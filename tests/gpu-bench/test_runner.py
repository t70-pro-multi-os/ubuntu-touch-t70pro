# test_runner: the runner's part of the GPU bench kit (records, plan, launcher, rounds).
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests of the runner.

Records, the plan and the helpers are tested in this process. The launcher
and whole rounds run against stand-ins of the conditions' and steps'
modules (runner_stubs), in a fake root, with the fake programs of fakebin:
the runner's own behaviour (sequencing, retries, resume after a kill at any
record, exit statuses, settings put back) is checked without depending on
the other parts. The end-to-end tests at the bottom run the real modules of
all three parts and are skipped while one of them is missing.
"""
import glob
import json
import os
import pwd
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
LIB = os.path.abspath(LIB)
SHARE = os.path.abspath(os.environ.get("T70_BENCH_SHARE") or
                        os.path.join(TREE, "overlay/system/usr/share/t70pro/gpu-bench"))
ENTRY = os.path.join(TREE, "overlay/system/usr/bin/t70pro-gpu-bench")
FAKEBIN = os.path.join(HERE, "fakebin")

sys.dont_write_bytecode = True
if LIB not in sys.path:
    sys.path.insert(0, LIB)
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import runner_stubs  # noqa: E402

_STUB_DIR = None


def stub_dir():
    """A temporary library with the runner's modules and the stand-ins, as gpubench and gbstub."""
    global _STUB_DIR
    if _STUB_DIR is None:
        _STUB_DIR = tempfile.mkdtemp(prefix="gpubench-stub-")
        runner_stubs.build(LIB, _STUB_DIR, "gpubench")
        runner_stubs.build(LIB, _STUB_DIR, "gbstub")
    return _STUB_DIR


def tearDownModule():
    if _STUB_DIR:
        shutil.rmtree(_STUB_DIR, ignore_errors=True)


def gbstub():
    d = stub_dir()
    if d not in sys.path:
        sys.path.insert(0, d)
    import gbstub.launcher
    import gbstub.runner
    return gbstub


# The runner's modules as a package of their own (gbstub): other test modules
# of the suite may replace functions of the gpubench package they import.
_GB = gbstub()
paths, planmod, records, tools = _GB.paths, _GB.plan, _GB.records, _GB.tools


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def make_stub_root(root, stack="H", boot_id="11111111-aaaa-bbbb-cccc-000000000001", session="lomiri"):
    uid = os.getuid()
    write(os.path.join(root, "proc/sys/kernel/random/boot_id"), boot_id + "\n")
    write(os.path.join(root, "run/t70pro/gfx-mode"), ("kms" if stack == "K" else "hwc") + "\n")
    write(os.path.join(root, "run/t70pro/gpu-session"), session + "\n")
    write(os.path.join(root, "dev/kmsg"), "")
    write(os.path.join(root, "sys/stub/pin"), "free\n")
    write(os.path.join(root, "sys/class/backlight/panel/brightness"), "100\n")
    write(os.path.join(root, "sys/devices/system/cpu/cpufreq/policy0/cpuinfo_max_freq"), "2000000\n")
    write(os.path.join(root, "sys/devices/system/cpu/cpufreq/policy0/related_cpus"), "0 1\n")
    write(os.path.join(root, "sys/devices/system/cpu/cpufreq/policy6/cpuinfo_max_freq"), "2200000\n")
    write(os.path.join(root, "sys/devices/system/cpu/cpufreq/policy6/related_cpus"), "2 3\n")
    write(os.path.join(root, "proc/version"), "Linux version 6.12.0-test\n")
    write(os.path.join(root, "proc/meminfo"), "MemTotal: 7864320 kB\n")
    write(os.path.join(root, "etc/os-release"), "NAME=\"Ubuntu Touch\"\n")
    write(os.path.join(root, "fake/stub.json"), "{}\n")
    write(os.path.join(root, "fake/units.txt"), "system dbus.service 0 1000\nuser lomiri.service 0 2000\n")
    os.makedirs(os.path.join(root, "run/user/%d" % uid), exist_ok=True)
    return root


def stub_plan(**changes):
    plan = {
        "schema": 1, "name": "stub", "user": "auto", "uclamp_min": 410, "attempts_max": 3,
        "limit_extra_s": 0.5, "stats": {"min_valid": 1}, "void_rules": {}, "expected": {},
        "conditions": {
            "A": {"title": "as shipped", "gpu": {"mode": "as_is"}, "cpu_floor": False, "dram_floor": False,
                  "k_profiling": 1, "h_job_trace": 1},
            "B": {"title": "pinned", "gpu": {"mode": "pin", "mhz": 921}, "cpu_floor": True, "dram_floor": True,
                  "k_profiling": 1, "h_job_trace": 1}},
        "workloads": {
            "w1": {"kind": "stubmark", "binary": "one", "context": "session", "timeout_s": 10, "est_s": 1},
            "w2": {"kind": "stubmark", "binary": "two", "context": "system", "timeout_s": 10, "est_s": 1},
            "hang": {"kind": "stubmark", "binary": "three", "hang": True, "context": "session", "timeout_s": 1}},
        "order": ["H1", "K1", "H2"],
        "boots": {
            "H1": {"mode": "H", "blocks": [{"condition": "A", "items": [["w1", 2], ["w2", 1]]},
                                           {"condition": "B", "items": [["w1", 1]]}]},
            "K1": {"mode": "K", "blocks": [{"condition": "A", "items": [["w1", 1]]}]},
            "H2": {"mode": "H", "blocks": [{"condition": "A", "items": [["w1", 1]]}]}},
        "comparisons": [{"name": "as-shipped", "kind": "cross", "role": "verdict", "h": ["H1", "A"],
                         "k": ["K1", "A"], "bracket": {"first": ["H1", "A"], "second": ["H2", "A"]}}]}
    plan.update(changes)
    return plan


class Env:
    """Environment variables of one test, put back afterwards."""

    def __init__(self, **values):
        self.values = values
        self.old = {}

    def __enter__(self):
        for k, v in self.values.items():
            self.old[k] = os.environ.get(k)
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        return self

    def __exit__(self, *exc):
        for k, v in self.old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def alive(pid):
    """True while the process exists and is no zombie."""
    try:
        os.kill(pid, 0)
        with open("/proc/%d/stat" % pid) as f:
            return f.read().rsplit(")", 1)[1].split()[0] != "Z"
    except OSError:
        return False


def kill_leftovers(root):
    """Ends programs a test left running (noted by the fake systemd-run)."""
    pids_dir = os.path.join(root, "fake/unit-pids")
    if not os.path.isdir(pids_dir):
        return
    for name in os.listdir(pids_dir):
        try:
            pid = int(read(os.path.join(pids_dir, name)).strip())
            os.kill(pid, signal.SIGKILL)
        except (ValueError, OSError):
            pass


# Records -------------------------------------------------------------------

class RecordsTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="gpubench-rec-")

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_write_once_refuses_an_existing_record(self):
        path = os.path.join(self.dir, "result.json")
        records.write_json(path, {"a": 1})
        with self.assertRaises(FileExistsError):
            records.write_json(path, {"a": 2})
        self.assertEqual(records.read_json(path), {"a": 1})
        self.assertEqual(os.stat(path).st_mode & 0o777, 0o644)
        self.assertEqual([n for n in os.listdir(self.dir) if ".tmp" in n], [])

    def test_a_torn_last_line_is_dropped_and_the_next_line_stays_whole(self):
        path = os.path.join(self.dir, "PROGRESS")
        records.append_json(path, {"event": "start", "seq": 1})
        with open(path, "ab") as f:
            f.write(b'{"event": "end", "se')
        self.assertEqual(records.read_jsonl(path), [{"event": "start", "seq": 1}])
        records.append_json(path, {"event": "interrupted", "seq": 1})
        self.assertEqual([e["event"] for e in records.read_jsonl(path)], ["start", "interrupted"])
        with open(path, "ab") as f:
            f.write(b"\x00\x00\x00\x00")
        self.assertEqual(len(records.read_jsonl(path)), 2)

    def test_replace_is_atomic_and_leaves_no_temporary_file(self):
        path = os.path.join(self.dir, "applied.json")
        records.replace_json(path, {"n": 1})
        records.replace_json(path, {"n": 2})
        self.assertEqual(records.read_json(path), {"n": 2})
        self.assertEqual(sorted(os.listdir(self.dir)), ["applied.json"])

    def test_read_json_of_a_missing_or_broken_file_is_none(self):
        self.assertIsNone(records.read_json(os.path.join(self.dir, "none")))
        write(os.path.join(self.dir, "bad"), "{")
        self.assertIsNone(records.read_json(os.path.join(self.dir, "bad")))

    def test_redact_env(self):
        out = records.redact_env({"GITHUB_TOKEN": "x", "DB_PASSWORD": "y", "API_KEY": "z", "PATH": "/bin",
                                  "XDG_SESSION_COOKIE": "c", "XAUTHORITY": "a"})
        self.assertEqual(out["PATH"], "/bin")
        for k in ("GITHUB_TOKEN", "DB_PASSWORD", "API_KEY", "XDG_SESSION_COOKIE", "XAUTHORITY"):
            self.assertEqual(out[k], "(redacted)")

    def test_kmsg_on_a_fake_root_appends_records(self):
        write(os.path.join(self.dir, "dev/kmsg"), "6,41,100,-;earlier line\n")
        with Env(T70_BENCH_ROOT=self.dir):
            records.kmsg("start h-1/001-A-w1-r1-a1")
            records.kmsg("end")
        lines = read(os.path.join(self.dir, "dev/kmsg")).splitlines()
        self.assertRegex(lines[1], r"^\d+,42,\d+,-;t70pro-gpu-bench: start h-1/001-A-w1-r1-a1$")
        self.assertRegex(lines[2], r"^\d+,43,")

    def test_kmsg_never_raises(self):
        with Env(T70_BENCH_ROOT=os.path.join(self.dir, "missing")):
            records.kmsg("nothing there")

    def test_environ_and_env_text(self):
        env = records.parse_environ(b"A=1\x00B=two=2\x00C=line\nbreak\x00\x00")
        self.assertEqual(env, {"A": "1", "B": "two=2", "C": "line\nbreak"})
        text = records.env_text(env, "header")
        self.assertEqual(text.splitlines(), ["# header", "A=1", "B=two=2", "C=line\\nbreak"])


class PathsAndToolsTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="gpubench-paths-")

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_root_and_glob(self):
        write(os.path.join(self.dir, "sys/a/x"), "1\n")
        write(os.path.join(self.dir, "sys/a/y"), " 2 \n")
        with Env(T70_BENCH_ROOT=self.dir):
            self.assertTrue(paths.fake())
            self.assertEqual(paths.glob("/sys/a/*"), ["/sys/a/x", "/sys/a/y"])
            self.assertEqual(paths.read("/sys/a/y"), "2")
            self.assertEqual(paths.read("/sys/a/none", "d"), "d")
            with self.assertRaises(OSError):
                paths.write("/sys/a/none", "1")
            paths.write("/sys/a/x", "5")
            self.assertEqual(paths.read_raw("/sys/a/x"), "5\n")
        with self.assertRaises(ValueError):
            paths.root("relative")

    def test_rmtree_instance_on_a_fake_root(self):
        inst = os.path.join(self.dir, "sys/kernel/tracing/instances/t70pro-gpu-bench")
        write(os.path.join(inst, "events/mali/mali_job_slots_event/enable"), "0\n")
        with Env(T70_BENCH_ROOT=self.dir):
            paths.rmtree_instance("/sys/kernel/tracing/instances/t70pro-gpu-bench")
            self.assertFalse(os.path.exists(inst))
            with self.assertRaises(OSError):
                paths.rmtree_instance("/sys/kernel/tracing/instances/t70pro-gpu-bench")

    def test_run_limits_and_missing_programs(self):
        start = time.monotonic()
        rc, out = tools.run(["sh", "-c", "echo before; sleep 30"], timeout=0.5)
        self.assertEqual(rc, tools.TIMED_OUT)
        self.assertIn("before", out)
        self.assertLess(time.monotonic() - start, 10)
        rc, out = tools.run(["no-such-program-of-the-kit"], timeout=5)
        self.assertEqual(rc, tools.MISSING)
        rc, out = tools.run(["sh", "-c", "echo out; echo err >&2; exit 3"], timeout=5)
        self.assertEqual((rc, sorted(out.split())), (3, ["err", "out"]))

    def test_have(self):
        write(os.path.join(self.dir, "usr/libexec/t70pro/gpu-floor"), "#!/bin/sh\n")
        os.chmod(os.path.join(self.dir, "usr/libexec/t70pro/gpu-floor"), 0o755)
        with Env(T70_BENCH_ROOT=self.dir):
            self.assertTrue(tools.have("/usr/libexec/t70pro/gpu-floor"))
            self.assertFalse(tools.have("/usr/libexec/t70pro/none"))
        self.assertTrue(tools.have("sh"))


# The plan ------------------------------------------------------------------

class PlanTest(unittest.TestCase):
    def load_default(self):
        plan, text = planmod.load(os.path.join(SHARE, "plan.json"))
        return plan

    def test_default_plan_validates_and_spells_everything_out(self):
        plan = self.load_default()
        text = read(os.path.join(SHARE, "plan.json"))
        self.assertNotIn("same", text)
        self.assertEqual(plan["order"], ["H1", "K1", "H2"])
        self.assertEqual(set(plan["boots"]), {"H1", "K1", "H2", "KT"})
        self.assertEqual(plan["boots"]["KT"]["session"], "headless")
        for name, spec in plan["workloads"].items():
            self.assertIn("timeout_s", spec, name)
            self.assertIn("judged", spec, name)
        self.assertEqual(plan["workloads"]["vk-2240-equal"]["wsi"], "equal")
        self.assertTrue(plan["workloads"]["vk-2240-equal"]["judged"])
        self.assertEqual(plan["workloads"]["vk-sweep"]["scenes"], "vkmark-sweep")
        self.assertNotIn("size", plan["workloads"]["gl-drm"])
        self.assertEqual(plan["boots"]["K1"]["blocks"][0]["items"], plan["boots"]["H1"]["blocks"][0]["items"])
        self.assertEqual(plan["boots"]["K1"]["blocks"][1]["items"], plan["boots"]["H1"]["blocks"][2]["items"])
        self.assertEqual(len(plan["comparisons"]), 11)

    def test_default_plan_time_estimate(self):
        plan = self.load_default()
        totals = {b: planmod.estimate(plan, b)[1] for b in plan["order"]}
        self.assertAlmostEqual(totals["H1"] / 3600.0, 3.24, delta=0.15)
        self.assertAlmostEqual(totals["K1"] / 3600.0, 2.24, delta=0.15)
        self.assertAlmostEqual(totals["H2"] / 60.0, 79, delta=5)

    def test_expansion_is_warmups_then_round_robin(self):
        plan = stub_plan()
        keys = [s["key"] for s in planmod.expand(plan, "H1")]
        self.assertEqual(keys, [
            "H1/A/warmup/w1/r0", "H1/A/warmup/w2/r0",
            "H1/A/measure/w1/r1", "H1/A/measure/w2/r1", "H1/A/measure/w1/r2",
            "H1/B/warmup/w1/r0", "H1/B/measure/w1/r1"])

    def test_one_warmup_per_kind_binary_and_scene_list(self):
        plan = self.load_default()
        block = planmod.blocks(plan, "H1")[0]
        self.assertEqual([w["workload"] for w in block["warmups"]], ["gl-2240", "gl-2240-full", "vk-2240-shipped"])
        self.assertEqual(len(block["steps"]), 29)
        self.assertEqual([s["workload"] for s in block["steps"][:7]],
                         ["gl-2240", "gl-2240-full", "vk-2240-shipped", "vk-2240-equal", "gl-800",
                          "vk-800-shipped", "vk-800-equal"])
        self.assertEqual([s["workload"] for s in block["steps"][21:]],
                         ["gl-2240", "gl-2240-full", "vk-2240-shipped", "vk-2240-equal",
                          "gl-2240", "gl-2240-full", "vk-2240-shipped", "vk-2240-equal"])

    def test_skip_removes_workloads_and_empty_blocks(self):
        plan = self.load_default()
        out = planmod.skip(plan, ["gl-2240-full", "gl-800", "vk-2240-equal", "vk-800-equal"])
        h1 = out["boots"]["H1"]["blocks"]
        self.assertEqual([b["condition"] for b in h1], ["A", "AT", "B", "S700", "S390"])
        self.assertNotIn("gl-800", json.dumps(out["boots"]))
        self.assertIn("gl-800", out["workloads"])
        self.assertEqual(out["skipped"], ["gl-2240-full", "gl-800", "vk-2240-equal", "vk-800-equal"])
        planmod.validate(out)
        with self.assertRaises(planmod.PlanError) as err:
            planmod.skip(plan, ["no-such"])
        self.assertEqual(err.exception.code, 2)

    def assertRefused(self, plan, pattern):
        with self.assertRaises(planmod.PlanError) as err:
            planmod.validate(plan)
        self.assertRegex(err.exception.detail, pattern)
        self.assertEqual(err.exception.code, 3)

    def test_validation_refuses_what_the_plan_does_not_define(self):
        p = stub_plan()
        p["boots"]["H1"]["blocks"][0]["condition"] = "Z"
        self.assertRefused(p, "unknown condition")
        p = stub_plan()
        p["boots"]["H1"]["blocks"][0]["items"][0][0] = "nothing"
        self.assertRefused(p, "unknown workload")
        p = stub_plan()
        p["boots"]["H1"]["blocks"][0]["items"][0][1] = 0
        self.assertRefused(p, "at least 1")
        p = stub_plan()
        p["boots"]["H1"]["mode"] = "Q"
        self.assertRefused(p, "mode must be")
        p = stub_plan()
        p["conditions"]["A"]["gpu"]["mode"] = "fast"
        self.assertRefused(p, "gpu.mode")
        p = stub_plan()
        p["conditions"]["B"]["gpu"].pop("mhz")
        self.assertRefused(p, "gpu.mhz")
        p = stub_plan()
        p["conditions"]["A"]["k_profiling"] = 2
        self.assertRefused(p, "k_profiling")
        p = stub_plan()
        p["conditions"]["A"]["h_job_trace"] = True
        self.assertRefused(p, "h_job_trace")
        p = stub_plan()
        p["comparisons"][0]["bracket"]["second"] = ["K1", "A"]
        self.assertRefused(p, "not a boot of stack H")
        p = stub_plan()
        p["comparisons"][0]["bracket"]["second"] = ["H1", "A"]
        self.assertRefused(p, "one boot twice")
        p = stub_plan()
        p["order"] = ["H1", "H9"]
        self.assertRefused(p, "unknown boot")
        p = stub_plan()
        p["comparisons"].append({"name": "w", "kind": "within", "a": ["H1", "A", "w1"], "b": ["H1", "A", "zz"]})
        self.assertRefused(p, "unknown workload")
        with self.assertRaises(planmod.PlanError):
            planmod.validate(stub_plan(), kinds={"glmark2"})

    def test_input_injection_is_refused(self):
        self.assertRefused(stub_plan(input_injection=True), "input_injection is not available")
        p = stub_plan()
        p["workloads"]["w1"]["input_injection"] = True
        self.assertRefused(p, "input_injection is not available")
        planmod.validate(stub_plan(input_injection=False))

    def test_test_plans_validate(self):
        for name in ("plan-test.json", "plan-vm.json"):
            planmod.load(os.path.join(HERE, name))


# The launcher, on the fakes ----------------------------------------------------

class LauncherTest(unittest.TestCase):
    def setUp(self):
        self.gb = gbstub()
        self.root = make_stub_root(tempfile.mkdtemp(prefix="gpubench-launch-"))
        self.step = os.path.join(self.root, "step")
        os.makedirs(self.step)
        self.env = Env(T70_BENCH_ROOT=self.root, PATH=FAKEBIN + os.pathsep + os.environ.get("PATH", ""))
        self.env.__enter__()
        uid = os.getuid()
        self.mode = types.SimpleNamespace(stack="H", session="lomiri", boot_id="b", chip="MT6789",
                                          user=pwd.getpwuid(uid).pw_name, uid=uid, gid=os.getgid())

    def tearDown(self):
        kill_leftovers(self.root)
        self.env.__exit__()
        shutil.rmtree(self.root, ignore_errors=True)

    def command(self, script, timeout=10, context="session", env=None):
        from gbstub.workloads.base import Command
        return Command(argv=["sh", "-c", script], env=env or {"STEP_VAR": "on"}, timeout_s=timeout,
                       offscreen=True, context=context, preroll_start=r"^\[", timed_start=r"FrameTime: ")

    def test_the_program_waits_at_its_gate_with_its_clamp_and_environment(self):
        flag = os.path.join(self.root, "ran")
        script = ("touch %s; echo var=$STEP_VAR; printf '[pre] a:'; sleep 0.2; echo ' FrameTime: 1.000 ms'; "
                  "echo '[s] b: FPS: 9 FrameTime: 2.000 ms'" % flag)
        launched = self.gb.launcher.start(self.command(script), self.step, 7, 1, self.mode, uclamp_min=410)
        time.sleep(0.3)
        self.assertFalse(os.path.exists(flag), "the program ran before its gate opened")
        self.assertEqual(launched.uclamp_min, 410)
        self.assertEqual(launched.uclamp_readback, 410)
        self.assertEqual(launched.voids, [])
        self.assertEqual(launched.unit, "t70pro-gpu-bench-7-a1.service")
        self.assertIn("STEP_VAR=on", read(os.path.join(self.step, "env")))
        entries = {e["id"]: e for e in self.gb.state.entries()}
        self.assertEqual(entries["unit.7"]["kind"], "user_unit")
        events = []
        launched.go()
        out = launched.wait(lambda name: events.append((name, time.monotonic())))
        self.assertEqual(out, {"rc": 0, "timed_out": False, "signal": None})
        self.assertEqual([e[0] for e in events], ["preroll_start", "timed_start"])
        self.assertGreaterEqual(events[1][1] - events[0][1], 0.15)
        lines = read(os.path.join(self.step, "stdout.txt")).splitlines()
        times = read(os.path.join(self.step, "stdout.times")).splitlines()
        self.assertEqual(lines[0], "var=on")
        self.assertEqual(len(times), len(lines))
        self.assertTrue(all(re.match(r"^-?\d+\.\d{3}$", t) for t in times))
        self.assertGreaterEqual(float(times[1]), 0.15)
        self.assertEqual(read(os.path.join(self.step, "rc")), "0\n")
        self.assertNotIn("unit.7", {e["id"] for e in self.gb.state.entries()})
        self.assertFalse(os.path.exists(os.path.join(self.root, "run/t70pro/gpu-bench/gate.7")))

    def test_a_clamp_that_does_not_read_back_is_a_void(self):
        bin_dir = os.path.join(self.root, "bin")
        write(os.path.join(bin_dir, "uclampset"), "#!/bin/sh\necho 'sh (1) util_clamp: min: 0 max: 1024'\n")
        os.chmod(os.path.join(bin_dir, "uclampset"), 0o755)
        with Env(PATH=bin_dir + os.pathsep + os.environ["PATH"]):
            launched = self.gb.launcher.start(self.command("true"), self.step, 8, 1, self.mode, uclamp_min=410)
        launched.go()
        launched.wait()
        self.assertEqual([v["rule"] for v in launched.voids], ["uclamp_not_applied"])

    def test_a_hanging_program_is_cut_at_its_limit(self):
        launched = self.gb.launcher.Launched(self.command("echo started; sleep 600", timeout=1), self.step, 9, 1,
                                             self.mode, limit_extra_s=0.5).start(410)
        launched.go()
        start = time.monotonic()
        out = launched.wait()
        self.assertTrue(out["timed_out"])
        self.assertEqual(out["rc"], 124)
        self.assertLess(time.monotonic() - start, 8)
        self.assertIn("started", read(os.path.join(self.step, "stdout.txt")))
        self.assertIn("stop t70pro-gpu-bench-9-a1.service", read(os.path.join(self.root, "fake/systemctl.log")))

    def test_system_context_has_its_own_environment(self):
        launched = self.gb.launcher.start(self.command("echo xdg=$XDG_RUNTIME_DIR gbm=$GBM_BACKEND v=$STEP_VAR",
                                                       context="system"), self.step, 10, 1, self.mode)
        entry = {e["id"]: e for e in self.gb.state.entries()}["proc.10"]
        self.assertEqual(entry["kind"], "kill")
        launched.go()
        self.assertEqual(launched.wait()["rc"], 0)
        line = read(os.path.join(self.step, "stdout.txt")).strip()
        self.assertEqual(line, "xdg=%s gbm=dri v=on" % os.path.join(self.root, "run/t70pro/gpu-bench/xdg"))
        self.assertEqual(os.stat(os.path.join(self.root, "run/t70pro/gpu-bench/xdg")).st_mode & 0o777, 0o700)
        self.assertNotIn("proc.10", {e["id"] for e in self.gb.state.entries()})

    def test_display_hold(self):
        hold = self.gb.launcher.DisplayHold()
        self.assertEqual(hold.start(), [])
        self.assertTrue(hold.alive())
        self.assertEqual({e["id"] for e in self.gb.state.entries()}, {"display"})
        pid = hold.proc.pid
        hold.stop()
        self.assertEqual(self.gb.state.entries(), [])
        with self.assertRaises(ProcessLookupError):
            os.kill(pid, 0)

    def test_display_hold_without_the_program(self):
        with Env(PATH=os.path.join(self.root, "nothing")):
            hold = self.gb.launcher.DisplayHold()
            self.assertEqual(hold.start(), ["no_display_hold"])
            hold.stop()

    def test_little_cpus(self):
        self.assertEqual(self.gb.launcher.little_cpus(), {0, 1})


class TrendTest(unittest.TestCase):
    def setUp(self):
        self.gb = gbstub()
        self.root = make_stub_root(tempfile.mkdtemp(prefix="gpubench-trend-"), stack="K")
        self.env = Env(T70_BENCH_ROOT=self.root)
        self.env.__enter__()
        self.mode = types.SimpleNamespace(stack="K")
        self.plan = planmod.load(os.path.join(SHARE, "plan.json"))[0]

    def tearDown(self):
        self.env.__exit__()
        shutil.rmtree(self.root, ignore_errors=True)

    def test_kms_card_is_the_one_panfrost_does_not_drive(self):
        for card, driver in (("card0", "panfrost"), ("card1", "mediatek-drm"), ("card1-DSI-1", "x")):
            d = os.path.join(self.root, "sys/class/drm", card, "device")
            os.makedirs(d)
            os.symlink("../../../bus/platform/drivers/" + driver, os.path.join(d, "driver"))
        self.assertEqual(self.gb.trend.kms_card(), "/dev/dri/card1")
        cmd = self.gb.trend.Kmscube().command({"frames": 600}, "/x", self.mode, self.plan)
        self.assertEqual(cmd.argv, ["kmscube", "-D", "/dev/dri/card1", "-c", "600"])
        self.assertEqual(cmd.context, "system")

    def test_kmscube_value_carries_the_rounding_of_its_seconds(self):
        step = os.path.join(self.root, "s")
        write(os.path.join(step, "stdout.txt"),
              '  renderer: "Mali-G57 MC2 (Panfrost)"\nRendered 600 frames in 10.000 sec (60.000 fps)\n')
        parsed = self.gb.trend.Kmscube().parse({"frames": 600}, step, self.mode, self.plan)
        self.assertTrue(parsed.ok)
        scene = parsed.scenes[0]
        self.assertAlmostEqual(scene["fps_lo"], 600 / 10.0005)
        self.assertAlmostEqual(scene["fps_hi"], 600 / 9.9995)
        self.assertEqual(parsed.voids, [])
        self.assertTrue(parsed.surface["vsync"])

    def test_kmscube_on_llvmpipe_is_void(self):
        step = os.path.join(self.root, "s")
        write(os.path.join(step, "stdout.txt"),
              '  renderer: "llvmpipe (LLVM 19.1.7, 128 bits)"\nRendered 60 frames in 1.000000 sec (60.0 fps)\n')
        parsed = self.gb.trend.Kmscube().parse({"frames": 60}, step, self.mode, self.plan)
        self.assertEqual([v["rule"] for v in parsed.voids], ["software_renderer"])

    def test_vkcube_value_is_frames_over_wall_time(self):
        step = os.path.join(self.root, "s")
        write(os.path.join(step, "stdout.txt"), "Selected GPU 0: Mali-G57 MC2, type: IntegratedGpu\n")
        write(os.path.join(step, "launch.json"), json.dumps({"t": {"wall_s": 5.0}, "exit": {"rc": 0}}))
        parsed = self.gb.trend.Vkcube().parse({"frames": 300}, step, self.mode, self.plan)
        self.assertTrue(parsed.ok)
        self.assertAlmostEqual(parsed.scenes[0]["fps_lo"], 300 / 5.0005)
        self.assertEqual(parsed.renderer["device"], "Mali-G57 MC2")
        self.assertEqual(parsed.voids, [])


# Whole rounds on stand-ins ------------------------------------------------------

class RoundBase(unittest.TestCase):
    """A log directory, fake roots and the entry point run on the stand-in library."""

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="gpubench-round-")
        self.log = os.path.join(self.dir, "log")
        self.share = os.path.join(self.dir, "share")
        os.makedirs(self.share)
        self.roots = []

    def tearDown(self):
        for root in self.roots:
            kill_leftovers(root)
        shutil.rmtree(self.dir, ignore_errors=True)

    def root(self, name, stack="H", boot_id=None, session="lomiri", scenario=None):
        root = make_stub_root(os.path.join(self.dir, name), stack=stack,
                              boot_id=boot_id or "%08x-0000-0000-0000-000000000000" % (len(self.roots) + 1),
                              session=session)
        if scenario:
            write(os.path.join(root, "fake/stub.json"), json.dumps(scenario))
        self.roots.append(root)
        return root

    def set_plan(self, plan):
        write(os.path.join(self.share, "plan.json"), json.dumps(plan))

    def env(self, root, lib=None):
        env = dict(os.environ)
        env.update({"T70_BENCH_ROOT": root, "T70_BENCH_LOG": self.log, "T70_BENCH_SHARE": self.share,
                    "T70_BENCH_LIB": lib or stub_dir(), "PYTHONDONTWRITEBYTECODE": "1",
                    "PATH": FAKEBIN + os.pathsep + env.get("PATH", "")})
        env.pop("T70_BENCH_STACK", None)
        return env

    def run_kit(self, root, *args, lib=None, timeout=120):
        proc = subprocess.run([sys.executable, "-B", ENTRY] + list(args), env=self.env(root, lib),
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=timeout)
        return proc.returncode, proc.stdout.decode("utf-8", "replace")

    def round_dir(self):
        return os.path.join(self.log, read(os.path.join(self.log, "current")).strip())

    def results(self, boot=None):
        out = {}
        rdir = self.round_dir()
        for bdir in sorted(os.listdir(rdir)):
            full = os.path.join(rdir, bdir)
            if not os.path.isdir(full):
                continue
            for step in sorted(os.listdir(full)):
                res = records.read_json(os.path.join(full, step, "result.json"))
                if isinstance(res, dict) and res.get("key") and (boot is None or res.get("boot") == boot):
                    out.setdefault(res["key"], []).append(res)
        return out

    def valid_keys(self, boot=None):
        return sorted(k for k, rs in self.results(boot).items()
                      if "/measure/" in k and any(r["status"] == "valid" for r in rs))

    def progress(self, boot_dir_glob="*"):
        lines = []
        rdir = self.round_dir()
        for bdir in sorted(os.listdir(rdir)):
            path = os.path.join(rdir, bdir, "PROGRESS")
            if os.path.exists(path):
                lines.extend(records.read_jsonl(path))
        return lines

    def round_events(self):
        return records.read_jsonl(os.path.join(self.round_dir(), "ROUND"))

    def assertPutBack(self, root):
        self.assertEqual(read(os.path.join(root, "sys/stub/pin")), "free\n")
        state = records.read_json(os.path.join(root, "run/t70pro/gpu-bench/applied.json"))
        self.assertEqual((state or {}).get("entries", []), [])
        pids_dir = os.path.join(root, "fake/unit-pids")
        for name in os.listdir(pids_dir) if os.path.isdir(pids_dir) else []:
            pid = int(read(os.path.join(pids_dir, name)).strip())
            deadline = time.monotonic() + 3
            while alive(pid) and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertFalse(alive(pid), "%s (pid %d) still runs" % (name, pid))


H1_KEYS = ["H1/A/measure/w1/r1", "H1/A/measure/w1/r2", "H1/A/measure/w2/r1", "H1/B/measure/w1/r1"]


class RoundTest(RoundBase):
    def test_a_whole_round_on_three_boots(self):
        self.set_plan(stub_plan())
        h1 = self.root("h1", "H")
        rc, out = self.run_kit(h1, "run", "--new-round")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.valid_keys("H1"), H1_KEYS)
        self.assertPutBack(h1)
        rc, out = self.run_kit(h1, "run")
        self.assertEqual(rc, 3, out)
        self.assertIn("needs stack K", out)
        k1 = self.root("k1", "K")
        rc, out = self.run_kit(k1, "run")
        self.assertEqual(rc, 0, out)
        h2 = self.root("h2", "H")
        rc, out = self.run_kit(h2, "run")
        self.assertEqual(rc, 0, out)
        self.assertPutBack(h2)
        rc, out = self.run_kit(h2, "run")
        self.assertEqual(rc, 3, out)
        self.assertIn("every boot of round", out)
        self.assertTrue(os.path.exists(os.path.join(self.round_dir(), "REPORT.txt")))
        self.assertEqual(read(os.path.join(self.round_dir(), "REPORT.txt")), "valid 6\n")
        events = self.round_events()
        self.assertEqual([e["event"] for e in events if e["event"] in ("boot-start", "boot-done")],
                         ["boot-start", "boot-done"] * 3)
        temps = [e for e in events if e["event"] == "start-temps"]
        self.assertEqual([t.get("reference") for t in temps], [None, "H1", "H1"])
        self.assertEqual(read(os.path.join(self.round_dir(), "plan.sha256")).split()[0],
                         planmod.sha256(read(os.path.join(self.round_dir(), "plan.json"))))
        rdir = self.round_dir()
        h1dir = [d for d in os.listdir(rdir) if d.startswith("h-00000001")][0]
        self.assertTrue(os.path.exists(os.path.join(rdir, h1dir, "000-inventory/result.json")))
        inv = records.read_json(os.path.join(rdir, h1dir, "000-inventory/result.json"))
        self.assertEqual(inv["probes"][0]["name"], "stub-probe")
        self.assertEqual(inv["errors"], [])
        res = self.results("H1")["H1/A/measure/w1/r1"][0]
        self.assertEqual(res["launcher"]["uclamp_readback"], 410)
        self.assertEqual(res["evidence"]["marks"], ["go", "preroll_start", "timed_start"])
        self.assertEqual(res["applied"]["condition"], "A")
        self.assertEqual(res["dir"], os.path.basename(res["dir"]))
        self.assertRegex(res["dir"], r"^\d{3}-A-w1-r1-a1$")
        for name in ("cmd", "env", "benchmarks.txt", "stdout.txt", "stdout.times", "sampler.csv", "rc"):
            self.assertTrue(os.path.exists(os.path.join(rdir, h1dir, res["dir"], name)), name)
        for path, dirs, files in os.walk(rdir):
            for d in dirs:
                self.assertEqual(os.stat(os.path.join(path, d)).st_mode & 0o777, 0o755)
            for f in files:
                want = 0o600 if f in ("env", "session-environment.txt", "lomiri-environment.txt", "kernel.log") else 0o644
                self.assertEqual(os.stat(os.path.join(path, f)).st_mode & 0o777, want, f)
        kmsg = read(os.path.join(h1, "dev/kmsg"))
        self.assertIn("t70pro-gpu-bench: start %s/%s" % (h1dir, res["dir"]), kmsg)

    def test_progress_lines_pair_every_start(self):
        self.set_plan(stub_plan())
        rc, out = self.run_kit(self.root("h1"), "run", "--new-round")
        self.assertEqual(rc, 0, out)
        starts = [(e["dir"], e["attempt"]) for e in self.progress() if e["event"] == "start"]
        ends = [(e["dir"], e["attempt"]) for e in self.progress() if e["event"] == "end"]
        self.assertEqual(starts, ends)
        events = [e["event"] for e in self.progress()]
        self.assertEqual(events[:3], ["preflight", "inventory", "condition"])
        self.assertEqual(events.count("released"), 2)

    def test_skip_and_plan_only_with_a_new_round(self):
        self.set_plan(stub_plan())
        h1 = self.root("h1")
        rc, out = self.run_kit(h1, "run", "--new-round", "--skip", "w2")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.valid_keys("H1"), ["H1/A/measure/w1/r1", "H1/A/measure/w1/r2", "H1/B/measure/w1/r1"])
        rc, out = self.run_kit(self.root("k1", "K"), "run", "--skip", "w1")
        self.assertEqual(rc, 2, out)
        rc, out = self.run_kit(h1, "run", "--new-round", "--skip", "zz")
        self.assertEqual(rc, 2, out)

    def test_resume_needs_a_round_and_plan_names_must_exist(self):
        self.set_plan(stub_plan())
        rc, out = self.run_kit(self.root("h1"), "resume")
        self.assertEqual(rc, 3, out)
        bad = stub_plan()
        bad["workloads"]["w1"]["kind"] = "nothing"
        self.set_plan(bad)
        rc, out = self.run_kit(self.root("h1b"), "run", "--new-round")
        self.assertEqual(rc, 3, out)
        self.assertIn("kind nothing", out)

    def test_a_second_plan_boot_needs_its_own_boot_of_the_tablet(self):
        plan = stub_plan(order=["H1", "H2"])
        plan["comparisons"] = []
        self.set_plan(plan)
        h1 = self.root("h1", boot_id="aaaaaaaa-0000-0000-0000-000000000000")
        self.assertEqual(self.run_kit(h1, "run", "--new-round")[0], 0)
        rc, out = self.run_kit(h1, "run")
        self.assertEqual(rc, 3, out)
        self.assertIn("a boot of the tablet of its own", out)

    def test_preflight_failure_is_exit_4_unless_forced(self):
        self.set_plan(stub_plan())
        fails = {"preflight": [{"level": "fail", "code": "battery_low", "detail": "60 %"},
                               {"level": "warn", "code": "no_job_trace", "detail": "x"}]}
        h1 = self.root("h1", scenario=fails)
        rc, out = self.run_kit(h1, "run", "--new-round")
        self.assertEqual(rc, 4, out)
        self.assertIn("preflight fail battery_low", out)
        self.assertEqual(self.valid_keys(), [])
        self.assertEqual(self.round_events()[-1]["event"], "boot-interrupted")
        self.assertPutBack(h1)
        rc, out = self.run_kit(h1, "run", "--force")
        self.assertEqual(rc, 0, out)
        pre = [e for e in self.progress() if e["event"] == "preflight"]
        self.assertEqual([p["forced"] for p in pre], [False, True])

    def test_safe_point_in_preflight_is_exit_5(self):
        self.set_plan(stub_plan())
        h1 = self.root("h1", scenario={"preflight": [{"level": "fail", "code": "safe_point", "detail": "x"}]})
        rc, out = self.run_kit(h1, "run", "--new-round")
        self.assertEqual(rc, 5, out)
        self.assertEqual(self.round_events()[-1]["event"], "boot-unusable")

    def test_gates_that_stop_the_boot_are_exit_5_and_resumable(self):
        self.set_plan(stub_plan())
        h1 = self.root("h1", scenario={"gate_fail": 1, "gate_stop_boot": True})
        rc, out = self.run_kit(h1, "run", "--new-round")
        self.assertEqual(rc, 5, out)
        self.assertEqual(self.round_events()[-1]["event"], "boot-unusable")
        self.assertPutBack(h1)
        rc, out = self.run_kit(h1, "run")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.valid_keys("H1"), H1_KEYS)
        skips = [e for e in self.progress() if e["event"] == "skip"]
        self.assertEqual(skips[0]["code"], "idle")

    def test_closed_gates_are_attempts(self):
        self.set_plan(stub_plan())
        rc, out = self.run_kit(self.root("h1", scenario={"gate_fail": 2}), "run", "--new-round")
        self.assertEqual(rc, 0, out)
        skips = [e for e in self.progress() if e["event"] == "skip"]
        self.assertEqual([(s["key"], s["attempt"]) for s in skips],
                         [("H1/A/warmup/w1/r0", 1), ("H1/A/warmup/w1/r0", 2)])
        self.assertEqual(self.results()["H1/A/warmup/w1/r0"][0]["attempt"], 3)

    def test_a_hanging_program_is_given_up_after_attempts_max(self):
        plan = stub_plan()
        plan["boots"]["H1"]["blocks"] = [{"condition": "A", "items": [["hang", 1], ["w1", 1]]}]
        self.set_plan(plan)
        h1 = self.root("h1")
        start = time.monotonic()
        rc, out = self.run_kit(h1, "run", "--new-round", "--boot", "H1")
        self.assertEqual(rc, 0, out)
        hang = self.results()["H1/A/measure/hang/r1"]
        self.assertEqual([(r["attempt"], r["status"], r["exit"]["rc"], r["exit"]["timed_out"]) for r in hang],
                         [(1, "failed", 124, True), (2, "failed", 124, True), (3, "failed", 124, True)])
        self.assertEqual(self.valid_keys(), ["H1/A/measure/w1/r1"])
        done = [e for e in self.round_events() if e["event"] == "boot-done"][0]
        self.assertEqual(done["given_up"], ["H1/A/measure/hang/r1"])
        self.assertLess(time.monotonic() - start, 60)
        self.assertPutBack(h1)

    def test_voids_are_retried_and_kept(self):
        self.set_plan(stub_plan())
        h1 = self.root("h1", scenario={"voids": [{"dir": "-A-w2-r1-a[12]$", "rule": "background_load"}]})
        rc, out = self.run_kit(h1, "run", "--new-round")
        self.assertEqual(rc, 0, out)
        w2 = self.results()["H1/A/measure/w2/r1"]
        self.assertEqual([r["status"] for r in w2], ["void", "void", "valid"])
        self.assertEqual(w2[0]["voids"][0]["rule"], "background_load")
        self.assertEqual(w2[0]["voids"][0]["source"], "conditions")

    def test_a_warmup_that_loses_the_clock_tries_the_next_method(self):
        self.set_plan(stub_plan())
        h1 = self.root("h1", scenario={"voids": [{"dir": "-B-w1-w-a1$", "rule": "clock_not_held"}],
                                       "methods": ["ged"]})
        rc, out = self.run_kit(h1, "run", "--new-round")
        self.assertEqual(rc, 0, out)
        warm = self.results()["H1/B/warmup/w1/r0"]
        self.assertEqual([r["status"] for r in warm], ["void", "valid"])
        self.assertEqual(warm[1]["applied"]["gpu"]["method"], "ged")
        cond = [e for e in self.progress() if e["event"] == "condition" and "next_method" in e]
        self.assertEqual(cond[0]["next_method"], "ged")

    def test_a_condition_that_cannot_be_applied_is_exit_5_and_counts_once(self):
        self.set_plan(stub_plan())
        h1 = self.root("h1", scenario={"prepare_fail": {"B": "thermal_guard"}})
        rc, out = self.run_kit(h1, "run", "--new-round")
        self.assertEqual(rc, 5, out)
        self.assertIn("B: thermal_guard", out)
        self.assertEqual(self.valid_keys(), H1_KEYS[:3])
        skips = [e for e in self.progress() if e["event"] == "skip"]
        self.assertEqual([(s["key"], s["code"]) for s in skips], [("H1/B/measure/w1/r1", "thermal_guard")])
        write(os.path.join(h1, "fake/stub.json"), "{}")
        rc, out = self.run_kit(h1, "run")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.valid_keys(), H1_KEYS)
        self.assertPutBack(h1)

    def test_a_stopped_block_is_tried_again_after_the_others(self):
        self.set_plan(stub_plan())
        h1 = self.root("h1", scenario={"voids": [{"dir": "-A-w1-r1-a1$", "rule": "over_temperature",
                                                  "stop_block": True}]})
        rc, out = self.run_kit(h1, "run", "--new-round")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.valid_keys(), H1_KEYS)
        conds = [(e["condition"], bool(e.get("skipped"))) for e in self.progress() if e["event"] == "condition"]
        self.assertEqual(conds, [("A", False), ("A", True), ("B", False), ("A", False)])
        self.assertPutBack(h1)

    def test_a_setting_that_is_not_put_back_is_exit_7(self):
        self.set_plan(stub_plan())
        h1 = self.root("h1", scenario={"release_fail": True})
        rc, out = self.run_kit(h1, "run", "--new-round")
        self.assertEqual(rc, 7, out)
        self.assertIn("not put back: pin /sys/stub/pin", out)
        released = [e for e in self.progress() if e["event"] == "released"]
        self.assertEqual(released[0]["not_restored"][0]["id"], "pin")

    def test_a_signal_stops_the_program_and_puts_everything_back(self):
        plan = stub_plan()
        plan["boots"]["H1"]["blocks"] = [{"condition": "B", "items": [["hang", 1]]}]
        plan["workloads"]["hang"]["timeout_s"] = 60
        self.set_plan(plan)
        h1 = self.root("h1")
        proc = subprocess.Popen([sys.executable, "-B", ENTRY, "run", "--new-round"], env=self.env(h1),
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            if os.path.exists(os.path.join(self.log, "current")) and \
                    any(e["event"] == "start" for e in self.progress()):
                break
            time.sleep(0.05)
        time.sleep(0.3)
        self.assertEqual(read(os.path.join(h1, "sys/stub/pin")), "921\n")
        proc.send_signal(signal.SIGTERM)
        out = proc.communicate(timeout=60)[0].decode()
        self.assertEqual(proc.returncode, 6, out)
        events = [e["event"] for e in self.progress()]
        self.assertEqual(events[-2:], ["interrupted", "released"])
        self.assertEqual(self.round_events()[-1]["event"], "boot-interrupted")
        self.assertPutBack(h1)
        rc, out = self.run_kit(h1, "status")
        self.assertEqual(rc, 0, out)
        self.assertIn("applied settings: none", out)
        self.assertIn("running: no", out)

    def test_restore_after_a_kill(self):
        plan = stub_plan()
        plan["boots"]["H1"]["blocks"] = [{"condition": "B", "items": [["hang", 1]]}]
        plan["workloads"]["hang"]["timeout_s"] = 60
        self.set_plan(plan)
        h1 = self.root("h1")
        proc = subprocess.Popen([sys.executable, "-B", ENTRY, "run", "--new-round"], env=self.env(h1),
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            if os.path.exists(os.path.join(self.log, "current")) and \
                    any(e["event"] == "start" for e in self.progress()):
                break
            time.sleep(0.05)
        time.sleep(0.3)
        proc.kill()
        proc.wait()
        state = records.read_json(os.path.join(h1, "run/t70pro/gpu-bench/applied.json"))
        self.assertEqual(sorted(e["kind"] for e in state["entries"]), ["kill", "user_unit", "write"])
        rc, out = self.run_kit(h1, "restore")
        self.assertEqual(rc, 0, out)
        self.assertPutBack(h1)

    def test_plan_and_status_change_nothing(self):
        self.set_plan(stub_plan())
        h1 = self.root("h1")
        rc, out = self.run_kit(h1, "plan")
        self.assertEqual(rc, 0, out)
        self.assertIn("H1/A/measure/w2/r1", out)
        self.assertFalse(os.path.exists(self.log))
        rc, out = self.run_kit(h1, "status")
        self.assertEqual(rc, 0, out)
        self.assertIn("no current round", out)
        self.assertFalse(os.path.exists(self.log))

    def test_the_trend_round(self):
        plan = stub_plan()
        plan["boots"]["KT"] = {"mode": "K", "session": "headless",
                               "blocks": [{"condition": "A", "items": [["w2", 1]]}]}
        self.set_plan(plan)
        kt = self.root("kt", "K", session="headless")
        for _ in range(2):
            rc, out = self.run_kit(kt, "trend")
            self.assertEqual(rc, 0, out)
        tdir = os.path.join(self.log, "trend")
        self.assertEqual(sorted(d for d in os.listdir(tdir) if os.path.isdir(os.path.join(tdir, d))),
                         ["k-00000001", "k-00000001r2"])
        self.assertFalse(os.path.exists(os.path.join(self.log, "current")))
        self.assertIn("trend runs", out)
        rc, out = self.run_kit(self.root("k-session", "K"), "trend")
        self.assertEqual(rc, 3, out)

    def test_inventory_alone(self):
        self.set_plan(stub_plan())
        h1 = self.root("h1")
        out_dir = os.path.join(self.dir, "inventory")
        rc, out = self.run_kit(h1, "inventory", out_dir)
        self.assertEqual(rc, 0, out)
        inv = records.read_json(os.path.join(out_dir, "result.json"))
        self.assertEqual((inv["stack"], inv["session"]), ("H", "lomiri"))
        self.assertEqual(inv["errors"], [])
        for name in ("proc-version.txt", "os-release.txt", "meminfo.txt", "packages.txt",
                     "session-environment.txt", "eglinfo.txt", "vulkaninfo.txt", "wayland-info.txt",
                     "stub-probe.txt", "describe.json", "plan.json"):
            self.assertIn(name, inv["files"])
            self.assertTrue(os.path.exists(os.path.join(out_dir, name)), name)
        self.assertEqual(inv["packages"]["vkmark"], "0.0-test1")
        self.assertNotIn("cmdline", " ".join(os.listdir(out_dir)))
        self.assertPutBack(h1)
        rc, out = self.run_kit(h1, "inventory", out_dir)
        self.assertEqual(rc, 2, out)

    def test_restore_while_a_run_holds_the_lock(self):
        self.set_plan(stub_plan())
        h1 = self.root("h1")
        lock = os.path.join(h1, "run/t70pro/gpu-bench/lock")
        os.makedirs(os.path.dirname(lock), exist_ok=True)
        holder = subprocess.Popen([sys.executable, "-c", "import fcntl, sys, time; f = open(sys.argv[1], 'w'); "
                                   "fcntl.flock(f, fcntl.LOCK_EX); print('held', flush=True); time.sleep(30)", lock],
                                  stdout=subprocess.PIPE)
        try:
            holder.stdout.readline()
            rc, out = self.run_kit(h1, "restore")
            self.assertEqual(rc, 4, out)
            rc, out = self.run_kit(h1, "run", "--new-round")
            self.assertEqual(rc, 4, out)
            rc, out = self.run_kit(h1, "status")
            self.assertIn("running: yes", out)
        finally:
            holder.kill()
            holder.wait()
            holder.stdout.close()

    def test_compare_exit_verdict(self):
        self.set_plan(stub_plan())
        h1 = self.root("h1")
        self.assertEqual(self.run_kit(h1, "run", "--new-round")[0], 0)
        rc, out = self.run_kit(h1, "compare", "--exit-verdict")
        self.assertEqual(rc, 0, out)
        rc, out = self.run_kit(h1, "compare", os.path.join(self.dir, "nothing"))
        self.assertNotEqual(rc, 0)


class KillResumeTest(RoundBase):
    """The runner killed at every PROGRESS line of a boot, then resumed."""

    def run_until(self, root, lines):
        proc = subprocess.Popen([sys.executable, "-B", ENTRY, "run"], env=self.env(root),
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        progress = None
        try:
            while proc.poll() is None:
                if progress is None and os.path.exists(os.path.join(self.log, "current")):
                    rdir = self.round_dir()
                    found = [os.path.join(rdir, d, "PROGRESS") for d in os.listdir(rdir)
                             if os.path.exists(os.path.join(rdir, d, "PROGRESS"))]
                    progress = found[0] if found else None
                if progress and len(records.read_jsonl(progress)) >= lines:
                    proc.kill()
                    break
                time.sleep(0.002)
        finally:
            proc.wait()
        return proc.returncode

    def test_kill_at_every_line_and_resume(self):
        plan = stub_plan()
        plan["boots"]["H1"]["blocks"] = [{"condition": "A", "items": [["w1", 2], ["w2", 1]]},
                                         {"condition": "B", "items": [["w1", 1]]}]
        self.set_plan(plan)
        clean = self.root("clean")
        rc, out = self.run_kit(clean, "run", "--new-round")
        self.assertEqual(rc, 0, out)
        expected = self.valid_keys("H1")
        total = len(self.progress())
        self.assertEqual(expected, H1_KEYS)
        shutil.rmtree(self.log)
        for n in range(1, total + 1):
            with self.subTest(line=n):
                shutil.rmtree(self.log, ignore_errors=True)
                root = self.root("kill%d" % n)
                if self.run_until(root, n) == 0:
                    continue
                if any(e["event"] == "boot-done" for e in self.round_events()):
                    # Killed after the boot's last record: what is left is
                    # putting the settings back, which the next start does.
                    rc, out = self.run_kit(root, "restore")
                else:
                    rc, out = self.run_kit(root, "run")
                self.assertEqual(rc, 0, out)
                self.assertEqual(self.valid_keys("H1"), expected)
                self.assertPutBack(root)
                lines = self.progress()
                starts = {(e["dir"], e["attempt"]) for e in lines if e["event"] == "start"}
                closed = {(e["dir"], e["attempt"]) for e in lines if e["event"] in ("end", "interrupted")}
                self.assertEqual(starts, closed)


# End to end, with every part of the kit ------------------------------------------

REAL_FILES = ("modes.py", "gpuclock.py", "floors.py", "jobtrace.py", "state.py", "sampler.py", "kmsg.py",
              "gates.py", "conditions.py", "workloads/__init__.py", "workloads/base.py", "workloads/glmark2.py",
              "workloads/vkmark.py", "stats.py", "compare.py", "report.py")


def _real_kit_missing():
    missing = [f for f in REAL_FILES if not os.path.exists(os.path.join(LIB, "gpubench", f))]
    for f in ("fakeroot.py", "fakebin/glmark2-es2-wayland", "fakebin/vkmark"):
        if not os.path.exists(os.path.join(HERE, f)):
            missing.append(f)
    return missing


@unittest.skipIf(_real_kit_missing(), "the conditions' or steps' files are not all there")
class EndToEndTest(RoundBase):
    WATCHED = ("/proc/gpufreqv2/fix_target_opp_index", "/sys/kernel/ged/hal/custom_boost_gpu_freq",
               "/sys/kernel/ged/hal/custom_upbound_gpu_freq", "/sys/class/devfreq/13000000.gpu/min_freq",
               "/sys/class/devfreq/13000000.gpu/max_freq", "/sys/bus/platform/devices/13000000.gpu/profiling",
               "/sys/class/devfreq/mtk-dvfsrc-devfreq/userspace/set_freq")

    def setUp(self):
        super().setUp()
        sys.path.insert(0, HERE)
        import fakeroot
        self.fakeroot = fakeroot
        self.kernels = []
        self.set_plan(json.loads(read(os.path.join(HERE, "plan-test.json"))))
        shutil.copytree(os.path.join(SHARE, "scenes"), os.path.join(self.share, "scenes"))

    def tearDown(self):
        for k in self.kernels:
            k.terminate()
            try:
                k.wait(timeout=10)
            except subprocess.TimeoutExpired:
                k.kill()
        super().tearDown()

    def real_root(self, name, stack, boot_id, session="lomiri"):
        root = os.path.join(self.dir, name)
        self.fakeroot.make(root, stack, session=session)
        write(os.path.join(root, "proc/sys/kernel/random/boot_id"), boot_id + "\n")
        self.roots.append(root)
        k = subprocess.Popen([sys.executable, "-B", os.path.join(HERE, "fakeroot.py"), "serve", root],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.kernels.append(k)
        time.sleep(0.2)
        return root

    def snapshot(self, root):
        """The settings the kit changes. The DRAM request reads "undefined" until
        a value is written and 0 after the kit put "no request" back."""
        out = {}
        policies = sorted(glob.glob(root + "/sys/devices/system/cpu/cpufreq/policy*/scaling_min_freq"))
        for path in self.WATCHED + tuple(p[len(root):] for p in policies):
            try:
                out[path] = read(root + path)
            except OSError:
                out[path] = None
            if path.endswith("/set_freq") and out[path] == "undefined\n":
                out[path] = "0\n"
        return out

    def run_real(self, root, *args):
        return self.run_kit(root, *args, lib=LIB, timeout=900)

    def test_round_h1_k1_h2_ends_in_a_report(self):
        h1 = self.real_root("h1", "H", "a1a1a1a1-0000-0000-0000-000000000001")
        before = self.snapshot(h1)
        rc, out = self.run_real(h1, "run", "--new-round")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.snapshot(h1), before)
        k1 = self.real_root("k1", "K", "b2b2b2b2-0000-0000-0000-000000000002")
        before = self.snapshot(k1)
        rc, out = self.run_real(k1, "run")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.snapshot(k1), before)
        h2 = self.real_root("h2", "H", "c3c3c3c3-0000-0000-0000-000000000003")
        rc, out = self.run_real(h2, "run")
        self.assertEqual(rc, 0, out)
        report = os.path.join(self.round_dir(), "REPORT.txt")
        self.assertTrue(os.path.exists(report), out)
        self.assertTrue(self.valid_keys("H1"))
        self.assertTrue(self.valid_keys("K1"))

    def test_kill_during_a_step_and_resume(self):
        h1 = self.real_root("h1", "H", "d4d4d4d4-0000-0000-0000-000000000004")
        before = self.snapshot(h1)
        proc = subprocess.Popen([sys.executable, "-B", ENTRY, "run", "--new-round"], env=self.env(h1, LIB),
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        deadline = time.monotonic() + 300
        while time.monotonic() < deadline and proc.poll() is None:
            if os.path.exists(os.path.join(self.log, "current")) and \
                    any(e["event"] == "start" and "/B/measure/" in e.get("key", "") for e in self.progress()):
                proc.kill()
                break
            time.sleep(0.05)
        proc.wait()
        rc, out = self.run_real(h1, "run")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.snapshot(h1), before)

    def test_trend_on_a_headless_k_boot(self):
        kt = self.real_root("kt", "K", "e5e5e5e5-0000-0000-0000-000000000005", session="headless")
        for card, driver in (("card0", "panfrost"), ("card1", "mediatek-drm")):
            d = os.path.join(kt, "sys/class/drm", card, "device")
            if not os.path.exists(os.path.join(d, "driver")):
                os.makedirs(d, exist_ok=True)
                os.symlink("../../../bus/platform/drivers/" + driver, os.path.join(d, "driver"))
        rc, out = self.run_real(kt, "trend")
        self.assertEqual(rc, 0, out)
        self.assertIn("kmscube valid", out)


class RunnerFixesTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="gpubench-fixes-")

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def _base_plan(self):
        return {
            "schema": 1,
            "stats": {"min_valid": 3, "require_h_top": True},
            "sampler": {"period_s": 1.0, "sync_s": 5.0, "units_every_s": 10},
            "void_rules": {"release_temp_c": 85},
            "gates": {"idle_window_s": 15, "idle_wait_max_s": 120},
            "conditions": {
                "A": {"gpu": {"mode": "as_is"}, "k_profiling": 1, "h_job_trace": 1},
                "AT": {"gpu": {"mode": "top"}, "k_profiling": 1, "h_job_trace": 1},
            },
            "workloads": {
                "gl": {"kind": "stubmark", "timeout_s": 60, "judged": True},
            },
            "order": ["H1", "K1", "H2"],
            "boots": {
                "H1": {"mode": "H", "blocks": [
                    {"condition": "A", "items": [["gl", 3]]},
                    {"condition": "AT", "items": [["gl", 3]]},
                ]},
                "K1": {"mode": "K", "blocks": [{"condition": "A", "items": [["gl", 3]]}]},
                "H2": {"mode": "H", "blocks": [
                    {"condition": "A", "items": [["gl", 3]]},
                    {"condition": "AT", "items": [["gl", 3]]},
                ]},
            },
            "comparisons": [
                {"name": "as-shipped", "kind": "cross", "role": "verdict",
                 "h": ["H1", "A"], "k": ["K1", "A"], "bracket": {"first": ["H1", "A"], "second": ["H2", "A"]}},
                {"name": "as-shipped-top", "kind": "cross", "role": "verdict",
                 "h": ["H1", "AT"], "k": ["K1", "A"], "bracket": {"first": ["H1", "AT"], "second": ["H2", "AT"]}},
            ],
        }

    def test_plan_validation_bounds_and_coverage(self):
        planmod.validate(self._base_plan())
        # Sampler period 0 refused.
        p = self._base_plan()
        p["sampler"]["period_s"] = 0
        with self.assertRaises(planmod.PlanError):
            planmod.validate(p)
        # Unsafe release_temp_c refused.
        p = self._base_plan()
        p["void_rules"]["release_temp_c"] = 150
        with self.assertRaises(planmod.PlanError):
            planmod.validate(p)
        # Path-traversal condition name refused.
        p = self._base_plan()
        p["conditions"]["../evil"] = p["conditions"]["A"]
        with self.assertRaises(planmod.PlanError):
            planmod.validate(p)
        # Judged workload missing from as-shipped-top refused.
        p = self._base_plan()
        p["boots"]["H1"]["blocks"][1]["items"] = []
        with self.assertRaises(planmod.PlanError):
            planmod.validate(p)
        # Judged workload missing from bracket refused.
        p = self._base_plan()
        p["boots"]["H2"]["blocks"][0]["items"] = [["gl", 2]]
        with self.assertRaises(planmod.PlanError):
            planmod.validate(p)

    def test_copy_pstore_filters_private_lines_and_sets_0600(self):
        root = os.path.join(self.dir, "root")
        make_stub_root(root)
        pstore = os.path.join(root, "sys/fs/pstore")
        os.makedirs(pstore, exist_ok=True)
        write(os.path.join(pstore, "console-ramoops-0"),
              "Kernel command line: androidboot.serialno=SERIAL999\n"
              "wlan0: 11:22:33:44:55:66\n"
              "mali: panic tail\n")
        dest = os.path.join(self.dir, "out")
        old = os.environ.get("T70_BENCH_ROOT")
        os.environ["T70_BENCH_ROOT"] = root
        try:
            copied = _GB.runner.copy_pstore(dest, None)
        finally:
            if old is None:
                os.environ.pop("T70_BENCH_ROOT", None)
            else:
                os.environ["T70_BENCH_ROOT"] = old
        self.assertEqual(len(copied), 1)
        saved = os.path.join(dest, os.listdir(dest)[0])
        self.assertEqual(os.stat(saved).st_mode & 0o777, 0o600)
        body = read(saved)
        self.assertNotIn("SERIAL999", body)
        self.assertNotIn("11:22:33:44:55:66", body)
        self.assertIn("mali: panic tail", body)

    def test_put_back_suppresses_further_signals_and_cleans_cache(self):
        root = os.path.join(self.dir, "root")
        make_stub_root(root)
        old = os.environ.get("T70_BENCH_ROOT")
        os.environ["T70_BENCH_ROOT"] = root
        try:
            cache = _GB.launcher._cache_dir("system")
            write(os.path.join(cache, "shader.bin"), "x")
            sig = _GB.runner.Signals()
            run = _GB.runner.Run(types.SimpleNamespace(), sig)
            run._put_back()
            self.assertTrue(sig.raised)
            self.assertFalse(os.path.exists(cache))
        finally:
            if old is None:
                os.environ.pop("T70_BENCH_ROOT", None)
            else:
                os.environ["T70_BENCH_ROOT"] = old

    def test_stdout_truncation_caps_output_and_flags(self):
        root = os.path.join(self.dir, "root")
        make_stub_root(root)
        step = os.path.join(self.dir, "step")
        os.makedirs(step)
        old_root = os.environ.get("T70_BENCH_ROOT")
        old_max = _GB.launcher.MAX_STDOUT_BYTES
        os.environ["T70_BENCH_ROOT"] = root
        _GB.launcher.MAX_STDOUT_BYTES = 1024
        try:
            mode = _GB.modes.detect({})
            cmd = _GB.workloads.base.Command(
                argv=["python3", "-c", "import sys; sys.stdout.write('x' * 4096 + '\\n')"],
                timeout_s=10, offscreen=True, context="system")
            launched = _GB.launcher.start(cmd, step, 1, 1, mode)
            launched.go()
            launched.wait()
            self.assertIn("output_truncated", launched.flags)
            self.assertGreater(launched.dropped_bytes, 0)
            self.assertLessEqual(os.path.getsize(os.path.join(step, "stdout.txt")), 1024)
            self.assertEqual(os.stat(os.path.join(step, "env")).st_mode & 0o777, 0o600)
        finally:
            _GB.launcher.MAX_STDOUT_BYTES = old_max
            if old_root is None:
                os.environ.pop("T70_BENCH_ROOT", None)
            else:
                os.environ["T70_BENCH_ROOT"] = old_root


if __name__ == "__main__":
    unittest.main()
