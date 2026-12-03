# gpubench.conditions: the conditions of a run, as the runner sees them.
# SPDX-License-Identifier: GPL-3.0-or-later
"""The facade between the runner and the tablet's state.

Conditions(plan, mode, boot_dir) belongs to one process of one boot. It
starts the kernel log follower, runs the preflight, describes the clocks
and limits for the inventory, applies one condition of the plan at a time
(prepare), opens the gate before every step, and begins every step's
readings (begin, which returns a Probe). release() puts back everything the
condition applied and returns what does not read as before; close() also
stops the follower.

A condition is a set of run-time settings:

  gpu          as_is, top (the stack's highest frequency held as a floor)
               or pin (one table frequency), with the stack's pin methods
               in the order of plan["pin_methods"]; a method that cannot be
               applied is undone and the next one is tried.
  cpu_floor    every CPU policy at its top; needs the thermal guard, and
               without it nothing of the condition is applied.
  dram_floor   the DRAM at its top frequency.
  k_profiling  panfrost's per-client counters (stack K).
  h_job_trace  kbase's job-start trace in the kit's own tracefs instance
               (stack H).

Every change is entered in the state file before it is made (state.py), so
a run that ends in any way, a SIGKILL included, is put back by the next
start. A setting is put back from the value read before the condition
touched it; for the GPU's lowest frequency on K, which reads the effective
value, from the stored floor setting (gpu-floor).
"""
import os
import re
import threading
import time

from . import floors
from . import gates
from . import gpuclock
from . import jobtrace
from . import kmsg
from . import modes
from . import paths
from . import records
from . import sampler
from . import state
from .state import ConditionError

__all__ = ["Conditions", "Probe", "ConditionError"]

FINAL_CODES = ("no_such_point", "above_limit", "no_table", "no_clock_control", "no_safety_zone", "ged_busy")
SAFETY_POLL_S = 0.5


def _save(path, text):
    """A record file of the step, written once and synced."""
    try:
        records.write_once(path, text if text is not None else "")
    except FileExistsError:
        pass


class Conditions:
    def __init__(self, plan, mode, boot_dir):
        self.plan = plan or {}
        self.mode = mode
        self.boot_dir = boot_dir
        self.clock = gpuclock.for_mode(mode)
        self.wait_s = float(self.plan.get("readback_wait_s", 0.5))
        self.patterns = self.plan.get("kernel_patterns") or {}
        log = os.path.join(boot_dir, "kernel.log") if boot_dir and mode.stack == "H" else None
        self.follower = kmsg.Follower(log, watch=self.patterns.get("safe_point")).start()
        self.gate_keeper = gates.Gate(self.plan, mode)
        self.trace_info = jobtrace.probe() if mode.stack == "H" else None
        self._lock = threading.RLock()
        self._carry = []
        self._overheated = None
        self._watch_stop = threading.Event()
        self._watch_thread = None
        self._watch_limit = None
        self._clear()

    def _clear(self):
        self._name = None
        self._applied = None
        self._touched = []
        self._ids = set()
        self._method_index = None
        self._trace = None

    # reading the tablet

    def _profiling_path(self):
        return self.clock.profiling_path() if isinstance(self.clock, gpuclock.KClock) else None

    def preflight(self):
        """[{"level", "code", "detail"}]; see gates.preflight."""
        self.follower.poll()
        return gates.preflight(self.plan, self.mode, self.clock, self.follower, self.gate_keeper,
                               self.trace_info, self._profiling_path())

    def describe(self, out_dir):
        """The clocks, limits and heat of the tablet now; raw copies of the files into out_dir."""
        zones = sampler.thermal_zones()
        cooling = sampler.cooling_devices()
        status_text = self.clock.status_text()
        files = {"gpu-clock.txt": self.clock.snapshot(status_text)}
        if self.mode.stack == "H":
            files["gpu-opp-table.txt"] = paths.read_raw(gpuclock.H_TABLE) or ""
        thermal = "".join("%s %s %s\n" % (p, n, paths.read(p + "/temp")) for p, n in zones)
        thermal += "".join("%s %s %s/%s\n" % (p, n, paths.read(p + "/cur_state"), paths.read(p + "/max_state"))
                           for p, n in cooling)
        for path in (floors.TTJ, sampler.IS_CPU_LIMIT, sampler.IS_GPU_LIMIT, sampler.DRAM_RATE):
            thermal += "%s %s\n" % (path, paths.read(path))
        files["thermal.txt"] = thermal
        cpufreq = ""
        policies = {}
        for policy in floors.policies():
            values = {name: paths.read(policy + "/" + name)
                      for name in ("related_cpus", "cpuinfo_min_freq", "cpuinfo_max_freq", "scaling_min_freq",
                                   "scaling_max_freq", "scaling_cur_freq", "scaling_governor")}
            policies[policy.rsplit("/", 1)[1]] = values
            cpufreq += "".join("%s/%s %s\n" % (policy, k, v) for k, v in values.items())
        files["cpufreq.txt"] = cpufreq
        dram = {name: paths.read(floors.DVFSRC + "/" + name)
                for name in ("available_frequencies", "cur_freq", "governor", "min_freq", "max_freq")}
        dram["set_freq"] = paths.read(floors.DVFSRC_SET)
        files["dram.txt"] = "".join("%s %s\n" % (k, v) for k, v in dram.items())
        if self.trace_info is not None:
            files["job-trace.txt"] = "".join("%s %s\n" % (k, v) for k, v in sorted(self.trace_info.items()))
        if out_dir:
            for name, text in files.items():
                _save(os.path.join(out_dir, name), text)
        status = self.clock.status(status_text)
        guard = floors.thermal_guard() if self.mode.stack in ("H", "K") else None
        return {"stack": self.mode.stack, "chip": self.mode.chip, "table_hz": self.clock.table(),
                "top_hz": self.clock.top_hz(), "limit_hz": self.clock.limit_hz(), "now": self.clock.now(),
                "status": status, "cores": self.clock.cores(),
                "time_in_state": self.clock.time_in_state() is not None,
                "k_max_param_mhz": paths.read(gpuclock.K_MAX_PARAM) if self.mode.stack == "K" else None,
                "k_profiling": paths.read(self._profiling_path()) if self._profiling_path() else None,
                "temps": sampler.read_temps(zones), "cooling": sampler.read_cooling(cooling),
                "thermal_guard": guard, "cpu_policies": policies, "dram": dram,
                "job_trace": self.trace_info, "panel_probe": bool(sampler.panel_files()),
                "kernel_log": self.follower.error}

    def start_temps(self):
        """{"temps": {zone: °C}, "battery": {...}, "brightness": int|None}."""
        return {"temps": sampler.read_temps(sampler.thermal_zones()),
                "battery": sampler.battery(sampler.battery_path()),
                "brightness": sampler.brightness(sampler.backlight_path())}

    def wait_for_start_temps(self, ref):
        """Waits until gpu2 and the battery are within gates.cross_boot_temp_c of ref.

        Waiting helps only a tablet that is warmer than the reference; one
        that is colder returns at once with ok false.
        """
        g = self.gate_keeper.g
        delta = float(g["cross_boot_temp_c"])
        limit = float(g["cross_boot_wait_max_s"])
        poll = min(5.0, max(0.05, limit / 20.0))
        ref_gpu = ((ref or {}).get("temps") or {}).get("gpu2")
        ref_bat = ((ref or {}).get("battery") or {}).get("temp_c")
        t0 = time.monotonic()
        while True:
            now = self.start_temps()
            pairs = [(now["temps"].get("gpu2"), ref_gpu), (now["battery"].get("temp_c"), ref_bat)]
            pairs = [(a, b) for a, b in pairs if a is not None and b is not None]
            ok = all(abs(a - b) <= delta for a, b in pairs)
            warmer = any(a > b + delta for a, b in pairs)
            waited = time.monotonic() - t0
            if ok or not warmer or waited >= limit:
                return {"ok": ok, "waited_s": round(waited, 1), "now": now}
            time.sleep(poll)

    # conditions

    def _ids_now(self):
        return {e["id"] for e in state.entries()}

    def _undo(self, ids):
        if ids:
            self._carry.extend(state.restore_all(only=set(ids)))

    def _apply_gpu(self, cond, first):
        """Applies the first method from index first that can be applied; the descriptor."""
        gpu = cond.get("gpu") or {"mode": "as_is"}
        gmode = gpu.get("mode", "as_is")
        if self.mode.stack == "X":
            self._method_index = 0
            return self.clock.descriptor(gmode, "as_is", None, None)
        methods = self.clock.methods(self.plan, gmode)
        hz = int(round(float(gpu.get("mhz", 0)) * 1e6)) if gmode == "pin" else None
        tried = []
        error = None
        for index in range(first, len(methods)):
            before = self._ids_now()
            try:
                desc, touched = self.clock.apply(gmode, methods[index], hz, self.wait_s)
            except ConditionError as err:
                self._undo(self._ids_now() - before)
                tried.append({"method": methods[index], "code": err.code, "detail": err.detail})
                error = err
                if err.code in FINAL_CODES:
                    break
                continue
            self._method_index = index
            self._ids |= self._ids_now() - before
            known = {t.path for t in self._touched}
            self._touched += [t for t in touched if t.path not in known]
            desc["tried"] = tried
            return desc
        if error is None:
            error = ConditionError("no_such_method", "no pin method for %s on stack %s" % (gmode, self.mode.stack))
        raise error

    def _safety_limit(self, applied):
        rules = self.plan.get("void_rules") or {}
        method = ((applied or {}).get("gpu") or {}).get("method")
        if method == "fix":
            return float(rules.get("release_temp_fix_c", gates.DEFAULT_RULES["release_temp_fix_c"]))
        return float(rules.get("release_temp_c", gates.DEFAULT_RULES["release_temp_c"]))

    def _start_watch(self, zones, limit_c):
        self._stop_watch()
        self._watch_limit = limit_c
        self._watch_stop = threading.Event()
        period = float((self.plan.get("sampler") or {}).get("period_s", SAFETY_POLL_S))
        interval = min(SAFETY_POLL_S, max(0.05, period))

        def run():
            while not self._watch_stop.is_set():
                limit = self._watch_limit
                if limit is not None:
                    temps = sampler.safety_temps(zones)
                    over = {name: val for name, val in temps.items() if val >= limit}
                    if over:
                        info = {"zones": over, "limit_c": limit, "error": None}
                        self._overheated = info
                        self._overheat(info)
                        return
                self._watch_stop.wait(interval)

        self._watch_thread = threading.Thread(target=run, name="safety-watch", daemon=True)
        self._watch_thread.start()

    def _stop_watch(self):
        self._watch_stop.set()
        thread = self._watch_thread
        self._watch_thread = None
        if thread is not None and thread is not threading.current_thread():
            thread.join(5)

    def overheated(self):
        """The overheat event dict when the safety watchdog put the condition back, else None."""
        return self._overheated

    def prepare(self, name):
        """Applies condition name; returns the applied descriptor.

        ConditionError when it cannot be applied; whatever was applied of it
        is put back first.
        """
        if self._applied is not None:
            self._carry.extend(self.release())
        with self._lock:
            self._overheated = None
            cond = (self.plan.get("conditions") or {}).get(name)
            if cond is None:
                raise ConditionError("no_such_condition", "the plan has no condition %s" % name)
            stack = self.mode.stack
            need_watch = stack in ("H", "K") and gates.needs_safety(cond)
            zones = []
            if need_watch:
                zones = sampler.safety_zones()
                if not sampler.safety_temps(zones):
                    raise ConditionError("no_safety_zone",
                                         "no thermal zone %s reads a temperature" % "/".join(sampler.SAFETY_ZONES))
            before = self._ids_now()
            self._name = name
            applied = {"condition": name, "title": cond.get("title", name), "gpu": None, "cpu_floor": None,
                       "cpu_top_khz": None, "dram_floor_hz": None, "k_profiling": None, "h_job_trace": None,
                       "thermal_guard": None}
            try:
                if stack in ("H", "K"):
                    guard = floors.thermal_guard()
                    applied["thermal_guard"] = {"ok": guard["ok"], "ttj": guard["ttj"]}
                    if cond.get("cpu_floor") and not guard["ok"]:
                        raise ConditionError("thermal_guard", guard["detail"])
                applied["gpu"] = self._apply_gpu(cond, 0)
                if stack in ("H", "K"):
                    if cond.get("cpu_floor"):
                        applied["cpu_top_khz"] = floors.cpu_top_khz()
                        applied["cpu_floor"], touched = floors.apply_cpu_floor(self.wait_s)
                        self._touched += touched
                    if cond.get("dram_floor"):
                        applied["dram_floor_hz"], touched = floors.apply_dram_floor(self.wait_s)
                        self._touched += touched
                if stack == "K" and cond.get("k_profiling") is not None:
                    applied["k_profiling"], touched = floors.apply_switch(
                        "k.profiling", self._profiling_path(), int(cond["k_profiling"]), self.wait_s)
                    self._touched += touched
                if stack == "H":
                    if cond.get("h_job_trace"):
                        trace = jobtrace.JobTrace()
                        applied["h_job_trace"] = trace.apply(self.wait_s)
                        self._trace = trace if trace.active else None
                    else:
                        applied["h_job_trace"] = {"wanted": 0, "active": False, "event": jobtrace.EVENT,
                                                  "tracefs": (self.trace_info or {}).get("tracefs")}
            except BaseException:
                self._undo(self._ids_now() - before)
                self._clear()
                raise
            self._ids |= self._ids_now() - before
            self._applied = applied
            if need_watch:
                self._start_watch(zones, self._safety_limit(applied))
            return dict(applied)

    def next_method(self):
        """The condition with the next GPU pin method of its list applied; None when there is none.

        The current method is put back first. When no further method can be
        applied, the first one is applied again; the steps then stay void.
        """
        with self._lock:
            if self._applied is None or self._method_index is None:
                return None
            cond = self.plan["conditions"][self._name]
            gmode = (cond.get("gpu") or {}).get("mode", "as_is")
            methods = self.clock.methods(self.plan, gmode)
            current = self._method_index
            if current + 1 >= len(methods):
                return None
            gpu_ids = {i for i in self._ids if i.startswith("gpu.")}
            self._undo(gpu_ids)
            self._ids -= gpu_ids
            try:
                self._applied["gpu"] = self._apply_gpu(cond, current + 1)
                self._watch_limit = self._safety_limit(self._applied)
                return dict(self._applied)
            except ConditionError as err:
                tried = [{"method": methods[current + 1], "code": err.code, "detail": err.detail}]
                try:
                    self._applied["gpu"] = self._apply_gpu(cond, current)
                except ConditionError:
                    gpu = cond.get("gpu") or {}
                    hz = int(round(float(gpu.get("mhz", 0)) * 1e6)) if gmode == "pin" else self.clock.top_hz()
                    self._applied["gpu"] = self.clock.descriptor(gmode, "none", hz, self.clock.limit_hz())
                    self._method_index = None
                self._watch_limit = self._safety_limit(self._applied)
                self._applied["gpu"]["tried"] = tried + self._applied["gpu"].get("tried", [])
                return None

    def applied(self):
        with self._lock:
            return dict(self._applied) if self._applied else None

    def gate(self, offscreen):
        """Waits for the conditions of a step; the gate result (see gates)."""
        shell = modes.shell_pids(self.mode) if self.mode.session == "lomiri" else {}
        return self.gate_keeper.run(offscreen, shell)

    def begin(self, step_dir, pid, offscreen, panel_probe=True):
        """Starts the readings of a step whose program (pid) waits at its start gate."""
        with self._lock:
            shell = modes.shell_pids(self.mode) if self.mode.session == "lomiri" else {}
            trace = self._trace
            arm_error = trace.arm(pid) if trace is not None else None
            kmark = self.follower.mark()
            try:
                readings = sampler.Sampler(self.clock, self.mode, self.plan, step_dir, pid, offscreen,
                                           panel_probe, self._applied or {}, shell, trace=trace,
                                           released=self.overheated)
                readings.start()
            except BaseException:
                if trace is not None:
                    trace.disarm()
                self.follower.release(kmark)
                raise
            return Probe(self, readings, step_dir, kmark, trace, arm_error)

    def _overheat(self, info=None):
        """The safety stop: every setting of the condition back at once."""
        try:
            self._carry.extend(self.release())
        except Exception as err:
            if info is not None:
                info["error"] = "%s: %s" % (type(err).__name__, err)

    def release(self):
        """Puts back the current condition; returns what does not read as before."""
        self._stop_watch()
        with self._lock:
            out, self._carry = self._carry, []
            if self._applied is None and not self._ids:
                return out
            if self._trace is not None:
                self._trace.active = False
                self._trace.armed = False
            failures = state.restore_all(only=set(self._ids))
            failed = {f.get("id") for f in failures}
            for touched in self._touched:
                if touched.entry_id in failed:
                    continue
                difference = touched.differs()
                if difference:
                    out.append(difference)
            out.extend(failures)
            self._clear()
            return out

    def close(self):
        """release() and stop the kernel log follower."""
        try:
            return self.release()
        finally:
            self.follower.stop()


class Probe:
    """The readings of one step; end() writes them and returns the evidence."""

    def __init__(self, conditions, readings, step_dir, kmark, trace, arm_error):
        self.conditions = conditions
        self.readings = readings
        self.step_dir = step_dir
        self.kmark = kmark
        self.trace = trace
        self.arm_error = arm_error
        self._evidence = None

    def mark(self, name):
        """"go", "preroll_start", "timed_start"; a later call of a name is ignored."""
        self.readings.mark(name)

    def abort(self):
        """Stops the sampler threads without taking end readings (on interruption)."""
        if self._evidence is not None:
            return
        try:
            self.readings.abort()
            if self.trace is not None:
                self.trace.disarm()
        finally:
            self.conditions.follower.release(self.kmark)

    def end(self):
        """Stops the sampler and writes sampler.csv, kernel.txt, gpu-after.txt and jobs.txt."""
        if self._evidence is not None:
            return self._evidence
        follower = self.conditions.follower
        trace_text = None
        try:
            self.readings.stop()
            if self.trace is not None:
                trace_text = self.trace.disarm()
            found = follower.since(self.kmark)
        finally:
            follower.release(self.kmark)
        patterns = self.conditions.patterns
        interest = re.compile(patterns.get("interest") or ".")
        safe = re.compile(patterns["safe_point"]) if patterns.get("safe_point") else None
        kept = [line for line in (kmsg.format_line(r) for r in found)
                if interest.search(line) or (safe and safe.search(line))]
        _save(os.path.join(self.step_dir, "kernel.txt"), "".join(line + "\n" for line in kept))
        findings = gates.kernel_findings(kept, patterns)
        kernel = {"lines": len(kept), "gpu_errors": findings["gpu_errors"], "safe_point": findings["safe_point"]}
        _save(os.path.join(self.step_dir, "gpu-after.txt"), self.readings.after_text())
        if trace_text is not None:
            _save(os.path.join(self.step_dir, "jobs.txt"), trace_text)
        evidence = self.readings.evidence(trace_text, kernel)
        if self.arm_error:
            evidence["shell"]["trace_detail"] = self.arm_error
        self._evidence = evidence
        return evidence
