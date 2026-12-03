# Tests of gpubench.compare and gpubench.report on made-up rounds.
# SPDX-License-Identifier: GPL-3.0-or-later
"""compare on made-up rounds: the verdict of each kind of line, the rules
that hold a verdict back, the probe check, the shell-reading rule, the
re-judgement, the report files and the exit codes."""
import contextlib
import copy
import hashlib
import io
import json
import math
import os
import shutil
import sys
import tempfile
import types
import unittest
import unittest.mock

HERE = os.path.dirname(os.path.abspath(__file__))
TREE = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.abspath(os.environ.get("T70_BENCH_LIB") or os.path.join(
    TREE, "overlay/system/usr/lib/t70pro/gpu-bench")))

try:
    from gpubench import records  # noqa: F401
except ImportError:
    # The records module stands in for itself where it is not there: compare
    # needs only these four functions of it.
    import gpubench

    def _read_json(path):
        try:
            with open(path) as f:
                return json.load(f)
        except (OSError, ValueError):
            return None

    def _read_jsonl(path):
        try:
            with open(path) as f:
                lines = f.read().split("\n")
        except OSError:
            return []
        out = []
        for line in lines:
            try:
                out.append(json.loads(line))
            except ValueError:
                pass
        return [o for o in out if isinstance(o, dict)]

    def _replace(path, text):
        with open(path + ".tmp", "w") as f:
            f.write(text)
        os.replace(path + ".tmp", path)

    records = types.ModuleType("gpubench.records")
    records.read_json = _read_json
    records.read_jsonl = _read_jsonl
    records.replace_text = _replace
    records.replace_json = lambda p, o: _replace(p, json.dumps(o, sort_keys=True, indent=1))
    sys.modules["gpubench.records"] = records
    gpubench.records = records

from gpubench import compare, report, stats  # noqa: E402

GL_SCENES = {"build:use-vbo=true": 400.0, "shading:shading=phong": 150.0, "jellyfish": 60.0}
VK_SCENES = {"vertex:device-local=true": 1200.0, "effect2d:kernel=blur": 600.0, "desktop": 300.0}
LOW = [1.0, 1.002, 0.998, 1.001, 0.999]
NOISY = [1.0, 1.08, 0.92, 1.06, 0.94]

GL = {"kind": "glmark2", "binary": "glmark2-es2-wayland", "size": "2240x1400", "scenes": "glmark2-subset",
      "duration_s": 5.0, "preroll": "shading:shading=phong", "preroll_s": 3.0, "offscreen": True,
      "context": "session", "timeout_s": 300, "judged": True}
VK = {"kind": "vkmark", "binary": "vkmark", "winsys": "headless", "size": "2240x1400",
      "scenes": "vkmark-default", "duration_s": 5.0, "preroll": "shading:shading=phong",
      "preroll_s": 3.0, "present": "mailbox", "pixel_format": "B8G8R8A8_SRGB", "offscreen": True,
      "context": "session", "timeout_s": 300}

PLAN = {
    "schema": 1, "name": "test", "uclamp_min": 410,
    "stats": {"margin": 0.98, "scene_floor": 0.95, "bracket_tolerance": 0.01, "min_valid": 3,
              "require_h_top": True, "vk_equal_trust": False, "wsi_effect_min": 0.01,
              "indirect_shell_ok": True},
    "void_rules": {"other_cpu_share_max": 0.06},
    "kernel_patterns": {"interest": "(?i)mali", "gpu_error": "(?i)fault", "safe_point": "MFGPLL is at"},
    "expected": {"software": "(?i)llvmpipe|lavapipe",
                 "H": {"gles": "^(?!.*Panfrost)Mali-G57", "vulkan": "^Wrapper\\(Mali-G57"},
                 "K": {"gles": "^Mali-G57.*\\(Panfrost\\)", "vulkan": "^(?!Wrapper)Mali-G57"},
                 "X": {"gles": ".", "vulkan": "."}},
    "wsi_env": {"shipped": {}, "equal": {"MESA_VK_WSI_DEBUG": "sw,linear"}},
    "conditions": {"A": {"title": "as shipped", "gpu": {"mode": "as_is"}},
                   "AT": {"title": "H at its top", "gpu": {"mode": "top"}},
                   "B": {"title": "equal clock", "gpu": {"mode": "pin", "mhz": 921}},
                   "S390": {"title": "sweep", "gpu": {"mode": "pin", "mhz": 390}}},
    "workloads": {
        "gl": GL,
        "gl-small": dict(GL, size="800x600", judged=False),
        "gl-sweep": dict(GL, judged=False),
        "vk-shipped": dict(VK, wsi="shipped", judged=False),
        "vk-equal": dict(VK, wsi="equal", judged=True)},
    "order": ["H1", "K1", "H2"],
    "boots": {
        "H1": {"mode": "H", "blocks": [
            {"condition": "A", "items": [["gl", 5], ["vk-shipped", 5], ["vk-equal", 5], ["gl-small", 3]]},
            {"condition": "AT", "items": [["gl", 5], ["vk-equal", 5]]},
            {"condition": "B", "items": [["gl", 5], ["vk-equal", 5], ["gl-sweep", 1]]},
            {"condition": "S390", "items": [["gl-sweep", 1]]}]},
        "K1": {"mode": "K", "blocks": [
            {"condition": "A", "items": [["gl", 5], ["vk-shipped", 5], ["vk-equal", 5], ["gl-small", 3]]},
            {"condition": "B", "items": [["gl", 5], ["vk-equal", 5], ["gl-sweep", 1]]},
            {"condition": "S390", "items": [["gl-sweep", 1]]}]},
        "H2": {"mode": "H", "blocks": [
            {"condition": "B", "items": [["gl", 3], ["vk-equal", 3]]},
            {"condition": "A", "items": [["gl", 3], ["vk-equal", 3]]}]}},
    "comparisons": [
        {"name": "as-shipped", "kind": "cross", "role": "verdict", "h": ["H1", "A"], "k": ["K1", "A"],
         "bracket": {"first": ["H1", "A"], "second": ["H2", "A"]}},
        {"name": "as-shipped-top", "kind": "cross", "role": "verdict", "h": ["H1", "AT"], "k": ["K1", "A"],
         "bracket": {"first": ["H1", "B"], "second": ["H2", "B"]}},
        {"name": "equal-clock", "kind": "cross", "role": "beside", "h": ["H1", "B"], "k": ["K1", "B"],
         "bracket": {"first": ["H1", "B"], "second": ["H2", "B"]}},
        {"name": "wsi-effect-h", "kind": "within", "a": ["H1", "A", "vk-equal"], "b": ["H1", "A", "vk-shipped"]}],
}

BOOT_DIRS = {"H1": "h-11111111", "K1": "k-22222222", "H2": "h-33333333"}
MODES = {"H1": "H", "K1": "K", "H2": "H"}
LIMIT_HZ = {"H": 1003000000, "K": 921000000}
RENDERER = {("H", "glmark2"): "Mali-G57 MC2", ("K", "glmark2"): "Mali-G57 MC2 (Panfrost)",
            ("H", "vkmark"): "Wrapper(Mali-G57 MC2)", ("K", "vkmark"): "Mali-G57 MC2"}


def probe(wsi, selected="B8G8R8A8Srgb"):
    return {"name": "vkmark-surface-%s-headless" % wsi, "rc": 0, "named": "B8G8R8A8_SRGB",
            "available": ["B8G8R8A8Unorm", "B8G8R8A8Srgb"], "selected": selected,
            "wsi": wsi, "winsys": "headless", "present": "mailbox"}


class RoundMaker:
    """Writes a round directory in the records' layout."""

    def __init__(self, base, plan=None):
        self.plan = copy.deepcopy(plan or PLAN)
        self.dir = os.path.join(base, "r001-test")
        os.makedirs(self.dir)
        text = json.dumps(self.plan, sort_keys=True, indent=1)
        with open(os.path.join(self.dir, "plan.json"), "w") as f:
            f.write(text)
        self.sha = hashlib.sha256(text.encode()).hexdigest()
        with open(os.path.join(self.dir, "plan.sha256"), "w") as f:
            f.write(self.sha + "\n")
        self.events = [{"event": "round-start", "round": "r001-test", "plan_sha256": self.sha}]
        self.seq = {}
        self.started = set()

    def boot(self, boot, probes=None):
        name = BOOT_DIRS[boot]
        if boot in self.started:
            return name
        self.started.add(boot)
        os.makedirs(os.path.join(self.dir, name, "000-inventory"))
        self.events.append({"event": "boot-start", "boot": boot, "dir": name,
                            "boot_id": name[2:] * 4, "mode": MODES[boot], "resumed": False})
        self.events.append({"event": "start-temps", "boot": boot, "dir": name,
                            "temps": {"gpu2": 31.0 if boot != "H2" else 33.5},
                            "battery": {"temp_c": 29.0}, "brightness": 120})
        inv = {"schema": 1, "kind": "inventory", "stack": MODES[boot],
               "probes": probes if probes is not None else [probe("shipped"), probe("equal")]}
        with open(os.path.join(self.dir, name, "000-inventory", "result.json"), "w") as f:
            json.dump(inv, f)
        with open(os.path.join(self.dir, name, "000-inventory", "proc-version.txt"), "w") as f:
            f.write("Linux version 6.12.38-t70pro (builder@host) #1 SMP PREEMPT\n")
        return name

    def result(self, boot, cond, workload, rep, factor=1.0, attempt=1, status="valid", voids=(),
               flags=(), phase="measure", scene_status=None, size=None, variant=None,
               evidence=None, limit_hz=None):
        mode = MODES[boot]
        name = self.boot(boot)
        spec = self.plan["workloads"][workload]
        kind = spec["kind"]
        seq = self.seq[name] = self.seq.get(name, 0) + 1
        step = "%03d-%s-%s-%s-a%d" % (seq, cond, workload, "w" if phase == "warmup" else "r%d" % rep, attempt)
        scenes = []
        table = GL_SCENES if kind == "glmark2" else VK_SCENES
        for key, base_fps in table.items():
            st = (scene_status or {}).get(key, "ok")
            row = {"key": key, "name": "[%s]" % key.split(":")[0], "status": st, "fps_lo": None,
                   "fps_hi": None, "frame_ms": None, "cpu_busy": None, "shader_ms": None}
            if st == "ok":
                fps = base_fps * factor
                if kind == "glmark2":
                    ms = round(1000.0 / fps, 3)
                    row.update(frame_ms=ms, fps_lo=1000.0 / (ms + 0.0005), fps_hi=1000.0 / (ms - 0.0005))
                else:
                    n = int(fps)
                    row.update(fps_lo=float(n), fps_hi=float(n + 1))
            scenes.append(row)
        if kind == "glmark2":
            surface = {"size": size or spec["size"], "frame_end": "finish",
                       "config": "buf=32 r=8 g=8 b=8 a=8 depth=24 stencil=0 samples=0"}
            renderer = {"api": "gles", "vendor": "x", "renderer": RENDERER[(mode, kind)], "version": "x"}
            var = ""
        else:
            surface = {"size": size or spec["size"], "format": spec["pixel_format"], "present": spec["present"]}
            renderer = {"api": "vulkan", "device": RENDERER[(mode, kind)], "vendor_id": "0x13B5",
                        "driver_version": "1"}
            var = "wsi=sw,linear" if spec.get("wsi") == "equal" else "wsi=shipped"
        gpu_mode = self.plan["conditions"][cond]["gpu"]["mode"]
        pinned = self.plan["conditions"][cond]["gpu"].get("mhz")
        res = {
            "schema": 1, "key": "%s/%s/%s/%s/r%d" % (boot, cond, phase, workload, 0 if phase == "warmup" else rep),
            "attempt": attempt, "seq": seq, "dir": step, "round": "r001-test", "boot": boot,
            "boot_id": name[2:] * 4, "mode": mode, "chip": "MT6789", "condition": cond, "phase": phase,
            "workload": workload, "kind": kind, "rep": rep, "spec": spec,
            "cmd": {"argv": [spec["binary"]], "env": {}, "variant": var if variant is None else variant,
                    "offscreen": True, "context": "session", "timeout_s": 300},
            "t": {"start_wall": "T%s-%06d" % (name, seq), "go_mono": 0.0, "timed_start_mono": 1.0,
                  "end_mono": 30.0, "wall_s": 30.0},
            "exit": {"rc": 0 if status != "failed" else 1, "timed_out": False, "signal": None},
            "launcher": {"unit": "t70pro-gpu-bench-%d-a%d.service" % (seq, attempt), "pid": 1000 + seq,
                         "user": "phablet", "uclamp_min": 410, "uclamp_readback": 410},
            "applied": {"condition": cond, "gpu": {"mode": gpu_mode, "method": "fix" if gpu_mode == "pin" else gpu_mode,
                                                   "pinned_hz": pinned * 1000000 if pinned else None,
                                                   "limit_hz": limit_hz or LIMIT_HZ[mode]},
                        "cpu_floor": {"policy0": 2000000} if gpu_mode == "pin" else None,
                        "dram_floor_hz": 3718000000 if gpu_mode == "pin" else None,
                        "k_profiling": 1 if mode == "K" else None,
                        "h_job_trace": {"wanted": 1, "active": True} if mode == "H" else None},
            "gate": {"ok": True},
            "evidence": evidence or {"cpu": {"other_share": 0.01},
                                     "shell": {"gpu_kind": "engine_ns" if mode == "K" else "jobs"},
                                     "gpu": {"share_at_top": 0.95 if mode == "H" else 1.0},
                                     "kernel": {"gpu_errors": [], "safe_point": False}},
            "parsed": {"ok": status != "failed", "detail": "" if status != "failed" else "no score line",
                       "renderer": renderer, "surface": surface, "scenes": scenes, "voids": [], "flags": []},
            "voids": [{"rule": r, "detail": "made up", "source": "conditions"} for r in voids],
            "flags": list(flags), "status": status}
        path = os.path.join(self.dir, name, step)
        os.makedirs(path)
        with open(os.path.join(path, "result.json"), "w") as f:
            json.dump(res, f, sort_keys=True, indent=1)
        with open(os.path.join(path, "kernel.txt"), "w") as f:
            f.write("")
        with open(os.path.join(self.dir, name, "PROGRESS"), "a") as f:
            f.write(json.dumps({"event": "start", "seq": seq, "dir": step, "key": res["key"],
                                "attempt": attempt}) + "\n")
            f.write(json.dumps({"event": "end", "seq": seq, "dir": step, "key": res["key"],
                                "attempt": attempt, "status": status, "voids": list(voids)}) + "\n")
        return path

    def fill(self, factor=lambda boot, cond, workload, rep: 1.0, noise=LOW, boots=("H1", "K1", "H2"),
             skip=lambda boot, cond, workload, rep: False, **kw):
        """Every repetition of the plan's chosen boots, valid, with
        factor() and the noise pattern applied."""
        for boot in boots:
            for block in self.plan["boots"][boot]["blocks"]:
                for workload, reps in block["items"]:
                    for rep in range(1, reps + 1):
                        if skip(boot, block["condition"], workload, rep):
                            continue
                        f = factor(boot, block["condition"], workload, rep) * noise[(rep - 1) % len(noise)]
                        self.result(boot, block["condition"], workload, rep, factor=f, **kw)
        return self

    def close(self):
        with open(os.path.join(self.dir, "ROUND"), "w") as f:
            for ev in self.events:
                f.write(json.dumps(ev) + "\n")
        return self.dir


def k_factor(k=1.0, h_equal_gain=1.05, h2=1.0):
    """K at k times H; the equal variant h_equal_gain times the shipped one
    in both stacks (with a gain other than 1 the variable acts); the second
    H boot at h2 times the first."""
    def f(boot, cond, workload, rep):
        v = 1.0
        if MODES[boot] == "K":
            v *= k
        if boot == "H2":
            v *= h2
        if workload == "vk-equal":
            v *= h_equal_gain
        if cond == "S390":
            v *= 0.45
        return v
    return f


def line(analysis, comparison, workload):
    comp = next(c for c in analysis["comparisons"] if c["name"] == comparison)
    return next(l for l in comp["lines"] if l["workload"] == workload)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="gpubench-compare-")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def maker(self, plan=None):
        return RoundMaker(self.tmp, plan)

    def analyse(self, round_dir, plan=None, rejudge=False):
        rnd = compare.Round(round_dir)
        return compare.analyse(rnd, rnd.plan, rejudge, plan)


class Verdicts(Base):
    def test_level_passes(self):
        a = self.analyse(self.maker().fill(k_factor(1.0)).close())
        gl = line(a, "as-shipped", "gl")
        self.assertEqual(gl["verdict"], "PASS", gl["notes"])
        self.assertEqual((gl["n_h"], gl["n_k"]), (5, 5))
        self.assertEqual(gl["position"], "level")
        self.assertIsNone(gl["provisional"])
        self.assertAlmostEqual(gl["ratio"], 1.0, places=3)
        self.assertEqual(line(a, "equal-clock", "gl")["verdict"], "PASS")
        row = next(r for r in a["summary"] if r["workload"] == "gl")
        self.assertEqual(row["as_shipped"], "PASS")
        self.assertEqual(row["equal_clock"], "PASS")

    def test_k_three_percent_behind_fails(self):
        a = self.analyse(self.maker().fill(k_factor(0.97)).close())
        gl = line(a, "as-shipped", "gl")
        self.assertEqual(gl["verdict"], "FAIL", gl["notes"])
        self.assertEqual(gl["position"], "behind")
        self.assertLess(gl["upper"], 0.98)
        self.assertEqual(a["exit"], 10)

    def test_k_five_percent_ahead_passes(self):
        a = self.analyse(self.maker().fill(k_factor(1.05)).close())
        gl = line(a, "as-shipped", "gl")
        self.assertEqual(gl["verdict"], "PASS")
        self.assertEqual(gl["position"], "ahead")
        self.assertGreater(gl["lower"], 1.0)

    def test_noisy_is_undecided(self):
        a = self.analyse(self.maker().fill(k_factor(1.0), noise=NOISY).close())
        gl = line(a, "as-shipped", "gl")
        self.assertEqual(gl["verdict"], "UNDECIDED")
        self.assertLess(gl["lower"], 0.98)
        self.assertGreater(gl["upper"], 0.98)

    def test_void_repetition_is_left_out(self):
        m = self.maker().fill(k_factor(1.0), skip=lambda b, c, w, r: (b, c, w, r) == ("K1", "A", "gl", 3))
        m.result("K1", "A", "gl", 3, factor=0.5, attempt=1, status="void", voids=["shell_drawing"])
        m.result("K1", "A", "gl", 3, factor=LOW[2], attempt=2)
        a = self.analyse(m.close())
        gl = line(a, "as-shipped", "gl")
        self.assertEqual(gl["n_k"], 5)
        self.assertEqual(gl["verdict"], "PASS", gl["notes"])
        voided = [p for p in a["problems"] if p["status"] == "void"]
        self.assertEqual(len(voided), 1)
        self.assertEqual(voided[0]["rules"], ["shell_drawing"])

    def test_scene_missing_in_k_fails(self):
        m = self.maker().fill(k_factor(1.0), boots=("H1", "H2"))
        m.fill(k_factor(1.0), boots=("K1",), scene_status={"jellyfish": "unsupported"})
        a = self.analyse(m.close())
        gl = line(a, "as-shipped", "gl")
        self.assertEqual(gl["verdict"], "FAIL")
        self.assertTrue(any("does not run in K: jellyfish" in n for n in gl["notes"]))
        self.assertEqual([s["status"] for s in gl["scenes"]][-1], "does not run in K")

    def test_scene_missing_in_h_is_left_out(self):
        m = self.maker().fill(k_factor(1.0), boots=("K1",))
        m.fill(k_factor(1.0), boots=("H1", "H2"), scene_status={"jellyfish": "failed"})
        gl = line(self.analyse(m.close()), "as-shipped", "gl")
        self.assertEqual(gl["verdict"], "PASS")
        self.assertTrue(any("does not run in H (left out): jellyfish" in n for n in gl["notes"]))

    def test_k_that_never_runs_fails(self):
        m = self.maker().fill(k_factor(1.0), skip=lambda b, c, w, r: b == "K1" and w == "gl")
        for rep in range(1, 6):
            m.result("K1", "A", "gl", rep, status="failed")
        gl = line(self.analyse(m.close()), "as-shipped", "gl")
        self.assertEqual(gl["verdict"], "FAIL")
        self.assertIn("does not run in K", gl["notes"][0])

    def test_sizes_differ_is_void(self):
        m = self.maker().fill(k_factor(1.0), boots=("H1", "H2"))
        m.fill(k_factor(1.0), boots=("K1",), size="1120x700")
        gl = line(self.analyse(m.close()), "as-shipped", "gl")
        self.assertEqual(gl["verdict"], "VOID")
        self.assertIn("not comparable", gl["notes"][0])
        self.assertIn("surface", gl["notes"][0])

    def test_no_ratio_across_wsi_variants(self):
        m = self.maker().fill(k_factor(1.0), boots=("H1", "H2"))
        m.fill(k_factor(1.0), boots=("K1",), variant="wsi=shipped")
        vk = line(self.analyse(m.close()), "as-shipped", "vk-equal")
        self.assertEqual(vk["verdict"], "VOID")
        self.assertIn("variant", vk["notes"][0])
        self.assertIsNone(vk["ratio"])

    def test_limit_differs_is_noted(self):
        gl = line(self.analyse(self.maker().fill(k_factor(1.0)).close()), "as-shipped", "gl")
        self.assertTrue(any(n.startswith("limit differs: H 1003 MHz / K 921 MHz") for n in gl["notes"]))
        self.assertEqual(gl["share_at_top"], {"h": 0.95, "k": 1.0})

    def test_unknown_rule_is_void(self):
        plan = copy.deepcopy(PLAN)
        plan["comparisons"][0]["rule"] = "headroom"
        gl = line(self.analyse(self.maker(plan).fill(k_factor(1.0)).close()), "as-shipped", "gl")
        self.assertEqual(gl["verdict"], "VOID")
        self.assertIn("no such rule", gl["notes"][0])


class Vulkan(Base):
    def test_shipped_is_never_judged(self):
        a = self.analyse(self.maker().fill(k_factor(0.5)).close())
        vk = line(a, "as-shipped", "vk-shipped")
        self.assertEqual(vk["verdict"], "-")
        self.assertTrue(any("as shipped: the H side includes" in n for n in vk["notes"]))
        self.assertIsNotNone(vk["ratio"])

    def test_equal_with_an_effect_on_h_is_judged(self):
        a = self.analyse(self.maker().fill(k_factor(1.05, h_equal_gain=1.05)).close())
        within = next(w for w in a["within"] if w["name"] == "wsi-effect-h")
        self.assertTrue(within["effect"])
        self.assertEqual(line(a, "as-shipped", "vk-equal")["verdict"], "PASS")

    def test_equal_without_an_effect_is_undecided(self):
        a = self.analyse(self.maker().fill(k_factor(1.05, h_equal_gain=1.0)).close())
        within = next(w for w in a["within"] if w["name"] == "wsi-effect-h")
        self.assertFalse(within["effect"])
        vk = line(a, "as-shipped", "vk-equal")
        self.assertEqual(vk["verdict"], "UNDECIDED")
        self.assertIn("no sign that the H side follows MESA_VK_WSI_DEBUG", vk["notes"])

    def test_equal_trusted(self):
        plan = copy.deepcopy(PLAN)
        plan["stats"]["vk_equal_trust"] = True
        a = self.analyse(self.maker(plan).fill(k_factor(1.05, h_equal_gain=1.0)).close())
        self.assertEqual(line(a, "as-shipped", "vk-equal")["verdict"], "PASS")

    def test_probe_format_not_as_named_is_void(self):
        m = self.maker()
        m.boot("H1", probes=[probe("shipped"), probe("equal", selected="B8G8R8A8Unorm")])
        a = self.analyse(m.fill(k_factor(1.05)).close())
        vk = line(a, "as-shipped", "vk-equal")
        self.assertEqual(vk["verdict"], "VOID")
        self.assertIn("format not as named: B8G8R8A8Unorm", vk["notes"][0])

    def test_probe_missing_is_void(self):
        m = self.maker()
        m.boot("K1", probes=[])
        vk = line(self.analyse(m.fill(k_factor(1.05)).close()), "as-shipped", "vk-equal")
        self.assertEqual(vk["verdict"], "VOID")
        self.assertIn("format not recorded", vk["notes"][0])

    def test_probe_read_from_its_output_file(self):
        m = self.maker()
        name = m.boot("K1", probes=[])
        with open(os.path.join(m.dir, name, "000-inventory", "vkmark-surface-equal-headless.txt"), "w") as f:
            f.write("Debug: SwapchainWindowSystem: Available surface format eB8G8R8A8Srgb\n"
                    "Debug: SwapchainWindowSystem: Selected swapchain format eB8G8R8A8Srgb\n")
        vk = line(self.analyse(m.fill(k_factor(1.05)).close()), "as-shipped", "vk-equal")
        self.assertEqual(vk["verdict"], "PASS", vk["notes"])


class Bracket(Base):
    def test_no_second_h_boot_is_undecided(self):
        a = self.analyse(self.maker().fill(k_factor(1.0), boots=("H1", "K1")).close())
        gl = line(a, "as-shipped", "gl")
        self.assertEqual(gl["verdict"], "UNDECIDED")
        self.assertEqual(a["exit"], 11)
        self.assertIn("0 valid results", gl["provisional"])
        self.assertTrue(any(n.startswith("the two H boots were not compared:") for n in gl["notes"]), gl["notes"])
        comp = next(c for c in a["comparisons"] if c["name"] == "as-shipped")
        self.assertFalse(comp["bracket_exists"])

    def test_two_h_boots_two_percent_apart_are_undecided(self):
        a = self.analyse(self.maker().fill(k_factor(1.0, h2=1.02)).close())
        gl = line(a, "as-shipped", "gl")
        self.assertEqual(gl["verdict"], "UNDECIDED")
        self.assertTrue(any(n.startswith("the two H boots differ by 2.0 %") for n in gl["notes"]), gl["notes"])
        self.assertAlmostEqual(gl["delta"], math.log(1.02), places=2)

    def test_bracket_with_two_valid_values_is_undecided(self):
        m = self.maker().fill(k_factor(1.0), skip=lambda b, c, w, r: (b, c, w, r) == ("H2", "A", "gl", 3))
        m.result("H2", "A", "gl", 3, status="failed")
        a = self.analyse(m.close())
        gl = line(a, "as-shipped", "gl")
        self.assertIn("2 valid results", gl["provisional"])
        self.assertEqual(gl["verdict"], "UNDECIDED")
        self.assertEqual(a["exit"], 11)

    def test_no_bracket_is_undecided(self):
        plan = copy.deepcopy(PLAN)
        del plan["comparisons"][0]["bracket"]
        a = self.analyse(self.maker(plan).fill(k_factor(1.0)).close())
        gl = line(a, "as-shipped", "gl")
        self.assertEqual(gl["provisional"], "no bracket")
        self.assertEqual(gl["verdict"], "UNDECIDED")
        self.assertEqual(a["exit"], 11)


class AsShipped(Base):
    def test_both_needed(self):
        self.assertEqual(compare.combine({"verdict": "PASS"}, {"verdict": "PASS"}, True), "PASS")
        self.assertEqual(compare.combine({"verdict": "PASS"}, {"verdict": "FAIL"}, True), "FAIL")
        self.assertEqual(compare.combine({"verdict": "VOID"}, {"verdict": "FAIL"}, True), "FAIL")
        self.assertEqual(compare.combine({"verdict": "VOID"}, {"verdict": "PASS"}, True), "VOID")
        self.assertEqual(compare.combine({"verdict": "PASS"}, {"verdict": "UNDECIDED"}, True), "UNDECIDED")
        self.assertEqual(compare.combine({"verdict": "PASS"}, None, True), "UNDECIDED")
        self.assertEqual(compare.combine({"verdict": "PASS"}, None, False), "PASS")

    def test_h_at_its_top_decides_too(self):
        def f(boot, cond, workload, rep):
            v = k_factor(1.0)(boot, cond, workload, rep)
            return v * 1.04 if (boot, cond) == ("H1", "AT") else v
        a = self.analyse(self.maker().fill(f).close())
        self.assertEqual(line(a, "as-shipped", "gl")["verdict"], "PASS")
        self.assertEqual(line(a, "as-shipped-top", "gl")["verdict"], "FAIL")
        self.assertEqual(next(r for r in a["summary"] if r["workload"] == "gl")["as_shipped"], "FAIL")


class ShellReadings(Base):
    def test_indirect_admitted_and_marked(self):
        m = self.maker().fill(k_factor(1.0), boots=("H1", "H2"))
        m.fill(k_factor(1.0), boots=("K1",), flags=["shell_reading_indirect"])
        gl = line(self.analyse(m.close()), "as-shipped", "gl")
        self.assertEqual(gl["verdict"], "PASS")
        self.assertIn("shell idleness: indirect (K)", gl["notes"])

    def test_indirect_refused_is_shell_unverified(self):
        plan = copy.deepcopy(PLAN)
        plan["stats"]["indirect_shell_ok"] = False
        m = self.maker(plan).fill(k_factor(1.0), boots=("H1", "H2"))
        m.fill(k_factor(1.0), boots=("K1",), flags=["shell_reading_indirect"])
        a = self.analyse(m.close())
        gl = line(a, "as-shipped", "gl")
        self.assertEqual(gl["verdict"], "VOID")
        self.assertEqual(gl["n_k"], 0)
        self.assertIn("shell_unverified", gl["notes"][0])
        self.assertTrue(all("shell_unverified" in p["rules"] for p in a["problems"]
                            if p["where"].startswith("k-")))

    def test_evidence_without_exact_reading_counts_as_indirect(self):
        plan = copy.deepcopy(PLAN)
        plan["stats"]["indirect_shell_ok"] = False
        m = self.maker(plan).fill(k_factor(1.0), boots=("H1", "H2"))
        m.fill(k_factor(1.0), boots=("K1",), evidence={"shell": {"gpu_kind": None}, "cpu": {"other_share": 0.0}})
        self.assertEqual(line(self.analyse(m.close()), "as-shipped", "gl")["verdict"], "VOID")


class Rejudge(Base):
    def stub_gates(self):
        def judge(evidence, rules, ctx):
            share = evidence["cpu"]["other_share"]
            if share > rules["other_cpu_share_max"]:
                return [{"rule": "background_load", "detail": "%.2f" % share, "stop_boot": False}]
            return []
        return types.SimpleNamespace(
            judge=judge, kernel_findings=lambda lines, patterns: {"gpu_errors": [], "safe_point": False})

    def test_rejudge_with_another_threshold(self):
        ev = {"cpu": {"other_share": 0.05}, "shell": {"gpu_kind": "jobs"}, "gpu": {"share_at_top": 1.0},
              "kernel": {"gpu_errors": [], "safe_point": False}}
        round_dir = self.maker().fill(k_factor(1.0), evidence=ev).close()
        before = {}
        for d, _, files in os.walk(round_dir):
            if "result.json" in files:
                with open(os.path.join(d, "result.json"), "rb") as f:
                    before[d] = f.read()
        strict = copy.deepcopy(PLAN)
        strict["void_rules"]["other_cpu_share_max"] = 0.04
        plan_file = os.path.join(self.tmp, "strict.json")
        with open(plan_file, "w") as f:
            json.dump(strict, f)
        with unittest.mock.patch.object(compare, "gates_module", self.stub_gates()):
            with contextlib.redirect_stdout(io.StringIO()):
                plain = compare.main(round_dir, out_dir=os.path.join(self.tmp, "plain"))
                code = compare.main(round_dir, plan_file, rejudge=True, out_dir=os.path.join(self.tmp, "re"))
                loose = compare.main(round_dir, None, rejudge=True, out_dir=os.path.join(self.tmp, "loose"))
        self.assertEqual(plain, 0)
        self.assertEqual(loose, 0)
        self.assertEqual(code, 11)
        with open(os.path.join(self.tmp, "re", "report.json")) as f:
            a = json.load(f)
        self.assertTrue(a["rejudged"])
        with open(plan_file, "rb") as f:
            self.assertEqual(a["judge_plan_sha256"], hashlib.sha256(f.read()).hexdigest())
        gl = line(a, "as-shipped", "gl")
        self.assertEqual(gl["verdict"], "VOID")
        self.assertTrue(all("background_load" in p["rules"] for p in a["problems"]))
        with open(os.path.join(self.tmp, "re", "REPORT.txt")) as f:
            self.assertIn("re-judged", f.read())
        for d, data in before.items():
            with open(os.path.join(d, "result.json"), "rb") as f:
                self.assertEqual(f.read(), data)


class ReportFiles(Base):
    def run_main(self, round_dir):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = compare.main(round_dir)
        return code, out.getvalue()

    def test_report_and_exit_codes(self):
        round_dir = self.maker().fill(k_factor(1.0)).close()
        code, printed = self.run_main(round_dir)
        self.assertEqual(code, 0)
        self.assertIn("REPORT.txt", printed)
        with open(os.path.join(round_dir, "REPORT.txt")) as f:
            text = f.read()
        for lineno, l in enumerate(text.splitlines(), 1):
            self.assertLessEqual(len(l), 100, "line %d: %r" % (lineno, l))
        for title in ("1. Boots", "2. Conditions that differed", "3. Summary", "4. Comparisons",
                      "5. Within comparisons", "6. Clock sweep", "7. Steps without a valid result",
                      "8. Counts"):
            self.assertIn(title, text)
        self.assertIn("6.12.38-t70pro", text)
        self.assertIn("start temperature gpu2 (C): H1 31.0 | K1 31.0 | H2 33.5", text)
        with open(os.path.join(round_dir, "report.json")) as f:
            a = json.load(f)
        self.assertEqual(a["exit"], 0)
        self.assertEqual(a["counts"]["summary"].get("PASS"), 2)

    def test_fail_gives_ten_and_undecided_eleven(self):
        self.assertEqual(self.run_main(self.maker().fill(k_factor(0.9)).close())[0], 10)
        shutil.rmtree(self.tmp)
        os.makedirs(self.tmp)
        self.assertEqual(self.run_main(self.maker().fill(k_factor(1.0), noise=NOISY).close())[0], 11)

    def test_sweep_table(self):
        a = self.analyse(self.maker().fill(k_factor(0.9)).close())
        sweep = next(s for s in a["sweep"] if s["workload"] == "gl-sweep")
        self.assertEqual([(p["condition"], p["mhz"]) for p in sweep["points"]], [("S390", 390), ("B", 921)])
        for p in sweep["points"]:
            self.assertAlmostEqual(p["ratio"], 0.9, places=2)
            self.assertIsNone(p["lower"])
        self.assertAlmostEqual(sweep["points"][0]["h"]["fps"] / sweep["points"][1]["h"]["fps"], 0.45, places=2)

    def test_problems_list_interrupted_and_skipped(self):
        m = self.maker().fill(k_factor(1.0))
        name = m.boot("K1")
        with open(os.path.join(m.dir, name, "PROGRESS"), "a") as f:
            f.write(json.dumps({"event": "skip", "key": "K1/A/measure/gl/r9", "attempt": 1,
                                "code": "idle", "detail": "the idle gate did not open"}) + "\n")
            f.write(json.dumps({"event": "start", "seq": 99, "dir": "099-A-gl-r9-a2",
                                "key": "K1/A/measure/gl/r9", "attempt": 2}) + "\n")
        os.makedirs(os.path.join(m.dir, name, "099-A-gl-r9-a2"))
        with open(os.path.join(m.dir, name, "099-A-gl-r9-a2", "result.json"), "w") as f:
            f.write('{"schema": 1, "key": ')
        a = self.analyse(m.close())
        kinds = {(p["status"], p["where"]) for p in a["problems"]}
        self.assertIn(("skipped", name), kinds)
        self.assertIn(("interrupted", name + "/099-A-gl-r9-a2"), kinds)
        self.assertEqual(sum(1 for p in a["problems"] if p["where"].endswith("099-A-gl-r9-a2")), 1)

    def test_not_a_round(self):
        with self.assertRaises(compare.RoundError):
            compare.Round(self.tmp)


class Render(unittest.TestCase):
    def test_empty_analysis_renders(self):
        a = {"round": "r", "plan_sha256": "x", "stats": {}, "boots": [], "differences": [],
             "summary": [], "comparisons": [], "within": [], "sweep": [], "problems": [],
             "counts": {}, "exit": 11}
        text = report.render(a)
        self.assertIn("8. Counts", text)
        self.assertTrue(report.render_short(a).endswith("\n"))


class MeasurementValidityFixes(Base):
    def _all_results(self, root):
        out = []
        for bdir in sorted(os.listdir(root)):
            full = os.path.join(root, bdir)
            if not os.path.isdir(full):
                continue
            for step in sorted(os.listdir(full)):
                rpath = os.path.join(full, step, "result.json")
                if os.path.isfile(rpath):
                    out.append(rpath)
        return out

    def _edit_json(self, path, fn):
        with open(path, encoding="utf-8") as f:
            obj = json.load(f)
        if fn(obj):
            with open(path, "w", encoding="utf-8") as f:
                json.dump(obj, f)
            return True
        return False

    def test_floor_values_must_match_between_stacks(self):
        m = self.maker().fill(k_factor(1.0))
        changed = sum(self._edit_json(p, lambda r: (
            r.get("boot") == "K1" and r.get("condition") == "B"
            and (r["applied"].__setitem__("dram_floor_hz", 2400000000) or True)
        )) for p in self._all_results(m.dir))
        self.assertGreater(changed, 0)
        eq = line(self.analyse(m.close()), "equal-clock", "gl")
        self.assertEqual(eq["verdict"], "VOID")
        self.assertTrue(any("DRAM floor" in n for n in eq["notes"]), eq["notes"])

    def test_kit_failure_on_k_is_void_not_fail(self):
        m = self.maker().fill(k_factor(1.0), skip=lambda b, c, w, r: (b, c, w) == ("K1", "A", "gl"))
        for r in (1, 2, 3):
            step = m.result("K1", "A", "gl", r, status="failed")
            self._edit_json(os.path.join(step, "result.json"), lambda res: (
                res.update(failure_kind="kit", detail="launch: systemd-run unreachable") or True
            ))
        gl = line(self.analyse(m.close()), "as-shipped", "gl")
        self.assertEqual(gl["verdict"], "VOID")
        self.assertTrue(any("could not start" in n for n in gl["notes"]), gl["notes"])

    def test_retried_gpu_errors_on_k_hold_back_pass(self):
        m = self.maker().fill(k_factor(1.02))
        m.result("K1", "A", "gl", 1, attempt=1, status="void", voids=("kernel_gpu_error",))
        gl = line(self.analyse(m.close()), "as-shipped", "gl")
        self.assertEqual(gl["verdict"], "UNDECIDED")
        self.assertEqual(gl["reliability"]["k"]["gpu_errors"], 1)
        self.assertTrue(any("kernel GPU error" in n for n in gl["notes"]), gl["notes"])

    def test_multi_boot_side_is_noted_and_undecided(self):
        m = self.maker().fill(k_factor(1.02))
        changed = sum(self._edit_json(p, lambda r: (
            r.get("boot") == "K1" and r.get("condition") == "A"
            and r.get("workload") == "gl" and r.get("rep") == 3
            and (r.__setitem__("boot_id", "bbbb0002-0000-0000-0000-000000000002") or True)
        )) for p in self._all_results(m.dir))
        self.assertEqual(changed, 1)
        gl = line(self.analyse(m.close()), "as-shipped", "gl")
        self.assertEqual(gl["verdict"], "UNDECIDED")
        self.assertTrue(any("spans 2 kernel boots" in n for n in gl["notes"]), gl["notes"])

    def test_parsed_surface_size_is_shown_in_line_and_summary(self):
        m = self.maker().fill(k_factor(1.02))
        changed = sum(self._edit_json(p, lambda r: (
            r.get("workload") == "gl"
            and (r["parsed"]["surface"].__setitem__("size", "2560x1512") or True)
        )) for p in self._all_results(m.dir))
        self.assertGreater(changed, 0)
        a = self.analyse(m.close())
        gl = line(a, "as-shipped", "gl")
        self.assertEqual(gl["size"], "2560x1512")
        self.assertTrue(any("surface size 2560x1512" in n for n in gl["notes"]), gl["notes"])
        row = next(r for r in a["summary"] if r["workload"] == "gl")
        self.assertEqual(row["size"], "2560x1512")
        text = report.render(a)
        self.assertIn("2560x1512", text)
        self.assertIn("PASS means K/H lower bound >= 0.98", text)

    def test_instrument_cost_outside_tolerance_holds_back_verdict(self):
        plan = copy.deepcopy(PLAN)
        for cond in plan["conditions"].values():
            cond.setdefault("cpu_floor", cond["gpu"]["mode"] == "pin")
            cond.setdefault("dram_floor", cond["gpu"]["mode"] == "pin")
            cond["k_profiling"] = 1
            cond["h_job_trace"] = 1
        plan["conditions"]["BN"] = {"gpu": {"mode": "pin", "mhz": 921}, "cpu_floor": True,
                                    "dram_floor": True, "k_profiling": 0, "h_job_trace": 0}
        plan["boots"]["H1"]["blocks"].append({"condition": "BN", "items": [["gl", 3]]})
        plan["comparisons"].append({"name": "h-trace-gl", "kind": "within",
                                    "a": ["H1", "B", "gl"], "b": ["H1", "BN", "gl"]})
        # Trace slows H by 2 % (outside [0.995, 1.005]): as-shipped gl cannot PASS.
        def slow_trace(b, c, w, r):
            return 1.02 if (b, c, w) == ("H1", "BN", "gl") else k_factor(1.02)(b, c, w, r)
        a = self.analyse(self.maker(plan).fill(slow_trace).close(), plan)
        gl = line(a, "as-shipped", "gl")
        self.assertEqual(gl["verdict"], "UNDECIDED")
        self.assertTrue(any("instrument cost h-trace-gl" in n for n in gl["notes"]), gl["notes"])
        self.assertIn("instrument cost h-trace-gl", report.render(a))
        # Within tolerance: PASS holds.
        other = tempfile.mkdtemp(prefix="gpubench-compare-ok-")
        self.addCleanup(shutil.rmtree, other, True)
        a_ok = self.analyse(RoundMaker(other, plan).fill(k_factor(1.02)).close(), plan)
        self.assertEqual(line(a_ok, "as-shipped", "gl")["verdict"], "PASS")


if __name__ == "__main__":
    unittest.main()
