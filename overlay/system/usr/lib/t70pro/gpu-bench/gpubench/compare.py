# gpubench.compare: verdicts on the records of a round
# SPDX-License-Identifier: GPL-3.0-or-later
"""Pairs the results of a round and gives each comparison of the plan its
numbers and its verdict.

compare reads files only: the round directory (plan.json, ROUND, the boot
directories with their PROGRESS lines, inventories and step results). It
runs on any machine on a copied round directory and never changes a record;
what it writes is REPORT.txt and report.json, each replaced whole.

What enters a bound. A result counts when its status is valid: it ran to its
end, its output parsed and no void rule applies. Of the attempts of one
repetition the last valid one counts. A result whose shell readings are
indirect only (flag shell_reading_indirect, or an off-screen step whose
evidence has no exact shell reading) counts only while the plan's
stats.indirect_shell_ok is true; otherwise it is void with the rule
shell_unverified. Fewer than stats.min_valid counting results on a side
leave a line VOID; a workload whose plan entry has "judged": false shows
its ratio without a bound instead, and "-" where a verdict would be.

Before any ratio the two sides must agree: kind, binary, size, scene list,
variant, the surface the output describes, the uclamp read-back, and for
conditions that pin the GPU clock the pinned clock and whether CPU and DRAM
floors were applied. A ratio across WSI variants is therefore never formed
between the stacks. A vkmark line also needs, for each side's boot, the
inventory probe of its variant to show that the selected swapchain format
is the named one.

The verdict rule and the boot term are in stats. The scene set of a line
is the scenes that ran in every counting result of both sides; a scene that
runs in H and not in K makes the line FAIL, one that does not run in H is
listed and left out. A suite FAILs also when one of its scenes is FAIL with
a ratio of medians below stats.scene_floor. The two boots of H that a
comparison's bracket names give the boot term; when they differ by more
than stats.bracket_tolerance the line is UNDECIDED, and without enough
results in both the line is provisional.

vkmark lines: a variant "shipped" (the driver's own presentation path) is
never judged. A variant "equal" is judged only when the within comparison
of equal against shipped on H shows that the variable acts, unless
stats.vk_equal_trust is set.

The result "as shipped" of a workload combines the comparisons as-shipped
and as-shipped-top (H held at its top): FAIL when either is FAIL, PASS when
both are PASS, VOID when as-shipped is VOID, UNDECIDED otherwise. With
stats.require_h_top false it is as-shipped alone.

A comparison of the plan may name its "rule". "throughput" (the default),
the bound on frames per second above, is the only rule there is; a line of
a comparison with any other rule is VOID "no such rule". Workloads of
other kinds enter through workloads.register() and compare like these as
long as their parser reports scenes with frame-rate intervals.

--rejudge recomputes every result's voids from its stored evidence, its
kernel.txt and its parsed output with the void rules, kernel patterns and
renderer patterns of the plan given, without touching the records.

main() returns 10 when a judged result is FAIL, 11 when none is FAIL but
one is UNDECIDED or VOID or there is no judged result, 0 when every judged
result is PASS.
"""
import collections
import copy
import hashlib
import importlib
import json
import os
import re
import sys
import types

from gpubench import SCHEMA, paths, records, stats
from gpubench.workloads import base, vkmark

PASS, FAIL, UNDECIDED, VOID = stats.PASS, stats.FAIL, stats.UNDECIDED, stats.VOID
NOT_JUDGED = "-"

VALID, VOID_STATUS, FAILED, SKIPPED = "valid", "void", "failed", "skipped"
RAN = (VALID, VOID_STATUS)

INDIRECT_FLAG = "shell_reading_indirect"
SHELL_UNVERIFIED = "shell_unverified"
# The rules gates.judge() decides; a re-judgement replaces exactly these.
JUDGE_RULES = frozenset((
    "clock_not_held", "clock_unverified", "clock_measured_off", "gpu_thermal_limit",
    "over_temperature", "cpu_thermal_limit", "gpu_cores_changed", "cpu_floor_not_held",
    "dram_not_held", "preroll_missing", "shell_drawing",
    "gpu_background", "background_load", "unit_restarted", "process_stopped",
    "kernel_gpu_error", "gpu_safe_point", "display_off"))
RENDERER_RULES = frozenset(base.RENDERER_RULES)

STATS_DEFAULTS = {"margin": 0.98, "scene_floor": 0.95, "bracket_tolerance": 0.01,
                  "instrument_tolerance": 0.005, "min_valid": 3, "require_h_top": True,
                  "vk_equal_trust": False, "wsi_effect_min": 0.01, "indirect_shell_ok": True}

AS_SHIPPED = "as-shipped"
AS_SHIPPED_TOP = "as-shipped-top"
EQUAL_CLOCK = "equal-clock"
THROUGHPUT = "throughput"

_BOOT_DIR = re.compile(r"^[hkx]-[0-9A-Za-z]+$")
_STEP_DIR = re.compile(r"^(\d{3,})-")
INVENTORY = "000-inventory"

# The conditions' module, loaded when a re-judgement needs it. A test puts
# a stand-in here.
gates_module = None


class RoundError(Exception):
    """The directory is not a round that can be compared."""


def _gates():
    return gates_module or importlib.import_module("gpubench.gates")


def _sha256_file(path):
    try:
        with open(path, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()
    except OSError:
        return None


def _read_text(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return None


def _get(obj, *keys, default=None):
    for key in keys:
        if not isinstance(obj, dict):
            return default
        obj = obj.get(key)
    return default if obj is None else obj


def _mhz(hz):
    return None if hz in (None, "") else int(round(float(hz) / 1e6))


# ---------------------------------------------------------------- the round

class Round:
    """A round directory as records: plan, events, boot directories,
    results, and what could not be read."""

    def __init__(self, path):
        self.path = os.path.abspath(path)
        self.name = os.path.basename(self.path.rstrip("/"))
        plan_file = os.path.join(self.path, "plan.json")
        self.plan = records.read_json(plan_file)
        if not isinstance(self.plan, dict):
            raise RoundError("%s has no readable plan.json: not a round directory" % self.path)
        sha = _read_text(os.path.join(self.path, "plan.sha256"))
        self.plan_sha256 = sha.split()[0] if sha and sha.split() else _sha256_file(plan_file)
        self.events = records.read_jsonl(os.path.join(self.path, "ROUND")) or []
        self.boot_dirs = []
        self.results = []
        self.unreadable = []
        self._load_boot_dirs()

    def _boot_dir_order(self):
        order = []
        for ev in self.events:
            if ev.get("event") == "boot-start" and ev.get("dir"):
                name = os.path.basename(str(ev["dir"]).rstrip("/"))
                if name not in order:
                    order.append(name)
        return order

    def _load_boot_dirs(self):
        try:
            names = sorted(os.listdir(self.path))
        except OSError as e:
            raise RoundError("%s: %s" % (self.path, e.strerror or e)) from None
        candidates = [n for n in names if os.path.isdir(os.path.join(self.path, n))
                      and (_BOOT_DIR.match(n) or os.path.exists(os.path.join(self.path, n, "PROGRESS")))]
        order = self._boot_dir_order()
        candidates.sort(key=lambda n: (order.index(n) if n in order else len(order), n))
        for name in candidates:
            self.boot_dirs.append(self._load_boot_dir(name))

    def _load_boot_dir(self, name):
        path = os.path.join(self.path, name)
        info = {"dir": name, "boot": None, "boot_id": None,
                "mode": {"h": "H", "k": "K", "x": "X"}.get(name[:1]),
                "progress": records.read_jsonl(os.path.join(path, "PROGRESS")) or [],
                "inventory": records.read_json(os.path.join(path, INVENTORY, "result.json")),
                "events": []}
        for ev in self.events:
            if ev.get("dir") and os.path.basename(str(ev["dir"]).rstrip("/")) == name:
                info["events"].append(ev)
                if ev.get("event") == "boot-start":
                    info["boot"] = ev.get("boot") or info["boot"]
                    info["boot_id"] = ev.get("boot_id") or info["boot_id"]
                    info["mode"] = ev.get("mode") or info["mode"]
        for step in sorted(os.listdir(path)):
            if not _STEP_DIR.match(step) or step == INVENTORY:
                continue
            step_path = os.path.join(path, step)
            if not os.path.isdir(step_path):
                continue
            res = records.read_json(os.path.join(step_path, "result.json"))
            if not isinstance(res, dict):
                self.unreadable.append({"where": name + "/" + step,
                                        "detail": "no result.json that parses"})
                continue
            if res.get("schema") != SCHEMA:
                self.unreadable.append({"where": name + "/" + step,
                                        "detail": "result.json of schema %r" % res.get("schema")})
                continue
            res["_dir"] = name + "/" + step
            res["_path"] = step_path
            res["_boot_dir"] = name
            info["boot"] = info["boot"] or res.get("boot")
            info["boot_id"] = info["boot_id"] or res.get("boot_id")
            info["mode"] = res.get("mode") or info["mode"]
            info["chip"] = info.get("chip") or res.get("chip")
            self.results.append(res)
        return info

    def boot_dir(self, name):
        for info in self.boot_dirs:
            if info["dir"] == name:
                return info
        return None


def _order_key(res):
    return (_get(res, "t", "start_wall", default=""), res.get("attempt") or 0, res.get("seq") or 0)


def _indirect(res):
    """True when the result's shell readings are indirect only."""
    if INDIRECT_FLAG in (res.get("flags") or []):
        return True
    shell = _get(res, "evidence", "shell")
    offscreen = _get(res, "cmd", "offscreen", default=False)
    return bool(offscreen and isinstance(shell, dict) and "gpu_kind" in shell
                and shell.get("gpu_kind") is None)


def _rejudge(res, plan):
    """The result's voids and status by the void rules and patterns of
    'plan'. Voids of other sources (the launcher's) stay as recorded."""
    status = res.get("status")
    if status not in RAN or not isinstance(res.get("evidence"), dict):
        return status, list(res.get("voids") or [])
    gates = _gates()
    evidence = copy.deepcopy(res["evidence"])
    kernel = _read_text(os.path.join(res["_path"], "kernel.txt"))
    if kernel is not None:
        found = gates.kernel_findings(kernel.splitlines(), plan.get("kernel_patterns") or {})
        evidence.setdefault("kernel", {})
        evidence["kernel"]["gpu_errors"] = found.get("gpu_errors", [])
        evidence["kernel"]["safe_point"] = found.get("safe_point", False)
    timed = bool(_get(res, "cmd", "timed_start") or res.get("kind") in ("glmark2", "vkmark"))
    preroll_not_ok = ("preroll_not_ok" in (res.get("flags") or [])
                      or "preroll_not_ok" in _get(res, "parsed", "flags", default=[]))
    if hasattr(gates, "context"):
        ctx = gates.context(res.get("mode"), res.get("condition"), res.get("applied"),
                            bool(_get(res, "cmd", "offscreen", default=False)), timed,
                            measure=(res.get("phase", "measure") == "measure"),
                            preroll_not_ok=preroll_not_ok)
    else:
        gpu = _get(res, "applied", "gpu", default={})
        ctx = {"stack": res.get("mode"), "condition": res.get("condition"),
               "offscreen": bool(_get(res, "cmd", "offscreen", default=False)),
               "pinned_hz": gpu.get("pinned_hz"), "limit_hz": gpu.get("limit_hz"),
               "cpu_floor": _get(res, "applied", "cpu_floor"),
               "cpu_top_khz": _get(res, "applied", "cpu_top_khz"),
               "dram_floor_hz": _get(res, "applied", "dram_floor_hz"),
               "timed": timed, "measure": res.get("phase", "measure") == "measure",
               "preroll_not_ok": preroll_not_ok}
    voids = [v for v in res.get("voids") or []
             if v.get("rule") not in JUDGE_RULES and v.get("rule") not in RENDERER_RULES
             and v.get("rule") != SHELL_UNVERIFIED and v.get("source") != "conditions"]
    for v in gates.judge(evidence, plan.get("void_rules") or {}, ctx):
        voids.append({"rule": v.get("rule"), "detail": v.get("detail", ""), "source": "conditions"})
    renderer = _get(res, "parsed", "renderer", default={})
    for v in base.check_renderer(renderer, res.get("mode"), plan.get("expected") or {}):
        voids.append(dict(v, source="parser"))
    return (VOID_STATUS if voids else VALID), voids


def judge_results(rnd, plan, rejudge=False):
    """Sets every result's effective "_status", "_voids" and "_indirect"."""
    indirect_ok = settings(plan)["indirect_shell_ok"]
    for res in rnd.results:
        if rejudge:
            status, voids = _rejudge(res, plan)
        else:
            status, voids = res.get("status"), list(res.get("voids") or [])
        res["_indirect"] = _indirect(res) and not any(
            v.get("rule") == "shell_drawing" for v in voids)
        if status == VALID and res["_indirect"] and not indirect_ok:
            status = VOID_STATUS
            voids.append({"rule": SHELL_UNVERIFIED, "source": "compare",
                          "detail": "the shell readings of this step are indirect only"})
        res["_status"] = status
        res["_voids"] = voids


def settings(plan):
    out = dict(STATS_DEFAULTS)
    out.update(plan.get("stats") or {})
    return out


# ---------------------------------------------------------------- sides

def plan_items(plan, boot, condition):
    """The workloads of the plan's blocks of (boot, condition), in order."""
    names = []
    for block in _get(plan, "boots", boot, "blocks", default=[]):
        if isinstance(block, dict) and block.get("condition") == condition:
            items = block.get("items")
            for item in items if isinstance(items, list) else []:
                name = item[0] if isinstance(item, (list, tuple)) and item else item
                if isinstance(name, str) and name not in names:
                    names.append(name)
    return names


def _is_kit_failure(res):
    """True when a failed step never got past the kit's own launch or start gate."""
    kind = res.get("failure_kind")
    if kind is not None:
        return kind == "kit"
    if _get(res, "launcher", "program_started") is False:
        return True
    detail = str(res.get("detail") or _get(res, "parsed", "detail", default="") or "")
    return detail.startswith(("launch:", "start gate:"))


class Side:
    """The measured results of one (plan boot, condition, workload)."""

    def __init__(self, rnd, boot, condition, workload):
        self.boot, self.condition, self.workload = boot, condition, workload
        self.label = "%s/%s" % (boot, condition)
        self.results = sorted(
            (r for r in rnd.results if r.get("phase") == "measure" and r.get("boot") == boot
             and r.get("condition") == condition and r.get("workload") == workload),
            key=_order_key)
        chosen = {}
        for res in self.results:
            if res["_status"] == VALID:
                chosen[res.get("rep")] = res
        self.valid = [chosen[k] for k in sorted(chosen, key=lambda k: (k is None, k or 0))]
        self.counts = collections.Counter(r["_status"] for r in self.results)
        self.rules = collections.Counter(
            v.get("rule") for r in self.results if r["_status"] != VALID for v in r["_voids"])
        self.ran = any(r["_status"] in RAN for r in self.results)
        self.indirect = any(r["_indirect"] for r in self.valid)
        self.boot_ids = sorted({r.get("boot_id") for r in self.valid if r.get("boot_id")})
        self.kit_failures = sum(1 for r in self.results if r["_status"] == FAILED and _is_kit_failure(r))
        self.program_failures = sum(1 for r in self.results if r["_status"] == FAILED and not _is_kit_failure(r))
        self.gpu_errors = sum(1 for r in self.results
                              if any(v.get("rule") == "kernel_gpu_error" for v in r["_voids"]))

    def describe(self):
        """How many results of each status, and the rules of the voids."""
        parts = ["%d valid" % len(self.valid)]
        for status in (VOID_STATUS, FAILED, SKIPPED):
            if self.counts.get(status):
                parts.append("%d %s" % (self.counts[status], status))
        if self.rules:
            parts.append("rules " + ", ".join("%s x%d" % (k, n) for k, n in sorted(self.rules.items())))
        return " ".join([self.label + ":"] + [", ".join(parts)])

    def values(self, getter):
        out = []
        for res in self.valid:
            value = getter(res)
            key = json.dumps(value, sort_keys=True)
            if key not in [json.dumps(v, sort_keys=True) for v in out]:
                out.append(value)
        return out

    def boot_dirs(self):
        return sorted({r["_boot_dir"] for r in self.valid})

    def mean_of(self, *keys):
        xs = [_get(r, *keys) for r in self.valid]
        xs = [float(x) for x in xs if isinstance(x, (int, float))]
        return sum(xs) / len(xs) if xs else None


def _spec(res):
    return res.get("spec") or {}


def _short(values):
    return " or ".join(json.dumps(v, sort_keys=True) if not isinstance(v, str) else v
                       for v in values) or "none"


def comparability(h, k, plan, check_variant=True, check_pin=True):
    """What makes the two sides' results incomparable; [] when nothing."""
    fields = [("kind", lambda r: r.get("kind")),
              ("binary", lambda r: _spec(r).get("binary")),
              ("size", lambda r: _spec(r).get("size")),
              ("scene list", lambda r: _spec(r).get("scenes")),
              ("surface", lambda r: _get(r, "parsed", "surface", default={})),
              ("uclamp read-back", lambda r: _get(r, "launcher", "uclamp_readback"))]
    if check_variant:
        fields.insert(4, ("variant", lambda r: _get(r, "cmd", "variant", default="")))
    if check_pin:
        fields += [("pinned clock", lambda r: _get(r, "applied", "gpu", "pinned_hz")),
                   ("CPU floor", lambda r: _get(r, "applied", "cpu_floor")),
                   ("DRAM floor", lambda r: _get(r, "applied", "dram_floor_hz"))]
    problems = []
    for label, getter in fields:
        vh, vk = h.values(getter), k.values(getter)
        if len(vh) > 1:
            problems.append("%s differs within %s (%s)" % (label, h.label, _short(vh)))
        if len(vk) > 1:
            problems.append("%s differs within %s (%s)" % (label, k.label, _short(vk)))
        if len(vh) == 1 and len(vk) == 1 and vh != vk:
            problems.append("%s %s / %s" % (label, _short(vh), _short(vk)))
    return problems


def _pins(plan, condition):
    return _get(plan, "conditions", condition, "gpu", "mode") == "pin"


# ---------------------------------------------------------------- probes

def _find_probes(obj, out):
    if isinstance(obj, dict):
        name = obj.get("name")
        if isinstance(name, str) and name.startswith("vkmark-surface-") and (
                "selected" in obj or "available" in obj):
            out.append(obj)
            return
        for value in obj.values():
            _find_probes(value, out)
    elif isinstance(obj, list):
        for value in obj:
            _find_probes(value, out)


def _boot_session(plan, boot):
    return _get(plan, "boots", boot, "session", default="lomiri")


def probe_problem(rnd, plan, side, spec):
    """Why the swapchain format of a vkmark side is not shown to be the
    named one, or None when every boot of the side's results shows it."""
    named = spec.get("pixel_format")
    if not named:
        return None
    key = vkmark.variant_key(spec)
    for dir_name in side.boot_dirs():
        info = rnd.boot_dir(dir_name) or {}
        mode = types.SimpleNamespace(stack=info.get("mode"), session=_boot_session(plan, side.boot))
        try:
            expected = [c for c in vkmark.inventory_commands(mode, plan)
                        if (c["wsi"], c["winsys"], c["named"], c["present"]) == key]
        except base.WorkloadError:
            expected = []
        names = [c["name"] for c in expected]
        found = []
        _find_probes(info.get("inventory"), found)
        probe = next((p for p in found if p.get("name") in names), None)
        if probe is None:
            probe = next((p for p in found
                          if (p.get("wsi"), p.get("winsys"), p.get("present")) == (key[0], key[1], key[3])
                          and vkmark.format_key(p.get("named")) == vkmark.format_key(named)), None)
        if probe is None and names:
            probe = _probe_from_files(os.path.join(rnd.path, dir_name, INVENTORY), names[0])
        if probe is None:
            return "format not recorded (%s)" % dir_name
        selected = probe.get("selected")
        if not selected:
            return "format not recorded (%s: the probe printed no selected format)" % dir_name
        if vkmark.format_key(selected) != vkmark.format_key(named):
            return "format not as named: %s (%s, named %s)" % (selected, dir_name, named)
    return None


def _probe_from_files(inventory_dir, name):
    try:
        files = sorted(os.listdir(inventory_dir))
    except OSError:
        return None
    for f in files:
        if name in f:
            text = _read_text(os.path.join(inventory_dir, f))
            if text is not None and "swapchain format" in text:
                found = vkmark.parse_probe(text)
                return {"name": name, "selected": found["selected"], "available": found["available"]}
    return None


# ---------------------------------------------------------------- numbers

def _scenes_of(res):
    return [s for s in _get(res, "parsed", "scenes", default=[]) if isinstance(s, dict)]


def _ok_everywhere(results):
    """The scene keys ok in every result, in the first result's order."""
    if not results:
        return []
    keys = [s.get("key") for s in _scenes_of(results[0]) if s.get("status") == "ok"]
    for res in results[1:]:
        ok = {s.get("key") for s in _scenes_of(res) if s.get("status") == "ok"}
        keys = [k for k in keys if k in ok]
    return keys


def _all_keys(results):
    keys = []
    for res in results:
        for s in _scenes_of(res):
            if s.get("key") not in keys:
                keys.append(s.get("key"))
    return keys


def _interval(res, key):
    for s in _scenes_of(res):
        if s.get("key") == key:
            return (s.get("fps_lo"), s.get("fps_hi"))
    raise KeyError(key)


def suite_values(results, scene_set):
    """One interval per result: the geometric mean over the scene set."""
    return [stats.geomean_interval([_interval(r, k) for k in scene_set]) for r in results]


def scene_split(h_results, k_results):
    """(scene set, ok in H but not in K, not ok in H), each in list order."""
    order = _all_keys(h_results + k_results)
    ok_h, ok_k = set(_ok_everywhere(h_results)), set(_ok_everywhere(k_results))
    return ([s for s in order if s in ok_h and s in ok_k],
            [s for s in order if s in ok_h and s not in ok_k],
            [s for s in order if s not in ok_h])


def _number_line(b):
    return {"n_h": b["n_h"], "n_k": b["n_k"], "median_h": b["median_h"], "median_k": b["median_k"],
            "ratio": b["ratio"], "lower": b["lower"], "upper": b["upper"],
            "position": b["position"], "df": b["df"], "t": b["t"], "se": b["se"]}


def measure(h_valid, k_valid, conf, delta=0.0):
    """The suite bound and the scene lines of two lists of results."""
    scene_set, not_in_k, not_in_h = scene_split(h_valid, k_valid)
    out = {"scene_set": scene_set, "not_in_k": not_in_k, "not_in_h": not_in_h,
           "suite": None, "scenes": []}
    if not scene_set:
        return out
    margin, min_valid = conf["margin"], conf["min_valid"]
    suite = stats.bound(suite_values(h_valid, scene_set), suite_values(k_valid, scene_set),
                        delta or 0.0, margin, min_valid)
    out["suite"] = suite
    for key in _all_keys(h_valid + k_valid):
        if key in scene_set:
            hv = [_interval(r, key) for r in h_valid]
            kv = [_interval(r, key) for r in k_valid]
            b = stats.bound(hv, kv, delta or 0.0, margin, min_valid)
            row = dict(_number_line(b), key=key, status="ok", verdict=b["verdict"])
            row["ratio_of_medians"] = (b["median_k"] / b["median_h"]
                                       if b["median_h"] and b["median_k"] else None)
        else:
            row = {"key": key, "status": "does not run in K" if key in not_in_k else "does not run in H",
                   "verdict": FAIL if key in not_in_k else None}
        out["scenes"].append(row)
    return out


# ---------------------------------------------------------------- lines

def _new_line(workload, spec):
    return {"workload": workload, "kind": spec.get("kind"), "variant": None,
            "size": spec.get("size"), "judged": spec.get("judged") is not False,
            "n_h": 0, "n_k": 0, "median_h": None, "median_k": None, "ratio": None,
            "lower": None, "upper": None, "position": None, "verdict": None,
            "provisional": None, "delta": None, "notes": [], "scenes": [],
            "indirect": None, "limit_mhz": None, "share_at_top": None, "share_at_limit": None,
            "reliability": None, "counts": {}}


def _variant(sides, spec, plan):
    for side in sides:
        for res in side.valid or side.results:
            v = _get(res, "cmd", "variant")
            if v is not None:
                return v
    if spec.get("kind") == "vkmark":
        try:
            return vkmark.wsi_variant(spec.get("wsi", "shipped"), plan)[1]
        except base.WorkloadError:
            return None
    return ""


def _is_shipped(spec):
    return spec.get("kind") == "vkmark" and (spec.get("wsi") or "shipped") == "shipped"


def _is_equal(spec):
    return spec.get("kind") == "vkmark" and spec.get("wsi") == "equal"


def _side_notes(line, h, k):
    line["counts"] = {"h": h.describe(), "k": k.describe()}
    line["reliability"] = {
        "h": {"program_failures": h.program_failures, "gpu_errors": h.gpu_errors},
        "k": {"program_failures": k.program_failures, "gpu_errors": k.gpu_errors},
    }
    if any((h.program_failures, h.gpu_errors, k.program_failures, k.gpu_errors)):
        line["notes"].append(
            "failures and GPU errors: H %d failed / %d kernel_gpu_error; K %d failed / %d kernel_gpu_error"
            % (h.program_failures, h.gpu_errors, k.program_failures, k.gpu_errors))
    flags = [name for name, side in (("H", h), ("K", k)) if side.indirect]
    if flags:
        line["indirect"] = "both" if len(flags) == 2 else flags[0]
        line["notes"].append("shell idleness: indirect (%s)" % line["indirect"])
    limits_h = h.values(lambda r: _get(r, "applied", "gpu", "limit_hz"))
    limits_k = k.values(lambda r: _get(r, "applied", "gpu", "limit_hz"))
    top_h, top_k = h.mean_of("evidence", "gpu", "share_at_top"), k.mean_of("evidence", "gpu", "share_at_top")
    line["share_at_top"] = {"h": top_h, "k": top_k}
    # Each side's time at its own limit: K's limit lies below the top of its
    # table, so its time at the top says nothing about whether it ran as
    # fast as it may. Results without the reading fall back to the top.
    at_h, at_k = _share_at_limit(h), _share_at_limit(k)
    line["share_at_limit"] = {"h": at_h, "k": at_k}
    if limits_h and limits_k:
        line["limit_mhz"] = {"h": [_mhz(x) for x in limits_h], "k": [_mhz(x) for x in limits_k]}
        if limits_h != limits_k:
            line["notes"].append(
                "limit differs: H %s MHz / K %s MHz; time at the limit: H %s / K %s"
                % ("/".join(str(_mhz(x)) for x in limits_h), "/".join(str(_mhz(x)) for x in limits_k),
                   _pct(at_h), _pct(at_k)))


def _share_at_limit(side):
    share = side.mean_of("evidence", "gpu", "share_at_limit")
    return share if share is not None else side.mean_of("evidence", "gpu", "share_at_top")


def _pct(share):
    return "-" if share is None else "%.1f %%" % (100.0 * share)


def _insufficient(line, h, k, min_valid):
    line["verdict"] = VOID
    line["notes"].insert(0, "fewer than %d valid results: %s; %s"
                         % (min_valid, h.describe(), k.describe()))


def bracket_term(rnd, plan, comp, workload, scene_set, conf):
    """(delta, reason): the boot term of a workload, or None with the reason
    the line is provisional."""
    bracket = comp.get("bracket")
    if not isinstance(bracket, dict) or not bracket.get("first") or not bracket.get("second"):
        return None, "no bracket"
    first = Side(rnd, bracket["first"][0], bracket["first"][1], workload)
    second = Side(rnd, bracket["second"][0], bracket["second"][1], workload)
    min_valid = conf["min_valid"]
    if len(first.valid) < min_valid or len(second.valid) < min_valid:
        return None, "the bracket %s / %s has %d and %d valid results" % (
            first.label, second.label, len(first.valid), len(second.valid))
    keys = [s for s in scene_set if s in set(_ok_everywhere(first.valid))
            and s in set(_ok_everywhere(second.valid))]
    if not keys:
        return None, "no scene of the line ran in both boots of the bracket"
    delta = stats.boot_term(suite_values(first.valid, keys), suite_values(second.valid, keys),
                            min_valid)
    return delta, None


def cross_line(rnd, plan, comp, workload, conf, effects, inst_checks=None):
    spec = _get(plan, "workloads", workload, default={})
    h = Side(rnd, comp["h"][0], comp["h"][1], workload)
    k = Side(rnd, comp["k"][0], comp["k"][1], workload)
    line = _new_line(workload, spec)
    line["variant"] = _variant((h, k), spec, plan)
    line["n_h"], line["n_k"] = len(h.valid), len(k.valid)
    if _is_shipped(spec):
        line["judged"] = False
    _side_notes(line, h, k)
    min_valid = conf["min_valid"]

    if comp.get("rule", THROUGHPUT) != THROUGHPUT:
        line["verdict"] = VOID
        line["notes"].insert(0, "no such rule: %s" % comp.get("rule"))
        return line
    if h.ran and not k.ran and k.program_failures:
        line["verdict"] = FAIL
        line["notes"].insert(0, "does not run in K (%s)" % k.describe())
        return _finish(line, spec, conf, effects, hard_fail=True)
    if h.ran and not k.ran and k.kit_failures:
        line["verdict"] = VOID
        line["notes"].insert(0, "the kit could not start the program in K (%s)" % k.describe())
        return line
    if not h.ran and h.counts.get(FAILED):
        line["verdict"] = VOID
        if h.kit_failures and not h.program_failures:
            line["notes"].insert(0, "the kit could not start the program in H (%s)" % h.describe())
        else:
            line["notes"].insert(0, "does not run in H (%s)" % h.describe())
        return line
    few = len(h.valid) < min_valid or len(k.valid) < min_valid
    if few and (line["judged"] or not h.valid or not k.valid):
        _insufficient(line, h, k, min_valid)
        return line
    problems = comparability(h, k, plan, True, _pins(plan, h.condition) and _pins(plan, k.condition))
    if problems:
        line["verdict"] = VOID
        line["notes"].insert(0, "not comparable: " + "; ".join(problems))
        return line
    if spec.get("kind") == "vkmark":
        problem = probe_problem(rnd, plan, h, spec) or probe_problem(rnd, plan, k, spec)
        if problem:
            line["verdict"] = VOID
            line["notes"].insert(0, problem)
            return line

    # Show the actual parsed surface size when it differs from the requested one.
    parsed_sizes = [s for s in h.values(lambda r: _get(r, "parsed", "surface", "size")) if s]
    if len(parsed_sizes) == 1:
        line["size"] = parsed_sizes[0]
        if spec.get("size") and parsed_sizes[0] != str(spec["size"]):
            line["notes"].append("surface size %s (requested %s)" % (parsed_sizes[0], spec["size"]))

    scene_set, _, _ = scene_split(h.valid, k.valid)
    delta, reason = bracket_term(rnd, plan, comp, workload, scene_set, conf)
    line["delta"] = delta
    provisional_parts = []
    if reason:
        provisional_parts.append(reason)
    for side in (h, k):
        if len(side.boot_ids) > 1:
            msg = "%s spans %d kernel boots" % (side.label, len(side.boot_ids))
            line["notes"].append(msg)
            provisional_parts.append(msg)
    line["provisional"] = "; ".join(provisional_parts) if provisional_parts else None
    m = measure(h.valid, k.valid, conf, delta)
    line["scenes"] = m["scenes"]
    if m["suite"] is None:
        line["verdict"] = VOID
        line["notes"].insert(0, "no scene runs on both sides")
        return line
    line.update(_number_line(m["suite"]))
    if few:
        # A workload that is not judged and has fewer repetitions than a
        # bound needs: its ratio is shown, nothing is decided.
        line["verdict"] = NOT_JUDGED
        line["notes"].append("fewer than %d valid results: no bound" % min_valid)
        return _finish(line, spec, conf, effects)
    verdict = m["suite"]["verdict"]
    if delta is not None and abs(delta) > conf["bracket_tolerance"]:
        verdict = UNDECIDED
        line["notes"].append("the two H boots differ by %.1f %%" % stats.percent(delta))
    low = [s for s in m["scenes"] if s.get("verdict") == FAIL and s["status"] == "ok"
           and s.get("ratio_of_medians") is not None and s["ratio_of_medians"] < conf["scene_floor"]]
    if low:
        verdict = FAIL
        line["notes"].append("scene below %.2f of H: %s" % (
            conf["scene_floor"], ", ".join(s["key"] for s in low)))
    if m["not_in_k"]:
        verdict = FAIL
        line["notes"].append("does not run in K: " + ", ".join(m["not_in_k"]))
    if m["not_in_h"]:
        line["notes"].append("does not run in H (left out): " + ", ".join(m["not_in_h"]))
    if (k.program_failures > 0 and h.program_failures == 0) or (k.gpu_errors > 0 and h.gpu_errors == 0):
        if line["judged"] and verdict == PASS:
            verdict = UNDECIDED
        line["notes"].append(
            "K had %d program failure(s) and %d kernel GPU error(s) that H did not have"
            % (k.program_failures, k.gpu_errors))
    if reason:
        if line["judged"] and verdict == PASS:
            verdict = UNDECIDED
            line["notes"].append("the two H boots were not compared: " + reason)
        else:
            line["notes"].append("provisional: " + reason)
    elif delta is not None:
        line["notes"].append("boot term %+.2f %%" % stats.percent(delta))
    if len(provisional_parts) > (1 if reason else 0) and line["judged"] and verdict == PASS:
        verdict = UNDECIDED
    if comp.get("role", "verdict") == "verdict" and inst_checks:
        tol = float(conf["instrument_tolerance"])
        for check in _applicable_instruments(plan, comp, spec.get("kind"), inst_checks):
            if not check["ok"]:
                if line["judged"] and verdict == PASS:
                    verdict = UNDECIDED
                if check["void"]:
                    line["notes"].append("instrument cost %s not measured (%s)" % (check["name"], check["void"]))
                elif check["lower"] is None or check["upper"] is None:
                    line["notes"].append("instrument cost %s has no bound" % check["name"])
                else:
                    line["notes"].append("instrument cost %s [%.3f, %.3f] outside [%.3f, %.3f]"
                                         % (check["name"], check["lower"], check["upper"], 1.0 - tol, 1.0 + tol))
    line["verdict"] = verdict
    return _finish(line, spec, conf, effects, hard_fail=bool(m["not_in_k"]))


def _finish(line, spec, conf, effects, hard_fail=False):
    """The rules that hold a computed verdict back. hard_fail is a FAIL
    because something does not run in K: no setting of the H side's
    presentation path changes that, so the WSI rule leaves it."""
    if _is_shipped(spec):
        line["notes"].append("as shipped: the H side includes the wrapper's presentation path")
    elif (_is_equal(spec) and line["verdict"] in (PASS, FAIL) and not hard_fail
          and not conf["vk_equal_trust"]):
        effect = effects.get(line["workload"])
        if not effect:
            line["verdict"] = UNDECIDED
            line["notes"].append("no sign that the H side follows MESA_VK_WSI_DEBUG")
    if not line["judged"]:
        if line["verdict"] in (PASS, FAIL, UNDECIDED):
            line["verdict"] = NOT_JUDGED
        for scene in line["scenes"]:
            if scene.get("verdict") in (PASS, FAIL, UNDECIDED):
                scene["verdict"] = NOT_JUDGED
    return line


def within_line(rnd, plan, comp, conf):
    """The ratio a/b of two results of one round, with its bounds."""
    a_ref, b_ref = comp["a"], comp["b"]
    spec_a = _get(plan, "workloads", a_ref[2], default={})
    spec_b = _get(plan, "workloads", b_ref[2], default={})
    a = Side(rnd, a_ref[0], a_ref[1], a_ref[2])
    b = Side(rnd, b_ref[0], b_ref[1], b_ref[2])
    line = {"name": comp.get("name"), "a": "/".join(a_ref), "b": "/".join(b_ref),
            "variant_a": _variant((a,), spec_a, plan), "variant_b": _variant((b,), spec_b, plan),
            "n_a": len(a.valid), "n_b": len(b.valid), "median_a": None, "median_b": None,
            "ratio": None, "lower": None, "upper": None, "position": None,
            "effect": False, "void": None, "notes": [], "scenes": [],
            "counts": {"a": a.describe(), "b": b.describe()}}
    if comp.get("rule", THROUGHPUT) != THROUGHPUT:
        line["void"] = "no such rule: %s" % comp.get("rule")
        return line
    if not a.valid or not b.valid:
        line["void"] = "no valid result on a side: %s; %s" % (a.describe(), b.describe())
        return line
    problems = comparability(b, a, plan, check_variant=False, check_pin=False)
    if problems:
        line["void"] = "not comparable: " + "; ".join(problems)
        return line
    for side, spec in ((a, spec_a), (b, spec_b)):
        if spec.get("kind") == "vkmark":
            problem = probe_problem(rnd, plan, side, spec)
            if problem:
                line["void"] = problem
                return line
    m = measure(b.valid, a.valid, conf, 0.0)
    if m["suite"] is None:
        line["void"] = "no scene runs in both"
        return line
    s = m["suite"]
    line.update(median_a=s["median_k"], median_b=s["median_h"], ratio=s["ratio"],
                lower=s["lower"], upper=s["upper"], position=s["position"])
    line["effect"] = stats.effect_shown(s["lower"], s["upper"], conf["wsi_effect_min"])
    if s["lower"] is None:
        line["notes"].append("fewer than %d valid results on a side: no bound" % conf["min_valid"])
    if a.indirect or b.indirect:
        line["notes"].append("shell idleness: indirect")
    for row in m["scenes"]:
        if row["status"] == "ok":
            row = dict(row, median_a=row["median_k"], median_b=row["median_h"])
        line["scenes"].append(row)
    return line


def instrument_checks(plan, within, conf):
    """Within comparisons that isolate an instrument switch (h_job_trace on H
    or k_profiling on K), judged against stats.instrument_tolerance."""
    tol = float(conf["instrument_tolerance"])
    checks = []
    for comp, line in within:
        a, b = comp["a"], comp["b"]
        if a[0] != b[0] or a[2] != b[2] or a[1] == b[1]:
            continue
        ca = _get(plan, "conditions", a[1], default={})
        cb = _get(plan, "conditions", b[1], default={})
        if (ca.get("gpu") != cb.get("gpu") or ca.get("cpu_floor") != cb.get("cpu_floor")
                or ca.get("dram_floor") != cb.get("dram_floor")):
            continue
        stack = _get(plan, "boots", a[0], "mode")
        instrument = None
        if stack == "H" and {ca.get("h_job_trace"), cb.get("h_job_trace")} == {0, 1}:
            instrument = "h_job_trace"
        elif stack == "K" and {ca.get("k_profiling"), cb.get("k_profiling")} == {0, 1}:
            instrument = "k_profiling"
        if instrument is None:
            continue
        lo, hi = line.get("lower"), line.get("upper")
        ok = (not line.get("void") and lo is not None and hi is not None
              and lo >= 1.0 - tol and hi <= 1.0 + tol)
        checks.append({"name": comp.get("name"), "stack": stack, "instrument": instrument,
                       "kind": _get(plan, "workloads", a[2], "kind"), "workload": a[2],
                       "ok": ok, "ratio": line.get("ratio"), "lower": lo, "upper": hi,
                       "void": line.get("void")})
    return checks


def _applicable_instruments(plan, comp, kind, checks):
    h_cond = _get(plan, "conditions", comp["h"][1], default={})
    k_cond = _get(plan, "conditions", comp["k"][1], default={})
    out = []
    for check in checks:
        if check["kind"] != kind:
            continue
        if check["stack"] == "H" and check["instrument"] == "h_job_trace" and h_cond.get("h_job_trace") == 1:
            out.append(check)
        elif check["stack"] == "K" and check["instrument"] == "k_profiling" and k_cond.get("k_profiling") == 1:
            out.append(check)
    return out


def wsi_effects(plan, within):
    """For each vkmark workload of variant "equal": whether a within
    comparison of it against a "shipped" variant on a stack H boot shows
    an effect."""
    effects = {}
    workloads = plan.get("workloads") or {}
    for comp, line in within:
        a, b = comp["a"], comp["b"]
        if _get(plan, "boots", a[0], "mode") != "H":
            continue
        if not _is_equal(workloads.get(a[2]) or {}) or not _is_shipped(workloads.get(b[2]) or {}):
            continue
        effects[a[2]] = effects.get(a[2], False) or bool(line.get("effect") and not line.get("void"))
    return effects


def sweep(rnd, plan, conf):
    """Frames per second against the pinned clock, per stack, and K/H at
    each point: from the workloads that run at two or more pinned
    frequencies in one boot. Each point takes the first boot of each stack,
    in the plan's order, that runs the workload in that condition."""
    conditions = plan.get("conditions") or {}
    pinned = {c: _get(conditions, c, "gpu", "mhz") for c in conditions if _pins(plan, c)}
    boots = list(plan.get("order") or (plan.get("boots") or {}).keys())
    found = collections.OrderedDict()
    for boot in boots:
        per = collections.defaultdict(list)
        for cond in pinned:
            for w in plan_items(plan, boot, cond):
                per[w].append(cond)
        for w, conds in per.items():
            if len({pinned.get(c) for c in conds}) >= 2:
                found.setdefault(w, set()).update(conds)
    out = []
    for w, conds in found.items():
        spec = _get(plan, "workloads", w, default={})
        points, variant = [], None
        for cond in sorted(conds, key=lambda c: (pinned.get(c) or 0)):
            point = {"condition": cond, "mhz": pinned.get(cond), "h": None, "k": None,
                     "ratio": None, "lower": None, "upper": None, "position": None, "void": None}
            sides = {}
            for name, stack in (("h", "H"), ("k", "K")):
                boot = next((b for b in boots if _get(plan, "boots", b, "mode") == stack
                             and w in plan_items(plan, b, cond)), None)
                if boot is None:
                    continue
                side = Side(rnd, boot, cond, w)
                sides[name] = side
                point[name] = {"boot": boot, "n": len(side.valid), "fps": None}
                keys = _ok_everywhere(side.valid)
                if keys:
                    point[name]["fps"] = stats.side(suite_values(side.valid, keys))["median"]
            if variant is None and sides:
                variant = _variant(list(sides.values()), spec, plan)
            h, k = sides.get("h"), sides.get("k")
            if h and k and h.valid and k.valid:
                problems = comparability(h, k, plan, True, True)
                problem = None
                if spec.get("kind") == "vkmark":
                    problem = probe_problem(rnd, plan, h, spec) or probe_problem(rnd, plan, k, spec)
                if problems:
                    point["void"] = "not comparable: " + "; ".join(problems)
                elif problem:
                    point["void"] = problem
                else:
                    m = measure(h.valid, k.valid, conf, 0.0)
                    if m["suite"] is not None:
                        s = m["suite"]
                        point.update(ratio=s["ratio"], lower=s["lower"], upper=s["upper"],
                                     position=s["position"])
            points.append(point)
        out.append({"workload": w, "variant": variant, "points": points})
    return out


# ---------------------------------------------------------------- summary

def combine(as_shipped, top, require_top):
    """The "as shipped" result of a workload from its two lines."""
    a = as_shipped["verdict"] if as_shipped else None
    t = top["verdict"] if top else None
    if a is None:
        return None
    if a == NOT_JUDGED:
        return NOT_JUDGED
    if not require_top:
        return a
    if FAIL in (a, t):
        return FAIL
    if a == PASS and t == PASS:
        return PASS
    if a == VOID:
        return VOID
    return UNDECIDED


def summarize(plan, comparisons, conf):
    by_name = {c["name"]: c for c in comparisons}
    def line_of(name, workload):
        comp = by_name.get(name)
        if not comp:
            return None
        return next((l for l in comp["lines"] if l["workload"] == workload), None)
    workloads = []
    for comp in comparisons:
        if comp["kind"] != "cross":
            continue
        for l in comp["lines"]:
            if l["workload"] not in workloads:
                workloads.append(l["workload"])
    rows = []
    for w in workloads:
        a, t, e = line_of(AS_SHIPPED, w), line_of(AS_SHIPPED_TOP, w), line_of(EQUAL_CLOCK, w)
        row = {"workload": w, "variant": (a or e or t or {}).get("variant"),
               "size": (a or e or t or {}).get("size"),
               "judged": any(l and l["judged"] for l in (a, t, e)),
               "as_shipped": combine(a, t, conf["require_h_top"]),
               "as_shipped_line": a["verdict"] if a else None,
               "as_shipped_top_line": t["verdict"] if t else None,
               "equal_clock": e["verdict"] if e else None, "notes": []}
        if a and conf["require_h_top"] and not t and row["as_shipped"] not in (NOT_JUDGED, FAIL, VOID):
            row["notes"].append("%s has no line for this workload" % AS_SHIPPED_TOP)
        if row["judged"] and any(l and l.get("provisional") for l in (a, t)):
            row["notes"].append("provisional")
        rows.append(row)
    return rows


def exit_code(summary, comparisons):
    """10 when a judged result is FAIL; 11 when none is FAIL but one is
    UNDECIDED or VOID, or nothing is judged; 0 otherwise."""
    verdicts = [r["as_shipped"] for r in summary if r["judged"] and r["as_shipped"] not in (None, NOT_JUDGED)]
    for comp in comparisons:
        if comp["kind"] == "cross" and comp.get("role") == "verdict" and comp["name"] not in (AS_SHIPPED, AS_SHIPPED_TOP):
            verdicts += [l["verdict"] for l in comp["lines"] if l["judged"] and l["verdict"] != NOT_JUDGED]
    if FAIL in verdicts:
        return 10
    if not verdicts or UNDECIDED in verdicts or VOID in verdicts:
        return 11
    for comp in comparisons:
        if comp["kind"] == "cross" and comp.get("role", "verdict") == "verdict":
            if any(l.get("judged") and l.get("provisional") for l in comp["lines"]):
                return 11
    return 0


# ---------------------------------------------------------------- round facts

def _inventory_value(info, rnd, keys, file_words):
    inv = info.get("inventory")
    stack = [inv]
    while stack:
        obj = stack.pop()
        if isinstance(obj, dict):
            for key in keys:
                if isinstance(obj.get(key), str) and obj[key].strip():
                    return obj[key].strip()
            stack.extend(obj.values())
        elif isinstance(obj, list):
            stack.extend(obj)
    try:
        files = sorted(os.listdir(os.path.join(rnd.path, info["dir"], INVENTORY)))
    except OSError:
        return None
    for f in files:
        if any(w in f for w in file_words):
            text = _read_text(os.path.join(rnd.path, info["dir"], INVENTORY, f))
            if text and text.strip():
                return text
    return None


def _image_version(text):
    if not text:
        return None
    if "=" not in text:
        return text.strip().splitlines()[0]
    fields = dict(re.findall(r"^([A-Z_]+)=\"?([^\"\n]*)\"?$", text, re.M))
    for key in ("IMAGE_VERSION", "BUILD_ID", "VERSION", "PRETTY_NAME"):
        if fields.get(key):
            return fields[key]
    return None


def boots_info(rnd, plan):
    out = []
    names = list(plan.get("order") or []) + [b for b in (plan.get("boots") or {}) if b not in (plan.get("order") or [])]
    for boot in names:
        dirs = []
        for info in rnd.boot_dirs:
            if info["boot"] != boot:
                continue
            kernel = _inventory_value(info, rnd, ("kernel", "proc_version", "kernel_version"), ("version",))
            image = _inventory_value(info, rnd, ("image", "image_version", "os_release"), ("os-release",))
            if kernel:
                kernel = kernel.strip().splitlines()[0]
                m = re.match(r"Linux version (\S+)", kernel)
                kernel = m.group(1) if m else kernel[:60]
            ends = [ev.get("event") for ev in info["events"]
                    if ev.get("event") in ("boot-done", "boot-unusable", "boot-interrupted")]
            dirs.append({"dir": info["dir"], "boot_id": info.get("boot_id"), "mode": info.get("mode"),
                         "chip": info.get("chip"), "kernel": kernel, "image": _image_version(image),
                         "end": ends[-1] if ends else None})
        out.append({"boot": boot, "mode": _get(plan, "boots", boot, "mode"), "dirs": dirs})
    return out


def differences(rnd, plan):
    """Run conditions per plan boot; differs marks those that are not the
    same in every boot that has a value."""
    per = collections.OrderedDict()

    def put(what, boot, value):
        if value in (None, "", [], {}):
            return
        per.setdefault(what, collections.OrderedDict()).setdefault(boot, [])
        if value not in per[what][boot]:
            per[what][boot].append(value)

    boot_of_dir = {info["dir"]: info["boot"] for info in rnd.boot_dirs}
    for ev in rnd.events:
        boot = ev.get("boot") or boot_of_dir.get(os.path.basename(str(ev.get("dir", ""))))
        if ev.get("event") == "start-temps":
            temps = ev.get("temps") or _get(ev, "now", "temps", default={})
            for zone in ("gpu2", "soc_max"):
                if zone in temps:
                    put("start temperature %s (C)" % zone, boot, temps[zone])
            put("start battery temperature (C)", boot, _get(ev, "battery", "temp_c"))
            put("start brightness", boot, ev.get("brightness"))
        if ev.get("event") and ev.get("ok") is False:
            put("start condition not reached", boot, ev.get("event") + (": " + str(ev["detail"]) if ev.get("detail") else ""))
        for flag in ev.get("flags") or []:
            put("round flags", boot, flag)
    for res in rnd.results:
        if res.get("phase") != "measure":
            continue
        boot, cond = res.get("boot"), res.get("condition")
        put("uclamp read-back", boot, _get(res, "launcher", "uclamp_readback"))
        gpu = _get(res, "applied", "gpu", default={})
        if gpu.get("limit_hz"):
            put("GPU limit %s (MHz)" % cond, boot, _mhz(gpu["limit_hz"]))
        if gpu.get("method"):
            put("pin method %s" % cond, boot, gpu["method"])
        if _get(res, "applied", "k_profiling") is not None:
            put("panfrost profiling %s" % cond, boot, _get(res, "applied", "k_profiling"))
        trace = _get(res, "applied", "h_job_trace")
        if isinstance(trace, dict):
            put("job trace %s" % cond, boot, "active" if trace.get("active") else "inactive")
        renderer = _get(res, "parsed", "renderer", default={})
        name = renderer.get("renderer") or renderer.get("device")
        if name:
            put("renderer %s" % renderer.get("api"), boot, name)
        if "warm_start" in (res.get("flags") or []):
            put("steps with warm_start", boot, "yes")
    out = []
    for what, by_boot in per.items():
        values = [json.dumps(v, sort_keys=True) for vs in by_boot.values() for v in vs]
        out.append({"what": what, "values": {b: vs for b, vs in by_boot.items()},
                    "differs": len(set(values)) > 1 or any(len(vs) > 1 for vs in by_boot.values())})
    return out


def problems(rnd):
    """Every step that did not give a valid result, with its rules."""
    out = []
    for res in rnd.results:
        if res["_status"] == VALID:
            continue
        out.append({"where": res["_dir"], "key": res.get("key"), "attempt": res.get("attempt"),
                    "status": res["_status"],
                    "rules": sorted({v.get("rule") for v in res["_voids"] if v.get("rule")}),
                    "detail": _get(res, "parsed", "detail", default="")
                    if res["_status"] == FAILED else ""})
    noted = set()
    for info in rnd.boot_dirs:
        ends = set()
        starts = {}
        for ev in info["progress"]:
            kind = ev.get("event")
            step = os.path.basename(str(ev.get("dir") or "").rstrip("/"))
            if kind == "start":
                starts[step] = ev
            elif kind in ("end", "interrupted"):
                ends.add(step)
            if kind == "skip":
                out.append({"where": info["dir"], "key": ev.get("key"), "attempt": ev.get("attempt"),
                            "status": SKIPPED, "rules": [ev.get("code")] if ev.get("code") else [],
                            "detail": ev.get("detail", "")})
            elif kind == "interrupted":
                where = "%s/%s" % (info["dir"], step)
                noted.add(where)
                out.append({"where": where, "key": ev.get("key"), "attempt": ev.get("attempt"),
                            "status": "interrupted", "rules": [], "detail": ""})
            elif kind == "condition" and ev.get("skipped"):
                out.append({"where": info["dir"], "key": ev.get("condition"), "attempt": None,
                            "status": "condition skipped",
                            "rules": [ev.get("code")] if ev.get("code") else [],
                            "detail": ev.get("detail", "")})
        for d, ev in starts.items():
            if d not in ends:
                where = "%s/%s" % (info["dir"], d)
                noted.add(where)
                out.append({"where": where, "key": ev.get("key"), "attempt": ev.get("attempt"),
                            "status": "interrupted", "rules": [],
                            "detail": "a start without an end"})
    for item in rnd.unreadable:
        if item["where"] not in noted:
            out.append({"where": item["where"], "key": None, "attempt": None,
                        "status": "interrupted", "rules": [], "detail": item["detail"]})
    return out


# ---------------------------------------------------------------- main

def analyse(rnd, plan, rejudge=False, judge_plan=None, judge_plan_sha256=None):
    """The whole comparison of a round as one dict (what report.json
    holds). 'plan' is the round's own plan: boots, conditions and
    workloads. 'judge_plan' (default: the same) gives the void rules,
    patterns, statistics settings and comparisons."""
    judge_plan = judge_plan or plan
    merged = dict(plan)
    for key in ("stats", "void_rules", "kernel_patterns", "expected", "comparisons"):
        if key in judge_plan:
            merged[key] = judge_plan[key]
    conf = settings(merged)
    judge_results(rnd, merged, rejudge)

    comps = [c for c in merged.get("comparisons") or [] if isinstance(c, dict)]
    within = []
    for comp in comps:
        if comp.get("kind") == "within":
            within.append((comp, within_line(rnd, merged, comp, conf)))
    effects = wsi_effects(merged, within)
    inst_checks = instrument_checks(merged, within, conf)

    comparisons = []
    for comp in comps:
        if comp.get("kind") != "cross":
            continue
        h_items = plan_items(merged, comp["h"][0], comp["h"][1])
        k_items = plan_items(merged, comp["k"][0], comp["k"][1])
        lines = [cross_line(rnd, merged, comp, w, conf, effects, inst_checks) for w in h_items if w in k_items]
        bracket = comp.get("bracket") or None
        exists = None
        if isinstance(bracket, dict) and bracket.get("second"):
            exists = any(r.get("boot") == bracket["second"][0] and r.get("condition") == bracket["second"][1]
                         and r.get("phase") == "measure" and r["_status"] == VALID for r in rnd.results)
        comparisons.append({"name": comp.get("name"), "kind": "cross", "role": comp.get("role", "verdict"),
                            "h": comp["h"], "k": comp["k"], "bracket": bracket,
                            "bracket_exists": exists, "lines": lines})

    summary = summarize(merged, comparisons, conf)
    code = exit_code(summary, comparisons)
    counts = {"lines": dict(collections.Counter(l["verdict"] for c in comparisons for l in c["lines"])),
              "summary": dict(collections.Counter(r["as_shipped"] for r in summary if r["as_shipped"]))}
    return {"schema": SCHEMA, "round": rnd.name, "round_dir": rnd.path,
            "plan_sha256": rnd.plan_sha256, "rejudged": bool(rejudge),
            "judge_plan_sha256": judge_plan_sha256 or rnd.plan_sha256,
            "stats": conf, "boots": boots_info(rnd, plan), "differences": differences(rnd, plan),
            "summary": summary, "instrument_costs": inst_checks, "comparisons": comparisons,
            "within": [line for _, line in within], "sweep": sweep(rnd, merged, conf),
            "problems": problems(rnd), "counts": counts, "exit": code}


def current_round():
    """The round named by <log>/current, or None."""
    base_dir = paths.log_base()
    text = _read_text(os.path.join(base_dir, "current"))
    if not text or not text.strip():
        return None
    return os.path.join(base_dir, text.strip().splitlines()[0])


def main(round_dir=None, plan_path=None, rejudge=False, out_dir=None):
    """Compares a round and writes REPORT.txt and report.json into out_dir
    (default: the round directory). Returns 0, 10 or 11 (see the module's
    text); a directory that is no round raises RoundError."""
    from gpubench import report
    if round_dir is None:
        round_dir = current_round()
        if round_dir is None:
            raise RoundError("no current round under %s" % paths.log_base())
    rnd = Round(round_dir)
    judge_plan, judge_sha = None, None
    if plan_path:
        judge_plan = records.read_json(plan_path)
        if not isinstance(judge_plan, dict):
            raise RoundError("%s is no readable plan" % plan_path)
        judge_sha = _sha256_file(plan_path)
    analysis = analyse(rnd, rnd.plan, rejudge, judge_plan, judge_sha)
    target = out_dir or rnd.path
    os.makedirs(target, exist_ok=True)
    text = report.render(analysis)
    records.replace_json(os.path.join(target, "report.json"), analysis)
    records.replace_text(os.path.join(target, "REPORT.txt"), text)
    sys.stdout.write(report.render_short(analysis))
    sys.stdout.write("report: %s\n" % os.path.join(target, "REPORT.txt"))
    sys.stdout.flush()
    return analysis["exit"]
