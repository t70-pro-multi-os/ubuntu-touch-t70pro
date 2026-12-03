# gpubench.plan: the run plan, its checks, and the order of the steps.
# SPDX-License-Identifier: GPL-3.0-or-later
"""The run plan.

A plan names conditions (how the GPU clock, the CPU and DRAM floors and the
GPU instruments are set), workloads (a program and its options), boots (the
tablet boots of a round, each in one stack, as blocks of one condition with
the workloads it runs and how often) and the comparisons the report makes.

validate() refuses a plan that names anything it does not define, so that a
spelling mistake shows before the first step instead of as a gap in the
report after hours. The key input_injection is refused: the kit has no way
to press anything on the tablet.

Order of a block: one warm-up per distinct (kind, binary, scene list), with
the first item that has it, whose results are never counted; then pass 1,
which is repetition 1 of every item in the order given, then pass 2 with
repetition 2 of every item that has one, and so on. Round robin puts the
session's drift into the spread of every workload's values instead of into
the difference between two workloads.
"""
import hashlib
import json
import numbers
import re

from . import paths

GPU_MODES = ("as_is", "top", "pin")
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,40}$")
MAX_WAIT_S = 3600
SAMPLER_RANGE = (0.05, 60.0)
RELEASE_TEMP_RANGE = (60.0, 85.0)
BOOT_MODES = ("H", "K", "X")
CONTEXTS = ("session", "system")
SESSIONS = ("lomiri", "headless")
GATE_EST_S = 30
DEFAULT_EST_S = 60
DEFAULT_PLAN = "plan.json"
EXIT_USAGE = 2
EXIT_NOT_HERE = 3


class PlanError(Exception):
    """The plan cannot be used: code is the exit status, detail the reason."""

    def __init__(self, detail, code=EXIT_NOT_HERE):
        super().__init__(detail)
        self.detail = detail
        self.code = code


def default_path():
    return paths.share(DEFAULT_PLAN)


def sha256(text):
    return hashlib.sha256(text.encode("utf-8") if isinstance(text, str) else text).hexdigest()


def load(path, kinds=None):
    """(plan, text) of a plan file, validated."""
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
    except OSError as err:
        raise PlanError("cannot read the plan %s: %s" % (path, err.strerror))
    try:
        plan = json.loads(text)
    except ValueError as err:
        raise PlanError("the plan %s is no valid JSON: %s" % (path, err))
    validate(plan, kinds)
    return plan, text


def dumps(plan):
    """The text a round stores as its plan.json."""
    return json.dumps(plan, sort_keys=True, indent=1, ensure_ascii=False) + "\n"


def _is_num(value):
    return isinstance(value, numbers.Real) and not isinstance(value, bool)


def _injection(obj, where="plan"):
    """The place of an input_injection key set to true, or None."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k == "input_injection" and v not in (False, None, 0):
                return where
            found = _injection(v, "%s.%s" % (where, k))
            if found:
                return found
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            found = _injection(v, "%s[%d]" % (where, i))
            if found:
                return found
    return None


def _pair(value, n):
    return isinstance(value, list) and len(value) == n and all(isinstance(v, str) for v in value)


def _check_name(name, what):
    if not isinstance(name, str) or not _NAME.match(name) or ".." in name:
        raise PlanError("%s %r is not a valid name" % (what, name))


def _block_conditions(plan, boot):
    return {b.get("condition") for b in plan["boots"][boot].get("blocks", [])}


def _block_reps(plan, boot, cond):
    reps = {}
    for b in plan["boots"][boot].get("blocks", []):
        if b.get("condition") == cond:
            for workload, n in b.get("items", []):
                reps[workload] = reps.get(workload, 0) + n
    return reps


def _is_judged(plan, workload):
    spec = plan["workloads"].get(workload) or {}
    if spec.get("judged") is False:
        return False
    if spec.get("kind") == "vkmark" and (spec.get("wsi") or "shipped") == "shipped":
        return False
    return True


def validate(plan, kinds=None):
    """Raises PlanError for the first thing that is wrong with the plan."""
    if not isinstance(plan, dict):
        raise PlanError("the plan is no JSON object")
    if plan.get("schema") != 1:
        raise PlanError("the plan has schema %r; this kit reads schema 1" % plan.get("schema"))
    where = _injection(plan)
    if where:
        raise PlanError("%s: input_injection is not available" % where)
    for key in ("conditions", "workloads", "boots"):
        if not isinstance(plan.get(key), dict) or not plan[key]:
            raise PlanError("the plan has no %s" % key)
    attempts = plan.get("attempts_max", 3)
    if not isinstance(attempts, int) or isinstance(attempts, bool) or attempts < 1:
        raise PlanError("attempts_max must be a whole number of at least 1")
    extra = plan.get("limit_extra_s", 20)
    if not (_is_num(extra) and 0 <= extra <= MAX_WAIT_S):
        raise PlanError("limit_extra_s must be between 0 and %d seconds" % MAX_WAIT_S)
    readback = plan.get("readback_wait_s")
    if readback is not None and not (_is_num(readback) and 0 < readback <= 60):
        raise PlanError("readback_wait_s must be between 0 and 60 seconds")
    uclamp = plan.get("uclamp_min", 0)
    if not isinstance(uclamp, int) or isinstance(uclamp, bool) or not 0 <= uclamp <= 1024:
        raise PlanError("uclamp_min must be a whole number from 0 to 1024")

    sampler_cfg = plan.get("sampler")
    if sampler_cfg is not None:
        if not isinstance(sampler_cfg, dict):
            raise PlanError("sampler must be an object")
        for field in ("period_s", "sync_s", "units_every_s"):
            if field in sampler_cfg:
                val = sampler_cfg[field]
                if not (_is_num(val) and SAMPLER_RANGE[0] <= val <= SAMPLER_RANGE[1]):
                    raise PlanError("sampler.%s must be between %g and %g" % (field, SAMPLER_RANGE[0], SAMPLER_RANGE[1]))

    rules_cfg = plan.get("void_rules")
    if rules_cfg is not None:
        if not isinstance(rules_cfg, dict):
            raise PlanError("void_rules must be an object")
        for field in ("release_temp_c", "release_temp_fix_c"):
            if field in rules_cfg:
                val = rules_cfg[field]
                if not (_is_num(val) and RELEASE_TEMP_RANGE[0] <= val <= RELEASE_TEMP_RANGE[1]):
                    raise PlanError("void_rules.%s must be between %g and %g C"
                                    % (field, RELEASE_TEMP_RANGE[0], RELEASE_TEMP_RANGE[1]))

    gates_cfg = plan.get("gates")
    if gates_cfg is not None:
        if not isinstance(gates_cfg, dict):
            raise PlanError("gates must be an object")
        for field in ("idle_window_s", "idle_wait_max_s", "heat_wait_max_s",
                      "restart_quiet_s", "cross_boot_wait_max_s"):
            if field in gates_cfg:
                val = gates_cfg[field]
                if not (_is_num(val) and 0 < val <= MAX_WAIT_S):
                    raise PlanError("gates.%s must be above 0 and at most %d s" % (field, MAX_WAIT_S))

    for name, cond in plan["conditions"].items():
        _check_name(name, "condition")
        if not isinstance(cond, dict):
            raise PlanError("condition %s is no object" % name)
        gpu = cond.get("gpu")
        if not isinstance(gpu, dict) or gpu.get("mode") not in GPU_MODES:
            raise PlanError("condition %s: gpu.mode must be one of %s" % (name, ", ".join(GPU_MODES)))
        if gpu["mode"] == "pin" and not (_is_num(gpu.get("mhz")) and gpu["mhz"] > 0):
            raise PlanError("condition %s: a pin needs gpu.mhz" % name)
        for switch in ("k_profiling", "h_job_trace"):
            if cond.get(switch) not in (0, 1) or isinstance(cond.get(switch), bool):
                raise PlanError("condition %s: %s must be 0 or 1" % (name, switch))
        for floor in ("cpu_floor", "dram_floor"):
            if not isinstance(cond.get(floor, False), bool):
                raise PlanError("condition %s: %s must be true or false" % (name, floor))

    for name, spec in plan["workloads"].items():
        _check_name(name, "workload")
        if not isinstance(spec, dict) or not isinstance(spec.get("kind"), str) or not spec["kind"]:
            raise PlanError("workload %s has no kind" % name)
        if kinds is not None and spec["kind"] not in kinds:
            raise PlanError("workload %s: unknown kind %s" % (name, spec["kind"]))
        if spec.get("context", "session") not in CONTEXTS:
            raise PlanError("workload %s: context must be one of %s" % (name, ", ".join(CONTEXTS)))
        for num in ("timeout_s", "est_s", "duration_s", "preroll_s"):
            if num in spec and not (_is_num(spec[num]) and spec[num] >= 0):
                raise PlanError("workload %s: %s must be a number" % (name, num))
        if "timeout_s" in spec and (spec["timeout_s"] <= 0 or spec["timeout_s"] > MAX_WAIT_S):
            raise PlanError("workload %s: timeout_s must be above 0 and at most %d s" % (name, MAX_WAIT_S))

    for name, boot in plan["boots"].items():
        _check_name(name, "boot")
        if not isinstance(boot, dict):
            raise PlanError("boot %s is no object" % name)
        if boot.get("mode") not in BOOT_MODES:
            raise PlanError("boot %s: mode must be H or K, or X for a machine without GPU clock control" % name)
        if boot.get("session", "lomiri") not in SESSIONS:
            raise PlanError("boot %s: session must be lomiri or headless" % name)
        blocks = boot.get("blocks")
        if not isinstance(blocks, list):
            raise PlanError("boot %s has no list of blocks" % name)
        for block in blocks:
            if not isinstance(block, dict) or block.get("condition") not in plan["conditions"]:
                raise PlanError("boot %s: a block names the unknown condition %r"
                                % (name, block.get("condition") if isinstance(block, dict) else block))
            items = block.get("items")
            if not isinstance(items, list):
                raise PlanError("boot %s, condition %s: items must be a list" % (name, block["condition"]))
            for item in items:
                if not (isinstance(item, list) and len(item) == 2):
                    raise PlanError("boot %s, condition %s: an item is not [workload, repetitions]"
                                    % (name, block["condition"]))
                workload, reps = item
                if workload not in plan["workloads"]:
                    raise PlanError("boot %s, condition %s: unknown workload %r"
                                    % (name, block["condition"], workload))
                if not isinstance(reps, int) or isinstance(reps, bool) or reps < 1:
                    raise PlanError("boot %s, condition %s, %s: repetitions must be at least 1"
                                    % (name, block["condition"], workload))

    order = plan.get("order", [])
    if not isinstance(order, list) or not all(isinstance(b, str) for b in order):
        raise PlanError("order must be a list of boot names")
    for boot in order:
        if boot not in plan["boots"]:
            raise PlanError("order names the unknown boot %s" % boot)
    if len(set(order)) != len(order):
        raise PlanError("order names a boot twice")

    def boot_cond(value, what, mode=None):
        if not _pair(value, 2):
            raise PlanError("%s must be [boot, condition]" % what)
        boot, cond = value
        if boot not in plan["boots"]:
            raise PlanError("%s names the unknown boot %s" % (what, boot))
        if cond not in plan["conditions"]:
            raise PlanError("%s names the unknown condition %s" % (what, cond))
        if mode and plan["boots"][boot]["mode"] != mode:
            raise PlanError("%s names boot %s, which is not a boot of stack %s" % (what, boot, mode))

    comparisons = plan.get("comparisons", [])
    if not isinstance(comparisons, list):
        raise PlanError("comparisons must be a list")
    names = set()
    cross_by_name = {}
    for comp in comparisons:
        if not isinstance(comp, dict) or not isinstance(comp.get("name"), str):
            raise PlanError("a comparison has no name")
        _check_name(comp["name"], "comparison")
        what = "comparison %s" % comp["name"]
        if comp["name"] in names:
            raise PlanError("%s is named twice" % what)
        names.add(comp["name"])
        if comp.get("kind") == "cross":
            boot_cond(comp.get("h"), what + " h", "H")
            boot_cond(comp.get("k"), what + " k", "K")
            if comp.get("role", "verdict") not in ("verdict", "beside"):
                raise PlanError("%s: role must be verdict or beside" % what)
            bracket = comp.get("bracket")
            if bracket is not None:
                if not isinstance(bracket, dict):
                    raise PlanError("%s: bracket must be {first, second}" % what)
                boot_cond(bracket.get("first"), what + " bracket first", "H")
                boot_cond(bracket.get("second"), what + " bracket second", "H")
                if bracket["first"][0] == bracket["second"][0]:
                    raise PlanError("%s: the bracket names one boot twice" % what)
            cross_by_name[comp["name"]] = comp
        elif comp.get("kind") == "within":
            for side in ("a", "b"):
                value = comp.get(side)
                if not _pair(value, 3):
                    raise PlanError("%s %s must be [boot, condition, workload]" % (what, side))
                boot_cond(value[:2], "%s %s" % (what, side))
                if value[2] not in plan["workloads"]:
                    raise PlanError("%s %s names the unknown workload %s" % (what, side, value[2]))
        else:
            raise PlanError("%s: kind must be cross or within" % what)

    stats_cfg = plan.get("stats") or {}
    min_valid = int(stats_cfg.get("min_valid", 3))
    require_top = stats_cfg.get("require_h_top", True)
    for comp in cross_by_name.values():
        if comp.get("role", "verdict") != "verdict":
            continue
        h_reps = _block_reps(plan, comp["h"][0], comp["h"][1])
        k_reps = _block_reps(plan, comp["k"][0], comp["k"][1])
        judged = [w for w in h_reps if w in k_reps and _is_judged(plan, w)]
        bracket = comp.get("bracket")
        if bracket is not None:
            b1 = _block_reps(plan, bracket["first"][0], bracket["first"][1])
            b2 = _block_reps(plan, bracket["second"][0], bracket["second"][1])
            for w in judged:
                if b1.get(w, 0) < min_valid or b2.get(w, 0) < min_valid:
                    raise PlanError(
                        "comparison %s: judged workload %s needs at least %d repetitions in both sides "
                        "of bracket %s / %s" % (
                            comp["name"], w, min_valid,
                            "/".join(bracket["first"]), "/".join(bracket["second"])))
    if require_top and "as-shipped" in cross_by_name and "as-shipped-top" in cross_by_name:
        a = cross_by_name["as-shipped"]
        t = cross_by_name["as-shipped-top"]
        ah = _block_reps(plan, a["h"][0], a["h"][1])
        ak = _block_reps(plan, a["k"][0], a["k"][1])
        th = _block_reps(plan, t["h"][0], t["h"][1])
        tk = _block_reps(plan, t["k"][0], t["k"][1])
        for w in ah:
            if w in ak and _is_judged(plan, w):
                if th.get(w, 0) < min_valid or tk.get(w, 0) < min_valid:
                    raise PlanError(
                        "comparison as-shipped: judged workload %s is missing from as-shipped-top "
                        "(needs at least %d repetitions on both sides)" % (w, min_valid))
    return plan


def skip(plan, names):
    """A copy of the plan without the named workloads in any block.

    A block left without items is dropped: it would set its condition for
    nothing. The workloads stay defined, so comparisons that name them stay
    valid and find no results.
    """
    names = [n for n in names if n]
    unknown = [n for n in names if n not in plan["workloads"]]
    if unknown:
        raise PlanError("--skip names workloads the plan does not have: %s" % ", ".join(unknown),
                        EXIT_USAGE)
    out = json.loads(json.dumps(plan))
    for boot in out["boots"].values():
        kept = []
        for block in boot.get("blocks", []):
            block["items"] = [item for item in block["items"] if item[0] not in names]
            if block["items"]:
                kept.append(block)
        boot["blocks"] = kept
    if names:
        out["skipped"] = sorted(set(out.get("skipped", [])) | set(names))
    return out


def key(boot, condition, phase, workload, rep):
    return "%s/%s/%s/%s/r%d" % (boot, condition, phase, workload, rep)


def _warm_class(spec):
    return (spec.get("kind"), spec.get("binary"), spec.get("scenes"))


def blocks(plan, boot):
    """The blocks of a plan boot: [{"index", "condition", "warmups": [...], "steps": [...]}].

    Every step is {"key", "boot", "condition", "block", "phase", "workload",
    "rep", "spec"}; warm-ups have phase "warmup" and rep 0.
    """
    if boot not in plan["boots"]:
        raise PlanError("the plan has no boot %s" % boot)
    out = []
    for index, block in enumerate(plan["boots"][boot]["blocks"]):
        cond = block["condition"]

        def step(workload, phase, rep):
            return {"key": key(boot, cond, phase, workload, rep), "boot": boot, "condition": cond,
                    "block": index, "phase": phase, "workload": workload, "rep": rep,
                    "spec": plan["workloads"][workload]}

        warmups, seen = [], set()
        for workload, _ in block["items"]:
            cls = _warm_class(plan["workloads"][workload])
            if cls not in seen:
                seen.add(cls)
                warmups.append(step(workload, "warmup", 0))
        steps = []
        most = max([reps for _, reps in block["items"]] or [0])
        for rep in range(1, most + 1):
            for workload, reps in block["items"]:
                if reps >= rep:
                    steps.append(step(workload, "measure", rep))
        out.append({"index": index, "condition": cond, "warmups": warmups, "steps": steps})
    return out


def expand(plan, boot):
    """Every step of a plan boot in run order, warm-ups included."""
    out = []
    for block in blocks(plan, boot):
        out.extend(block["warmups"])
        out.extend(block["steps"])
    return out


def est_s(spec):
    """Seconds a workload's program is expected to take."""
    if _is_num(spec.get("est_s")):
        return float(spec["est_s"])
    if _is_num(spec.get("frames")):
        return spec["frames"] / 60.0 + 5.0
    return float(DEFAULT_EST_S)


def step_est_s(step):
    return est_s(step["spec"]) + GATE_EST_S


def estimate(plan, boot, pending=None):
    """[(condition, seconds, steps)] per block, and the total seconds.

    With pending (a set of measure keys still to run), only blocks that
    have one count, with their warm-ups and their pending steps.
    """
    rows, total = [], 0.0
    for block in blocks(plan, boot):
        steps = block["steps"]
        if pending is not None:
            steps = [s for s in steps if s["key"] in pending]
            if not steps:
                continue
        todo = block["warmups"] + steps
        seconds = sum(step_est_s(s) for s in todo)
        rows.append((block["condition"], seconds, len(todo)))
        total += seconds
    return rows, total


def hms(seconds):
    seconds = int(round(seconds))
    h, rest = divmod(seconds, 3600)
    return "%d h %02d min" % (h, rest // 60) if h else "%d min" % (rest // 60)


def describe(plan, boot):
    """The expanded step list of a plan boot with its time estimate, as text."""
    spec = plan["boots"][boot]
    lines = ["boot %s (stack %s%s)" % (boot, spec["mode"],
                                     ", session %s" % spec["session"] if spec.get("session") else "")]
    total = 0.0
    for block in blocks(plan, boot):
        cond = plan["conditions"][block["condition"]]
        todo = block["warmups"] + block["steps"]
        seconds = sum(step_est_s(s) for s in todo)
        total += seconds
        lines.append("  %s: %s, %d steps, about %s" % (block["condition"], cond.get("title", ""),
                                                      len(todo), hms(seconds)))
        for s in todo:
            lines.append("    %-46s %s" % (s["key"], "warm-up, not counted" if s["phase"] == "warmup" else ""))
    lines.append("  total about %s" % hms(total))
    return "\n".join(line.rstrip() for line in lines)
