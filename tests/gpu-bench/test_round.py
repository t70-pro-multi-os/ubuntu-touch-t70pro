# test_round: a whole round of the real kit on fake roots, with known numbers and faults.
# SPDX-License-Identifier: GPL-3.0-or-later
"""A round H1 -> K1 -> H2 of the real kit, on fake roots of both stacks.

The fake programs draw at rates the test sets per boot, and the fake
kernel holds stack H as shipped at the top of its table (1003 MHz) and
stack K at the driver's limit (921 MHz), and a pin of 921 MHz holds both
there. With the rate following the
clock, the verdicts are known before the round runs:

  as-shipped, glmark2   K draws 921/1003 of H's rate          FAIL
  as-shipped, vkmark    K level with H1, but H2 draws 2 %
                        faster than H1: the boot term         UNDECIDED
  equal-clock, glmark2  both stacks at 921 MHz, same rate     PASS

One run in each boot is made bad on purpose ("once" in the fake
programs' scenario): H1 draws one glmark2 run with llvmpipe, K1 one vkmark
run with lavapipe, and in H2 one glmark2 run at the pinned condition lets
the clock leave its pin. Each must come out void for its rule and be
repeated, and none may reach a verdict. K1 is killed (SIGKILL) while a
pinned step runs: its settings stay applied until "restore" puts them
back, and "run" then finishes the boot, marking the cut step interrupted.
After every boot the fake root's settings read as they did before it.
"""
import glob
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
TREE = os.path.dirname(os.path.dirname(HERE))
LIB = os.path.abspath(os.environ.get("T70_BENCH_LIB") or os.path.join(TREE, "overlay/system/usr/lib/t70pro/gpu-bench"))
SHARE = os.path.abspath(os.environ.get("T70_BENCH_SHARE") or
                        os.path.join(TREE, "overlay/system/usr/share/t70pro/gpu-bench"))
ENTRY = os.path.join(TREE, "overlay/system/usr/bin/t70pro-gpu-bench")
FAKEBIN = os.path.join(HERE, "fakebin")

sys.dont_write_bytecode = True
for p in (LIB, HERE):
    if p not in sys.path:
        sys.path.insert(0, p)

WATCHED = ("/proc/gpufreqv2/fix_target_opp_index", "/sys/kernel/ged/hal/custom_boost_gpu_freq",
           "/sys/kernel/ged/hal/custom_upbound_gpu_freq", "/sys/class/devfreq/13000000.gpu/min_freq",
           "/sys/class/devfreq/13000000.gpu/max_freq", "/sys/bus/platform/devices/13000000.gpu/profiling",
           "/sys/class/devfreq/mtk-dvfsrc-devfreq/userspace/set_freq")

SOFT_GL = {"gles": "llvmpipe (LLVM 19.1.7, 128 bits)", "gles_vendor": "Mesa"}
SOFT_VK = {"vulkan": "llvmpipe (LLVM 19.1.7, 256 bits)"}
# glmark2 runs of a boot of plan-test.json, in order: A warm-up, A r1, A r2,
# B warm-up, B r1, B r2; vkmark counted runs: A warm-up, A r1, A r2.
SCENARIOS = {
    "H1": {"fps": {"glmark2": 300.0, "vkmark": 250}, "fps_follows_clock": True,
           "once": {"glmark2": {"after": 1, "renderer": SOFT_GL}}},
    "K1": {"fps": {"glmark2": 300.0, "vkmark": 272.3}, "fps_follows_clock": True,
           "once": {"vkmark": {"after": 1, "renderer": SOFT_VK}}},
    "H2": {"fps": {"glmark2": 300.0, "vkmark": 255}, "fps_follows_clock": True,
           "once": {"glmark2": {"after": 4, "clock": "unpinned"}}},
}


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def read_jsonl(path):
    out = []
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                try:
                    out.append(json.loads(line))
                except ValueError:
                    pass
    except OSError:
        pass
    return out


def _real_kit_missing():
    needed = [os.path.join(LIB, "gpubench", f) for f in ("conditions.py", "compare.py", "workloads/glmark2.py")]
    needed += [os.path.join(HERE, f) for f in ("fakeroot.py", "fakebin/glmark2-es2-wayland", "fakebin/vkmark")]
    return [f for f in needed if not os.path.exists(f)]


@unittest.skipIf(_real_kit_missing(), "a part of the kit is not there")
class InjectedRoundTest(unittest.TestCase):
    def setUp(self):
        import fakeroot
        self.fakeroot = fakeroot
        self.dir = tempfile.mkdtemp(prefix="gpubench-injected-")
        self.log = os.path.join(self.dir, "log")
        self.share = os.path.join(self.dir, "share")
        os.makedirs(self.share)
        shutil.copy(os.path.join(HERE, "plan-test.json"), os.path.join(self.share, "plan.json"))
        shutil.copytree(os.path.join(SHARE, "scenes"), os.path.join(self.share, "scenes"))
        self.kernels = []
        self.roots = []

    def tearDown(self):
        for k in self.kernels:
            k.terminate()
            try:
                k.wait(timeout=10)
            except subprocess.TimeoutExpired:
                k.kill()
        for root in self.roots:
            pids = os.path.join(root, "fake/unit-pids")
            for name in os.listdir(pids) if os.path.isdir(pids) else []:
                try:
                    os.kill(int(read(os.path.join(pids, name)).strip()), signal.SIGKILL)
                except (ValueError, OSError):
                    pass
        shutil.rmtree(self.dir, ignore_errors=True)

    # helpers
    def boot(self, name, stack, boot_id):
        root = os.path.join(self.dir, name)
        self.fakeroot.make(root, stack)
        with open(os.path.join(root, "proc/sys/kernel/random/boot_id"), "w") as f:
            f.write(boot_id + "\n")
        with open(os.path.join(root, "fake/scenario.json"), "w") as f:
            json.dump(SCENARIOS[name], f)
        self.roots.append(root)
        self.kernels.append(subprocess.Popen([sys.executable, "-B", os.path.join(HERE, "fakeroot.py"), "serve", root],
                                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
        time.sleep(0.3)
        return root

    def env(self, root):
        env = dict(os.environ)
        env.update({"T70_BENCH_ROOT": root, "T70_BENCH_LOG": self.log, "T70_BENCH_SHARE": self.share,
                    "T70_BENCH_LIB": LIB, "PYTHONDONTWRITEBYTECODE": "1",
                    "PATH": FAKEBIN + os.pathsep + env.get("PATH", "")})
        env.pop("T70_BENCH_STACK", None)
        return env

    def kit(self, root, *args):
        proc = subprocess.run([sys.executable, "-B", ENTRY] + list(args), env=self.env(root),
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=900)
        return proc.returncode, proc.stdout.decode("utf-8", "replace")

    def snapshot(self, root):
        """What the kit may change on the fake root. The DRAM request reads
        "undefined" until a value is written and 0 once "no request" is back."""
        out = {}
        policies = sorted(glob.glob(root + "/sys/devices/system/cpu/cpufreq/policy*/scaling_min_freq"))
        for path in WATCHED + tuple(p[len(root):] for p in policies):
            try:
                out[path] = read(root + path)
            except OSError:
                out[path] = None
            if path.endswith("/set_freq") and out[path] == "undefined\n":
                out[path] = "0\n"
        out["instances"] = sorted(os.listdir(root + "/sys/kernel/tracing/instances")) \
            if os.path.isdir(root + "/sys/kernel/tracing/instances") else None
        return out

    def entries(self, root):
        return (read_json(os.path.join(root, "run/t70pro/gpu-bench/applied.json")) or {}).get("entries", [])

    def round_dir(self):
        return os.path.join(self.log, read(os.path.join(self.log, "current")).strip())

    def results(self, boot):
        out = []
        for path in sorted(glob.glob(os.path.join(self.round_dir(), "*", "*", "result.json"))):
            res = read_json(path)
            if isinstance(res, dict) and res.get("boot") == boot:
                out.append(res)
        return out

    def progress(self, boot):
        lines = []
        for ev in read_jsonl(os.path.join(self.round_dir(), "ROUND")):
            if ev.get("event") == "boot-start" and ev.get("boot") == boot:
                path = os.path.join(self.round_dir(), ev["dir"], "PROGRESS")
                if not any(l.get("_file") == path for l in lines):
                    lines.extend(dict(l, _file=path) for l in read_jsonl(path))
        return lines

    def assertReleasedClean(self, boot):
        released = [ev for ev in self.progress(boot) if ev.get("event") == "released"]
        self.assertTrue(released, boot)
        for ev in released:
            self.assertEqual(ev.get("not_restored"), [], ev)

    def voided(self, results, rule):
        return [r for r in results if r.get("status") == "void" and rule in [v.get("rule") for v in r.get("voids", [])]]

    # the round
    def test_verdicts_follow_the_injected_numbers(self):
        # H1: one glmark2 run draws with llvmpipe.
        h1 = self.boot("H1", "H", "a1a1a1a1-1111-0000-0000-000000000001")
        before = self.snapshot(h1)
        rc, out = self.kit(h1, "run", "--new-round")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.snapshot(h1), before)
        self.assertEqual(self.entries(h1), [])
        self.assertReleasedClean("H1")
        res = self.results("H1")
        soft = self.voided(res, "software_renderer")
        self.assertEqual(len(soft), 1, out)
        self.assertEqual(soft[0]["workload"], "gl")
        self.assertEqual(soft[0]["key"], "H1/A/measure/gl/r1")
        self.assertEqual(soft[0]["parsed"]["renderer"]["renderer"], SOFT_GL["gles"])
        again = [r for r in res if r["key"] == "H1/A/measure/gl/r1" and r["attempt"] == soft[0]["attempt"] + 1]
        self.assertEqual([r["status"] for r in again], ["valid"], out)
        self.assertEqual(read_json(os.path.join(h1, "fake/scenario.json")).get("once"), {})

        # K1: one vkmark run draws with lavapipe; the run is killed while a pinned step draws.
        k1 = self.boot("K1", "K", "b2b2b2b2-2222-0000-0000-000000000002")
        before = self.snapshot(k1)
        proc = subprocess.Popen([sys.executable, "-B", ENTRY, "run"], env=self.env(k1),
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        killed_in = None
        deadline = time.monotonic() + 600
        while time.monotonic() < deadline and proc.poll() is None and killed_in is None:
            for ev in self.progress("K1") if os.path.exists(os.path.join(self.log, "current")) else []:
                if ev.get("event") == "start" and ev.get("key") == "K1/B/measure/gl/r1":
                    step = os.path.join(os.path.dirname(ev["_file"]), ev["dir"])
                    if os.path.exists(os.path.join(step, "stdout.txt")) and \
                            "FrameTime" in read(os.path.join(step, "stdout.txt")):
                        killed_in = ev
                        break
            if killed_in is None:
                time.sleep(0.02)
        self.assertIsNotNone(killed_in, "the pinned step of K1 never drew; the run %s" % proc.poll())
        proc.kill()
        out = proc.communicate()[0].decode("utf-8", "replace")
        held = self.snapshot(k1)
        self.assertNotEqual(held, before, "a pinned step leaves its settings until they are put back")
        self.assertEqual(held["/sys/bus/platform/devices/13000000.gpu/profiling"], "1\n")
        self.assertTrue(self.entries(k1), "the state file names what the stopped run applied")
        rc, out = self.kit(k1, "status")
        self.assertEqual(rc, 0, out)
        self.assertIn("applied settings (put back by t70pro-gpu-bench restore)", out)
        rc, out = self.kit(k1, "restore")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.snapshot(k1), before)
        self.assertEqual(self.entries(k1), [])
        rc, out = self.kit(k1, "run")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.snapshot(k1), before)
        self.assertEqual(self.entries(k1), [])
        self.assertReleasedClean("K1")
        cut = [ev for ev in self.progress("K1") if ev.get("event") == "interrupted"]
        self.assertEqual([(ev["key"], ev["attempt"]) for ev in cut],
                         [("K1/B/measure/gl/r1", killed_in["attempt"])])
        res = self.results("K1")
        self.assertIn("valid", [r["status"] for r in res if r["key"] == "K1/B/measure/gl/r1"])
        soft = self.voided(res, "software_renderer")
        self.assertEqual(len(soft), 1)
        self.assertEqual((soft[0]["workload"], soft[0]["key"]), ("vk", "K1/A/measure/vk/r1"))
        for r in res:
            if r["phase"] == "measure" and r["status"] == "valid":
                self.assertEqual(r["applied"]["gpu"]["limit_hz"], 921000000)

        # H2: one glmark2 run at the pinned condition lets the clock go.
        h2 = self.boot("H2", "H", "c3c3c3c3-3333-0000-0000-000000000003")
        before = self.snapshot(h2)
        rc, out = self.kit(h2, "run")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.snapshot(h2), before)
        self.assertEqual(self.entries(h2), [])
        self.assertReleasedClean("H2")
        res = self.results("H2")
        loose = self.voided(res, "clock_not_held")
        self.assertEqual(len(loose), 1, out)
        self.assertEqual((loose[0]["condition"], loose[0]["workload"]), ("B", "gl"))
        self.assertIn("clock_measured_off", [v["rule"] for v in loose[0]["voids"]])
        self.assertEqual(loose[0]["evidence"]["gpu"]["share_at_pinned"], 0.0)
        for r in res:
            if r["condition"] == "B" and r["status"] == "valid":
                self.assertEqual(r["applied"]["gpu"]["method"], "fix")
                self.assertGreaterEqual(r["evidence"]["gpu"]["share_at_pinned"], 0.99)

        # The verdicts.
        report = read_json(os.path.join(self.round_dir(), "report.json"))
        self.assertIsNotNone(report, out)
        lines = {(c["name"], l["workload"]): l for c in report["comparisons"] for l in c["lines"]}
        self.assertEqual(lines[("as-shipped", "gl")]["verdict"], "FAIL")
        self.assertEqual(lines[("as-shipped", "vk")]["verdict"], "UNDECIDED")
        self.assertEqual(lines[("equal-clock", "gl")]["verdict"], "PASS")
        ratio = lines[("as-shipped", "gl")]["ratio"]
        self.assertAlmostEqual(ratio, 921.0 / 1003.0, delta=0.005)
        self.assertAlmostEqual(lines[("equal-clock", "gl")]["ratio"], 1.0, delta=0.002)
        for line in lines.values():
            self.assertEqual((line["n_h"], line["n_k"]), (2, 2), line)
        text = read(os.path.join(self.round_dir(), "REPORT.txt"))
        for rule in ("software_renderer", "clock_not_held", "interrupted"):
            self.assertIn(rule, text)
        rc, out = self.kit(h2, "compare", "--exit-verdict")
        self.assertEqual(rc, 10, out)


if __name__ == "__main__":
    unittest.main()
