#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""A fake root that imitates the tablet's kernel files, for the GPU bench kit.

  fakeroot.py make DIR --stack H|K [--chip MT6789|MT6789T] [--session lomiri|headless]
                       [--gpufreq legacy|v2] [--no-tracefs]
  fakeroot.py serve DIR

make builds every file the kit reads or writes, in the kernel's own format:
the GPU clock files of the chosen stack with the real tables of both chip
grades (stack H: gpufreq's procfs files in the spelling of the gpufreq tree
the image builds, or with --gpufreq v2 in the other tree's spelling, GED's
files, kbase's core mask and a tracefs with kbase's job-slot event; stack K:
panfrost's devfreq device, its profiling switch and module parameter),
cpufreq policies, the DRAM devfreq device, thermal zones and cooling
devices, a battery, a backlight, the DRM atomic state in debugfs, /proc/stat
and the shell's processes, /dev/kmsg as a regular file, gpu-floor and the
files under fake/ that steer the emulation.

serve (or FakeKernel(dir).start() in a test) emulates the kernel: a write by
the kit turns into the file's read format and moves the GPU clock where the
pins allow; while fake/gpu-busy names a pid, time at the current frequency,
CPU time and GPU engine time accrue (a second word "unpinned" in it lets the
clock leave its pin for that run); the scenario in fake/scenario.json
(times in seconds since the emulator started) adds heat, restarts, kernel
lines, a drawing shell or another GPU client:

  shell_draws       the shell uses CPU and GPU and changes the panel's
                    frame buffer while a workload is busy
  others_draw       the same for maliit-server (pid 2101)
  trace_lost        the job trace reports lost events
  dvfs_drop_at_s    DVFSState loses bit 0x4 while the fix still reads set
  fmeter_zero       FmeterFreq reads 0
  thermal_at_s      the GPU cooling state is 1; H: is_gpu_limit 1 and a
                    THERMAL_AP ceiling; K: max_freq one point lower
  unpin_at_s        the current frequency ignores the pins
  unit_restart_at_s, unit    that unit's NRestarts grows by one
  kmsg_at_s, kmsg_line       the line is appended to /dev/kmsg
  opp_logs          "unsupported": opp_logs and trans_stat say Not Supported.
  debugfs_state     false: no DRM state file
  busy_other        that share of every CPU is busy

fake/units.txt holds "<scope> <unit> <NRestarts> <ActiveEnterTimestampMonotonic µs>"
lines, scope system or user.
"""
import argparse
import json
import os
import shutil
import signal
import sys
import threading
import time
import uuid

H_SIGNED_KHZ = [1100000, 1086000, 1072000, 1058000, 1045000, 1031000, 1017000, 1003000, 990000, 976000,
                962000, 948000, 935000, 921000, 907000, 893000, 880000, 868000, 857000, 846000, 835000,
                823000, 812000, 801000, 790000, 778000, 767000, 756000, 745000, 733000, 722000, 711000,
                700000, 674000, 648000, 622000, 596000, 570000, 545000, 519000, 493000, 467000, 441000,
                415000, 390000]
K_MHZ = [390, 467, 545, 622, 700, 745, 790, 835, 880, 921, 962, 1003]
K_MHZ_T = K_MHZ + [1045, 1100]
LIMITERS = ["SEGMENT", "DEBUG", "THERMAL_AP", "THERMAL_EB", "SRAMRC", "BATT_OC", "BATT_PERCENT", "LOW_BATT",
            "PBM", "APIBOOST", "POWERHAL", "FIXCMD"]
ZONES = ["soc_max", "cpu_little1", "cpu_little2", "cpu_little3", "cpu_little4", "cpu_big1", "cpu_big2",
         "cpu_big3", "cpu_big4", "gpu1", "gpu2", "soc1", "soc2"]
NCPU = 8
BIG = (6, 7)
LOMIRI, COMPOSITOR, THERMAL_CORE, MALIIT = 2001, 1501, 801, 2101
TRACEFS = "/sys/kernel/tracing"
EVENT_DIR = "events/mali/mali_job_slots_event"
DEVFREQ = "/sys/class/devfreq/13000000.gpu"
PLATFORM = "/sys/devices/platform/13000000.gpu"
DVFSRC = "/sys/class/devfreq/mtk-dvfsrc-devfreq"
GPU_COOLING = 2
JOBS_PER_S = 100.0
TICK_S = 0.01
CLOCKS = ["local", "global", "counter", "uptime", "perf", "mono", "mono_raw", "boot"]


def h_table(chip):
    return H_SIGNED_KHZ if chip == "MT6789T" else H_SIGNED_KHZ[7:]


def k_table(chip):
    return [m * 1000000 for m in (K_MHZ_T if chip == "MT6789T" else K_MHZ)]


def _write(path, text, mode=0o644):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)
    os.chmod(path, mode)


def _link(path, target):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if not os.path.lexists(path):
        os.symlink(target, path)


def proc_stat_line(pid, comm, state, ppid, utime, stime=0, starttime=1000):
    fields = [state, ppid, pid, pid, 0, -1, 4194560, 100, 0, 0, 0, int(utime), int(stime), 0, 0, 20, 0, 4, 0,
              starttime, 100000000, 5000] + [0] * 30
    return "%d (%s) %s\n" % (pid, comm, " ".join(str(f) for f in fields))


def make_process(root, pid, comm, uid, gid, ppid=1, env=None):
    base = "%s/proc/%d" % (root, pid)
    _write(base + "/comm", comm + "\n")
    _write(base + "/stat", proc_stat_line(pid, comm, "S", ppid, 0))
    _write(base + "/status", "Name:\t%s\nState:\tS (sleeping)\nPid:\t%d\nPPid:\t%d\nUid:\t%d\t%d\t%d\t%d\n"
           "Gid:\t%d\t%d\t%d\t%d\n" % (comm, pid, ppid, uid, uid, uid, uid, gid, gid, gid, gid))
    _write(base + "/environ", "".join("%s=%s\0" % kv for kv in sorted((env or {}).items())))
    os.makedirs(base + "/fd", exist_ok=True)
    os.makedirs(base + "/fdinfo", exist_ok=True)


def h_status_text(spelling, index, khz, fmeter, con1, points, ceiling, ceiling_limiter, floor, dvfs):
    if spelling == "v2":
        lines = ["[GPUFREQ-DEBUG] Current Status of GPUFREQ",
                 "%-16s Index: %2d, Freq: %7d, Volt: %6d, Vsram: %6d" % ("[GPU   OPP]", index, khz, 80000, 80000),
                 "%-16s FmeterFreq: %7d, OutFreq: %7d, ReguVolt: %6d, ReguVsram: %6d"
                 % ("[GPU   REALOPP]", fmeter, con1, 80000, 80000),
                 "%-16s SegmentID: %d, WorkingOPPNum: %2d, SignedOPPNum: %2d, DACLow: %6d"
                 % ("[GPU   Segment]", 1, points, 45, 0),
                 "%-16s LimitIndex: %2d, Limiter: %2d, Priority: %2d" % ("[PPM Ceiling]", ceiling, ceiling_limiter, 7),
                 "%-16s LimitIndex: %2d, Limiter: %2d, Priority: %2d" % ("[PPM Floor]", floor, 0, 9),
                 "%-16s PowerCount: %d, Active: %d, CG: %d, MTCMOS: %d, BUCK: %d" % ("[Power State]", 1, 1, 1, 1, 1),
                 "%-16s Timestamp: %d, DVFSState: 0x%04x" % ("[Power State]", 0, dvfs),
                 "%-16s PowerStatus: 0x%08x, ShaderPresent: 0x%08x" % ("[Power State]", 1, 5),
                 "%-16s DualBuck: %s, GPUEBSupport: %s, StressTest: %s" % ("[MFGSYS Config]", "False", "Off", "Off"),
                 "%-16s InFreq: %d/%d, OutFreq: %d/%d, CC: %d/%d, FC: %d/%d, Mode: %s (%d)"
                 % ("[PTP3 Config]", 0, 0, 0, 0, 0, 0, 0, 0, "Off", 0)]
    else:
        lines = ["[GPUFREQ-DEBUG] Current Status of GPUFREQ",
                 "%-15s Index: %d, Freq: %d, Volt: %d, Vsram: %d" % ("[GPU-OPP]", index, khz, 80000, 80000),
                 "%-15s FmeterFreq: %d, Con1Freq: %d, ReguVolt: %d, ReguVsram: %d"
                 % ("[GPU-REALOPP]", fmeter, con1, 80000, 80000),
                 "%-15s PowerCount: %d, CG: %d, MTCMOS: %d, BUCK: %d" % ("[GPU-Power]", 1, 1, 1, 1),
                 "%-15s SegmentID: %d, WorkingOPPNum: %d, SignedOPPNum: %d" % ("[GPU-Segment]", 1, points, 45),
                 "%-15s CeilingIndex: %d, Limiter: %d, Priority: %d" % ("[GPU-LimitC]", ceiling, ceiling_limiter, 7),
                 "%-15s FloorIndex: %d, Limiter: %d, Priority: %d" % ("[GPU-LimitF]", floor, 0, 9),
                 "%-15s Dual Buck: %s, GPUEB Support: %s" % ("[Common-Status]", "False", "Off"),
                 "%-15s DVFSState: 0x%04x, ShaderPresent: 0x%08x" % ("[Common-Status]", dvfs, 5),
                 "%-15s Aging: %s, AVS: %s, StressTest: %s, GPM1.0: %s"
                 % ("[Common-Status]", "Enable", "Enable", "Disable", "Disable"),
                 "%-15s GPU_SB_Ver: 0x%04x, GPU_PTP_Ver: 0x%04x, Temp_Compensate: %s"
                 % ("[Common-Status]", 0, 0, "Disable")]
    return "\n".join(lines) + "\n"


def h_fix_text(spelling, index):
    if spelling == "v2":
        return ("[GPUFREQ-DEBUG] fix GPU OPP index is disabled\n" if index < 0
                else "[GPUFREQ-DEBUG] fix GPU OPP index: %d\n" % index)
    return ("[GPUFREQ-DEBUG] fixed OPP index is disabled\n" if index < 0
            else "[GPUFREQ-DEBUG] fix OPP index: %d\n" % index)


def limit_table_text(ceiling_limiter_active):
    lines = ["%4s %15s %11s %10s %8s %11s %11s" % ("[id]", "[name]", "[priority]", "[ceiling]", "[floor]",
                                                    "[c_enable]", "[f_enable]")]
    for i, name in enumerate(LIMITERS):
        ceiling = 1 if (ceiling_limiter_active and name == "THERMAL_AP") else -1
        lines.append("%4d %15s %11d %10d %8d %11d %11d" % (i, name, 9 - min(i, 5), ceiling, -1, 1, 1))
    return "\n".join(lines) + "\n"


def make(dir, stack, chip="MT6789", session="lomiri", gpufreq="legacy", tracefs=True):
    """Builds the fake root in dir (see the module text)."""
    root = os.path.abspath(dir)
    uid, gid = os.getuid(), os.getgid()
    os.makedirs(root + "/fake", exist_ok=True)
    config = {"stack": stack, "chip": chip, "session": session, "gpufreq": gpufreq, "tracefs": tracefs,
              "uid": uid, "gid": gid}
    _write(root + "/fake/config.json", json.dumps(config, indent=1) + "\n")
    _write(root + "/fake/scenario.json", "{}\n")
    _write(root + "/fake/units.txt", "system dbus.service 0 1000000\nsystem lightdm.service 0 2000000\n"
           "user lomiri.service 0 3000000\nuser maliit-server.service 0 3000000\n")
    _write(root + "/fake/session-env", "WAYLAND_DISPLAY=wayland-0\nXDG_SESSION_TYPE=wayland\n")
    _write(root + "/run/t70pro/gfx-mode", "kms\n" if stack == "K" else "hwc\n")
    _write(root + "/run/t70pro/gpu-session", session + "\n")
    os.makedirs(root + "/run/user/%d" % uid, exist_ok=True)
    _write(root + "/proc/sys/kernel/random/boot_id", str(uuid.uuid4()) + "\n")
    _write(root + "/proc/version", "Linux version 6.12.23-t70pro (builder@fake) (clang) #1 SMP PREEMPT\n")
    _write(root + "/proc/meminfo", "MemTotal:        7864320 kB\nMemFree:         4000000 kB\n"
           "MemAvailable:    5000000 kB\n")
    _write(root + "/etc/os-release", 'NAME="Ubuntu"\nVERSION_ID="24.04"\nID=ubuntu\n')
    _write(root + "/proc/stat", "cpu  0 0 0 0 0 0 0 0 0 0\n")
    if session == "lomiri":
        make_process(root, LOMIRI, "lomiri", uid, gid, env={"QT_QPA_PLATFORM": "mirserver",
                                                            "WAYLAND_DISPLAY": "wayland-0"})
        if stack == "H":
            make_process(root, COMPOSITOR, "lomiri-system-c", uid, gid)
    make_process(root, THERMAL_CORE, "thermal_core", 0, 0)
    make_process(root, MALIIT, "maliit-server", uid, gid)
    for i, name in enumerate(ZONES):
        _write("%s/sys/class/thermal/thermal_zone%d/type" % (root, i), name + "\n")
        _write("%s/sys/class/thermal/thermal_zone%d/temp" % (root, i), "%d\n" % (40000 + i * 100))
    gpu_cooler = "devfreq-13000000.gpu" if stack == "K" else "mtk-gpu-cooler"
    for i, name in enumerate(["thermal-cpufreq-0", "thermal-cpufreq-6", gpu_cooler]):
        base = "%s/sys/class/thermal/cooling_device%d" % (root, i)
        _write(base + "/type", name + "\n")
        _write(base + "/cur_state", "0\n")
        _write(base + "/max_state", "3\n")
    _write(root + "/sys/kernel/thermal/ttj", "95000, 95000, 95000\n")
    _write(root + "/sys/kernel/thermal/is_cpu_limit", "0\n")
    _write(root + "/sys/kernel/thermal/is_gpu_limit", "0\n")
    _write(root + "/sys/kernel/thermal/dram_data_rate", "3733\n")
    for policy, cpus, low, high in ((0, "0 1 2 3 4 5", 500000, 2000000), (6, "6 7", 650000, 2200000)):
        base = "%s/sys/devices/system/cpu/cpufreq/policy%d" % (root, policy)
        for name, value in (("related_cpus", cpus), ("affected_cpus", cpus), ("cpuinfo_min_freq", low),
                            ("cpuinfo_max_freq", high), ("scaling_min_freq", low), ("scaling_max_freq", high),
                            ("scaling_cur_freq", low), ("scaling_governor", "schedutil")):
            _write("%s/%s" % (base, name), "%s\n" % value)
    _write(root + DVFSRC + "/available_frequencies", "800000000 1600000000 2400000000 3718000000\n")
    _write(root + DVFSRC + "/cur_freq", "1600000000\n")
    _write(root + DVFSRC + "/governor", "userspace\n")
    _write(root + DVFSRC + "/userspace/set_freq", "undefined\n")
    supply = root + "/sys/class/power_supply/battery"
    for name, value in (("type", "Battery"), ("capacity", 90), ("status", "Charging"), ("temp", 300),
                        ("current_now", 500000)):
        _write("%s/%s" % (supply, name), "%s\n" % value)
    _write(root + "/sys/class/power_supply/usb/type", "USB\n")
    os.makedirs(root + "/sys/class/backlight", exist_ok=True)
    _write(root + "/sys/class/leds/lcd-backlight/brightness", "800\n")
    _write(root + "/sys/kernel/debug/dri/0/state", panel_text(52))
    _write(root + "/dev/kmsg", "6,1,100,-;Booting Linux on physical CPU 0x0\n"
           "6,2,200,-;Linux version 6.12.23-t70pro\n SUBSYSTEM=fake\n6,3,300,-;random: crng init done\n")
    floor_script = ("#!/bin/sh\n# SPDX-License-Identifier: GPL-3.0-or-later\n"
                    "# gpu-floor of the fake root: the table top as the lowest frequency.\n"
                    "df='%s%s'\n[ -w \"$df/min_freq\" ] || exit 0\n"
                    "want=$(tr ' ' '\\n' < \"$df/available_frequencies\" | sort -n | tail -n 1)\n"
                    "echo \"$want\" > \"$df/min_freq\"\n" % (root, DEVFREQ))
    _write(root + "/usr/libexec/t70pro/gpu-floor", floor_script, 0o755)
    if stack == "H":
        table = h_table(chip)
        n = len(table)
        _write(root + "/proc/gpufreqv2/gpu_working_opp_table",
               "".join("[%02d] freq: %d, volt: %d, vsram: %d, posdiv: %d, margin: %d, power: %d\n"
                       % (i, f, 80000 - i * 100, 80000, 4, 1250, 500) for i, f in enumerate(table)))
        _write(root + "/proc/gpufreqv2/gpufreq_status",
               h_status_text(gpufreq, n - 1, table[-1], 0, 0, n, 0, 0, n - 1, 0))
        _write(root + "/proc/gpufreqv2/limit_table", limit_table_text(False))
        _write(root + "/proc/gpufreqv2/fix_target_opp_index", h_fix_text(gpufreq, -1))
        hal = root + "/sys/kernel/ged/hal"
        _write(hal + "/current_freqency", "%d %d\n" % (n - 1, table[-1]))
        _write(hal + "/gpu_utilization", "0 0 100\n")
        _write(hal + "/opp_logs", "Not Supported.\n")
        _write(hal + "/custom_boost_gpu_freq", "%d\nno command\n" % (n - 1))
        _write(hal + "/custom_upbound_gpu_freq", "0\nno command\n")
        _write(hal + "/dcs_mode", "dcs_mode disabled\n")
        _write(root + "/sys/class/misc/mali0/device/core_mask",
               "Current debug core mask : 0x5\nCurrent desired core mask : 0x5\n"
               "Current in use core mask : 0x5\nCurrent core mask (JS0) : 0x5\n"
               "Current core mask (JS1) : 0x5\nCurrent core mask (JS2) : 0x5\nAvailable core mask : 0x5\n")
        _write(root + "/sys/module/ged/parameters/gpu_opp_logs_enable", "1\n")
        if tracefs:
            base = root + TRACEFS
            os.makedirs(base + "/instances", exist_ok=True)
            _write(base + "/trace_clock", " ".join("[%s]" % c if c == "local" else c for c in CLOCKS) + "\n")
            _write(base + "/trace", "# tracer: nop\n#\n")
            _write("%s/%s/enable" % (base, EVENT_DIR), "0\n")
            _write("%s/%s/filter" % (base, EVENT_DIR), "none\n")
            _write("%s/%s/format" % (base, EVENT_DIR), "name: mali_job_slots_event\n")
    else:
        table = k_table(chip)
        _write(root + "/sys/module/panfrost/parameters/devfreq_max_mhz", "921\n")
        os.makedirs(root + "/sys/bus/platform/drivers/panfrost", exist_ok=True)
        _link(root + PLATFORM + "/driver", "../../../bus/platform/drivers/panfrost")
        _write(root + PLATFORM + "/profiling", "0\n")
        _link(root + "/sys/bus/platform/devices/13000000.gpu", "../../../devices/platform/13000000.gpu")
        real = PLATFORM + "/devfreq/13000000.gpu"
        _link(root + real + "/device", "../..")
        _link(root + DEVFREQ, "../../devices/platform/13000000.gpu/devfreq/13000000.gpu")
        limit = max(f for f in table if f <= 921000000)
        _write(root + real + "/available_frequencies", " ".join(str(f) for f in table) + "\n")
        for name, value in (("cur_freq", limit), ("min_freq", limit), ("max_freq", limit),
                            ("governor", "simple_ondemand"), ("polling_interval", 50)):
            _write("%s%s/%s" % (root, real, name), "%s\n" % value)
        _write(root + real + "/trans_stat", "Not Supported.\n")
    kernel = FakeKernel(root)
    kernel.step(0.0)


def panel_text(fb):
    return ("plane[31]: plane-0\n\tcrtc=crtc-0\n\tfb=%d\n\tcrtc-pos=2240x1400+0+0\n"
            "plane[37]: plane-1\n\tcrtc=(null)\n\tfb=0\n"
            "crtc[45]: crtc-0\n\tenable=1\n\tactive=1\nconnector[47]: DSI-1\n\tcrtc=crtc-0\n" % fb)


class FakeKernel:
    """The kernel's reaction to the kit's writes, and time passing on the GPU and CPUs."""

    def __init__(self, dir):
        self.root = os.path.abspath(dir)
        with open(self.root + "/fake/config.json") as f:
            self.config = json.load(f)
        self.stack = self.config["stack"]
        self.chip = self.config["chip"]
        self.spelling = self.config.get("gpufreq", "legacy")
        self.t0 = time.monotonic()
        self.t = 0.0
        self.own = {}
        self.cache = {}
        self.scenario = {}
        self.scenario_mtime = None
        self.cpu = [[0.0, 0.0] for _ in range(NCPU)]
        self.procs = {}
        self.jobs = 0
        self.job_acc = {}
        self.fb = 52
        self.done = set()
        self.instances = {}
        self.kmsg_seq = 3
        self._stop = threading.Event()
        self._thread = None
        self._lock = threading.Lock()
        if self.stack == "H":
            self.table = h_table(self.chip)
            self.fix = -1
            self.boost = len(self.table) - 1
            self.upbound = 0
            self.opp_ms = [0.0] * len(self.table)
            self.index = len(self.table) - 1
        else:
            self.table = k_table(self.chip)
            self.user_min = max(self.table)
            self.user_max = None
            self.trans_ms = {f: 0.0 for f in self.table}
            self.cur = None
            self.eff = None
        self.scaling_min = {}
        self.dram_set = None
        self.profiling = 0

    # files

    def p(self, path):
        return self.root + path

    def read(self, path):
        try:
            with open(self.p(path)) as f:
                return f.read()
        except OSError:
            return None

    def put(self, path, text):
        """A file only the kernel writes: replaced whole, so a reader never sees half of it."""
        if self.cache.get(path) == text:
            return
        full = self.p(path)
        tmp = os.path.join(os.path.dirname(full), "." + os.path.basename(full) + ".tmp")
        try:
            with open(tmp, "w") as f:
                f.write(text)
            os.replace(tmp, full)
        except OSError:
            return
        self.cache[path] = text

    def put_node(self, path, text):
        """A file the kit writes too: rewritten in place, as the kernel's node keeps its inode."""
        full = self.p(path)
        try:
            fd = os.open(full, os.O_WRONLY | os.O_TRUNC)
        except OSError:
            return
        try:
            os.write(fd, text.encode())
        finally:
            os.close(fd)
        self.remember(path, text)

    def remember(self, path, text=None):
        try:
            mtime = os.stat(self.p(path)).st_mtime_ns
        except OSError:
            return
        self.own[path] = (mtime, text if text is not None else self.read(path))

    def written(self, path):
        """The kit's new text in a node since the emulator last wrote or saw it, else None."""
        try:
            mtime = os.stat(self.p(path)).st_mtime_ns
        except OSError:
            return None
        known = self.own.get(path)
        text = self.read(path)
        if known is not None and known[0] == mtime and known[1] == text:
            return None
        if text is None:
            return None
        self.own[path] = (mtime, text)
        if known is None:
            return None
        return text

    def _scenario(self):
        path = self.p("/fake/scenario.json")
        try:
            mtime = os.stat(path).st_mtime_ns
        except OSError:
            return self.scenario
        if mtime != self.scenario_mtime:
            try:
                with open(path) as f:
                    self.scenario = json.load(f) or {}
                self.scenario_mtime = mtime
            except (OSError, ValueError):
                pass
        return self.scenario

    def at(self, key):
        value = self.scenario.get(key)
        return value is not None and self.t >= float(value)

    def busy_pid(self):
        text = self.read("/fake/gpu-busy")
        try:
            pid = int((text or "").split()[0])
        except (ValueError, IndexError):
            return None
        return pid if os.path.exists("/proc/%d" % pid) else None

    def unpinned(self, busy):
        """True while the clock ignores the pins: from the scenario's
        unpin_at_s on, or for a run that marks itself "unpinned"."""
        if busy is None:
            return False
        return self.at("unpin_at_s") or "unpinned" in (self.read("/fake/gpu-busy") or "").split()[1:]

    # the emulation

    def start(self):
        self._thread = threading.Thread(target=self._run, name="fake-kernel", daemon=True)
        self._thread.start()
        return self

    def stop(self):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(5)

    def _run(self):
        last = time.monotonic()
        while not self._stop.is_set():
            now = time.monotonic()
            try:
                self.step(now - last)
            except Exception as err:  # the emulator keeps going; a test sees the files
                sys.stderr.write("fake kernel: %s: %s\n" % (type(err).__name__, err))
            last = now
            self._stop.wait(TICK_S)

    def step(self, dt):
        """Advances the emulation by dt seconds."""
        with self._lock:
            self.t = time.monotonic() - self.t0
            sc = self._scenario()
            busy = self.busy_pid()
            self._nodes()
            if self.stack == "H":
                self._h_gpu(dt, busy, sc)
            else:
                self._k_gpu(dt, busy, sc)
            self._processes(dt, busy, sc)
            self._cpu(dt, busy, sc)
            self._trace(dt, busy, sc)
            self._events(sc)
            self._panel(busy, sc)

    def _nodes(self):
        """The kit's writes to the nodes that are not GPU clock files."""
        for policy in (0, 6):
            path = "/sys/devices/system/cpu/cpufreq/policy%d/scaling_min_freq" % policy
            text = self.written(path)
            if text is not None and text.strip().isdigit():
                low = int(self.read(path.replace("scaling_min_freq", "cpuinfo_min_freq")))
                high = int(self.read(path.replace("scaling_min_freq", "scaling_max_freq")))
                clamped = min(max(int(text), low), high)
                self.put_node(path, "%d\n" % clamped)
                self.put(path.replace("scaling_min_freq", "scaling_cur_freq"), "%d\n" % clamped)
            elif text is not None:
                self.remember(path)
        text = self.written(DVFSRC + "/userspace/set_freq")
        if text is not None and text.strip().isdigit():
            self.dram_set = int(text)
            self.put_node(DVFSRC + "/userspace/set_freq", "%d\n" % self.dram_set)
            self.put(DVFSRC + "/cur_freq", "%d\n" % (self.dram_set or 1600000000))
        if self.stack == "K":
            text = self.written(PLATFORM + "/profiling")
            if text is not None and text.strip() in ("0", "1"):
                self.profiling = int(text)

    def _h_gpu(self, dt, busy, sc):
        n = len(self.table)
        hal = "/sys/kernel/ged/hal"
        text = self.written("/proc/gpufreqv2/fix_target_opp_index")
        if text is not None:
            word = text.strip()
            if word == "min":
                self.fix = n - 1
            elif word.lstrip("-").isdigit() and -1 <= int(word) < n:
                self.fix = int(word)
            self.put_node("/proc/gpufreqv2/fix_target_opp_index", h_fix_text(self.spelling, self.fix))
        for name in ("custom_boost_gpu_freq", "custom_upbound_gpu_freq"):
            text = self.written(hal + "/" + name)
            if text is not None:
                words = text.split()
                if words and words[0].lstrip("-").isdigit():
                    value = min(max(int(words[0]), 0), n - 1)
                    if name.startswith("custom_boost"):
                        self.boost = value
                    else:
                        self.upbound = value
                    self.put_node(hal + "/" + name, "%d\nno command\n" % value)
        thermal = self.at("thermal_at_s")
        ceiling = 1 if thermal else 0
        if self.unpinned(busy):
            index = 0
        elif self.fix >= 0:
            index = self.fix
        elif busy is not None:
            index = min(max(self.upbound, ceiling), n - 1)
        else:
            index = min(self.boost, n - 1)
        self.index = index
        khz = self.table[index]
        if busy is not None:
            self.opp_ms[index] += dt * 1000.0
        dvfs = 0x4 if self.fix >= 0 and not self.at("dvfs_drop_at_s") else 0
        fmeter = 0 if (busy is None or sc.get("fmeter_zero")) else khz
        con1 = khz if busy is not None else 0
        self.put("/proc/gpufreqv2/gpufreq_status",
                 h_status_text(self.spelling, index, khz, fmeter, con1, n, ceiling, 2 if thermal else 0, n - 1, dvfs))
        self.put("/proc/gpufreqv2/limit_table", limit_table_text(thermal))
        self.put(hal + "/current_freqency", "%d %d\n" % (index, khz))
        self.put(hal + "/gpu_utilization", "100 0 0\n" if busy is not None else "0 0 100\n")
        if sc.get("opp_logs") == "unsupported":
            self.put(hal + "/opp_logs", "Not Supported.\n")
        else:
            rows = "".join("%s%4u    %d\n" % ("*" if i == index else " ", f // 1000, int(self.opp_ms[i]))
                           for i, f in enumerate(self.table))
            self.put(hal + "/opp_logs", "Last TS: %d\nGPU Freq(MHz)  Time(ms)\n%s" % (int(self.t * 1e6), rows))
        self.put("/sys/kernel/thermal/is_gpu_limit", "1\n" if thermal else "0\n")
        self.put("/sys/class/thermal/cooling_device%d/cur_state" % GPU_COOLING, "1\n" if thermal else "0\n")

    def _k_gpu(self, dt, busy, sc):
        real = PLATFORM + "/devfreq/13000000.gpu"
        for name in ("min_freq", "max_freq"):
            text = self.written(real + "/" + name)
            if text is not None and text.strip().isdigit():
                value = int(text)
                if name == "min_freq":
                    self.user_min = value or None
                else:
                    self.user_max = value or None
                self.eff = None
        ascending = sorted(self.table)
        driver = int((self.read("/sys/module/panfrost/parameters/devfreq_max_mhz") or "0").strip() or 0) * 1000000
        allowed = [f for f in ascending if not driver or f <= driver] or ascending[:1]
        limit = allowed[-1]
        thermal = self.at("thermal_at_s")
        if thermal and len(allowed) > 1:
            limit = allowed[-2]
        eff_max = min(self.user_max or ascending[-1], limit)
        eff_max = max([f for f in ascending if f <= eff_max] or ascending[:1])
        eff_min = min(max(self.user_min or ascending[0], ascending[0]), eff_max)
        eff_min = min([f for f in ascending if f >= eff_min] or ascending[-1:])
        if (eff_min, eff_max) != self.eff:
            self.eff = (eff_min, eff_max)
            self.put_node(real + "/max_freq", "%d\n" % eff_max)
            self.put_node(real + "/min_freq", "%d\n" % eff_min)
        if self.unpinned(busy):
            cur = limit
        else:
            cur = eff_max if busy is not None else eff_min
        self.cur = cur
        if busy is not None:
            self.trans_ms[cur] += dt * 1000.0
        self.put(real + "/cur_freq", "%d\n" % cur)
        if sc.get("opp_logs") == "unsupported":
            self.put(real + "/trans_stat", "Not Supported.\n")
        else:
            head = "     From  :   To\n           :" + "".join("%10d" % f for f in ascending) + "   time(ms)\n"
            rows = "".join("%s%10d:%s%10d\n" % ("*" if f == ascending[2] else " ", f, "%10d" % 0 * len(ascending),
                                               int(self.trans_ms[f])) for f in ascending)
            self.put(real + "/trans_stat", head + rows + "Total transition : 0\n")
        self.put("/sys/class/thermal/cooling_device%d/cur_state" % GPU_COOLING, "1\n" if thermal else "0\n")

    def _cur_hz(self):
        return self.table[self.index] * 1000 if self.stack == "H" else (self.cur or 0)

    def _proc(self, pid, comm=None, ppid=1, client=None):
        """The emulated record of a process; made on first use."""
        if pid not in self.procs:
            self.procs[pid] = {"comm": comm or "workload", "ppid": ppid, "utime": 0.0, "engine": 0.0,
                               "cycles": 0.0, "client": client or (10 + len(self.procs))}
        return self.procs[pid]

    def _write_proc(self, pid, state, fd):
        rec = self.procs[pid]
        base = "/proc/%d" % pid
        if not os.path.isdir(self.p(base)):
            make_process(self.root, pid, rec["comm"], self.config["uid"], self.config["gid"], rec["ppid"])
        self.put(base + "/stat", proc_stat_line(pid, rec["comm"], state, rec["ppid"], rec["utime"]))
        if self.stack == "K" and fd is not None:
            link = self.p("%s/fd/%d" % (base, fd))
            if not os.path.lexists(link):
                os.symlink("/dev/dri/renderD128", link)
            lines = ["pos:\t0", "flags:\t02100002", "mnt_id:\t26", "ino:\t%d" % (1000 + pid),
                     "drm-driver:\tpanfrost", "drm-client-id:\t%d" % rec["client"]]
            if self.profiling:
                lines += ["drm-engine-fragment:\t%d ns" % int(rec["engine"]),
                          "drm-cycles-fragment:\t%d" % int(rec["cycles"]),
                          "drm-engine-vertex-tiler:\t%d ns" % int(rec["engine"] / 4),
                          "drm-cycles-vertex-tiler:\t%d" % int(rec["cycles"] / 4)]
            lines += ["drm-maxfreq-fragment:\t%d Hz" % max(self.table), "drm-curfreq-fragment:\t%d Hz" % self._cur_hz()]
            self.put("%s/fdinfo/%d" % (base, fd), "\n".join(lines) + "\n")

    def _advance(self, rec, dt, cpu_share, gpu_share):
        rec["utime"] += dt * 100.0 * cpu_share
        if self.stack == "K" and self.profiling:
            engine = dt * 1e9 * gpu_share
            rec["engine"] += engine
            rec["cycles"] += engine * self._cur_hz() / 1e9

    def _processes(self, dt, busy, sc):
        if busy is not None:
            comm, ppid, state = "workload", 1, "R"
            try:
                with open("/proc/%d/stat" % busy) as f:
                    host = f.read()
                comm = host[host.find("(") + 1:host.rfind(")")]
                words = host.rsplit(")", 1)[1].split()
                ppid = int(words[1])
                state = "T" if words[0] in ("T", "t") else "R"
            except (OSError, ValueError, IndexError):
                pass
            rec = self._proc(busy, comm, ppid)
            if state == "R":
                self._advance(rec, dt, 1.0, 0.9)
            self._write_proc(busy, state, 5)
        for pid in list(self.procs):
            if pid != busy and pid not in (LOMIRI, COMPOSITOR, MALIIT) and not os.path.exists("/proc/%d" % pid):
                del self.procs[pid]
                shutil.rmtree(self.p("/proc/%d" % pid), ignore_errors=True)
            elif pid != busy and pid not in (LOMIRI, COMPOSITOR, MALIIT):
                self._write_proc(pid, "S", 5)
        drawing = busy is not None and sc.get("shell_draws")
        others = busy is not None and sc.get("others_draw")
        shell = [LOMIRI] + ([COMPOSITOR] if self.stack == "H" else [])
        if self.config["session"] == "lomiri":
            for pid in shell:
                rec = self._proc(pid, "lomiri" if pid == LOMIRI else "lomiri-system-c", 1, client=3)
                if drawing:
                    self._advance(rec, dt, 0.2, 0.05)
                self._write_proc(pid, "R" if drawing else "S", 7 if pid == LOMIRI else None)
        rec = self._proc(MALIIT, "maliit-server", 1, client=4)
        if others:
            self._advance(rec, dt, 0.2, 0.05)
        self._write_proc(MALIIT, "R" if others else "S", 7)

    def _cpu(self, dt, busy, sc):
        ticks = dt * 100.0
        load = [0.0] * NCPU
        if busy is not None and self.procs.get(busy) is not None:
            load[NCPU - 1] += 1.0
        if busy is not None and sc.get("shell_draws"):
            load[0] += 0.2
        if busy is not None and sc.get("others_draw"):
            load[1] += 0.2
        other = float(sc.get("busy_other") or 0.0)
        for cpu in range(NCPU):
            share = min(1.0, load[cpu] + other)
            self.cpu[cpu][0] += ticks * share
            self.cpu[cpu][1] += ticks * (1.0 - share)
        total_user = sum(c[0] for c in self.cpu)
        total_idle = sum(c[1] for c in self.cpu)
        lines = ["cpu  %d 0 0 %d 0 0 0 0 0 0" % (total_user, total_idle)]
        lines += ["cpu%d %d 0 0 %d 0 0 0 0 0 0" % (i, c[0], c[1]) for i, c in enumerate(self.cpu)]
        lines += ["intr 0", "ctxt 0", "btime 0", "processes 0", "procs_running 1", "procs_blocked 0"]
        self.put("/proc/stat", "\n".join(lines) + "\n")

    def _trace(self, dt, busy, sc):
        if self.stack != "H" or not self.config.get("tracefs"):
            return
        base = TRACEFS + "/instances"
        try:
            names = sorted(os.listdir(self.p(base)))
        except OSError:
            return
        for gone in set(self.instances) - set(names):
            del self.instances[gone]
        for name in names:
            inst = "%s/%s" % (base, name)
            if name not in self.instances:
                if not os.path.isdir(self.p(inst)):
                    continue
                try:
                    _write(self.p(inst + "/trace"), "# tracer: nop\n#\n")
                    _write(self.p(inst + "/trace_clock"),
                           " ".join("[%s]" % c if c == "local" else c for c in CLOCKS) + "\n")
                    _write(self.p("%s/%s/enable" % (inst, EVENT_DIR)), "0\n")
                    _write(self.p("%s/%s/filter" % (inst, EVENT_DIR)), "none\n")
                    _write(self.p("%s/%s/format" % (inst, EVENT_DIR)), "name: mali_job_slots_event\n")
                except OSError:
                    continue
                for leaf in ("trace", "trace_clock", EVENT_DIR + "/enable", EVENT_DIR + "/filter"):
                    self.remember("%s/%s" % (inst, leaf))
                self.instances[name] = {"enable": False, "exclude": set(), "lost": False}
            state = self.instances[name]
            text = self.written(inst + "/trace_clock")
            if text is not None:
                word = text.strip().strip("[]")
                if word in CLOCKS:
                    self.put_node(inst + "/trace_clock", " ".join("[%s]" % c if c == word else c for c in CLOCKS) + "\n")
            text = self.written("%s/%s/enable" % (inst, EVENT_DIR))
            if text is not None:
                state["enable"] = text.strip() == "1"
                if state["enable"]:
                    state["lost"] = False
            text = self.written("%s/%s/filter" % (inst, EVENT_DIR))
            if text is not None:
                expr = text.strip()
                state["exclude"] = set()
                if expr not in ("", "0", "none"):
                    for part in expr.split("&&"):
                        words = part.split()
                        if len(words) == 3 and words[0] == "tgid" and words[1] == "!=" and words[2].isdigit():
                            state["exclude"].add(int(words[2]))
            text = self.written(inst + "/trace")
            if text is not None and not text.startswith("#"):
                self.put_node(inst + "/trace", "# tracer: nop\n#\n")
            if not state["enable"]:
                continue
            sources = []
            if busy is not None:
                sources.append((busy, self.procs.get(busy, {}).get("comm", "workload")))
            if busy is not None and sc.get("shell_draws") and self.config["session"] == "lomiri":
                sources += [(LOMIRI, "lomiri"), (COMPOSITOR, "lomiri-system-c")]
            if busy is not None and sc.get("others_draw"):
                sources.append((MALIIT, "maliit-server"))
            out = []
            if sc.get("trace_lost") and not state["lost"]:
                out.append("CPU:0 [LOST 12 EVENTS]\n")
                state["lost"] = True
            for pid, comm in sources:
                key = (name, pid)
                self.job_acc[key] = self.job_acc.get(key, 0.0) + dt * JOBS_PER_S
                count = int(self.job_acc[key])
                self.job_acc[key] -= count
                if pid in state["exclude"]:
                    continue
                for _ in range(count):
                    self.jobs += 1
                    out.append("%15s-%-7d [000] ..... %.6f: mali_job_slots_event: gpu=0 event=16777216 "
                               "tgid=%d pid=%d job_id=%d\n" % (comm[:15], pid, time.monotonic(), pid, pid,
                                                              self.jobs % 256))
            if out:
                try:
                    fd = os.open(self.p(inst + "/trace"), os.O_WRONLY | os.O_APPEND)
                except OSError:
                    continue
                try:
                    os.write(fd, "".join(out).encode())
                finally:
                    os.close(fd)
                self.remember(inst + "/trace")

    def _events(self, sc):
        if self.at("unit_restart_at_s") and sc.get("unit") and ("unit", sc["unit"]) not in self.done:
            self.done.add(("unit", sc["unit"]))
            lines = []
            for line in (self.read("/fake/units.txt") or "").splitlines():
                words = line.split()
                if len(words) == 4 and words[1] == sc["unit"]:
                    words[2] = str(int(words[2]) + 1)
                    words[3] = str(int(time.monotonic() * 1e6))
                lines.append(" ".join(words))
            tmp = self.p("/fake/.units.txt.tmp")
            _write(tmp, "\n".join(lines) + "\n")
            os.replace(tmp, self.p("/fake/units.txt"))
        if self.at("kmsg_at_s") and sc.get("kmsg_line") and ("kmsg", sc["kmsg_line"]) not in self.done:
            self.done.add(("kmsg", sc["kmsg_line"]))
            self.kmsg_seq += 1
            record = "3,%d,%d,-;%s\n" % (self.kmsg_seq, int(self.t * 1e6) + 1000000, sc["kmsg_line"])
            with open(self.p("/dev/kmsg"), "a") as f:
                f.write(record)

    def _panel(self, busy, sc):
        path = "/sys/kernel/debug/dri/0/state"
        if sc.get("debugfs_state") is False:
            if os.path.exists(self.p(path)):
                os.unlink(self.p(path))
                self.cache.pop(path, None)
            return
        if busy is not None and sc.get("shell_draws"):
            self.fb += 1
        self.put(path, panel_text(self.fb))


def set_scenario(dir, **keys):
    """Merges keys into fake/scenario.json (a helper for tests)."""
    path = os.path.join(os.path.abspath(dir), "fake", "scenario.json")
    try:
        with open(path) as f:
            data = json.load(f) or {}
    except (OSError, ValueError):
        data = {}
    data.update(keys)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f)
    os.replace(tmp, path)


def main(argv):
    parser = argparse.ArgumentParser(prog="fakeroot.py", description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    mk = sub.add_parser("make", help="build a fake root")
    mk.add_argument("dir")
    mk.add_argument("--stack", choices=("H", "K"), required=True)
    mk.add_argument("--chip", choices=("MT6789", "MT6789T"), default="MT6789")
    mk.add_argument("--session", choices=("lomiri", "headless"), default="lomiri")
    mk.add_argument("--gpufreq", choices=("legacy", "v2"), default="legacy")
    mk.add_argument("--no-tracefs", action="store_true")
    sv = sub.add_parser("serve", help="emulate the kernel of a fake root until SIGTERM")
    sv.add_argument("dir")
    args = parser.parse_args(argv)
    if args.cmd == "make":
        make(args.dir, args.stack, args.chip, args.session, args.gpufreq, not args.no_tracefs)
        return 0
    kernel = FakeKernel(args.dir).start()
    done = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(sig, lambda *_: done.set())
    while not done.is_set():
        done.wait(1.0)
    kernel.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
