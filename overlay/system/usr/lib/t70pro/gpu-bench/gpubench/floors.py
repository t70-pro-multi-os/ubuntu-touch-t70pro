# gpubench.floors: CPU and DRAM floors, the thermal guard, panfrost's profiling switch.
# SPDX-License-Identifier: GPL-3.0-or-later
"""Settings of a condition other than the GPU clock.

CPU floor     every cpufreq policy's scaling_min_freq at its cpuinfo_max_freq,
              so the CPU side of a GPU benchmark is the same in both stacks.
              The firmware (MCUPM) throttles the CPUs on heat by itself, with
              the TTJ that the vendor's thermal_core writes; a floor without
              that protection could hold the CPUs at their top past the trip,
              so the floor is applied only while the thermal guard holds.
DRAM floor    the highest frequency of mtk-dvfsrc-devfreq through its
              userspace governor's set_freq, the floor perf-max uses.
k_profiling   panfrost's per-client GPU time and cycle counters; they cost
              a little per job, so they are a setting of the condition and
              their cost is measured as a condition pair.

Every change goes through state.write (entered before it is made, read back
after it) and comes back with a state.Touched holding what the file read
before, which release() compares with what it reads afterwards.
"""
import re
import time

from . import modes
from . import paths
from . import state
from . import tools
from .state import ConditionError

CPUFREQ = "/sys/devices/system/cpu/cpufreq"
DVFSRC = "/sys/class/devfreq/mtk-dvfsrc-devfreq"
DVFSRC_SET = DVFSRC + "/userspace/set_freq"
TTJ = "/sys/kernel/thermal/ttj"
TTJ_RANGE = (50000, 125000)
THERMAL_DAEMON = "thermal_core"
BUSY_WAIT_S = 3.0


def _int(text):
    try:
        return int(str(text).strip())
    except (TypeError, ValueError):
        return None


def policies():
    """The cpufreq policy directories, in name order."""
    return [p for p in paths.glob(CPUFREQ + "/policy*") if re.search(r"/policy\d+$", p)]


def policy_cpus(policy):
    """The CPU numbers of a policy (related_cpus, else affected_cpus)."""
    for name in ("related_cpus", "affected_cpus"):
        words = (paths.read(policy + "/" + name, "") or "").split()
        cpus = [int(w) for w in words if w.isdigit()]
        if cpus:
            return cpus
    return []


def big_policy():
    """The policy with the highest cpuinfo_max_freq, or None."""
    best = None
    for policy in policies():
        top = _int(paths.read(policy + "/cpuinfo_max_freq"))
        if top is not None and (best is None or top > best[0]):
            best = (top, policy)
    return best[1] if best else None


def little_policy():
    """The policy with the lowest cpuinfo_max_freq, or None."""
    best = None
    for policy in policies():
        top = _int(paths.read(policy + "/cpuinfo_max_freq"))
        if top is not None and (best is None or top < best[0]):
            best = (top, policy)
    return best[1] if best else None


def thermal_guard():
    """{"ok", "daemon", "ttj", "detail"}: whether the vendor's heat protection is up.

    It is up when thermal_core runs (as a process of this kernel, or as the
    Android container's service) and the CPU TTJ it writes, the first number
    of /sys/kernel/thermal/ttj in millidegrees, lies in a sane range.
    """
    daemon = bool(modes.pids_named(THERMAL_DAEMON)[THERMAL_DAEMON])
    if not daemon:
        rc, out = tools.run(["getprop", "init.svc.%s" % THERMAL_DAEMON], timeout=5)
        daemon = rc == 0 and (out or "").strip() == "running"
    found = re.search(r"-?\d+", paths.read(TTJ, "") or "")
    ttj = int(found.group(0)) if found else None
    ok = daemon and ttj is not None and TTJ_RANGE[0] <= ttj <= TTJ_RANGE[1]
    if not daemon:
        detail = "%s is not running" % THERMAL_DAEMON
    elif ttj is None:
        detail = "%s gives no CPU TTJ" % TTJ
    elif not ok:
        detail = "the CPU TTJ reads %d, outside %d..%d" % (ttj, TTJ_RANGE[0], TTJ_RANGE[1])
    else:
        detail = "%s running, CPU TTJ %d" % (THERMAL_DAEMON, ttj)
    return {"ok": ok, "daemon": daemon, "ttj": ttj, "detail": detail}


def cpu_top_khz():
    """{policy: cpuinfo_max_freq} in kHz for every policy whose top is readable."""
    out = {}
    for policy in policies():
        top = _int(paths.read(policy + "/cpuinfo_max_freq"))
        if top is not None:
            out[policy.rsplit("/", 1)[1]] = top
    return out


def apply_cpu_floor(wait_s):
    """Every policy's lowest frequency at its highest; ({policy: kHz}, [Touched]).

    Every policy must read scaling_min_freq == cpuinfo_min_freq before the
    floor is written, so a transient boost from the touch driver or power
    HAL is never captured as the restore value. The read-back accepts the
    policy's scaling_max_freq when that is lower; the step's void rule
    checks whether the big cluster held its cpuinfo_max_freq.
    """
    all_policies = policies()
    poll_s = wait_s if paths.fake() else max(wait_s, BUSY_WAIT_S)
    end = time.monotonic() + poll_s
    while True:
        busy = []
        for policy in all_policies:
            name = policy.rsplit("/", 1)[1]
            low = _int(paths.read(policy + "/cpuinfo_min_freq"))
            cur_min = _int(paths.read(policy + "/scaling_min_freq"))
            if low is not None and cur_min is not None and cur_min != low:
                busy.append("%s reads %d kHz above cpuinfo_min_freq %d kHz" % (name, cur_min, low))
        if not busy:
            break
        if time.monotonic() >= end:
            raise ConditionError("cpu_floor_busy", "; ".join(busy))
        time.sleep(state.POLL_S)
    applied, touched = {}, []
    for policy in all_policies:
        name = policy.rsplit("/", 1)[1]
        path = policy + "/scaling_min_freq"
        want = _int(paths.read(policy + "/cpuinfo_max_freq"))
        low = _int(paths.read(policy + "/cpuinfo_min_freq"))
        before = paths.read(path)
        if want is None or before is None:
            continue
        restore_val = str(low) if low is not None else before
        touched.append(state.Touched("cpu.floor." + name, path, restore_val,
                                     lambda b, n: _int(b) == _int(n)))
        entry = {"id": "cpu.floor." + name, "kind": "write", "path": path, "value": restore_val,
                 "expect": restore_val}

        def accept(text, want=want, policy=policy):
            now = _int(text)
            ceiling = _int(paths.read(policy + "/scaling_max_freq"))
            return now is not None and (now >= want or (ceiling is not None and now == ceiling))

        text = state.write(entry, path, want, accept, wait_s)
        applied[name] = _int(text)
    return applied, touched


def dram_floor_target():
    """The highest frequency of the DRAM devfreq device, or None when there is no floor to set."""
    if not paths.exists(DVFSRC_SET):
        return None
    words = (paths.read(DVFSRC + "/available_frequencies", "") or "").split()
    freqs = [int(w) for w in words if w.isdigit()]
    return max(freqs) if freqs else None


def apply_dram_floor(wait_s):
    """The DRAM floor at the highest frequency; (Hz or None, [Touched]).

    set_freq reads "undefined" until the governor has a request; the way
    back from that is 0 (no request), which reads "0" afterwards and counts
    as the same.
    """
    want = dram_floor_target()
    if want is None:
        return None, []
    before = paths.read(DVFSRC_SET)
    if before is None:
        return None, []
    value = before if _int(before) is not None else "0"

    def same(b, n):
        if _int(b) is None:
            return n is not None and (_int(n) is None or _int(n) == 0)
        return _int(b) == _int(n)

    touched = [state.Touched("dram.floor", DVFSRC_SET, before, same)]
    entry = {"id": "dram.floor", "kind": "write", "path": DVFSRC_SET, "value": value}
    state.write(entry, DVFSRC_SET, want, lambda text: _int(text) == want, wait_s)
    return want, touched


def apply_switch(entry_id, path, wanted, wait_s):
    """A 0/1 switch at wanted; (the value read back, [Touched]); (None, []) without the file."""
    before = paths.read(path)
    if before is None:
        return None, []
    touched = [state.Touched(entry_id, path, before, lambda b, n: _int(b) == _int(n))]
    if _int(before) == wanted:
        return wanted, touched
    entry = {"id": entry_id, "kind": "write", "path": path, "value": before, "expect": before}
    state.write(entry, path, wanted, lambda text: _int(text) == wanted, wait_s)
    return wanted, touched


def require_guard():
    """The thermal guard's result; ConditionError("thermal_guard") when it does not hold."""
    guard = thermal_guard()
    if not guard["ok"]:
        raise ConditionError("thermal_guard", guard["detail"])
    return guard
