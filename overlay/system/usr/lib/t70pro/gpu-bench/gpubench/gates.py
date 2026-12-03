# gpubench.gates: the preflight, the gate before every step and the void rules.
# SPDX-License-Identifier: GPL-3.0-or-later
"""When a step may start, and when its result does not count.

judge(), kernel_findings() and evidence_flags() are pure functions of the
records: compare uses them on any machine to judge a round again with other
thresholds. Gate and preflight() read the system.

The gate before a step waits for a machine at rest, so that every step of
both stacks starts from the same state:

  idle    over a sliding window of gates.idle_window_s, the busy share of
          all CPUs together (user, nice, system, irq, softirq; iowait is
          idle) below gates.idle_total_max, less the kit's own CPU time,
          and every core of the biggest cluster idle at least
          gates.idle_big_core_min_idle. Waits up to gates.idle_wait_max_s.
  shell   for an off-screen step, the shell's CPU share (of one CPU) over
          the same window at or below void_rules.shell_cpu_share_max.
  heat    zone gpu2 and the hottest zone matching gates.cpu_zone_regex at or
          below their reading at the boot's first gate plus
          gates.heat_delta_c; up to gates.heat_wait_max_s, after which the
          step runs with the flag warm_start.
  units   no service restarted or entered the active state within
          gates.restart_quiet_s; waits up to gates.idle_wait_max_s.
  display the backlight is on, when the tablet has one.

A gate that does not open is not a result: the step is skipped and tried
again. Three gates in a row closed for idle, or the same unit restarting at
three gates in a row, end the boot's use (stop_boot): a tablet that never
comes to rest gives no results.
"""
import os
import re
import time
from collections import deque

from . import floors
from . import paths
from . import sampler
from . import tools

DEFAULT_RULES = {"clock_share_min": 0.99, "clock_measured_tolerance": 0.01,
                 "shell_gpu_share_max": 0.005, "shell_jobs_per_s_max": 4.0, "shell_cpu_share_max": 0.03,
                 "panel_fb_changes_max": 1, "panel_fb_changes_per_min_max": 2.0,
                 "other_gpu_share_max": 0.005, "other_gpu_jobs_per_s_max": 4.0,
                 "other_cpu_share_max": 0.06, "floor_tolerance": 0.01,
                 "release_temp_c": 85, "release_temp_fix_c": 80,
                 "gpu_cooling_regex": "(?i)gpu|mali|devfreq", "cpu_cooling_regex": "(?i)cpu",
                 "gpu_limiter_regex": "(?i)therm|batt|pbm|oc"}
PANEL_FLAG = "panel_changed"
INDIRECT_FLAG = "shell_reading_indirect"
DEFAULT_GATES = {"idle_window_s": 15, "idle_total_max": 0.05, "idle_big_core_min_idle": 0.95,
                 "idle_wait_max_s": 120, "heat_delta_c": 3, "heat_wait_max_s": 180,
                 "cpu_zone_regex": "^cpu_(big|little)", "restart_quiet_s": 60,
                 "cross_boot_temp_c": 3, "cross_boot_wait_max_s": 600}
DVFS_FIX_OPP = 0x4
KIT_TAG = "t70pro-gpu-bench:"
DISPLAY_WAIT_S = 5.0
STOP_AFTER = 3
LOG_FREE_MIN_MIB = 1024


def _num(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def needs_safety(cond):
    """True for a condition whose settings keep the vendor's heat limits
    from lowering a clock: a GPU pin or top, a CPU floor, a DRAM floor."""
    cond = cond or {}
    return bool((cond.get("gpu") or {}).get("mode", "as_is") != "as_is"
                or cond.get("cpu_floor") or cond.get("dram_floor"))


def context(stack, condition, applied, offscreen, timed, measure=True, preroll_not_ok=False):
    """The ctx of judge() for a step: the stack, the condition and what it
    applied (pinned clock, limit, CPU and DRAM floors), whether the step is
    off-screen and whether its program marks the start of its counted part."""
    applied = applied or {}
    gpu = applied.get("gpu") or {}
    return {"stack": stack, "condition": condition, "offscreen": bool(offscreen),
            "pinned_hz": gpu.get("pinned_hz"), "limit_hz": gpu.get("limit_hz"),
            "cpu_floor": applied.get("cpu_floor"), "cpu_top_khz": applied.get("cpu_top_khz"),
            "dram_floor_hz": applied.get("dram_floor_hz"), "timed": bool(timed),
            "measure": bool(measure), "preroll_not_ok": bool(preroll_not_ok)}


def _panel_over(shell, window, r):
    """(changes, allowed) when the panel's frame buffers changed more often
    than a still shell explains, else None.

    The allowance grows with the counted part: the shell redraws its clock
    once a minute, and each redraw is a new frame buffer on the panel.
    """
    changes = _num(shell.get("panel_fb_changes"))
    if changes is None:
        return None
    minutes = (_num((window or {}).get("counted_s")) or 0.0) / 60.0
    allowed = max(float(r["panel_fb_changes_max"]), float(r["panel_fb_changes_per_min_max"]) * minutes)
    return (changes, allowed) if changes > allowed else None


def _exact_shell(shell):
    """True when the evidence has an exact reading of the shell's GPU work."""
    return shell.get("gpu_kind") is not None


def judge(evidence, rules, ctx):
    """The void rules a step's evidence breaks: [{"rule", "detail", "stop_boot", "stop_block"}].

    ctx: see context(). Stack X has no clock rules. A reading that is None
    is not evidence of anything and breaks no rule.
    """
    r = dict(DEFAULT_RULES)
    r.update(rules or {})
    ev = evidence or {}
    ctx = ctx or {}
    found = {}

    def void(rule, detail, stop_boot=False, stop_block=False):
        entry = found.setdefault(rule, {"rule": rule, "detail": [], "stop_boot": False, "stop_block": False})
        entry["detail"].append(detail)
        entry["stop_boot"] = entry["stop_boot"] or stop_boot
        entry["stop_block"] = entry["stop_block"] or stop_block

    stack = ctx.get("stack")
    gpu = ev.get("gpu") or {}
    pinned = ctx.get("pinned_hz") if "pinned_hz" in ctx else gpu.get("pinned_hz")
    if stack != "X" and pinned:
        tis = gpu.get("tis_ms") or {}
        total = sum(v for v in tis.values() if _num(v) is not None)
        if total <= 0:
            void("clock_unverified", "no time at any GPU frequency was recorded in the counted part")
        else:
            share = _num(gpu.get("share_at_pinned"))
            if share is None:
                share = (_num(tis.get(str(pinned))) or 0) / total
            if share < r["clock_share_min"]:
                void("clock_not_held", "%.2f %% of the %s at the pinned %.0f MHz (minimum %.0f %%)"
                     % (share * 100, gpu.get("tis_kind") or "time", pinned / 1e6, r["clock_share_min"] * 100))
        end_state = _num(gpu.get("dvfs_state_end"))
        if gpu.get("method") == "fix" and end_state is not None and not int(end_state) & DVFS_FIX_OPP:
            void("clock_not_held", "DVFSState reads 0x%04x at the end: the fixed point is no longer in force"
                 % int(end_state))
        measured = _num(gpu.get("measured_hz"))
        if measured and abs(measured / pinned - 1) > r["clock_measured_tolerance"]:
            void("clock_measured_off", "measured %.1f MHz (%s) against the pinned %.0f MHz"
                 % (measured / 1e6, gpu.get("measured_kind"), pinned / 1e6))
    limit = gpu.get("limit") or {}
    gpu_cooling = re.compile(r["gpu_cooling_regex"])
    for name, value in sorted((limit.get("cooling_max") or {}).items()):
        if (_num(value) or 0) > 0 and gpu_cooling.search(name):
            void("gpu_thermal_limit", "cooling device %s at state %s" % (name, value))
    if stack == "H":
        if (_num(limit.get("is_gpu_limit_max")) or 0) >= 1:
            void("gpu_thermal_limit", "is_gpu_limit read 1")
        ceiling = _num(limit.get("ceiling_index"))
        name = limit.get("ceiling_limiter_name") or ""
        if ceiling and ceiling > 0 and re.search(r["gpu_limiter_regex"], name):
            void("gpu_thermal_limit", "ceiling at index %d by limiter %s" % (ceiling, name))
    if stack == "K":
        # The kit's own devfreq pin is the highest frequency it allows; any
        # other condition keeps the limit the block started with.
        low = _num(limit.get("max_hz_min"))
        block_limit = pinned if gpu.get("method") == "devfreq" and pinned else _num(ctx.get("limit_hz"))
        if low is not None and block_limit is not None and low < block_limit:
            void("gpu_thermal_limit", "max_freq fell to %.0f MHz below the block's %.0f MHz"
                 % (low / 1e6, block_limit / 1e6))
    thermal = ev.get("thermal") or {}
    if thermal.get("released"):
        limit_c = thermal.get("released_limit_c") or r["release_temp_c"]
        void("over_temperature", "a zone reached %s C: the condition was put back during the step"
             % limit_c, stop_block=True)
    cpu = ev.get("cpu") or {}
    if (_num(cpu.get("is_cpu_limit_max")) or 0) >= 1:
        void("cpu_thermal_limit", "is_cpu_limit read 1")
    cpu_cooling = re.compile(r["cpu_cooling_regex"])
    for name, value in sorted((cpu.get("cooling_max") or {}).items()):
        if (_num(value) or 0) > 0 and cpu_cooling.search(name):
            void("cpu_thermal_limit", "cooling device %s at state %s" % (name, value))
    if stack == "H" and (gpu.get("cores") or {}).get("changed"):
        void("gpu_cores_changed", "the in-use core mask changed during the counted part")
    tolerance = float(r["floor_tolerance"])
    floor = ctx.get("cpu_floor")
    if isinstance(floor, dict) and floor:
        # The workload's threads run on the biggest cluster; its clock is
        # what the floor must hold. A clock the floor's read-back accepted
        # below the top (a limit someone else holds) is not held either.
        big = cpu.get("big_policy")
        lowest = (cpu.get("policy_khz_min") or {}).get(big)
        want = (ctx.get("cpu_top_khz") or {}).get(big) or floor.get(big)
        if big in floor and _num(lowest) is not None and _num(want):
            if lowest < want * (1 - tolerance):
                void("cpu_floor_not_held", "%s fell to %d kHz under the floor at %d kHz" % (big, lowest, want))
    dram_floor = _num(ctx.get("dram_floor_hz"))
    dram_low = _num((ev.get("dram") or {}).get("hz_min"))
    if dram_floor and dram_low is not None and dram_low < dram_floor * (1 - tolerance):
        void("dram_not_held", "the DRAM read %.0f MHz under the floor at %.0f MHz" % (dram_low / 1e6, dram_floor / 1e6))
    window = ev.get("window") or {}
    if ctx.get("timed") and ctx.get("measure", True):
        if "no_timed_start" in (window.get("flags") or []):
            void("preroll_missing", "the program never marked the start of its counted part")
        if ctx.get("preroll_not_ok"):
            void("preroll_missing", "the untimed pre-roll scene did not complete")
    shell = ev.get("shell") or {}
    if ctx.get("offscreen"):
        checks = (("gpu_share", "shell_gpu_share_max", "GPU share %.4f"),
                  ("jobs_per_s", "shell_jobs_per_s_max", "%.2f GPU job starts per second"),
                  ("cpu_share", "shell_cpu_share_max", "CPU share %.4f of one CPU"))
        for key, limit_key, text in checks:
            value = _num(shell.get(key))
            if value is not None and value > r[limit_key]:
                void("shell_drawing", "the shell: " + text % value)
        # The panel's frame buffers are an indirect reading: a void only
        # when nothing exact says what the shell drew (see evidence_flags).
        panel = _panel_over(shell, window, r)
        if panel and not _exact_shell(shell):
            void("shell_drawing", "the shell: %d frame-buffer changes on the panel (at most %.1f)" % panel)
    others = ev.get("gpu_others") or {}
    if (_num(others.get("share")) or 0) > r["other_gpu_share_max"]:
        void("gpu_background", "other GPU clients: share %.4f" % others["share"])
    if (_num(others.get("jobs_per_s")) or 0) > r["other_gpu_jobs_per_s_max"]:
        void("gpu_background", "other processes: %.2f GPU job starts per second" % others["jobs_per_s"])
    if others.get("lost"):
        void("gpu_background", "the job trace lost events: the count is unknown")
    if (_num(cpu.get("other_share")) or 0) > r["other_cpu_share_max"]:
        void("background_load", "other processes used %.4f of all CPUs" % cpu["other_share"])
    restarted = (ev.get("units") or {}).get("restarted") or []
    if restarted:
        void("unit_restarted", ", ".join("%s:%s" % (u.get("scope"), u.get("unit")) for u in restarted))
    if (ev.get("process") or {}).get("stopped"):
        void("process_stopped", "the workload was stopped (state T) at a sample")
    kernel = ev.get("kernel") or {}
    if kernel.get("gpu_errors"):
        void("kernel_gpu_error", "; ".join(kernel["gpu_errors"][:3]))
    if kernel.get("safe_point"):
        void("gpu_safe_point", "the kernel log has a safe-point line: the GPU clock is at its safe point",
             stop_boot=True)
    if (ev.get("display") or {}).get("on_min") == 0:
        void("display_off", "the backlight was off at a sample")
    out = []
    for entry in found.values():
        entry = dict(entry)
        entry["detail"] = "; ".join(entry["detail"])
        out.append(entry)
    return out


def kernel_findings(lines, patterns):
    """{"gpu_errors": [...], "safe_point": bool} of kernel log lines.

    gpu_error applies within the lines that match interest; the kit's own
    marks are not errors. safe_point applies to every line.
    """
    patterns = patterns or {}
    interest = re.compile(patterns.get("interest") or ".")
    error = re.compile(patterns["gpu_error"]) if patterns.get("gpu_error") else None
    safe = re.compile(patterns["safe_point"]) if patterns.get("safe_point") else None
    errors = [line for line in lines
              if error and interest.search(line) and KIT_TAG not in line and error.search(line)]
    return {"gpu_errors": errors[:50], "safe_point": bool(safe and any(safe.search(line) for line in lines))}


def evidence_flags(evidence, ctx, voids=None, rules=None):
    """The flags a result carries from its evidence and its voids.

    shell_reading_indirect: an off-screen step without an exact reading of
    the shell's GPU work (no profiling on K, no job trace on H) and without
    a shell_drawing void; only the shell's CPU time and the panel's
    frame-buffer changes say it was quiet.
    panel_changed: the panel's frame buffers changed more often than
    void_rules allow while an exact reading showed the shell quiet; the
    exact reading decides, the flag keeps the observation.
    """
    r = dict(DEFAULT_RULES)
    r.update(rules or {})
    flags = set(((evidence or {}).get("window") or {}).get("flags") or [])
    shell = (evidence or {}).get("shell") or {}
    drawing = any(v.get("rule") == "shell_drawing" for v in voids or [])
    offscreen = (ctx or {}).get("offscreen")
    if offscreen and "gpu_kind" in shell and shell["gpu_kind"] is None and not drawing:
        flags.add(INDIRECT_FLAG)
    if offscreen and _exact_shell(shell) and _panel_over(shell, (evidence or {}).get("window"), r):
        flags.add(PANEL_FLAG)
    return sorted(flags)


# The gate --------------------------------------------------------------

class Gate:
    """The gate before every step of one boot; it remembers the first gate's heat."""

    def __init__(self, plan, mode):
        self.plan = plan or {}
        self.mode = mode
        self.g = dict(DEFAULT_GATES)
        self.g.update(self.plan.get("gates") or {})
        self.rules = dict(DEFAULT_RULES)
        self.rules.update(self.plan.get("void_rules") or {})
        self.units_every = float((self.plan.get("sampler") or {}).get("units_every_s", 10))
        self.heat_base = None
        self.idle_closed = 0
        self.unit_runs = {}
        self.unit_history = {}

    def heat(self):
        """{"gpu2", "cpu"}: the GPU zone and the hottest CPU zone, °C."""
        temps = sampler.read_temps(sampler.thermal_zones())
        cpu_zone = re.compile(self.g["cpu_zone_regex"])
        cpu = [v for name, v in temps.items() if v is not None and cpu_zone.search(name)]
        return {"gpu2": temps.get("gpu2"), "cpu": max(cpu) if cpu else None}

    def _heat_ok(self, now):
        base = self.heat_base or {}
        for key in ("gpu2", "cpu"):
            if now.get(key) is not None and base.get(key) is not None:
                if now[key] > base[key] + float(self.g["heat_delta_c"]):
                    return False
        return True

    def watch(self, offscreen, shell_pids, need_heat=True, need_units=True, display=True):
        """Waits for the conditions of a step; returns the gate result (without stop_boot)."""
        g = self.g
        window = float(g["idle_window_s"])
        period = min(1.0, max(0.05, window / 5.0))
        idle_wait = float(g["idle_wait_max_s"])
        heat_wait = float(g["heat_wait_max_s"])
        quiet = float(g["restart_quiet_s"])
        shell = sorted({p for pids in (shell_pids or {}).values() for p in pids})
        big = sampler.big_cpus()
        t0 = time.monotonic()
        procs0 = sampler.all_process_ticks()
        result = {"ok": False, "waited_s": 0.0, "idle": {}, "heat": {}, "units": {}, "display_on": None,
                  "top": [], "fail": [], "flags": [], "stop_boot": False}
        light = sampler.backlight_path() if display else None
        if light:
            end = t0 + DISPLAY_WAIT_S
            level = sampler.brightness(light)
            while level is not None and level <= 0 and time.monotonic() < end:
                time.sleep(0.2)
                level = sampler.brightness(light)
            result["display_on"] = None if level is None else level > 0
            if level is not None and level <= 0:
                result["fail"].append("display")
        if need_heat and self.heat_base is None:
            self.heat_base = self.heat()
        samples = deque()
        heat_ok = not need_heat
        heat_now = {}
        units_ok = not need_units
        recent = []
        errors = []
        next_units = t0
        idle_ok = shell_ok = False
        idle = {"window_s": window}
        while not result["fail"]:
            now = time.monotonic()
            samples.append((now, sampler.cpu_times(), sampler.kit_ticks(),
                            sampler.ticks_of(shell) if shell else None))
            while len(samples) >= 2 and samples[1][0] <= now - window:
                samples.popleft()
            a, b = samples[0], samples[-1]
            if b[0] - a[0] >= window * 0.999 and "cpu" in a[1] and "cpu" in b[1]:
                total = b[1]["cpu"][1] - a[1]["cpu"][1]
                busy = b[1]["cpu"][0] - a[1]["cpu"][0] - (b[2] - a[2])
                if total > 0:
                    share = max(0.0, busy) / total
                    idles = [1 - s for s in (sampler.busy_share(a[1], b[1], c) for c in big) if s is not None]
                    big_idle = min(idles) if idles else None
                    shell_share = None
                    if shell and a[3] is not None and b[3] is not None:
                        shell_share = (b[3] - a[3]) / ((b[0] - a[0]) * sampler.CLK_TCK)
                    idle = {"window_s": window, "total_share": round(share, 4),
                            "big_min_idle": round(big_idle, 4) if big_idle is not None else None,
                            "shell_cpu_share": round(shell_share, 4) if shell_share is not None else None}
                    idle_ok = share < float(g["idle_total_max"]) and (
                        big_idle is None or big_idle >= float(g["idle_big_core_min_idle"]))
                    shell_ok = (not offscreen or shell_share is None
                                or shell_share <= float(self.rules["shell_cpu_share_max"]))
            if not heat_ok:
                heat_now = self.heat()
                if self._heat_ok(heat_now):
                    heat_ok = True
                elif now - t0 >= heat_wait:
                    heat_ok = True
                    result["flags"].append("warm_start")
            if need_units and now >= next_units:
                snap = sampler.units_snapshot(self.mode)
                errors = snap["errors"]
                recent = sampler.recent_units(snap, quiet, self.unit_history)
                units_ok = not recent
                next_units = time.monotonic() + min(self.units_every, max(period, quiet / 6.0))
            elapsed = time.monotonic() - t0
            if idle_ok and shell_ok and units_ok and heat_ok:
                result["ok"] = True
                break
            if elapsed >= idle_wait and not (idle_ok and shell_ok):
                result["fail"].append("idle" if not idle_ok else "shell_busy")
            if elapsed >= idle_wait and not units_ok:
                result["fail"].append("units")
            if result["fail"]:
                break
            time.sleep(period)
        waited = time.monotonic() - t0
        result["waited_s"] = round(waited, 2)
        result["idle"] = idle
        if need_heat:
            result["heat"] = {"now": heat_now or self.heat(), "base": self.heat_base,
                              "delta_c": g["heat_delta_c"], "ok": "warm_start" not in result["flags"]}
        result["units"] = {"recent": recent, "errors": errors}
        result["top"] = sampler.busiest(procs0, sampler.all_process_ticks(), waited)
        if result["fail"]:
            result["ok"] = False
        return result

    def run(self, offscreen, shell_pids):
        """The gate before a step, with the boot-level stop rules."""
        result = self.watch(offscreen, shell_pids)
        if "idle" in result["fail"]:
            self.idle_closed += 1
        else:
            self.idle_closed = 0
        if "units" in result["fail"]:
            names = set(result["units"]["recent"])
            self.unit_runs = {n: self.unit_runs.get(n, 0) + 1 for n in names}
        else:
            self.unit_runs = {}
        if self.idle_closed >= STOP_AFTER:
            result["stop_boot"] = True
            result["stop_reason"] = "the gate closed for idle %d times in a row" % self.idle_closed
        repeated = sorted(n for n, k in self.unit_runs.items() if k >= STOP_AFTER)
        if repeated:
            result["stop_boot"] = True
            result["stop_reason"] = "%s kept restarting at %d gates in a row" % (", ".join(repeated), STOP_AFTER)
        return result


# Preflight -------------------------------------------------------------

ALLOWED_PROBES = (("waydroid", "status"), ("getprop",))


def _allowed_probe(argv):
    argv = [str(a) for a in argv or []]
    return any(argv[:len(allowed)] == list(allowed) for allowed in ALLOWED_PROBES)


def preflight(plan, mode, clock, follower, gate, trace_info=None, profiling_path=None):
    """[{"level": "fail"|"warn", "code", "detail"}] of the checks before a run.

    A fail stops the run unless it is forced; safe_point stops the boot.
    The idle check comes last: it takes at least one idle window.
    """
    plan = plan or {}
    pre = plan.get("preflight") or {}
    out = []

    def add(level, code, detail):
        out.append({"level": level, "code": code, "detail": detail})

    stack = mode.stack
    conditions = (plan.get("conditions") or {}).values()
    if not paths.fake() and os.geteuid() != 0:
        add("fail", "not_root", "the kit runs as root: it writes the kernel's clock and limit files")
    need_mib = float(pre.get("log_free_min_mib", LOG_FREE_MIN_MIB))
    free_mib = paths.free_mib(paths.log_base())
    if free_mib is not None and free_mib < need_mib:
        add("fail", "log_space", "%s has %.0f MiB free, below %.0f MiB: the records of a boot do not fit"
            % (paths.log_base(), free_mib, need_mib))
    bat_path = sampler.battery_path()
    if bat_path is None:
        add("warn", "no_battery", "no power supply of type Battery: charge and power are not checked")
    else:
        bat = sampler.battery(bat_path)
        need = pre.get("battery_min_percent", 80)
        if bat["percent"] is None or bat["percent"] < need:
            add("fail", "battery_low", "battery at %s %%, below %s %%" % (bat["percent"], need))
        if bat["status"] not in ("Charging", "Full"):
            add("fail", "no_external_power", "battery status %r: the tablet is not on external power"
                % bat["status"])
    for path in pre.get("must_be_absent") or []:
        if paths.exists(path):
            code = "perf_max_on" if path.rstrip("/").endswith("/perf-max") else "must_be_absent"
            add("fail", code, "%s exists: the tablet is not in its shipped state" % path)
    for item in pre.get("must_not_match") or []:
        argv = item.get("argv") or []
        if not _allowed_probe(argv):
            add("warn", "must_not_match_refused", "%s is not a command the kit runs" % " ".join(map(str, argv)))
            continue
        rc, text = tools.run(argv, timeout=20)
        if rc == 127:
            add("warn", "must_not_match_unchecked", "%s is not installed" % argv[0])
        elif re.search(item.get("pattern") or "$^", text or ""):
            add("fail", "must_not_match", item.get("message") or "%s matches %s" % (" ".join(argv), item["pattern"]))
    light = sampler.backlight_path()
    if light is not None and (sampler.brightness(light) or 0) <= 0:
        add("fail", "display_off", "%s reads 0" % light)
    snap = sampler.units_snapshot(mode)
    quiet = float(gate.g["restart_quiet_s"])
    recent = sampler.recent_units(snap, quiet, gate.unit_history)
    if recent:
        add("fail", "unit_restarting", "restarted or started within %.0f s: %s" % (quiet, ", ".join(recent)))
    for error in snap["errors"]:
        add("warn", "units_unread", error)
    if stack == "K" and follower is not None and follower.watched:
        add("fail", "safe_point", "the kernel log has a safe-point line: %s" % follower.watched[-1])
    if stack in ("H", "K"):
        missing = clock.missing()
        if missing:
            add("fail", "clock_files", "; ".join(missing))
        guard = floors.thermal_guard()
        if not guard["ok"]:
            add("warn", "thermal_guard", "%s: conditions with a CPU floor will be skipped" % guard["detail"])
        if any(needs_safety(c) for c in conditions) and not sampler.safety_temps():
            add("warn", "no_safety_zone", "no thermal zone %s reads a temperature: conditions that pin the "
                "GPU or set a CPU or DRAM floor will be skipped" % "/".join(sampler.SAFETY_ZONES))
        if clock.time_in_state() is None:
            add("warn", "no_time_in_state", "the kernel keeps no time per GPU frequency: the 1 Hz samples stand in")
        if any(c.get("dram_floor") for c in conditions) and floors.dram_floor_target() is None:
            add("warn", "no_dram_floor", "%s is missing: no DRAM floor can be set" % floors.DVFSRC_SET)
    if not sampler.panel_files():
        add("warn", "no_panel_probe", "no %s: the panel's frame-buffer changes are not read" % sampler.DRI_STATE)
    if stack == "K" and profiling_path and not paths.exists(profiling_path):
        add("warn", "profiling_missing", "no %s: the shell's GPU time and the measured clock are not read"
            % profiling_path)
    if stack == "H" and any(c.get("h_job_trace") for c in conditions):
        if not (trace_info or {}).get("event"):
            add("warn", "no_job_trace", "%s: the shell's GPU work is read indirectly"
                % (trace_info or {}).get("detail", "no job trace"))
    idle = gate.watch(False, {}, need_heat=False, need_units=False, display=False)
    if not idle["ok"]:
        add("fail", "not_idle", "the tablet did not come to rest within %s s (%s); busiest: %s"
            % (gate.g["idle_wait_max_s"], idle["idle"], "; ".join(idle["top"])))
    return out
