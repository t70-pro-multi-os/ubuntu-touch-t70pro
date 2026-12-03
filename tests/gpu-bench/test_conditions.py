# test_conditions: the conditions' part of the GPU bench kit on fake roots.
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests of the kit's conditions: stack detection, GPU clock read and pin on
both stacks and both chip grades, floors, the job trace, the state file and
every way back, the sampler, the gates, the preflight and every void rule.

Each test builds a fake root (fakeroot.py) and runs its kernel emulator in a
thread. External programs never run: for the length of each test, tools.run
is replaced by an emulation of the few programs the conditions call
(systemctl show from fake/units.txt, getprop, waydroid status, and the fake
root's own gpu-floor script), so the tests read nothing of the machine they
run on. paths, records and tools are used when they are there; a minimal
stand-in takes the place of a missing one.
"""
import errno
import glob as globmod
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
TREE = os.path.dirname(os.path.dirname(HERE))
LIB = os.environ.get("T70_BENCH_LIB") or os.path.join(TREE, "overlay/system/usr/lib/t70pro/gpu-bench")
if not os.path.isabs(LIB):
    LIB = os.path.join(TREE, LIB)
sys.dont_write_bytecode = True
for entry in (LIB, HERE):
    if entry not in sys.path:
        sys.path.insert(0, entry)

import fakeroot  # noqa: E402

MHZ = 1000000


# Stand-ins for the runner's modules --------------------------------------

def _stub_paths():
    def prefix():
        return os.environ.get("T70_BENCH_ROOT", "").rstrip("/")

    def root(path):
        return prefix() + path

    def read_raw(path):
        try:
            with open(root(path), encoding="utf-8", errors="replace") as f:
                return f.read()
        except (OSError, ValueError):
            return None

    def read(path, default=None):
        text = read_raw(path)
        return default if text is None else text.strip()

    def write(path, text):
        fd = os.open(root(path), os.O_WRONLY | os.O_TRUNC)
        try:
            os.write(fd, (str(text) + "\n").encode())
        finally:
            os.close(fd)

    def run_dir():
        path = root("/run/t70pro/gpu-bench")
        os.makedirs(path, 0o755, exist_ok=True)
        return path

    def glob(pattern):
        cut = len(prefix())
        return sorted(p[cut:] for p in globmod.glob(root(pattern)))

    def rmtree_instance(path):
        if prefix():
            shutil.rmtree(root(path))
        else:
            os.rmdir(root(path))

    return {"prefix": prefix, "root": root, "fake": lambda: bool(prefix()), "read_raw": read_raw, "read": read,
            "write": write, "run_dir": run_dir, "exists": lambda p: os.path.exists(root(p)), "glob": glob,
            "rmtree_instance": rmtree_instance}


def _stub_records():
    def write_once(path, data):
        if os.path.lexists(path):
            raise FileExistsError(errno.EEXIST, "record exists already", path)
        with open(path, "wb") as f:
            f.write(data.encode() if isinstance(data, str) else data)
            f.flush()
            os.fsync(f.fileno())

    def replace_json(path, obj):
        tmp = path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(obj, f, sort_keys=True, indent=1)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)

    def read_json(path):
        try:
            with open(path) as f:
                return json.load(f)
        except (OSError, ValueError):
            return None

    return {"write_once": write_once, "replace_json": replace_json, "read_json": read_json,
            "kmsg": lambda text: None}


SYSTEMCTL_LOG = []


def fake_run(argv, timeout=20, env=None, user=None):
    """The programs the conditions call, emulated on the fake root."""
    argv = [str(a) for a in argv]
    root = os.environ.get("T70_BENCH_ROOT", "")
    name = os.path.basename(argv[0])
    if name == "systemctl":
        SYSTEMCTL_LOG.append(argv)
        if "show" in argv:
            scope = "user" if "--user" in argv else "system"
            blocks = []
            try:
                with open(root + "/fake/units.txt") as f:
                    lines = f.read().splitlines()
            except OSError:
                lines = []
            for line in lines:
                words = line.split()
                if len(words) == 4 and words[0] == scope:
                    blocks.append("Id=%s\nNRestarts=%s\nActiveEnterTimestampMonotonic=%s\nActiveState=active\n"
                                  % (words[1], words[2], words[3]))
            return 0, "\n".join(blocks)
        return 0, ""
    if name == "getprop":
        props = {}
        try:
            with open(root + "/fake/getprop") as f:
                props = dict(line.strip().split("=", 1) for line in f if "=" in line)
        except OSError:
            props = {"init.svc.thermal_core": "running"}
        return 0, props.get(argv[1] if len(argv) > 1 else "", "") + "\n"
    if name == "waydroid":
        return 0, "Session:\tSTOPPED\n"
    if root and argv[0].startswith(root + "/"):
        done = subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              timeout=timeout)
        return done.returncode, done.stdout.decode("utf-8", "replace")
    return 127, "%s: not found" % argv[0]


def ensure_modules():
    """Imports the package, with a stand-in for each of the runner's modules that is missing."""
    import gpubench
    for name, make in (("paths", _stub_paths), ("records", _stub_records)):
        try:
            module = __import__("gpubench." + name, fromlist=[name])
        except ImportError:
            module = types.ModuleType("gpubench." + name)
            sys.modules["gpubench." + name] = module
            setattr(gpubench, name, module)
        for attr, func in make().items():
            if not hasattr(module, attr):
                setattr(module, attr, func)
    try:
        from gpubench import tools
    except ImportError:
        tools = types.ModuleType("gpubench.tools")
        sys.modules["gpubench.tools"] = tools
        gpubench.tools = tools
    return tools


FAKE_TOOLS = {"run": fake_run, "run_user": lambda mode, argv, timeout=20: fake_run(argv, timeout),
              "have": lambda name: name in ("systemctl", "getprop", "waydroid")}


def install_stubs():
    """The emulated programs in place of tools' own, for good; returns what they replaced.

    Tests put the originals back in tearDown (unpatch_tools), so the other
    test modules of the same process see the real tools.
    """
    tools = ensure_modules()
    saved = {name: getattr(tools, name, None) for name in FAKE_TOOLS}
    for name, func in FAKE_TOOLS.items():
        setattr(tools, name, func)
    return saved


def unpatch_tools(saved):
    tools = ensure_modules()
    for name, func in saved.items():
        if func is None:
            if hasattr(tools, name):
                delattr(tools, name)
        else:
            setattr(tools, name, func)


ensure_modules()

from gpubench import conditions, floors, gates, gpuclock, jobtrace, kmsg, modes, paths, sampler, state  # noqa: E402
from gpubench.state import ConditionError  # noqa: E402


def test_plan(**gates_over):
    plan = {
        "schema": 1, "name": "conditions-test", "user": "auto", "uclamp_min": 0,
        "sampler": {"period_s": 0.1, "sync_s": 0.2, "units_every_s": 0.3},
        "readback_wait_s": 0.5, "attempts_max": 3,
        "gates": {"idle_window_s": 0.3, "idle_total_max": 0.05, "idle_big_core_min_idle": 0.95,
                  "idle_wait_max_s": 1.0, "heat_delta_c": 3, "heat_wait_max_s": 0.6,
                  "cpu_zone_regex": "^cpu_(big|little)", "restart_quiet_s": 2,
                  "cross_boot_temp_c": 3, "cross_boot_wait_max_s": 1},
        "void_rules": dict(gates.DEFAULT_RULES),
        "kernel_patterns": {"interest": "(?i)panfrost|13000000\\.gpu|mali|kbase|gpufreq|\\bged\\b|mfg|t70pro-gpu-bench",
                            "gpu_error": "(?i)fault|timeout|timed out|job .*fail|reset",
                            "safe_point": "MFGPLL is at|divided down"},
        "preflight": {"battery_min_percent": 80, "must_be_absent": ["/run/t70pro/perf-max"],
                      "must_not_match": [{"argv": ["waydroid", "status"], "pattern": "Session:\\s*RUNNING",
                                          "message": "the Waydroid session is running"}]},
        "pin_methods": {"H": {"pin": ["fix", "ged"], "top": ["ged_floor", "fix"]},
                        "K": {"pin": ["devfreq"], "top": ["devfreq_floor"]}},
        "conditions": {
            "A": {"title": "as shipped", "gpu": {"mode": "as_is"}, "cpu_floor": False, "dram_floor": False,
                  "k_profiling": 1, "h_job_trace": 1},
            "AT": {"title": "held at its top", "gpu": {"mode": "top"}, "cpu_floor": False, "dram_floor": False,
                   "k_profiling": 1, "h_job_trace": 1},
            "B": {"title": "equal clock 921 MHz", "gpu": {"mode": "pin", "mhz": 921}, "cpu_floor": True,
                  "dram_floor": True, "k_profiling": 1, "h_job_trace": 1},
            "BN": {"title": "equal clock, instruments off", "gpu": {"mode": "pin", "mhz": 921}, "cpu_floor": True,
                   "dram_floor": True, "k_profiling": 0, "h_job_trace": 0},
            "S700": {"title": "sweep 700", "gpu": {"mode": "pin", "mhz": 700}, "cpu_floor": True,
                     "dram_floor": True, "k_profiling": 1, "h_job_trace": 1},
            "S390": {"title": "sweep 390", "gpu": {"mode": "pin", "mhz": 390}, "cpu_floor": True,
                     "dram_floor": True, "k_profiling": 1, "h_job_trace": 1},
            "P1003": {"title": "above the limit", "gpu": {"mode": "pin", "mhz": 1003}, "cpu_floor": False,
                      "dram_floor": False, "k_profiling": 1, "h_job_trace": 0},
            "P925": {"title": "not a point", "gpu": {"mode": "pin", "mhz": 925}, "cpu_floor": False,
                     "dram_floor": False, "k_profiling": 1, "h_job_trace": 0}},
    }
    plan["gates"].update(gates_over)
    return plan


# Base -----------------------------------------------------------------

class Base(unittest.TestCase):
    stack = "H"
    chip = "MT6789"
    gpufreq = "legacy"
    tracefs = True
    session = "lomiri"

    def setUp(self):
        self.saved_tools = install_stubs()
        self.tmp = tempfile.mkdtemp(prefix="gpubench-cond-")
        self.root = os.path.join(self.tmp, "root")
        fakeroot.make(self.root, self.stack, self.chip, self.session, self.gpufreq, self.tracefs)
        self.saved_env = {k: os.environ.get(k) for k in ("T70_BENCH_ROOT", "T70_BENCH_STACK", "T70_BENCH_LOG")}
        os.environ["T70_BENCH_ROOT"] = self.root
        os.environ["T70_BENCH_LOG"] = os.path.join(self.tmp, "log")
        os.environ.pop("T70_BENCH_STACK", None)
        self.kernel = fakeroot.FakeKernel(self.root).start()
        time.sleep(0.05)
        self.plan = test_plan()
        self.mode = modes.detect(self.plan)
        self.boot = os.path.join(self.tmp, "boot")
        os.makedirs(self.boot)
        self.cond = None
        self.workers = []
        self.steps = 0

    def tearDown(self):
        try:
            if self.cond is not None:
                self.cond.close()
            for proc in self.workers:
                if proc.poll() is None:
                    try:
                        os.kill(proc.pid, signal.SIGCONT)
                    except OSError:
                        pass
                    proc.kill()
                    proc.wait()
                for stream in (proc.stdout, proc.stderr):
                    if stream is not None:
                        stream.close()
            self.kernel.stop()
        finally:
            for key, value in self.saved_env.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value
            shutil.rmtree(self.tmp, ignore_errors=True)
            unpatch_tools(self.saved_tools)

    # helpers

    def f(self, path):
        return self.root + path

    def read(self, path):
        with open(self.f(path)) as f:
            return f.read()

    def put(self, path, text):
        with open(self.f(path), "w") as f:
            f.write(text)

    def scenario(self, **keys):
        fakeroot.set_scenario(self.root, **keys)
        time.sleep(0.03)

    def zone(self, name):
        for path in globmod.glob(self.f("/sys/class/thermal/thermal_zone*/type")):
            zone = path[len(self.root):-len("/type")]
            if self.read(zone + "/type").strip() == name:
                return zone + "/temp"
        raise KeyError(name)

    def conditions(self):
        self.cond = conditions.Conditions(self.plan, self.mode, self.boot)
        return self.cond

    def snapshot_files(self):
        """The files a condition may touch, as they read now."""
        names = ["/sys/devices/system/cpu/cpufreq/policy0/scaling_min_freq",
                 "/sys/devices/system/cpu/cpufreq/policy6/scaling_min_freq",
                 "/sys/class/devfreq/mtk-dvfsrc-devfreq/userspace/set_freq"]
        if self.stack == "H":
            names += ["/proc/gpufreqv2/fix_target_opp_index", "/sys/kernel/ged/hal/custom_boost_gpu_freq",
                      "/sys/kernel/ged/hal/custom_upbound_gpu_freq"]
        else:
            names += ["/sys/class/devfreq/13000000.gpu/min_freq", "/sys/class/devfreq/13000000.gpu/max_freq",
                      "/sys/devices/platform/13000000.gpu/profiling"]
        out = {}
        for name in names:
            text = self.read(name).strip()
            if name.endswith("set_freq") and text == "0":
                text = "undefined"
            out[name] = text.split("\n")[0]
        return out

    def assert_restored(self, before):
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            if self.snapshot_files() == before:
                break
            time.sleep(0.05)
        self.assertEqual(self.snapshot_files(), before)
        self.assertEqual(state.entries(), [])
        self.assertEqual(globmod.glob(self.f(jobtrace.CANDIDATES[0] + "/instances/*")), [])

    def step(self, offscreen=True, busy_s=0.8, preroll_s=0.15, during=None, timed=True, name=None):
        """One step with a sleep process as the workload; returns (step_dir, evidence)."""
        self.steps += 1
        step_dir = os.path.join(self.boot, name or "%03d-step" % self.steps)
        os.makedirs(step_dir)
        proc = subprocess.Popen(["sleep", "60"])
        self.workers.append(proc)
        self.last_pid = proc.pid
        time.sleep(0.03)
        probe = self.cond.begin(step_dir, proc.pid, offscreen)
        probe.mark("go")
        self.put("/fake/gpu-busy", "%d\n" % proc.pid)
        time.sleep(0.03)
        probe.mark("preroll_start")
        time.sleep(preroll_s)
        if timed:
            probe.mark("timed_start")
        if during:
            during(proc)
        time.sleep(busy_s)
        os.unlink(self.f("/fake/gpu-busy"))
        time.sleep(0.03)
        evidence = probe.end()
        proc.kill()
        proc.wait()
        return step_dir, evidence

    def judge(self, evidence, applied, offscreen=True):
        ctx = {"stack": self.mode.stack, "condition": applied["condition"], "offscreen": offscreen,
               "pinned_hz": applied["gpu"]["pinned_hz"], "limit_hz": applied["gpu"]["limit_hz"]}
        return gates.judge(evidence, self.plan["void_rules"], ctx)

    def rules(self, voids):
        return sorted({v["rule"] for v in voids})


# Parsers (no fake root) ---------------------------------------------------

LEGACY = fakeroot.h_status_text("legacy", 6, 921000, 921100, 921000, 38, 1, 2, 37, 0x4)
V2 = fakeroot.h_status_text("v2", 6, 921000, 921100, 921000, 38, 1, 2, 37, 0x4)


class ParserTests(unittest.TestCase):
    def test_status_both_spellings(self):
        for text in (LEGACY, V2):
            found = gpuclock.parse_h_status(text)
            self.assertEqual(found["index"], 6)
            self.assertEqual(found["hz"], 921 * MHZ)
            self.assertEqual(found["fmeter_hz"], 921100000)
            self.assertEqual(found["programmed_hz"], 921 * MHZ)
            self.assertEqual(found["points"], 38)
            self.assertEqual(found["ceiling_index"], 1)
            self.assertEqual(found["ceiling_limiter"], 2)
            self.assertEqual(found["floor_index"], 37)
            self.assertEqual(found["dvfs_state"], 0x4)

    def test_status_meter_zero(self):
        found = gpuclock.parse_h_status(fakeroot.h_status_text("legacy", 6, 921000, 0, 0, 38, 0, 0, 37, 0))
        self.assertEqual(found["fmeter_khz"], 0)
        self.assertIsNone(found["fmeter_hz"])
        self.assertIsNone(found["programmed_hz"])

    def test_fix_readback(self):
        self.assertEqual(gpuclock.parse_h_fix("[GPUFREQ-DEBUG] fix OPP index: 6\n"), 6)
        self.assertEqual(gpuclock.parse_h_fix("[GPUFREQ-DEBUG] fix GPU OPP index: 13\n"), 13)
        self.assertEqual(gpuclock.parse_h_fix("[GPUFREQ-DEBUG] fixed OPP index is disabled\n"), -1)
        self.assertEqual(gpuclock.parse_h_fix("[GPUFREQ-DEBUG] fix GPU OPP index is disabled\n"), -1)
        self.assertIsNone(gpuclock.parse_h_fix("[GPUFREQ-DEBUG] invalid state of OPP index: 99\n"))
        self.assertIsNone(gpuclock.parse_h_fix("6"))

    def test_limit_table_names(self):
        names = gpuclock.parse_h_limiters(fakeroot.limit_table_text(True))
        self.assertEqual(names[2], "THERMAL_AP")
        self.assertEqual(names[11], "FIXCMD")

    def test_opp_logs_by_position(self):
        text = "Last TS: 5\nGPU Freq(MHz)  Time(ms)\n 1003    10\n* 990    20\n  976    30\n"
        self.assertEqual(gpuclock.parse_h_opp_logs(text), [10, 20, 30])
        self.assertIsNone(gpuclock.parse_h_opp_logs("Not Supported.\n"))

    def test_trans_stat(self):
        text = ("     From  :   To\n           : 390000000 467000000   time(ms)\n"
                "* 390000000:         0         1        40\n  467000000:         2         0       123\n"
                "Total transition : 3\n")
        self.assertEqual(gpuclock.parse_k_trans_stat(text), {390000000: 40, 467000000: 123})
        self.assertIsNone(gpuclock.parse_k_trans_stat("Not Supported.\n"))
        self.assertIsNone(gpuclock.parse_k_trans_stat(""))

    def test_job_trace_parse(self):
        text = ("# tracer: nop\n#\n# entries-in-buffer/entries-written: 3/3   #P:8\n#\n"
                "  lomiri-2001 [000] d.h1. 10.000100: mali_job_slots_event: gpu=0 event=16777216 tgid=2001 pid=2003 job_id=1\n"
                "  lomiri-2001 [000] d.h1. 10.500000: mali_job_slots_event: gpu=0 event=16842752 tgid=2001 pid=2003 job_id=2\n"
                "  <idle>-0    [000] d.h1. 11.000000: mali_job_slots_event: gpu=0 event=33554432 tgid=0 pid=0 job_id=1\n"
                "  maliit-2101 [001] ..... 12.000000: mali_job_slots_event: gpu=0 event=16777216 tgid=2101 pid=2101 job_id=3\n")
        parsed = jobtrace.parse(text)
        self.assertFalse(parsed["lost"])
        self.assertEqual(jobtrace.count(parsed, 10.0, 11.5), {2001: 2})
        self.assertEqual(jobtrace.count(parsed, 0, 20), {2001: 2, 2101: 1})
        self.assertTrue(jobtrace.parse(text + "CPU:0 [LOST 12 EVENTS]\n")["lost"])
        self.assertTrue(jobtrace.parse("# entries-in-buffer/entries-written: 3/9   #P:8\n")["lost"])

    def test_panel_fb(self):
        tmp = tempfile.mkdtemp()
        try:
            os.makedirs(tmp + "/sys/kernel/debug/dri/0")
            with open(tmp + "/sys/kernel/debug/dri/0/state", "w") as f:
                f.write(fakeroot.panel_text(52))
            os.environ["T70_BENCH_ROOT"] = tmp
            self.assertEqual(sampler.panel_fb(sampler.panel_files()), "0:52")
        finally:
            os.environ.pop("T70_BENCH_ROOT", None)
            shutil.rmtree(tmp)

    def test_units_restarts(self):
        before = {"units": {("system", "a.service"): {"n": 0, "enter_us": 5, "state": "active"},
                            ("user", "b.service"): {"n": 1, "enter_us": 5, "state": "active"}}, "errors": [], "t": 1}
        after = {"units": {("system", "a.service"): {"n": 1, "enter_us": 5, "state": "active"},
                           ("user", "b.service"): {"n": 1, "enter_us": 9000000, "state": "active"},
                           ("user", "c.service"): {"n": 0, "enter_us": 1, "state": "active"}}, "errors": [], "t": 10}
        found = sampler.restarts(before, after, since_us=1000000)
        self.assertEqual([(u["scope"], u["unit"], u["n_restarts"]) for u in found],
                         [("system", "a.service", [0, 1]), ("user", "b.service", [1, 1])])
        units = sampler.parse_units("Id=x.service\nNRestarts=2\nActiveEnterTimestampMonotonic=7\nActiveState=active\n\n"
                                    "Id=y.service\nNRestarts=0\nActiveEnterTimestampMonotonic=0\nActiveState=inactive\n")
        self.assertEqual(units["x.service"], {"n": 2, "enter_us": 7, "state": "active"})


class JudgeTests(unittest.TestCase):
    """The void rules on made-up evidence."""

    def base(self):
        return {"window": {"flags": []},
                "gpu": {"top_hz": 1003 * MHZ, "pinned_hz": 921 * MHZ, "method": "fix", "tis_kind": "active_ms",
                        "tis_ms": {str(921 * MHZ): 5000}, "share_at_pinned": 1.0, "share_at_top": 0.0,
                        "measured_hz": 921100000, "measured_kind": "fmeter", "dvfs_state": 4, "dvfs_state_end": 4,
                        "limit": {"ceiling_index": 0, "ceiling_limiter": 0, "ceiling_limiter_name": "SEGMENT",
                                  "is_gpu_limit_max": 0, "max_hz_min": None, "cooling_max": {"mtk-gpu-cooler:2": 0}},
                        "cores": {"mask": "0x5", "changed": False}},
                "cpu": {"is_cpu_limit_max": 0, "cooling_max": {"thermal-cpufreq-0:0": 0}, "other_share": 0.01},
                "thermal": {"released": False},
                "shell": {"gpu_kind": "jobs", "jobs_per_s": 0.0, "cpu_share": 0.0, "gpu_share": None,
                          "panel_fb_changes": 0, "frames": None},
                "gpu_others": {"share": None, "jobs_per_s": 0.0, "lost": False},
                "units": {"restarted": []}, "process": {"stopped": False},
                "kernel": {"gpu_errors": [], "safe_point": False}, "display": {"on_min": 1}}

    ctx = {"stack": "H", "condition": "B", "offscreen": True, "pinned_hz": 921 * MHZ, "limit_hz": 1003 * MHZ}

    def rules(self, ev, ctx=None):
        return sorted(v["rule"] for v in gates.judge(ev, gates.DEFAULT_RULES, ctx or self.ctx))

    def test_clean(self):
        self.assertEqual(self.rules(self.base()), [])

    def test_clock_rules(self):
        ev = self.base()
        ev["gpu"]["share_at_pinned"] = 0.985
        self.assertEqual(self.rules(ev), ["clock_not_held"])
        ev = self.base()
        ev["gpu"]["dvfs_state_end"] = 0
        self.assertEqual(self.rules(ev), ["clock_not_held"])
        ev = self.base()
        ev["gpu"]["tis_ms"] = {}
        self.assertEqual(self.rules(ev), ["clock_unverified"])
        ev = self.base()
        ev["gpu"]["measured_hz"] = 911000000
        self.assertEqual(self.rules(ev), ["clock_measured_off"])
        ev = self.base()
        ev["gpu"]["measured_hz"] = 921 * MHZ * 1.0099
        self.assertEqual(self.rules(ev), [])
        ev = self.base()
        ev["gpu"]["measured_hz"] = None
        self.assertEqual(self.rules(ev), [])
        ev = self.base()
        ev["gpu"]["tis_ms"] = {}
        self.assertEqual(self.rules(ev, dict(self.ctx, stack="X")), [])

    def test_thermal_rules(self):
        ev = self.base()
        ev["gpu"]["limit"]["cooling_max"]["mtk-gpu-cooler:2"] = 1
        ev["cpu"]["cooling_max"]["thermal-cpufreq-0:0"] = 2
        self.assertEqual(self.rules(ev), ["cpu_thermal_limit", "gpu_thermal_limit"])
        ev = self.base()
        ev["gpu"]["limit"].update(ceiling_index=1, ceiling_limiter=2, ceiling_limiter_name="THERMAL_AP")
        self.assertEqual(self.rules(ev), ["gpu_thermal_limit"])
        ev = self.base()
        ev["gpu"]["limit"].update(ceiling_index=3, ceiling_limiter=9, ceiling_limiter_name="APIBOOST")
        self.assertEqual(self.rules(ev), [])
        ev = self.base()
        ev["gpu"]["limit"]["max_hz_min"] = 880 * MHZ
        self.assertEqual(self.rules(ev, dict(self.ctx, stack="K", limit_hz=921 * MHZ)), ["gpu_thermal_limit"])
        ev = self.base()
        ev["thermal"]["released"] = True
        voids = gates.judge(ev, {}, self.ctx)
        self.assertEqual([(v["rule"], v["stop_block"]) for v in voids], [("over_temperature", True)])

    def test_shell_and_background(self):
        for key, value in (("jobs_per_s", 4.5), ("cpu_share", 0.031), ("gpu_share", 0.006)):
            ev = self.base()
            ev["shell"][key] = value
            self.assertEqual(self.rules(ev), ["shell_drawing"], key)
            self.assertEqual(self.rules(ev, dict(self.ctx, offscreen=False)), [], key)
        # panel_fb_changes voids only when gpu_kind is None (indirect) and rate exceeds limit.
        ev = self.base()
        ev["shell"]["gpu_kind"] = None
        ev["shell"]["panel_fb_changes"] = 3
        ev["window"]["counted_s"] = 60.0
        self.assertEqual(self.rules(ev), ["shell_drawing"])
        # Once-a-minute clock redraw in a 200 s step is allowed (allowed = 200/60*2 = 6.67).
        ev["window"]["counted_s"] = 200.0
        ev["shell"]["panel_fb_changes"] = 4
        self.assertEqual(self.rules(ev), [])
        # With an exact GPU reading, panel changes flag only and do not void.
        ev = self.base()
        ev["shell"]["gpu_kind"] = "jobs"
        ev["shell"]["panel_fb_changes"] = 5
        ev["window"]["counted_s"] = 60.0
        self.assertEqual(self.rules(ev), [])
        self.assertIn(gates.PANEL_FLAG, gates.evidence_flags(ev, self.ctx, []))
        ev = self.base()
        ev["shell"]["jobs_per_s"] = 4.0
        ev["shell"]["panel_fb_changes"] = 1
        self.assertEqual(self.rules(ev), [])
        for key, value in (("share", 0.006), ("jobs_per_s", 4.1), ("lost", True)):
            ev = self.base()
            ev["gpu_others"][key] = value
            self.assertEqual(self.rules(ev), ["gpu_background"], key)
        ev = self.base()
        ev["cpu"]["other_share"] = 0.061
        self.assertEqual(self.rules(ev), ["background_load"])

    def test_other_rules(self):
        cases = ((("units", "restarted"), [{"unit": "x.service", "scope": "system", "n_restarts": [0, 1]}],
                  "unit_restarted"),
                 (("process", "stopped"), True, "process_stopped"),
                 (("kernel", "gpu_errors"), ["[1.0] mali: job fault"], "kernel_gpu_error"),
                 (("display", "on_min"), 0, "display_off"),
                 (("gpu", "cores"), {"mask": "0x5", "changed": True}, "gpu_cores_changed"))
        for (a, b), value, rule in cases:
            ev = self.base()
            ev[a][b] = value
            self.assertEqual(self.rules(ev), [rule])
        # CPU and DRAM floor rules (MV-6).
        ev = self.base()
        ev["cpu"]["big_policy"] = "policy6"
        ev["cpu"]["policy_khz_min"] = {"policy0": 2000000, "policy6": 1800000}
        ctx = dict(self.ctx, cpu_floor={"policy0": 2000000, "policy6": 2200000},
                   cpu_top_khz={"policy0": 2000000, "policy6": 2200000})
        self.assertEqual(self.rules(ev, ctx), ["cpu_floor_not_held"])
        ev = self.base()
        ev.setdefault("dram", {})["hz_min"] = 1600000000
        self.assertEqual(self.rules(ev, dict(self.ctx, dram_floor_hz=3718000000)), ["dram_not_held"])
        # Preroll missing rules (MV-13).
        ev = self.base()
        ev["window"]["flags"] = ["no_timed_start"]
        self.assertEqual(self.rules(ev, dict(self.ctx, timed=True, measure=True)), ["preroll_missing"])
        self.assertEqual(self.rules(ev, dict(self.ctx, timed=True, measure=False)), [])
        ev = self.base()
        self.assertEqual(self.rules(ev, dict(self.ctx, timed=True, measure=True, preroll_not_ok=True)),
                         ["preroll_missing"])
        ev = self.base()
        ev["kernel"]["safe_point"] = True
        voids = gates.judge(ev, {}, self.ctx)
        self.assertEqual([(v["rule"], v["stop_boot"]) for v in voids], [("gpu_safe_point", True)])
        ev = self.base()
        ev["display"]["on_min"] = None
        self.assertEqual(self.rules(ev), [])

    def test_kernel_findings(self):
        patterns = test_plan()["kernel_patterns"]
        lines = ["[1.0] t70pro-gpu-bench: start 001-B-gl-reset-r1-a1", "[2.0] mali 13000000.gpu: job fault",
                 "[3.0] usb: reset high-speed device", "[4.0] gpufreq: MFGPLL is at 238 MHz"]
        found = gates.kernel_findings(lines, patterns)
        self.assertEqual(found["gpu_errors"], ["[2.0] mali 13000000.gpu: job fault"])
        self.assertTrue(found["safe_point"])
        self.assertFalse(gates.kernel_findings(lines[:3], patterns)["safe_point"])

    def test_flags(self):
        ev = self.base()
        ev["shell"]["gpu_kind"] = None
        self.assertEqual(gates.evidence_flags(ev, self.ctx), ["shell_reading_indirect"])
        self.assertEqual(gates.evidence_flags(ev, dict(self.ctx, offscreen=False)), [])
        drawing = [{"rule": "shell_drawing", "detail": "", "stop_boot": False, "stop_block": False}]
        self.assertEqual(gates.evidence_flags(ev, self.ctx, drawing), [])


# Stack H ------------------------------------------------------------------

class HTests(Base):
    stack = "H"

    def test_detect_and_table(self):
        self.assertEqual((self.mode.stack, self.mode.chip, self.mode.session), ("H", "MT6789", "lomiri"))
        self.assertEqual(self.mode.uid, os.getuid())
        clock = gpuclock.for_mode(self.mode)
        table = clock.table()
        self.assertEqual(len(table), 38)
        self.assertEqual((table[0], table[6], table[25], table[37]), (1003 * MHZ, 921 * MHZ, 700 * MHZ, 390 * MHZ))
        self.assertEqual(modes.shell_pids(self.mode), {"lomiri": [2001], "lomiri-system-compositor": [1501]})

    def test_mode_error(self):
        os.unlink(self.f("/proc/gpufreqv2/gpu_working_opp_table"))
        with self.assertRaises(modes.ModeError):
            modes.detect(self.plan)
        os.environ["T70_BENCH_STACK"] = "X"
        try:
            self.assertEqual(modes.detect(self.plan).stack, "X")
        finally:
            os.environ.pop("T70_BENCH_STACK")

    def test_pin_fix_and_release(self):
        before = self.snapshot_files()
        cond = self.conditions()
        applied = cond.prepare("B")
        self.assertEqual((applied["gpu"]["method"], applied["gpu"]["index"], applied["gpu"]["pinned_hz"]),
                         ("fix", 6, 921 * MHZ))
        self.assertEqual(applied["gpu"]["limit_hz"], 1003 * MHZ)
        self.assertEqual(applied["cpu_floor"], {"policy0": 2000000, "policy6": 2200000})
        self.assertEqual(applied["dram_floor_hz"], 3718000000)
        self.assertTrue(applied["h_job_trace"]["active"])
        self.assertIsNone(applied["k_profiling"])
        self.assertTrue(applied["thermal_guard"]["ok"])
        self.assertIn("fix OPP index: 6", self.read("/proc/gpufreqv2/fix_target_opp_index"))
        ids = {e["id"] for e in state.entries()}
        self.assertEqual(ids, {"gpu.fix", "cpu.floor.policy0", "cpu.floor.policy6", "dram.floor", "trace.instance"})
        instance = "/sys/kernel/tracing/instances/t70pro-gpu-bench"
        self.assertTrue(os.path.isdir(self.f(instance)))
        self.assertIn("[mono]", self.read(instance + "/trace_clock"))
        self.assertEqual(cond.release(), [])
        self.assert_restored(before)

    def test_entry_before_write(self):
        cond = self.conditions()
        seen = []
        real_write = paths.write

        def watching(path, text):
            if path == gpuclock.H_FIX:
                seen.append(sorted(e["id"] for e in state.entries()))
            return real_write(path, text)

        paths.write = watching
        try:
            cond.prepare("B")
        finally:
            paths.write = real_write
        self.assertIn("gpu.fix", seen[0])

    def test_step_valid(self):
        cond = self.conditions()
        applied = cond.prepare("B")
        gate = cond.gate(True)
        self.assertTrue(gate["ok"], gate)
        self.assertGreaterEqual(gate["waited_s"], 0.3)
        step_dir, ev = self.step()
        self.assertEqual(self.judge(ev, applied), [])
        gpu = ev["gpu"]
        self.assertEqual(gpu["tis_kind"], "active_ms")
        self.assertGreaterEqual(gpu["share_at_pinned"], 0.99)
        self.assertEqual(gpu["measured_hz"], 921 * MHZ)
        self.assertEqual(gpu["measured_kind"], "fmeter")
        self.assertEqual(gpu["programmed_hz"], 921 * MHZ)
        self.assertEqual((gpu["dvfs_state"], gpu["dvfs_state_end"]), (4, 4))
        self.assertEqual(gpu["cores"], {"mask": "0x5", "changed": False})
        self.assertEqual(gpu["limit"]["ceiling_limiter_name"], "SEGMENT")
        self.assertEqual(ev["shell"]["gpu_kind"], "jobs")
        self.assertEqual(ev["shell"]["jobs"], 0)
        self.assertEqual(ev["gpu_others"]["kind"], "jobs")
        self.assertEqual(ev["units"]["restarted"], [])
        self.assertGreater(ev["window"]["counted_s"], 0.7)
        self.assertEqual(ev["window"]["flags"], [])
        self.assertEqual(ev["display"]["on_min"], 1)
        self.assertFalse(ev["process"]["stopped"])
        self.assertGreater(ev["cpu"]["workload_share"], 0.08)
        for name in ("sampler.csv", "kernel.txt", "gpu-before.txt", "gpu-after.txt", "jobs.txt"):
            self.assertTrue(os.path.exists(os.path.join(step_dir, name)), name)
        with open(os.path.join(step_dir, "jobs.txt")) as f:
            jobs = f.read()
        self.assertNotIn("tgid=%d " % self.last_pid, jobs)
        filt = self.read("/sys/kernel/tracing/instances/t70pro-gpu-bench/events/mali/mali_job_slots_event/filter")
        self.assertRegex(filt, r"^tgid != \d+ && tgid != 0")
        self.assertEqual(self.read("/sys/kernel/tracing/instances/t70pro-gpu-bench/events/mali/"
                                   "mali_job_slots_event/enable").strip(), "0")

    def test_sampler_file(self):
        cond = self.conditions()
        cond.prepare("A")
        step_dir, ev = self.step(busy_s=1.0)
        with open(os.path.join(step_dir, "sampler.csv")) as f:
            lines = f.read().splitlines()
        header = lines[0].split(",")
        for column in ("t_mono", "t_wall", "mark", "gpu_hz", "gpu_index", "gpu_load", "is_gpu_limit", "is_cpu_limit",
                       "core_mask", "cpu_busy", "big_busy", "pol0_khz", "pol6_khz", "dram_hz", "dram_rate",
                       "temp:gpu2", "temp:soc_max", "cool:mtk-gpu-cooler:2", "bat_pct", "bat_temp", "bat_ua",
                       "bat_status", "display", "panel_fb", "proc_state", "proc_cpu_ms", "shell_cpu_ms",
                       "kit_cpu_ms", "units"):
            self.assertIn(column, header)
        for column in ("gpu_min_hz", "proc_gpu_ns", "shell_gpu_ns", "others_gpu_ns"):
            self.assertNotIn(column, header)
        self.assertEqual(len(lines) - 1, ev["sampler"]["rows"])
        self.assertGreaterEqual(ev["sampler"]["rows"], 9)
        self.assertLessEqual(ev["sampler"]["rows"], 16)
        marks = [line.split(",")[2] for line in lines[1:]]
        for name in ("go", "preroll_start", "timed_start", "end"):
            self.assertTrue(any(name in m for m in marks), name)
        self.assertIsNone(ev["gpu"]["pinned_hz"])
        self.assertEqual(self.judge(ev, cond.applied()), [])

    def test_ged_methods(self):
        self.plan["pin_methods"]["H"]["pin"] = ["ged"]
        before = self.snapshot_files()
        cond = self.conditions()
        applied = cond.prepare("B")
        self.assertEqual(applied["gpu"]["method"], "ged")
        self.assertEqual(self.read("/sys/kernel/ged/hal/custom_boost_gpu_freq").split()[0], "6")
        self.assertEqual(self.read("/sys/kernel/ged/hal/custom_upbound_gpu_freq").split()[0], "6")
        cond.gate(True)
        _, ev = self.step()
        self.assertEqual(self.judge(ev, applied), [])
        self.assertEqual(cond.release(), [])
        applied = cond.prepare("AT")
        self.assertEqual((applied["gpu"]["method"], applied["gpu"]["pinned_hz"]), ("ged_floor", 1003 * MHZ))
        self.assertEqual(self.read("/sys/kernel/ged/hal/custom_boost_gpu_freq").split()[0], "0")
        self.assertEqual(cond.release(), [])
        self.assert_restored(before)

    def test_next_method(self):
        before = self.snapshot_files()
        cond = self.conditions()
        self.assertEqual(cond.prepare("B")["gpu"]["method"], "fix")
        nxt = cond.next_method()
        self.assertEqual(nxt["gpu"]["method"], "ged")
        self.assertIn("disabled", self.read("/proc/gpufreqv2/fix_target_opp_index"))
        self.assertEqual(self.read("/sys/kernel/ged/hal/custom_boost_gpu_freq").split()[0], "6")
        self.assertIsNone(cond.next_method())
        self.assertEqual(cond.release(), [])
        self.assert_restored(before)

    def test_fix_refused_falls_back(self):
        os.chmod(self.f("/proc/gpufreqv2/fix_target_opp_index"), 0o444)
        cond = self.conditions()
        applied = cond.prepare("B")
        self.assertEqual(applied["gpu"]["method"], "ged")
        self.assertEqual(applied["gpu"]["tried"][0]["method"], "fix")
        self.assertEqual(cond.release(), [])

    def test_no_such_point(self):
        before = self.snapshot_files()
        cond = self.conditions()
        with self.assertRaises(ConditionError) as caught:
            cond.prepare("P925")
        self.assertEqual(caught.exception.code, "no_such_point")
        self.assert_restored(before)

    def test_thermal_guard(self):
        before = self.snapshot_files()
        self.put("/sys/kernel/thermal/ttj", "0, 0, 0\n")
        cond = self.conditions()
        with self.assertRaises(ConditionError) as caught:
            cond.prepare("B")
        self.assertEqual(caught.exception.code, "thermal_guard")
        self.assert_restored(before)
        self.assertEqual(cond.prepare("A")["gpu"]["method"], "as_is")
        self.put("/sys/kernel/thermal/ttj", "95000, 95000, 95000\n")
        shutil.rmtree(self.f("/proc/801"))
        self.put("/fake/getprop", "init.svc.thermal_core=running\n")
        self.assertTrue(floors.thermal_guard()["ok"])
        self.put("/fake/getprop", "init.svc.thermal_core=stopped\n")
        self.assertFalse(floors.thermal_guard()["ok"])

    def test_void_unpinned(self):
        cond = self.conditions()
        applied = cond.prepare("B")
        self.scenario(unpin_at_s=0)
        _, ev = self.step()
        self.assertIn("clock_not_held", self.rules(self.judge(ev, applied)))
        self.assertIn("clock_measured_off", self.rules(self.judge(ev, applied)))

    def test_void_dvfs_dropped(self):
        cond = self.conditions()
        applied = cond.prepare("B")
        self.scenario(dvfs_drop_at_s=0)
        _, ev = self.step()
        self.assertEqual(ev["gpu"]["dvfs_state_end"], 0)
        voids = self.judge(ev, applied)
        self.assertEqual(self.rules(voids), ["clock_not_held"])
        self.assertIn("DVFSState", voids[0]["detail"])

    def test_fmeter_zero(self):
        cond = self.conditions()
        applied = cond.prepare("B")
        self.scenario(fmeter_zero=True)
        _, ev = self.step()
        self.assertIsNone(ev["gpu"]["measured_hz"])
        self.assertEqual(ev["gpu"]["programmed_hz"], 921 * MHZ)
        self.assertIn("fmeter_zero", ev["window"]["flags"])
        self.assertEqual(self.judge(ev, applied), [])

    def test_void_gpu_thermal(self):
        cond = self.conditions()
        applied = cond.prepare("A")
        self.scenario(thermal_at_s=0)
        _, ev = self.step()
        self.assertEqual(ev["gpu"]["limit"]["ceiling_limiter_name"], "THERMAL_AP")
        self.assertEqual(ev["gpu"]["limit"]["is_gpu_limit_max"], 1)
        self.assertEqual(self.rules(self.judge(ev, applied)), ["gpu_thermal_limit"])

    def test_void_over_temperature(self):
        before = self.snapshot_files()
        cond = self.conditions()
        applied = cond.prepare("B")
        zone = self.zone("gpu2")

        def heat(proc):
            self.put(zone, "90000\n")
            time.sleep(0.3)
            self.assertIn("disabled", self.read("/proc/gpufreqv2/fix_target_opp_index"))

        _, ev = self.step(during=heat)
        self.assertTrue(ev["thermal"]["released"])
        voids = self.judge(ev, applied)
        self.assertIn(("over_temperature", True), [(v["rule"], v["stop_block"]) for v in voids])
        self.put(zone, "40000\n")
        self.assertEqual(cond.release(), [])
        self.assert_restored(before)

    def test_void_cpu_thermal_and_cores(self):
        cond = self.conditions()
        applied = cond.prepare("A")
        self.put("/sys/kernel/thermal/is_cpu_limit", "1\n")

        def cores(proc):
            time.sleep(0.2)
            self.put("/sys/class/misc/mali0/device/core_mask", "Current in use core mask : 0x1\n")

        _, ev = self.step(during=cores)
        self.assertEqual(self.rules(self.judge(ev, applied)), ["cpu_thermal_limit", "gpu_cores_changed"])

    def test_void_shell_drawing(self):
        cond = self.conditions()
        applied = cond.prepare("B")
        self.scenario(shell_draws=True)
        _, ev = self.step()
        self.assertGreater(ev["shell"]["jobs_per_s"], 50)
        self.assertGreater(ev["shell"]["cpu_share"], 0.1)
        self.assertGreater(ev["shell"]["panel_fb_changes"], 1)
        self.assertEqual(self.rules(self.judge(ev, applied)), ["shell_drawing"])
        self.assertEqual(self.rules(self.judge(ev, applied, offscreen=False)), [])

    def test_void_gpu_background(self):
        cond = self.conditions()
        applied = cond.prepare("A")
        self.scenario(others_draw=True)
        _, ev = self.step()
        self.assertGreater(ev["gpu_others"]["jobs_per_s"], 50)
        self.assertEqual(ev["gpu_others"]["top"][0]["comm"], "maliit-server")
        self.assertEqual(self.rules(self.judge(ev, applied)), ["gpu_background"])

    def test_void_trace_lost(self):
        cond = self.conditions()
        applied = cond.prepare("A")
        self.scenario(trace_lost=True)
        _, ev = self.step()
        self.assertTrue(ev["gpu_others"]["lost"])
        self.assertIn("job_trace_lost", ev["window"]["flags"])
        self.assertEqual(self.rules(self.judge(ev, applied)), ["gpu_background"])

    def test_void_background_load(self):
        cond = self.conditions()
        applied = cond.prepare("A")
        _, ev = self.step(during=lambda proc: self.scenario(busy_other=0.3))
        self.assertGreater(ev["cpu"]["other_share"], 0.2)
        self.assertEqual(self.rules(self.judge(ev, applied)), ["background_load"])

    def test_void_unit_restarted(self):
        cond = self.conditions()
        applied = cond.prepare("A")
        _, ev = self.step(during=lambda proc: self.scenario(unit_restart_at_s=self.kernel.t + 0.2,
                                                            unit="lightdm.service"))
        self.assertEqual([(u["scope"], u["unit"], u["n_restarts"]) for u in ev["units"]["restarted"]],
                         [("system", "lightdm.service", [0, 1])])
        self.assertEqual(self.rules(self.judge(ev, applied)), ["unit_restarted"])

    def test_void_process_stopped(self):
        cond = self.conditions()
        applied = cond.prepare("A")

        def stop(proc):
            os.kill(proc.pid, signal.SIGSTOP)
            time.sleep(0.4)
            os.kill(proc.pid, signal.SIGCONT)

        _, ev = self.step(during=stop)
        self.assertIn("T", ev["process"]["states"])
        self.assertIn("process_stopped", self.rules(self.judge(ev, applied)))

    def test_void_kernel_lines(self):
        cond = self.conditions()
        applied = cond.prepare("A")
        step_dir, ev = self.step(during=lambda proc: self.scenario(
            kmsg_at_s=self.kernel.t, kmsg_line="mali 13000000.gpu: job fault in slot 0"))
        self.assertEqual(self.rules(self.judge(ev, applied)), ["kernel_gpu_error"])
        with open(os.path.join(step_dir, "kernel.txt")) as f:
            self.assertIn("job fault", f.read())
        _, ev = self.step(during=lambda proc: self.scenario(
            kmsg_at_s=self.kernel.t, kmsg_line="gpufreq: MFGPLL is at 238 MHz"))
        voids = self.judge(ev, applied)
        self.assertEqual([(v["rule"], v["stop_boot"]) for v in voids], [("gpu_safe_point", True)])

    def test_void_display_off(self):
        cond = self.conditions()
        applied = cond.prepare("A")
        _, ev = self.step(during=lambda proc: self.put("/sys/class/leds/lcd-backlight/brightness", "0\n"))
        self.assertEqual(self.rules(self.judge(ev, applied)), ["display_off"])

    def test_opp_logs_unsupported(self):
        self.scenario(opp_logs="unsupported")
        cond = self.conditions()
        applied = cond.prepare("B")
        _, ev = self.step()
        self.assertEqual(ev["gpu"]["tis_kind"], "samples")
        self.assertGreaterEqual(ev["gpu"]["share_at_pinned"], 0.99)
        self.assertEqual(self.judge(ev, applied), [])
        self.assertIn("no_time_in_state", [p["code"] for p in cond.preflight()])

    def test_no_timed_start(self):
        cond = self.conditions()
        applied = cond.prepare("B")
        _, ev = self.step(timed=False)
        self.assertIn("no_timed_start", ev["window"]["flags"])
        self.assertIsNone(ev["window"]["timed_start_mono"])
        self.assertGreater(ev["window"]["counted_s"], 0.8)
        self.assertEqual(self.rules(self.judge(ev, applied)), [])

    def test_instruments_off(self):
        cond = self.conditions()
        applied = cond.prepare("BN")
        self.assertFalse(applied["h_job_trace"]["active"])
        self.assertEqual(applied["h_job_trace"]["wanted"], 0)
        self.assertNotIn("trace.instance", {e["id"] for e in state.entries()})
        _, ev = self.step()
        self.assertIsNone(ev["shell"]["gpu_kind"])
        self.assertIn("shell_reading_indirect", gates.evidence_flags(ev, {"offscreen": True}))
        self.assertEqual(self.judge(ev, applied), [])

    def test_preflight_clean(self):
        cond = self.conditions()
        found = cond.preflight()
        self.assertEqual([p for p in found if p["level"] == "fail"], [])
        self.assertEqual([p["code"] for p in found], [])

    def test_preflight_failures(self):
        self.put("/sys/class/power_supply/battery/capacity", "50\n")
        self.put("/sys/class/power_supply/battery/status", "Discharging\n")
        self.put("/run/t70pro/perf-max", "")
        self.put("/sys/class/leds/lcd-backlight/brightness", "0\n")
        self.put("/sys/kernel/thermal/ttj", "0\n")
        os.unlink(self.f("/sys/kernel/debug/dri/0/state"))
        self.scenario(debugfs_state=False)
        os.unlink(self.f("/proc/gpufreqv2/fix_target_opp_index"))
        with open(self.f("/fake/units.txt"), "a") as f:
            f.write("system modem.service 3 %d\n" % int(time.monotonic() * 1e6))
        cond = self.conditions()
        codes = {(p["level"], p["code"]) for p in cond.preflight()}
        for item in (("fail", "battery_low"), ("fail", "no_external_power"), ("fail", "perf_max_on"),
                     ("fail", "display_off"), ("fail", "clock_files"), ("fail", "unit_restarting"),
                     ("warn", "thermal_guard"), ("warn", "no_panel_probe")):
            self.assertIn(item, codes)

    def test_preflight_not_idle(self):
        self.scenario(busy_other=0.5)
        cond = self.conditions()
        found = [p for p in cond.preflight() if p["code"] == "not_idle"]
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["level"], "fail")

    def test_gate_idle_stop_boot(self):
        cond = self.conditions()
        self.scenario(busy_other=0.5)
        results = [cond.gate(True) for _ in range(3)]
        self.assertEqual([r["ok"] for r in results], [False, False, False])
        self.assertEqual(results[0]["fail"], ["idle"])
        self.assertEqual([r["stop_boot"] for r in results], [False, False, True])
        self.assertGreater(results[0]["idle"]["total_share"], 0.4)
        self.scenario(busy_other=0)
        self.assertTrue(cond.gate(True)["ok"])

    def test_gate_units(self):
        cond = self.conditions()
        with open(self.f("/fake/units.txt"), "a") as f:
            f.write("user lomiri-indicator.service 1 %d\n" % int((time.monotonic() + 5) * 1e6))
        results = [cond.gate(True) for _ in range(3)]
        self.assertEqual(results[0]["fail"], ["units"])
        self.assertEqual(results[0]["units"]["recent"], ["user:lomiri-indicator.service"])
        self.assertTrue(results[2]["stop_boot"])

    def test_gate_heat(self):
        cond = self.conditions()
        self.assertTrue(cond.gate(True)["ok"])
        self.put(self.zone("cpu_big1"), "50000\n")
        result = cond.gate(True)
        self.assertTrue(result["ok"])
        self.assertIn("warm_start", result["flags"])
        self.assertGreaterEqual(result["waited_s"], 0.6)
        self.put(self.zone("cpu_big1"), "40600\n")
        self.assertNotIn("warm_start", cond.gate(True)["flags"])

    def test_gate_shell_busy(self):
        self.plan = test_plan(idle_total_max=0.5, idle_big_core_min_idle=0.0)
        cond = self.conditions()
        self.scenario(shell_draws=True)
        proc = subprocess.Popen(["sleep", "60"])
        self.workers.append(proc)
        self.put("/fake/gpu-busy", "%d\n" % proc.pid)
        result = cond.gate(True)
        self.assertEqual(result["fail"], ["shell_busy"])
        self.assertTrue(cond.gate(False)["ok"])
        os.unlink(self.f("/fake/gpu-busy"))

    def test_start_temps(self):
        cond = self.conditions()
        ref = cond.start_temps()
        self.assertEqual(ref["temps"]["gpu2"], 41.0)
        self.assertEqual(ref["battery"]["temp_c"], 30.0)
        self.assertEqual(ref["brightness"], 800)
        self.assertTrue(cond.wait_for_start_temps(ref)["ok"])
        self.put(self.zone("gpu2"), "50000\n")
        waited = cond.wait_for_start_temps(ref)
        self.assertFalse(waited["ok"])
        self.assertGreaterEqual(waited["waited_s"], 1.0)
        self.put(self.zone("gpu2"), "30000\n")
        colder = cond.wait_for_start_temps(ref)
        self.assertFalse(colder["ok"])
        self.assertLess(colder["waited_s"], 0.5)

    def test_describe(self):
        cond = self.conditions()
        out = os.path.join(self.tmp, "inventory")
        os.makedirs(out)
        found = cond.describe(out)
        self.assertEqual(found["chip"], "MT6789")
        self.assertEqual(len(found["table_hz"]), 38)
        self.assertTrue(found["thermal_guard"]["ok"])
        self.assertTrue(found["job_trace"]["event"])
        for name in ("gpu-clock.txt", "gpu-opp-table.txt", "thermal.txt", "cpufreq.txt", "dram.txt", "job-trace.txt"):
            self.assertTrue(os.path.exists(os.path.join(out, name)), name)


class HV2Tests(Base):
    stack = "H"
    gpufreq = "v2"

    def test_pin_and_step(self):
        before = self.snapshot_files()
        self.assertIn("fix GPU OPP index is disabled", self.read("/proc/gpufreqv2/fix_target_opp_index"))
        cond = self.conditions()
        applied = cond.prepare("S700")
        self.assertEqual((applied["gpu"]["method"], applied["gpu"]["index"]), ("fix", 25))
        self.assertIn("fix GPU OPP index: 25", self.read("/proc/gpufreqv2/fix_target_opp_index"))
        _, ev = self.step()
        self.assertEqual(ev["gpu"]["measured_hz"], 700 * MHZ)
        self.assertEqual(ev["gpu"]["dvfs_state_end"], 4)
        self.assertEqual(self.judge(ev, applied), [])
        self.assertEqual(cond.release(), [])
        self.assert_restored(before)


class HTurboTests(Base):
    stack = "H"
    chip = "MT6789T"

    def test_table_and_pin(self):
        self.assertEqual(self.mode.chip, "MT6789T")
        cond = self.conditions()
        table = cond.clock.table()
        self.assertEqual(len(table), 45)
        self.assertEqual(table[0], 1100 * MHZ)
        applied = cond.prepare("B")
        self.assertEqual(applied["gpu"]["index"], 13)
        applied = cond.prepare("S390")
        self.assertEqual(applied["gpu"]["index"], 44)
        self.assertEqual(cond.release(), [])


class HNoTraceTests(Base):
    stack = "H"
    tracefs = False

    def test_no_job_trace(self):
        cond = self.conditions()
        self.assertIn(("warn", "no_job_trace"), {(p["level"], p["code"]) for p in cond.preflight()})
        applied = cond.prepare("B")
        self.assertFalse(applied["h_job_trace"]["active"])
        self.assertNotIn("trace.instance", {e["id"] for e in state.entries()})
        _, ev = self.step()
        self.assertIsNone(ev["shell"]["gpu_kind"])
        self.assertIn("shell_reading_indirect", gates.evidence_flags(ev, {"offscreen": True}))
        self.assertEqual(self.judge(ev, applied), [])
        self.assertEqual(cond.release(), [])


# Stack K ------------------------------------------------------------------

class KTests(Base):
    stack = "K"

    def test_detect_and_table(self):
        self.assertEqual((self.mode.stack, self.mode.chip), ("K", "MT6789"))
        clock = gpuclock.for_mode(self.mode)
        self.assertEqual(len(clock.table()), 12)
        self.assertEqual(clock.table()[0], 1003 * MHZ)
        self.assertEqual(clock.limit_hz(), 921 * MHZ)
        self.assertEqual(modes.shell_pids(self.mode), {"lomiri": [2001]})

    def test_as_shipped(self):
        before = self.snapshot_files()
        cond = self.conditions()
        applied = cond.prepare("A")
        self.assertEqual((applied["gpu"]["method"], applied["gpu"]["pinned_hz"]), ("as_is", 921 * MHZ))
        self.assertEqual(applied["k_profiling"], 1)
        self.assertIsNone(applied["h_job_trace"])
        self.assertEqual(self.read("/sys/devices/platform/13000000.gpu/profiling").strip(), "1")
        step_dir, ev = self.step()
        self.assertEqual(self.judge(ev, applied), [])
        gpu = ev["gpu"]
        self.assertEqual(gpu["tis_kind"], "powered_ms")
        self.assertGreaterEqual(gpu["share_at_pinned"], 0.99)
        self.assertEqual(gpu["measured_kind"], "cycles")
        self.assertAlmostEqual(gpu["measured_hz"] / (921 * MHZ), 1.0, places=3)
        self.assertEqual(ev["shell"]["gpu_kind"], "engine_ns")
        self.assertEqual(ev["shell"]["gpu_ns"], 0)
        self.assertEqual(ev["gpu_others"]["share"], 0.0)
        with open(os.path.join(step_dir, "sampler.csv")) as f:
            header = f.readline().strip().split(",")
        for column in ("gpu_min_hz", "gpu_max_hz", "proc_gpu_ns", "proc_gpu_cycles", "shell_gpu_ns", "others_gpu_ns"):
            self.assertIn(column, header)
        for column in ("gpu_index", "gpu_load", "is_gpu_limit", "core_mask"):
            self.assertNotIn(column, header)
        self.assertFalse(os.path.exists(os.path.join(step_dir, "jobs.txt")))
        self.assertFalse(os.path.exists(os.path.join(self.boot, "kernel.log")))
        self.assertEqual(cond.release(), [])
        self.assert_restored(before)

    def test_pin_and_release(self):
        before = self.snapshot_files()
        cond = self.conditions()
        applied = cond.prepare("S700")
        self.assertEqual((applied["gpu"]["method"], applied["gpu"]["pinned_hz"]), ("devfreq", 700 * MHZ))
        self.assertEqual(self.read("/sys/class/devfreq/13000000.gpu/min_freq").strip(), str(700 * MHZ))
        self.assertEqual(self.read("/sys/class/devfreq/13000000.gpu/max_freq").strip(), str(700 * MHZ))
        _, ev = self.step()
        self.assertEqual(self.judge(ev, applied), [])
        self.assertAlmostEqual(ev["gpu"]["measured_hz"] / (700 * MHZ), 1.0, places=3)
        self.assertEqual(cond.release(), [])
        self.assert_restored(before)

    def test_top_and_limits(self):
        before = self.snapshot_files()
        cond = self.conditions()
        applied = cond.prepare("AT")
        self.assertEqual((applied["gpu"]["method"], applied["gpu"]["pinned_hz"]), ("devfreq_floor", 921 * MHZ))
        self.assertEqual(cond.release(), [])
        with self.assertRaises(ConditionError) as caught:
            cond.prepare("P1003")
        self.assertEqual(caught.exception.code, "above_limit")
        self.assert_restored(before)

    def test_void_shell_and_others(self):
        cond = self.conditions()
        applied = cond.prepare("B")
        self.scenario(shell_draws=True)
        _, ev = self.step()
        self.assertGreater(ev["shell"]["gpu_share"], 0.01)
        self.assertEqual(self.rules(self.judge(ev, applied)), ["shell_drawing"])
        self.scenario(shell_draws=False, others_draw=True)
        _, ev = self.step()
        self.assertGreater(ev["gpu_others"]["share"], 0.01)
        self.assertEqual(ev["gpu_others"]["top"][0]["pid"], fakeroot.MALIIT)
        self.assertEqual(self.rules(self.judge(ev, applied)), ["gpu_background"])

    def test_void_thermal(self):
        cond = self.conditions()
        applied = cond.prepare("A")
        self.scenario(thermal_at_s=0)
        _, ev = self.step()
        self.assertEqual(ev["gpu"]["limit"]["max_hz_min"], 880 * MHZ)
        self.assertIn("gpu_thermal_limit", self.rules(self.judge(ev, applied)))

    def test_instruments_off(self):
        cond = self.conditions()
        applied = cond.prepare("BN")
        self.assertEqual(applied["k_profiling"], 0)
        _, ev = self.step()
        self.assertIsNone(ev["shell"]["gpu_kind"])
        self.assertIsNone(ev["gpu"]["measured_hz"])
        self.assertIn("shell_reading_indirect", gates.evidence_flags(ev, {"offscreen": True}))
        self.assertEqual(self.judge(ev, applied), [])

    def test_preflight(self):
        cond = self.conditions()
        self.assertEqual([p for p in cond.preflight() if p["level"] == "fail"], [])
        os.unlink(self.f("/sys/devices/platform/13000000.gpu/profiling"))
        with open(self.f("/dev/kmsg"), "a") as f:
            f.write("3,9,9000000,-;panfrost 13000000.gpu: MFGPLL is at 238 MHz\n")
        time.sleep(0.4)
        codes = {(p["level"], p["code"]) for p in cond.preflight()}
        self.assertIn(("fail", "safe_point"), codes)
        self.assertIn(("warn", "profiling_missing"), codes)


class KTurboTests(Base):
    stack = "K"
    chip = "MT6789T"

    def test_table(self):
        self.assertEqual(self.mode.chip, "MT6789T")
        clock = gpuclock.for_mode(self.mode)
        self.assertEqual(len(clock.table()), 14)
        self.assertEqual(clock.table()[0], 1100 * MHZ)


class HeadlessTests(Base):
    stack = "K"
    session = "headless"

    def test_headless(self):
        self.assertEqual((self.mode.session, self.mode.user), ("headless", None))
        cond = self.conditions()
        applied = cond.prepare("A")
        _, ev = self.step(offscreen=False)
        self.assertEqual(ev["shell"]["pids"], {})
        self.assertEqual(self.judge(ev, applied, offscreen=False), [])


class NoClockTests(Base):
    """Stack X: a machine without GPU clock control (T70_BENCH_STACK=X)."""
    stack = "H"

    def test_nothing_applied(self):
        os.environ["T70_BENCH_STACK"] = "X"
        self.mode = modes.detect(self.plan)
        self.assertEqual(self.mode.stack, "X")
        before = self.snapshot_files()
        cond = self.conditions()
        applied = cond.prepare("B")
        self.assertEqual((applied["gpu"]["method"], applied["gpu"]["pinned_hz"]), ("as_is", None))
        self.assertIsNone(applied["cpu_floor"])
        self.assertIsNone(applied["h_job_trace"])
        self.assertEqual(state.entries(), [])
        step_dir, ev = self.step()
        self.assertIsNone(ev["gpu"]["tis_kind"])
        with open(os.path.join(step_dir, "sampler.csv")) as f:
            self.assertNotIn("gpu_hz", f.readline())
        self.assertEqual(self.judge(ev, applied), [])
        self.assertEqual(cond.release(), [])
        self.assert_restored(before)


# Every way back -------------------------------------------------------------

CHILD = r'''
import os, signal, sys, time
sys.path.insert(0, sys.argv[1])
import test_conditions as t
t.install_stubs()
from gpubench import conditions, modes
plan = t.test_plan()
cond = conditions.Conditions(plan, modes.detect(plan), sys.argv[2])
def stop(signum, frame):
    left = cond.close()
    os.write(1, b"left %d\n" % len(left))
    os._exit(6)
signal.signal(signal.SIGTERM, stop)
signal.signal(signal.SIGINT, stop)
cond.prepare(sys.argv[3])
os.write(1, b"ready\n")
while True:
    time.sleep(1)
'''


class RestoreTests(Base):
    stack = "H"

    def child(self, name="B"):
        proc = subprocess.Popen([sys.executable, "-B", "-c", CHILD, HERE, self.boot, name],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=dict(os.environ))
        self.workers.append(proc)
        line = []
        reader = threading.Thread(target=lambda: line.append(proc.stdout.readline()))
        reader.start()
        reader.join(20)
        if not line or line[0] != b"ready\n":
            proc.kill()
            self.fail("the child did not apply the condition: %s" % proc.stderr.read().decode()[-2000:])
        return proc

    def applied_now(self):
        self.assertIn("fix OPP index: 6", self.read("/proc/gpufreqv2/fix_target_opp_index"))
        self.assertTrue(os.path.isdir(self.f("/sys/kernel/tracing/instances/t70pro-gpu-bench")))
        self.assertEqual(self.read("/sys/devices/system/cpu/cpufreq/policy6/scaling_min_freq").strip(), "2200000")

    def test_after_exception(self):
        before = self.snapshot_files()
        cond = self.conditions()
        try:
            cond.prepare("B")
            self.applied_now()
            raise RuntimeError("a step failed")
        except RuntimeError:
            pass
        finally:
            self.assertEqual(cond.close(), [])
            self.cond = None
        self.assert_restored(before)

    def test_after_sigint_and_sigterm(self):
        before = self.snapshot_files()
        for sig in (signal.SIGINT, signal.SIGTERM):
            proc = self.child()
            self.applied_now()
            proc.send_signal(sig)
            out, err = proc.communicate(timeout=30)
            self.assertEqual(proc.returncode, 6, err.decode()[-3000:])
            self.assertEqual(out.strip(), b"left 0")
            self.assert_restored(before)

    def test_after_sigkill(self):
        before = self.snapshot_files()
        proc = self.child()
        self.applied_now()
        proc.kill()
        proc.wait()
        self.assertEqual(len(state.entries()), 5)
        self.assertEqual(state.restore_all(), [])
        self.assert_restored(before)

    def test_state_of_another_boot(self):
        path = os.path.join(paths.run_dir(), state.FILE)
        with open(path, "w") as f:
            json.dump({"schema": 1, "boot_id": "another-boot", "runner_pid": 1,
                       "entries": [{"id": "gpu.fix", "kind": "write", "path": gpuclock.H_FIX, "value": "5"}]}, f)
        self.assertEqual(state.restore_all(), [])
        self.assertFalse(os.path.exists(path))
        self.assertIn("disabled", self.read(gpuclock.H_FIX))

    def test_release_reports_what_stays(self):
        cond = self.conditions()
        cond.prepare("B")
        os.chmod(self.f("/sys/devices/system/cpu/cpufreq/policy6/scaling_min_freq"), 0o444)
        left = cond.release()
        self.assertEqual([(x["id"], x["path"]) for x in left],
                         [("cpu.floor.policy6", "/sys/devices/system/cpu/cpufreq/policy6/scaling_min_freq")])
        self.assertEqual([e["id"] for e in state.entries()], ["cpu.floor.policy6"])
        os.chmod(self.f("/sys/devices/system/cpu/cpufreq/policy6/scaling_min_freq"), 0o644)
        self.assertEqual(state.restore_all(), [])


# Kernel log -----------------------------------------------------------------

class KmsgTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="gpubench-kmsg-")
        os.makedirs(self.tmp + "/dev")
        self.kmsg = self.tmp + "/dev/kmsg"
        with open(self.kmsg, "w") as f:
            f.write("6,1,100,-;first\n SUBSYSTEM=x\n6,2,200,-;second\n")
        os.environ["T70_BENCH_ROOT"] = self.tmp

    def tearDown(self):
        os.environ.pop("T70_BENCH_ROOT", None)
        shutil.rmtree(self.tmp)

    def append(self, text):
        with open(self.kmsg, "a") as f:
            f.write(text)

    def test_follow_regular_file(self):
        log = self.tmp + "/kernel.log"
        follower = kmsg.Follower(log, watch="MFGPLL is at")
        follower.poll()
        mark = follower.mark()
        self.assertEqual(mark, 2)
        self.append("3,3,300,-;mali: job fault\n6,2,200,-;second\n6,4,400,-;MFGPLL is at 238 MHz\n6,5,5")
        records = follower.since(mark)
        self.assertEqual([r[0] for r in records], [3, 4])
        self.assertEqual(kmsg.format_line(records[0]), "[    0.000300] mali: job fault")
        self.assertEqual(follower.watched, ["[    0.000400] MFGPLL is at 238 MHz"])
        self.append("00,-;fifth\n")
        self.assertEqual([r[0] for r in follower.since(mark)], [3, 4, 5])
        follower.release(mark)
        follower.stop()
        with open(log) as f:
            lines = f.read().splitlines()
        self.assertEqual([kmsg.parse_record(l)[0] for l in lines], [1, 2, 3, 4, 5])
        self.assertEqual(os.stat(log).st_mode & 0o777, 0o600)
        again = kmsg.Follower(log)
        self.append("6,6,600,-;sixth\n")
        again.poll()
        again.stop()
        with open(log) as f:
            self.assertEqual([kmsg.parse_record(l)[0] for l in f.read().splitlines()], [1, 2, 3, 4, 5, 6])

    def test_thread(self):
        follower = kmsg.Follower().start()
        mark = follower.mark()
        self.append("3,7,700,-;panfrost 13000000.gpu: js fault\n")
        time.sleep(0.6)
        with follower._lock:
            self.assertEqual([r[3] for r in follower._records if r[0] > mark], ["panfrost 13000000.gpu: js fault"])
        follower.stop()


class SafetyAndRobustnessFixes(Base):
    stack = "H"

    def setUp(self):
        super().setUp()
        self.cond = conditions.Conditions(self.plan, self.mode, self.boot)

    def test_no_safety_zone_refused_in_prepare_and_warned_in_preflight(self):
        for p in paths.glob("/sys/class/thermal/thermal_zone*"):
            if paths.read(p + "/type") in sampler.SAFETY_ZONES:
                os.unlink(paths.root(p + "/temp"))
        checks = self.cond.preflight()
        self.assertTrue(any(c["code"] == "no_safety_zone" for c in checks), checks)
        with self.assertRaises(conditions.ConditionError) as ctx:
            self.cond.prepare("B")
        self.assertEqual(ctx.exception.code, "no_safety_zone")

    def test_watchdog_releases_at_fix_limit_without_a_step(self):
        self.cond.prepare("B")
        self.assertEqual(self.cond.applied()["gpu"]["method"], "fix")
        # Method fix releases at 80 C even with no step running.
        for p in paths.glob("/sys/class/thermal/thermal_zone*"):
            if paths.read(p + "/type") == "gpu2":
                with open(paths.root(p + "/temp"), "w") as f:
                    f.write("81000\n")
        deadline = time.monotonic() + 3.0
        while self.cond.overheated() is None and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertIsNotNone(self.cond.overheated())
        self.assertEqual(self.cond.overheated()["limit_c"], 80.0)
        self.assertIsNone(self.cond.applied())
        self.assertEqual(state.entries(), [])

    def test_cpu_floor_busy_refuses_boosted_baseline(self):
        with open(self.f("/sys/devices/system/cpu/cpufreq/policy6/scaling_min_freq"), "w") as f:
            f.write("1500000\n")
        with self.assertRaises(conditions.ConditionError) as ctx:
            self.cond.prepare("B")
        self.assertEqual(ctx.exception.code, "cpu_floor_busy")

    def test_ged_busy_refuses_boosted_baseline(self):
        with open(self.f("/sys/kernel/ged/hal/custom_boost_gpu_freq"), "w") as f:
            f.write("2\nno command\n")
        with self.assertRaises(conditions.ConditionError) as ctx:
            self.cond.prepare("AT")
        self.assertEqual(ctx.exception.code, "ged_busy")

    def test_kmsg_filters_private_lines(self):
        with open(self.f("/dev/kmsg"), "a") as f:
            f.write("6,900,1000,-;Kernel command line: androidboot.serialno=SECRET123\n")
            f.write("6,901,1001,-;wlan0: MAC aa:bb:cc:dd:ee:ff\n")
            f.write("6,902,1002,-;mali: harmless status line\n")
        self.cond.follower.poll()
        self.cond.follower._sync(force=True)
        with open(os.path.join(self.boot, "kernel.log")) as f:
            text = f.read()
        self.assertNotIn("SECRET123", text)
        self.assertNotIn("aa:bb:cc:dd:ee:ff", text)
        self.assertIn("harmless status line", text)

    def test_state_entries_is_readonly(self):
        path = state.file_path()
        with open(path, "w") as f:
            f.write('{"schema": 1, "boot_id": "other-boot", "entries": [{"id": "x"}]}\n')
        self.assertEqual(state.entries(), [])
        # Read-only inspection must not delete the file.
        self.assertTrue(os.path.exists(path))


if __name__ == "__main__":
    unittest.main()
