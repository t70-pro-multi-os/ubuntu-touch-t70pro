# gpubench.sampler: the system readings of a step, once a second, and the step's evidence.
# SPDX-License-Identifier: GPL-3.0-or-later
"""The 1 Hz sampler and the readers it shares with the gates.

A step's sampler starts at Conditions.begin() and writes sampler.csv: a
header fixed at the start from the files that exist, then one row per tick
on the monotonic clock. A file that fails later stays in the header with an
empty cell. The file is flushed and synced every sampler.sync_s seconds, so
a forced restart leaves the rows up to the last sync.

Besides the ticks the sampler takes exact readings at the marks: at "go",
at "timed_start" (the counted part begins) and at the end. Counts that the
kernel keeps (time at each GPU frequency, CPU ticks, process CPU time, GPU
engine time per DRM client) are differenced between the mark and the end;
the 1 Hz rows serve for minima, maxima and changes. On stack H the clock
driver's status is read once 1.5 s after "preroll_start" (or at
"timed_start" when that comes first), while the untimed scene keeps the GPU
powered: that reading carries the measured clock.

Processes whose CPU time the evidence separates: the workload (its pid),
the shell (lomiri and, on H, lomiri-system-compositor) and the kit itself
(this process and the children it has waited for, from os.times(), which
reads the same counters as /proc/self/stat fields 14-17). The kit's own
time is not background load.

On stack K with panfrost profiling on, every process's DRM files are
looked up at the start, at "timed_start" and every SCAN_EVERY_TICKS ticks;
between lookups only the known fdinfo files are read. drm-engine-fragment
and drm-cycles-fragment are taken at the same two moments of every job, so
cycles over engine time is the GPU clock the workload's jobs ran at.

Units: at the start, every sampler.units_every_s and at the end, systemctl
show of the system manager and, as the session user, of the user manager.
A unit restarted when its NRestarts grew, or when its
ActiveEnterTimestampMonotonic lies inside the step; the kit's own units are
left out.

Safety stop: a GPU pin that switches the vendor's scaling off, and the CPU
and DRAM floors, also keep the vendor's heat limits from lowering the
clocks. While such a setting is applied, a reading of zone gpu1, gpu2 or
soc_max at or above void_rules.release_temp_c makes the sampler put every
setting of the condition back at once.
"""
import csv
import io
import os
import re
import threading
import time

from . import floors
from . import jobtrace
from . import paths
from . import records
from . import tools

try:
    CLK_TCK = os.sysconf("SC_CLK_TCK")
except (AttributeError, ValueError, OSError):
    CLK_TCK = 100

STAT = "/proc/stat"
THERMAL = "/sys/class/thermal"
IS_CPU_LIMIT = "/sys/kernel/thermal/is_cpu_limit"
IS_GPU_LIMIT = "/sys/kernel/thermal/is_gpu_limit"
DRAM_RATE = "/sys/kernel/thermal/dram_data_rate"
DRAM_CUR = floors.DVFSRC + "/cur_freq"
POWER_SUPPLY = "/sys/class/power_supply"
BACKLIGHTS = "/sys/class/backlight/*/brightness"
LCD_BACKLIGHT = "/sys/class/leds/lcd-backlight/brightness"
DRI_STATE = "/sys/kernel/debug/dri/*/state"
UNIT_PREFIX = "t70pro-gpu-bench"
SAFETY_ZONES = ("gpu1", "gpu2", "soc_max")
MEASURE_AFTER_PREROLL_S = 1.5
SCAN_EVERY_TICKS = 10
UNIT_PROPERTIES = ["-p", "Id", "-p", "NRestarts", "-p", "ActiveEnterTimestampMonotonic", "-p", "ActiveState"]


def _int(text):
    try:
        return int(str(text).strip())
    except (TypeError, ValueError):
        return None


# Readers ---------------------------------------------------------------

def cpu_times():
    """{"cpu": (busy, total), "cpu0": ...} in clock ticks.

    busy is user, nice, system, irq and softirq; iowait counts as idle.
    """
    out = {}
    for line in (paths.read_raw(STAT) or "").splitlines():
        if not line.startswith("cpu"):
            continue
        words = line.split()
        nums = [int(w) for w in words[1:9] if w.isdigit()]
        if len(nums) < 4:
            continue
        nums += [0] * (8 - len(nums))
        user, nice, system, idle, iowait, irq, softirq, steal = nums[:8]
        busy = user + nice + system + irq + softirq
        out[words[0]] = (busy, busy + idle + iowait + steal)
    return out


def busy_share(a, b, name="cpu"):
    """Busy share of one line of /proc/stat between two cpu_times(); None without time."""
    if name not in a or name not in b:
        return None
    busy = b[name][0] - a[name][0]
    total = b[name][1] - a[name][1]
    return busy / total if total > 0 else None


def big_cpus():
    """The names ("cpu6", ...) of the CPUs of the policy with the highest top frequency."""
    policy = floors.big_policy()
    return ["cpu%d" % n for n in floors.policy_cpus(policy)] if policy else []


def kit_ticks():
    """CPU time of this process and of the children it has waited for, in clock ticks."""
    t = os.times()
    return (t.user + t.system + t.children_user + t.children_system) * CLK_TCK


def thermal_zones():
    """[(path, name)] of the thermal zones; a repeated type gets "#2", "#3"."""
    zones, seen = [], {}
    for zone in paths.glob(THERMAL + "/thermal_zone*"):
        kind = paths.read(zone + "/type")
        if not kind:
            continue
        seen[kind] = seen.get(kind, 0) + 1
        zones.append((zone, kind if seen[kind] == 1 else "%s#%d" % (kind, seen[kind])))
    return zones


def read_temps(zones):
    """{name: °C} of the zones; None for a zone that cannot be read."""
    out = {}
    for path, name in zones:
        milli = _int(paths.read(path + "/temp"))
        out[name] = milli / 1000.0 if milli is not None else None
    return out


def safety_zones(zones=None):
    """[(path, name)] of the zones the safety stop watches (SAFETY_ZONES)."""
    return [(path, name) for path, name in (thermal_zones() if zones is None else zones)
            if name in SAFETY_ZONES]


def safety_temps(zones=None):
    """{name: °C} of the safety zones that read a temperature."""
    return {name: value for name, value in read_temps(safety_zones(zones)).items() if value is not None}


def cooling_devices():
    """[(path, name)] of the cooling devices; name is "<type>:<n>"."""
    devices = []
    for device in paths.glob(THERMAL + "/cooling_device*"):
        number = re.search(r"(\d+)$", device)
        kind = paths.read(device + "/type")
        if kind and number:
            devices.append((device, "%s:%s" % (kind, number.group(1))))
    return devices


def read_cooling(devices):
    return {name: _int(paths.read(path + "/cur_state")) for path, name in devices}


def battery_path():
    for supply in paths.glob(POWER_SUPPLY + "/*"):
        if paths.read(supply + "/type") == "Battery":
            return supply
    return None


def battery(path):
    """{"percent", "status", "temp_c", "current_ua"} of a battery; Nones without one."""
    if not path:
        return {"percent": None, "status": None, "temp_c": None, "current_ua": None}
    tenths = _int(paths.read(path + "/temp"))
    return {"percent": _int(paths.read(path + "/capacity")), "status": paths.read(path + "/status"),
            "temp_c": tenths / 10.0 if tenths is not None else None,
            "current_ua": _int(paths.read(path + "/current_now"))}


def backlight_path():
    found = paths.glob(BACKLIGHTS)
    if found:
        return found[0]
    return LCD_BACKLIGHT if paths.exists(LCD_BACKLIGHT) else None


def brightness(path):
    return _int(paths.read(path)) if path else None


def panel_files():
    return paths.glob(DRI_STATE)


def panel_fb(files):
    """The fb ids of the planes that have a CRTC, as one string; None when nothing is readable."""
    ids, readable = [], False
    for path in files:
        text = paths.read_raw(path)
        if text is None:
            continue
        readable = True
        card = path.split("/")[-2]
        crtc = fb = None
        plane = None
        for line in text.splitlines() + ["plane[end]"]:
            head = re.match(r"^(plane|crtc|connector)\[", line)
            if head:
                if plane is not None and crtc and crtc != "(null)" and fb and fb != "0":
                    ids.append("%s:%s" % (card, fb))
                plane = line if head.group(1) == "plane" else None
                crtc = fb = None
                continue
            if plane is None:
                continue
            found = re.match(r"^\s+(crtc|fb)=(\S+)", line)
            if found:
                if found.group(1) == "crtc":
                    crtc = found.group(2)
                else:
                    fb = found.group(2)
    return "+".join(ids) if readable else None


def proc_stat(pid):
    """{"state", "ticks", "child_ticks", "ppid", "comm"} of a process; None when it is gone."""
    if not pid:
        return None
    text = paths.read("/proc/%d/stat" % int(pid))
    if not text or ")" not in text:
        return None
    comm = text[text.find("(") + 1:text.rfind(")")]
    words = text.rsplit(")", 1)[1].split()
    try:
        return {"state": words[0], "ppid": int(words[1]), "ticks": int(words[11]) + int(words[12]),
                "child_ticks": int(words[13]) + int(words[14]), "comm": comm}
    except (IndexError, ValueError):
        return None


def ticks_of(pids):
    """CPU ticks of several processes together; None when none can be read."""
    total, seen = 0, False
    for pid in pids:
        found = proc_stat(pid)
        if found:
            total += found["ticks"]
            seen = True
    return total if seen else None


def all_process_ticks():
    """{pid: (comm, ticks)} of every process."""
    out = {}
    for path in paths.glob("/proc/[0-9]*/stat"):
        try:
            pid = int(path.split("/")[2])
        except ValueError:
            continue
        found = proc_stat(pid)
        if found:
            out[pid] = (found["comm"], found["ticks"])
    return out


def busiest(before, after, seconds, n=10):
    """The n busiest processes between two all_process_ticks() as "pid comm share" (of one CPU)."""
    rows = []
    for pid, (comm, ticks) in after.items():
        start = before.get(pid, (comm, ticks if pid not in before else 0))[1]
        used = ticks - start
        if used > 0 and seconds > 0:
            rows.append((used / (seconds * CLK_TCK), pid, comm))
    rows.sort(reverse=True)
    return ["%d %s %.3f" % (pid, comm, share) for share, pid, comm in rows[:n]]


def read_fdinfo(path):
    """{"client_id", "engine_ns", "cycles"} of a panfrost DRM file; None for any other file."""
    text = paths.read_raw(path)
    if not text or not re.search(r"^drm-driver:\s*panfrost\s*$", text, re.M):
        return None
    client = re.search(r"^drm-client-id:\s*(\d+)", text, re.M)
    engine = re.search(r"^drm-engine-fragment:\s*(\d+)", text, re.M)
    cycles = re.search(r"^drm-cycles-fragment:\s*(\d+)", text, re.M)
    return {"client_id": int(client.group(1)) if client else None,
            "engine_ns": int(engine.group(1)) if engine else None,
            "cycles": int(cycles.group(1)) if cycles else None}


def drm_files(pid):
    """The fdinfo paths of a process's files that are DRM devices."""
    out = []
    for fd in paths.glob("/proc/%d/fd/*" % int(pid)):
        try:
            target = os.readlink(paths.root(fd))
        except OSError:
            continue
        if target.startswith("/dev/dri/"):
            out.append(fd.replace("/fd/", "/fdinfo/"))
    return out


def panfrost_clients(pids=None):
    """{client id: {"pid", "path"}} of the panfrost DRM clients of pids (every process without pids).

    One DRM file can be open in several descriptors or processes; it is one
    client and is counted once, for the first process found.
    """
    if pids is None:
        pids = []
        for path in paths.glob("/proc/[0-9]*"):
            try:
                pids.append(int(path.split("/")[2]))
            except ValueError:
                continue
    clients = {}
    for pid in sorted(pids):
        for path in drm_files(pid):
            info = read_fdinfo(path)
            if info and info["client_id"] is not None and info["client_id"] not in clients:
                clients[info["client_id"]] = {"pid": pid, "path": path}
    return clients


def parse_units(text):
    """{unit: {"n", "enter_us", "state"}} from systemctl show blocks."""
    units = {}
    for block in re.split(r"\n\s*\n", text or ""):
        fields = dict(line.split("=", 1) for line in block.splitlines() if "=" in line)
        unit = fields.get("Id")
        if not unit:
            continue
        units[unit] = {"n": _int(fields.get("NRestarts")) or 0,
                       "enter_us": _int(fields.get("ActiveEnterTimestampMonotonic")) or 0,
                       "state": fields.get("ActiveState", "")}
    return units


def units_snapshot(mode):
    """{(scope, unit): {...}} of the services of the system manager and the session user's manager.

    The kit's own units are left out. A manager that does not answer gives
    no entries; the snapshot says so in its "errors".
    """
    out, errors = {}, []
    argv = ["systemctl", "show", "*.service"] + UNIT_PROPERTIES
    rc, text = tools.run(argv, timeout=20)
    if rc == 0:
        for unit, info in parse_units(text).items():
            out[("system", unit)] = info
    else:
        errors.append("system manager: exit status %d" % rc)
    if mode is not None and getattr(mode, "uid", None) is not None:
        rc, text = tools.run_user(mode, ["systemctl", "--user", "show", "*.service"] + UNIT_PROPERTIES,
                                  timeout=20)
        if rc == 0:
            for unit, info in parse_units(text).items():
                out[("user", unit)] = info
        else:
            errors.append("user manager: exit status %d" % rc)
    out = {key: info for key, info in out.items() if not key[1].startswith(UNIT_PREFIX)}
    return {"units": out, "errors": errors, "t": time.monotonic()}


def restarts(before, after, since_us):
    """[{"unit", "scope", "n_restarts": [a, b]}] of the units that restarted between two snapshots.

    A unit restarted when its NRestarts grew, or when it entered the active
    state after since_us (monotonic microseconds) at another time than in
    the earlier snapshot.
    """
    found = []
    for key, now in sorted(after["units"].items()):
        old = before["units"].get(key)
        grew = old is not None and now["n"] > old["n"]
        entered = now["enter_us"] > since_us and (old is None or now["enter_us"] != old["enter_us"])
        if grew or entered:
            found.append({"unit": key[1], "scope": key[0],
                          "n_restarts": [old["n"] if old else now["n"], now["n"]]})
    return found


def recent_units(snapshot, quiet_s, history=None):
    """Names of the units that entered the active state, or whose NRestarts grew, within quiet_s.

    history ({key: (n, monotonic time the growth was seen)}) carries growth
    seen in earlier snapshots; it is updated.
    """
    now = snapshot["t"]
    limit_us = (now - quiet_s) * 1e6
    names = []
    for key, info in sorted(snapshot["units"].items()):
        recent = info["enter_us"] and info["enter_us"] > limit_us
        if history is not None:
            seen = history.get(key)
            if seen is not None and info["n"] > seen[0]:
                history[key] = (info["n"], now)
            elif seen is None:
                history[key] = (info["n"], None)
            grown_at = history[key][1]
            recent = recent or (grown_at is not None and grown_at > now - quiet_s)
        if recent:
            names.append("%s:%s" % key)
    return names


# The sampler -----------------------------------------------------------

def _fsync_dir(path):
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def _cell(value):
    if value is None:
        return ""
    if isinstance(value, float):
        return "%.4f" % value
    return str(value)


class Sampler:
    """One step's readings: start(), mark() from any thread, stop(), then evidence()."""

    def __init__(self, clock, mode, plan, step_dir, pid, offscreen, panel_probe, applied,
                 shell_pids, trace=None, released=None):
        self.clock = clock
        self.mode = mode
        self.plan = plan or {}
        self.step_dir = step_dir
        self.pid = int(pid) if pid else None
        self.offscreen = bool(offscreen)
        self.applied = applied or {}
        self.shell = shell_pids or {}
        self.shell_list = sorted({p for pids in self.shell.values() for p in pids})
        self.trace = trace
        # The safety stop belongs to the condition (Conditions' watch), not
        # to the step: released() says whether it put the condition back.
        self.released_by = released or (lambda: None)
        config = self.plan.get("sampler", {})
        self.period = float(config.get("period_s", 1.0))
        self.sync_s = float(config.get("sync_s", 5.0))
        self.units_every = float(config.get("units_every_s", 10))
        gpu = self.applied.get("gpu") or {}
        self.pinned_hz = gpu.get("pinned_hz")
        self.limit_hz = gpu.get("limit_hz")
        self.method = gpu.get("method")
        self.profiling = mode.stack == "K" and self.applied.get("k_profiling") == 1
        self.panel_probe = panel_probe
        self.late_ticks = 0
        self.rows = []
        self.marks = {}
        self.points = {}
        self.flags = []
        self.measured = None
        self.end_status = None
        self.end_status_text = None
        self.clients = {}
        self.units_first = None
        self.units_prev = None
        self.restarted = {}
        self.workload_child = False
        self.last_proc = None
        self.last_workload_gpu = None
        self._lock = threading.Lock()
        self._pending = []
        self._row_marks = []
        self._measure_due = None
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread = None
        self._units_thread = None
        self._csv = None
        self._writer = None
        self._last_sync = 0.0
        self._ticks = 0
        self._prev_cpu = None
        self._unit_names = []
        self._released_marked = False

    # setup

    def _discover(self):
        stack = self.mode.stack
        self.zones = thermal_zones()
        self.cooling = cooling_devices()
        self.policies = floors.policies()
        self.big_policy = floors.big_policy()
        self.big = big_cpus()
        self.battery = battery_path()
        self.backlight = backlight_path()
        self.panels = panel_files() if self.panel_probe else []
        cols = ["t_mono", "t_wall", "mark"]
        if stack in ("H", "K"):
            cols += ["gpu_hz"]
        if stack == "H":
            cols += ["gpu_index", "gpu_load"]
        if stack == "K":
            cols += ["gpu_min_hz", "gpu_max_hz"]
        if stack == "H" and paths.exists(IS_GPU_LIMIT):
            cols.append("is_gpu_limit")
        if paths.exists(IS_CPU_LIMIT):
            cols.append("is_cpu_limit")
        if stack == "H" and self.clock.cores() is not None:
            cols.append("core_mask")
        cols.append("cpu_busy")
        if self.big:
            cols.append("big_busy")
        cols += ["pol%s_khz" % p.rsplit("policy", 1)[1] for p in self.policies]
        if paths.exists(DRAM_CUR):
            cols.append("dram_hz")
        if paths.exists(DRAM_RATE):
            cols.append("dram_rate")
        cols += ["temp:%s" % name for _, name in self.zones]
        cols += ["cool:%s" % name for _, name in self.cooling]
        if self.battery:
            cols += ["bat_pct", "bat_temp", "bat_ua", "bat_status"]
        if self.backlight:
            cols.append("display")
        if self.panels:
            cols.append("panel_fb")
        if self.pid:
            cols += ["proc_state", "proc_cpu_ms"]
            if stack == "K":
                cols += ["proc_gpu_ns", "proc_gpu_cycles"]
        if self.shell_list:
            cols.append("shell_cpu_ms")
            if stack == "K":
                cols.append("shell_gpu_ns")
        if self.profiling:
            cols.append("others_gpu_ns")
        cols += ["kit_cpu_ms", "units"]
        self.columns = cols

    def start(self):
        """Writes gpu-before.txt, takes the first readings, opens sampler.csv, starts the thread."""
        self.t_begin = time.monotonic()
        self._discover()
        records.write_once(os.path.join(self.step_dir, "gpu-before.txt"), self.clock.snapshot())
        first = proc_stat(self.pid)
        self.workload_child = bool(first and first["ppid"] == os.getpid())
        if self.profiling:
            self._scan_clients(full=True)
        self.units_first = self.units_prev = units_snapshot(self.mode)
        self.points["begin"] = self._point()
        path = os.path.join(self.step_dir, "sampler.csv")
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
        self._csv = io.open(fd, "w", encoding="utf-8", newline="")
        self._writer = csv.writer(self._csv, lineterminator="\n")
        self._writer.writerow(self.columns)
        self._sync(force=True)
        _fsync_dir(self.step_dir)
        self._tick(late=False)
        self._thread = threading.Thread(target=self._run, name="sampler", daemon=True)
        self._thread.start()
        self._units_thread = threading.Thread(target=self._run_units, name="sampler-units", daemon=True)
        self._units_thread.start()
        return self

    # marks

    def mark(self, name):
        now = time.monotonic()
        with self._lock:
            if name in self.marks:
                return
            self.marks[name] = now
            self._pending.append((name, now))
        self._wake.set()

    def _handle_mark(self, name, when):
        self._row_marks.append(name)
        if name == "go":
            self.points["go"] = self._point()
        elif name == "preroll_start":
            # The untimed scene runs: the place for the lookup of every
            # process's DRM files, which costs CPU time and fdinfo locks.
            if self.profiling:
                self._scan_clients(full=True)
            if self.measured is None and self._measure_due is None and self.mode.stack == "H":
                self._measure_due = when + MEASURE_AFTER_PREROLL_S
        elif name == "timed_start":
            # At the counted part's start only the workload's own files are
            # looked up again, so the window starts on time on both stacks.
            if self.profiling and self.pid:
                self._scan_clients(full=False, pids=[self.pid])
            self.points["timed_start"] = self._point()
            if self.measured is None and self.mode.stack == "H":
                self._measure_due = time.monotonic()

    # readings

    def _point(self):
        """Exact counts at one moment."""
        point = {"t": time.monotonic(), "cpu": cpu_times(), "kit": kit_ticks(), "proc": proc_stat(self.pid),
                 "shell": ticks_of(self.shell_list), "tis": self.clock.time_in_state()}
        if self.profiling:
            point["clients"] = self._read_clients()
        return point

    def _scan_clients(self, full, pids=None):
        """Looks up the panfrost clients again; new ones join self.clients.

        full: every process; else the given pids, by default the workload
        and the shell.
        """
        if full:
            found = panfrost_clients()
        else:
            found = panfrost_clients(pids if pids is not None else
                                     ([self.pid] if self.pid else []) + self.shell_list)
        for cid, info in found.items():
            if cid not in self.clients:
                if info["pid"] == self.pid:
                    role = "workload"
                elif info["pid"] in self.shell_list:
                    role = "shell"
                else:
                    role = "other"
                self.clients[cid] = {"pid": info["pid"], "path": info["path"], "role": role,
                                     "last": None, "start": None, "found_t": time.monotonic()}

    def _read_clients(self):
        values = {}
        for cid, client in self.clients.items():
            info = read_fdinfo(client["path"])
            if info is None or info["client_id"] != cid:
                continue
            value = (info["engine_ns"] or 0, info["cycles"] or 0)
            client["last"] = value
            values[cid] = value
        return values

    def _sum_role(self, values, role):
        total, seen = 0, False
        for cid, value in values.items():
            if self.clients.get(cid, {}).get("role") == role:
                total += value[0]
                seen = True
        return total if seen else None

    def _measure(self):
        text = self.clock.status_text()
        self.measured = {"t": time.monotonic(), "status": self.clock.status(text), "text": text}

    def _units(self):
        """A units snapshot against the previous one; the names that
        restarted. The systemctl calls run outside the lock."""
        snap = units_snapshot(self.mode)
        since_us = self.t_begin * 1e6
        names = []
        with self._lock:
            found = restarts(self.units_prev, snap, since_us)
            self.units_prev = snap
            for item in found:
                key = (item["scope"], item["unit"])
                if key in self.restarted:
                    self.restarted[key]["n_restarts"][1] = item["n_restarts"][1]
                else:
                    self.restarted[key] = item
                names.append("%s:%s" % key)
            self._unit_names += names
        return names

    def _run_units(self):
        """The periodic units snapshots, in a thread of their own: a
        systemctl call that takes its time never delays a tick."""
        next_units = self.t_begin + self.units_every
        while not self._stop.wait(max(0.0, next_units - time.monotonic())):
            try:
                self._units()
            except Exception as err:  # one bad reading never stops the sampler
                with self._lock:
                    if "sampler_error" not in self.flags:
                        self.flags.append("sampler_error")
                    self.error = "%s: %s" % (type(err).__name__, err)
            now = time.monotonic()
            next_units += self.units_every
            while next_units <= now:
                next_units += self.units_every

    def _tick(self, late, extra_mark=None):
        now_mono = time.monotonic()
        marks = self._row_marks + ([extra_mark] if extra_mark else [])
        self._row_marks = []
        row = {"t_mono": now_mono, "t_wall": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime()) + "Z",
               "mark": "+".join(marks) or None}
        cols = self.columns
        if "gpu_hz" in cols:
            now = self.clock.now()
            row.update({"gpu_hz": now["hz"], "gpu_index": now["index"], "gpu_load": now["load"],
                        "gpu_min_hz": now["min_hz"], "gpu_max_hz": now["max_hz"]})
        if "is_gpu_limit" in cols:
            row["is_gpu_limit"] = _int(paths.read(IS_GPU_LIMIT))
        if "is_cpu_limit" in cols:
            row["is_cpu_limit"] = _int(paths.read(IS_CPU_LIMIT))
        if "core_mask" in cols:
            row["core_mask"] = self.clock.cores()
        cpu = cpu_times()
        if self._prev_cpu is not None:
            row["cpu_busy"] = busy_share(self._prev_cpu, cpu)
            if self.big:
                shares = [busy_share(self._prev_cpu, cpu, name) for name in self.big]
                shares = [s for s in shares if s is not None]
                row["big_busy"] = sum(shares) / len(shares) if shares else None
        self._prev_cpu = cpu
        for policy in self.policies:
            row["pol%s_khz" % policy.rsplit("policy", 1)[1]] = _int(paths.read(policy + "/scaling_cur_freq"))
        if "dram_hz" in cols:
            row["dram_hz"] = _int(paths.read(DRAM_CUR))
        if "dram_rate" in cols:
            row["dram_rate"] = _int(paths.read(DRAM_RATE))
        temps = read_temps(self.zones)
        row.update({"temp:" + name: value for name, value in temps.items()})
        row.update({"cool:" + name: value for name, value in read_cooling(self.cooling).items()})
        if self.battery:
            bat = battery(self.battery)
            row.update({"bat_pct": bat["percent"], "bat_temp": bat["temp_c"], "bat_ua": bat["current_ua"],
                        "bat_status": bat["status"]})
        if self.backlight:
            level = brightness(self.backlight)
            row["display"] = None if level is None else int(level > 0)
        if self.panels:
            row["panel_fb"] = panel_fb(self.panels)
        if self.pid:
            proc = proc_stat(self.pid)
            if proc:
                self.last_proc = proc
                row["proc_state"] = proc["state"]
                row["proc_cpu_ms"] = proc["ticks"] * 1000 // CLK_TCK
        if self.shell_list:
            ticks = ticks_of(self.shell_list)
            row["shell_cpu_ms"] = ticks * 1000 // CLK_TCK if ticks is not None else None
        if self.profiling:
            self._ticks += 1
            if self._ticks % SCAN_EVERY_TICKS == 0:
                self._scan_clients(full=True)
            values = self._read_clients()
            workload = [v for cid, v in values.items() if self.clients[cid]["role"] == "workload"]
            if workload:
                self.last_workload_gpu = (sum(v[0] for v in workload), sum(v[1] for v in workload))
                row["proc_gpu_ns"], row["proc_gpu_cycles"] = self.last_workload_gpu
            row["shell_gpu_ns"] = self._sum_role(values, "shell")
            row["others_gpu_ns"] = self._sum_role(values, "other")
        row["kit_cpu_ms"] = int(kit_ticks() * 1000 // CLK_TCK)
        with self._lock:
            row["units"] = " ".join(self._unit_names) if self._unit_names else None
            self._unit_names = []
        self.rows.append(row)
        if self._writer is not None:
            self._writer.writerow([_cell(row.get(c)) for c in cols])
            self._sync()
        if late:
            self.late_ticks += 1
        if not self._released_marked and self.released_by() is not None:
            self._released_marked = True
            self._row_marks.append("released")

    def _sync(self, force=False):
        if self._csv is None:
            return
        now = time.monotonic()
        if force or now - self._last_sync >= self.sync_s:
            self._csv.flush()
            os.fsync(self._csv.fileno())
            self._last_sync = now

    def _run(self):
        next_tick = self.t_begin + self.period
        while True:
            self._wake.clear()
            with self._lock:
                pending, self._pending = self._pending, []
            for name, when in pending:
                try:
                    self._handle_mark(name, when)
                except Exception as err:  # one bad reading never stops the sampler
                    self.flags.append("sampler_error")
                    self.error = "%s: %s" % (type(err).__name__, err)
            if self._stop.is_set():
                break
            now = time.monotonic()
            try:
                if self._measure_due is not None and now >= self._measure_due:
                    self._measure_due = None
                    self._measure()
                now = time.monotonic()
                if now >= next_tick:
                    late = now - next_tick > self.period / 2
                    next_tick += self.period
                    while next_tick <= now:
                        next_tick += self.period
                        self.late_ticks += 1
                    self._tick(late)
            except Exception as err:  # one bad reading never stops the sampler
                if "sampler_error" not in self.flags:
                    self.flags.append("sampler_error")
                self.error = "%s: %s" % (type(err).__name__, err)
            deadline = min(next_tick, self._measure_due if self._measure_due is not None else next_tick)
            self._wake.wait(max(0.0, deadline - time.monotonic()))

    # end

    def _join(self, timeout):
        for thread in (self._thread, self._units_thread):
            if thread is not None and thread is not threading.current_thread():
                thread.join(timeout)

    def stop(self):
        """Stops the thread and takes the end readings; returns the end time."""
        self.t_end = time.monotonic()
        self._stop.set()
        self._wake.set()
        self._join(30)
        with self._lock:
            pending, self._pending = self._pending, []
        for name, when in pending:
            self._handle_mark(name, when)
        if self.mode.stack == "H":
            if self.measured is None and self._measure_due is not None:
                self._measure()
            self.end_status_text = self.clock.status_text()
            self.end_status = self.clock.status(self.end_status_text)
        self._units()
        if self.profiling:
            self._scan_clients(full=False)
        self.points["end"] = self._point()
        self._tick(late=False, extra_mark="end")
        if self._csv is not None:
            self._sync(force=True)
            self._csv.close()
            self._csv = None
        return self.t_end

    def abort(self):
        """Stops the threads and closes sampler.csv with what it has, without
        the end readings: the step was cut off and leaves no evidence."""
        self._stop.set()
        self._wake.set()
        self._join(5)
        if self._csv is not None:
            try:
                self._sync(force=True)
                self._csv.close()
            except (OSError, ValueError):
                pass
            self._csv = None

    def after_text(self):
        return self.clock.snapshot(self.end_status_text)

    def evidence(self, trace_text=None, kernel=None):
        """The evidence of the step (see Conditions.Probe.end)."""
        begin = self.points["begin"]
        end = self.points["end"]
        start = self.points.get("timed_start") or self.points.get("go") or begin
        flags = list(self.flags)
        if "timed_start" not in self.points:
            flags.append("no_timed_start")
        t0, t1 = start["t"], end["t"]
        counted_s = max(t1 - t0, 1e-6)
        rows = [r for r in self.rows if r["t_mono"] >= t0]
        total_ticks = None
        if "cpu" in start["cpu"] and "cpu" in end["cpu"]:
            total_ticks = end["cpu"]["cpu"][1] - start["cpu"]["cpu"][1]

        def col(name):
            return [r[name] for r in rows if r.get(name) is not None]

        def lo(name):
            values = col(name)
            return min(values) if values else None

        def hi(name):
            values = col(name)
            return max(values) if values else None

        gpu = self._gpu_evidence(start, end, rows, col, lo, hi, flags)
        cpu = self._cpu_evidence(start, end, total_ticks, hi, lo)
        cooling_max = {}
        for name in [c.split(":", 1)[1] for c in self.columns if c.startswith("cool:")]:
            value = hi("cool:" + name)
            if value is not None:
                cooling_max[name] = value
        gpu["limit"]["cooling_max"] = dict(cooling_max)
        cpu["cooling_max"] = dict(cooling_max)
        temps_start, temps_max = {}, {}
        for name in [c[5:] for c in self.columns if c.startswith("temp:")]:
            if self.rows and self.rows[0].get("temp:" + name) is not None:
                temps_start[name] = self.rows[0]["temp:" + name]
            values = [r["temp:" + name] for r in self.rows if r.get("temp:" + name) is not None]
            if values:
                temps_max[name] = max(values)
        last = self.rows[-1] if self.rows else {}
        released = self.released_by()
        thermal = {"start_c": temps_start, "max_c": temps_max, "released": released is not None,
                   "battery": {"percent": last.get("bat_pct"), "status": last.get("bat_status"),
                               "temp_c": last.get("bat_temp"), "current_ua": last.get("bat_ua")}}
        if released is not None:
            thermal["released_by"] = dict(released.get("zones") or {})
            if released.get("limit_c") is not None:
                thermal["released_limit_c"] = released["limit_c"]
            if released.get("error"):
                flags.append("release_failed")
                thermal["release_error"] = released["error"]
        shell, others = self._shell_evidence(start, end, counted_s, rows, trace_text, flags)
        states = "".join(r["proc_state"] for r in rows if r.get("proc_state"))
        process = {"states": states, "stopped": any(s in "Tt" for s in states),
                   "cpu_ms": self._workload_ms(start, end)}
        units = sorted(self.restarted.values(), key=lambda u: (u["scope"], u["unit"]))
        display = col("display")
        return {"window": {"go_mono": self.marks.get("go"), "timed_start_mono": self.marks.get("timed_start"),
                           "end_mono": t1, "counted_s": round(counted_s, 3), "flags": sorted(set(flags))},
                "gpu": gpu, "cpu": cpu,
                "dram": {"hz_min": lo("dram_hz"), "hz_max": hi("dram_hz"),
                         "rate_min": lo("dram_rate"), "rate_max": hi("dram_rate")},
                "thermal": thermal, "shell": shell, "gpu_others": others, "process": process,
                "units": {"restarted": units, "errors": sorted(set(self.units_first["errors"]
                                                                  + self.units_prev["errors"]))},
                "kernel": kernel or {"lines": 0, "gpu_errors": [], "safe_point": False},
                "display": {"on_min": min(display) if display else None},
                "sampler": {"rows": len(self.rows), "late_ticks": self.late_ticks}}

    def _gpu_evidence(self, start, end, rows, col, lo, hi, flags):
        top = self.clock.top_hz()
        tis_kind = self.clock.tis_kind
        tis = {}
        if start["tis"] is not None and end["tis"] is not None:
            for key, value in end["tis"].items():
                tis[key] = max(0, value - start["tis"].get(key, 0))
        elif tis_kind is not None:
            tis_kind = "samples"
            for r in rows:
                if r.get("gpu_hz") is not None:
                    tis[r["gpu_hz"]] = tis.get(r["gpu_hz"], 0) + self.period * 1000
        total = sum(tis.values())
        pinned = self.pinned_hz
        # The top of the table and the highest frequency the stack allows
        # differ on K (the driver's limit, 921 MHz unless gpu-max says
        # otherwise): the time at the limit shows whether a stack ran as
        # fast as it may, the time at the top whether it reached the table.
        limit = self.limit_hz
        gpu = {"top_hz": top, "limit_hz": limit, "pinned_hz": pinned, "method": self.method,
               "tis_kind": tis_kind, "tis_ms": {str(k): round(v, 3) for k, v in tis.items()},
               "share_at_pinned": (tis.get(pinned, 0) / total) if pinned and total > 0 else None,
               "share_at_top": (tis.get(top, 0) / total) if top and total > 0 else None,
               "share_at_limit": (tis.get(limit, 0) / total) if limit and total > 0 else None,
               "measured_hz": None, "measured_kind": None, "programmed_hz": None,
               "dvfs_state": None, "dvfs_state_end": None,
               "cur_hz_min": lo("gpu_hz"), "cur_hz_max": hi("gpu_hz"), "load_mean": None,
               "limit": {"ceiling_index": None, "ceiling_limiter": None, "ceiling_limiter_name": None,
                         "is_gpu_limit_max": hi("is_gpu_limit"), "max_hz_min": lo("gpu_max_hz"),
                         "cooling_max": {}},
               "cores": {"mask": None, "changed": False}}
        loads = col("gpu_load")
        if loads:
            gpu["load_mean"] = round(sum(loads) / len(loads), 2)
        if self.mode.stack == "H":
            reads = []
            if self.measured:
                status = self.measured["status"]
                reads.append(status)
                gpu["dvfs_state"] = status["dvfs_state"]
                gpu["programmed_hz"] = status["programmed_hz"]
                if status["fmeter_hz"]:
                    gpu["measured_hz"] = status["fmeter_hz"]
                    gpu["measured_kind"] = "fmeter"
                else:
                    flags.append("fmeter_zero")
            elif self.pinned_hz:
                flags.append("no_clock_reading")
            if self.end_status:
                reads.append(self.end_status)
                gpu["dvfs_state_end"] = self.end_status["dvfs_state"]
            worst = None
            for status in reads:
                if status.get("ceiling_index") is not None and (
                        worst is None or status["ceiling_index"] > worst["ceiling_index"]):
                    worst = status
            if worst:
                gpu["limit"].update({"ceiling_index": worst["ceiling_index"],
                                     "ceiling_limiter": worst["ceiling_limiter"],
                                     "ceiling_limiter_name": worst.get("ceiling_limiter_name")})
            masks = col("core_mask")
            if masks:
                gpu["cores"] = {"mask": masks[0], "changed": len(set(masks)) > 1}
        elif self.mode.stack == "K" and self.profiling:
            first = None
            if "clients" in start:
                values = [v for cid, v in start["clients"].items()
                          if self.clients.get(cid, {}).get("role") == "workload"]
                if values:
                    first = (sum(v[0] for v in values), sum(v[1] for v in values))
            last = self.last_workload_gpu
            if first and last and last[0] > first[0]:
                gpu["measured_hz"] = int(round((last[1] - first[1]) * 1e9 / (last[0] - first[0])))
                gpu["measured_kind"] = "cycles"
        return gpu

    def _workload_start(self, start):
        """The workload's reading at the window's start; zero for a process not there yet."""
        return start["proc"] or {"ticks": 0, "child_ticks": 0}

    def _workload_ms(self, start, end):
        b = end["proc"] or self.last_proc
        if not b:
            return None
        return (b["ticks"] - self._workload_start(start)["ticks"]) * 1000 // CLK_TCK

    def _cpu_evidence(self, start, end, total_ticks, hi, lo=None):
        cpu = {"is_cpu_limit_max": hi("is_cpu_limit"), "cooling_max": {},
               "busy_share": None, "workload_share": None, "other_share": None,
               "big_policy": None, "policy_khz_min": {}}
        # The lowest clock of each policy in the counted part, and which
        # policy is the biggest: what a CPU floor must hold.
        if self.big_policy:
            cpu["big_policy"] = self.big_policy.rsplit("/", 1)[1]
        if lo is not None:
            for policy in self.policies:
                name = policy.rsplit("/", 1)[1]
                cpu["policy_khz_min"][name] = lo("pol%s_khz" % name.rsplit("policy", 1)[1])
        if not total_ticks or total_ticks <= 0:
            return cpu
        busy = end["cpu"]["cpu"][0] - start["cpu"]["cpu"][0]
        kit = end["kit"] - start["kit"]
        a, b = self._workload_start(start), end["proc"] or self.last_proc
        workload = (b["ticks"] - a["ticks"]) if b else 0
        if self.workload_child and end["proc"] is None:
            # The workload was this process's child and has been reaped: its
            # whole CPU time is in the kit's children time now, the part
            # before the counted window included.
            other = busy - kit + a["ticks"] + a["child_ticks"]
        else:
            other = busy - workload - kit
        cpu["busy_share"] = round(busy / total_ticks, 5)
        cpu["workload_share"] = round(workload / total_ticks, 5)
        cpu["other_share"] = round(max(0.0, other) / total_ticks, 5)
        cpu["kit_share"] = round(max(0.0, kit) / total_ticks, 5)
        return cpu

    def _shell_evidence(self, start, end, counted_s, rows, trace_text, flags):
        shell = {"pids": self.shell, "gpu_kind": None, "gpu_ns": None, "gpu_share": None,
                 "jobs": None, "jobs_per_s": None, "cpu_ms": None, "cpu_share": None,
                 "panel_fb_changes": None, "panel_samples": 0, "frames": None}
        others = {"kind": None, "share": None, "jobs_per_s": None, "lost": False, "top": []}
        if start["shell"] is not None and end["shell"] is not None:
            shell["cpu_ms"] = (end["shell"] - start["shell"]) * 1000 // CLK_TCK
            shell["cpu_share"] = round(shell["cpu_ms"] / (counted_s * 1000.0), 5)
        if self.panels:
            fbs = [r.get("panel_fb") for r in rows if r.get("panel_fb") is not None]
            shell["panel_samples"] = len(fbs)
            shell["panel_fb_changes"] = sum(1 for x, y in zip(fbs, fbs[1:]) if x != y)
        if self.profiling and "clients" in start:
            per = {"shell": 0, "other": 0}
            per_pid = {}
            for cid, client in self.clients.items():
                if client["role"] not in per or client["last"] is None:
                    continue
                first = start["clients"].get(cid)
                if first is None:
                    first = (0, 0) if client["found_t"] >= start["t"] else client["last"]
                used = max(0, client["last"][0] - first[0])
                per[client["role"]] += used
                if client["role"] == "other" and used:
                    per_pid[client["pid"]] = per_pid.get(client["pid"], 0) + used
            shell.update({"gpu_kind": "engine_ns", "gpu_ns": per["shell"],
                          "gpu_share": round(per["shell"] / (counted_s * 1e9), 6)})
            others.update({"kind": "engine_ns", "share": round(per["other"] / (counted_s * 1e9), 6),
                           "top": self._top(per_pid)})
        elif self.trace is not None and trace_text is not None:
            parsed = jobtrace.parse(trace_text)
            counts = jobtrace.count(parsed, start["t"], end["t"])
            shell_jobs = sum(n for tgid, n in counts.items() if tgid in self.shell_list)
            other = {tgid: n for tgid, n in counts.items() if tgid not in self.shell_list and tgid != self.pid}
            shell.update({"gpu_kind": "jobs", "jobs": shell_jobs,
                          "jobs_per_s": round(shell_jobs / counted_s, 3)})
            others.update({"kind": "jobs", "jobs_per_s": round(sum(other.values()) / counted_s, 3),
                           "lost": parsed["lost"], "top": self._top(other)})
            if parsed["lost"]:
                flags.append("job_trace_lost")
        elif self.trace is not None:
            flags.append("job_trace_off")
        return shell, others

    @staticmethod
    def _top(values, n=5):
        out = []
        for pid, value in sorted(values.items(), key=lambda kv: (-kv[1], kv[0]))[:n]:
            out.append({"pid": pid, "comm": paths.read("/proc/%d/comm" % pid, "") or "", "value": value})
        return out
