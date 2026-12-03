# Tests of the glmark2 and vkmark workloads, their scene lists and fakes.
# SPDX-License-Identifier: GPL-3.0-or-later
"""glmark2 and vkmark as workloads: scene lists, command lines, the parsers
on outputs in the programs' real format, the renderer check, the vkmark
format probe, the registry, and the fake programs the other tests use.

The files under samples/ are outputs written for the parser tests in the
programs' format; versions and numbers are invented."""
import json
import os
import select
import shutil
import subprocess
import sys
import tempfile
import time
import types
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
TREE = os.path.dirname(os.path.dirname(HERE))
LIB = os.path.abspath(os.environ.get("T70_BENCH_LIB") or os.path.join(
    TREE, "overlay/system/usr/lib/t70pro/gpu-bench"))
SHARE = os.path.join(TREE, "overlay/system/usr/share/t70pro/gpu-bench")
SAMPLES = os.path.join(HERE, "samples")
FAKEBIN = os.path.join(HERE, "fakebin")
sys.path.insert(0, LIB)

from gpubench import workloads  # noqa: E402
from gpubench.workloads import base, glmark2, vkmark  # noqa: E402

PLAN = {
    "expected": {"software": "(?i)llvmpipe|softpipe|swiftshader|lavapipe|swrast",
                 "H": {"gles": "^(?!.*Panfrost)Mali-G57", "vulkan": "^Wrapper\\(Mali-G57"},
                 "K": {"gles": "^Mali-G57.*\\(Panfrost\\)", "vulkan": "^(?!Wrapper)Mali-G57"},
                 "X": {"gles": ".", "vulkan": "."}},
    "wsi_env": {"shipped": {}, "equal": {"MESA_VK_WSI_DEBUG": "sw,linear"}},
    "workloads": {
        "gl-2240": {"kind": "glmark2", "binary": "glmark2-es2-wayland", "size": "2240x1400",
                    "scenes": "glmark2-subset", "duration_s": 5.0, "preroll": "shading:shading=phong",
                    "preroll_s": 3.0, "offscreen": True, "context": "session", "timeout_s": 300},
        "gl-drm": {"kind": "glmark2", "binary": "glmark2-es2-drm", "scenes": "glmark2-subset",
                   "duration_s": 5.0, "preroll": "shading:shading=phong", "preroll_s": 3.0,
                   "offscreen": False, "context": "system", "timeout_s": 300},
        "vk-2240-shipped": {"kind": "vkmark", "binary": "vkmark", "winsys": "headless",
                            "size": "2240x1400", "scenes": "vkmark-default", "duration_s": 5.0,
                            "preroll": "shading:shading=phong", "preroll_s": 3.0,
                            "present": "mailbox", "pixel_format": "B8G8R8A8_SRGB", "wsi": "shipped",
                            "offscreen": True, "context": "session", "timeout_s": 300},
        "vk-2240-equal": {"kind": "vkmark", "binary": "vkmark", "winsys": "headless",
                          "size": "2240x1400", "scenes": "vkmark-default", "duration_s": 5.0,
                          "preroll": "shading:shading=phong", "preroll_s": 3.0,
                          "present": "mailbox", "pixel_format": "B8G8R8A8_SRGB", "wsi": "equal",
                          "offscreen": True, "context": "session", "timeout_s": 300},
        "vk-800-equal": {"kind": "vkmark", "binary": "vkmark", "winsys": "headless",
                         "size": "800x600", "scenes": "vkmark-default", "duration_s": 5.0,
                         "preroll": "shading:shading=phong", "preroll_s": 3.0,
                         "present": "mailbox", "pixel_format": "B8G8R8A8_SRGB", "wsi": "equal",
                         "offscreen": True, "context": "session", "timeout_s": 300},
        "vk-kms": {"kind": "vkmark", "binary": "vkmark", "winsys": "kms", "scenes": "vkmark-default",
                   "duration_s": 5.0, "preroll": "shading:shading=phong", "preroll_s": 3.0,
                   "wsi": "shipped", "offscreen": False, "context": "system", "timeout_s": 300}},
    "boots": {
        "H1": {"mode": "H", "blocks": [{"condition": "A", "items": [
            ["gl-2240", 5], ["vk-2240-shipped", 5], ["vk-2240-equal", 5], ["vk-800-equal", 3]]}]},
        "K1": {"mode": "K", "blocks": [{"condition": "A", "items": [
            ["gl-2240", 5], ["vk-2240-shipped", 5], ["vk-2240-equal", 5]]}]},
        "KT": {"mode": "K", "session": "headless", "blocks": [{"condition": "A", "items": [
            ["gl-drm", 1], ["vk-kms", 1]]}]}},
}

GL_SUBSET = ["build:use-vbo=true", "texture:texture-filter=linear", "shading:shading=phong",
             "bump:bump-render=normals", "effect2d:kernel=1,1,1,1,1;1,1,1,1,1;1,1,1,1,1;",
             "pulsar:quads=5:texture=false:light=false",
             "desktop:windows=4:effect=blur:blur-radius=5:passes=1:separable=true",
             "desktop:windows=4:effect=shadow",
             "buffer:update-fraction=0.5:update-dispersion=0.9:columns=200:update-method=map:interleave=true",
             "jellyfish", "terrain", "refract"]
VK_DEFAULT = ["vertex:device-local=true", "vertex:device-local=false", "texture:anisotropy=0",
              "texture:anisotropy=16", "shading:shading=gouraud", "shading:shading=blinn-phong-inf",
              "shading:shading=phong", "shading:shading=cel", "effect2d:kernel=edge",
              "effect2d:kernel=blur", "desktop", "cube", "clear"]


def mode(stack, session="lomiri"):
    return types.SimpleNamespace(stack=stack, session=session, boot_id="0" * 32, chip="MT6789",
                                 user=None, uid=None, gid=None)


class WithShare(unittest.TestCase):
    def setUp(self):
        self._env = {k: os.environ.get(k) for k in ("T70_BENCH_SHARE", "T70_BENCH_ROOT")}
        os.environ["T70_BENCH_SHARE"] = SHARE
        os.environ.pop("T70_BENCH_ROOT", None)
        self.tmp = tempfile.mkdtemp(prefix="gpubench-workloads-")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def step_with(self, sample):
        step = tempfile.mkdtemp(dir=self.tmp)
        if sample is not None:
            shutil.copy(os.path.join(SAMPLES, sample), os.path.join(step, "stdout.txt"))
        return step


class SceneLists(WithShare):
    def test_lists_load(self):
        default = base.scene_list("glmark2-default")
        self.assertEqual(len(default), 33)
        self.assertEqual(default[0], "build:use-vbo=false")
        self.assertEqual(default[-1], "loop:vertex-steps=5:fragment-steps=5:fragment-uniform=true")
        self.assertEqual(base.scene_list("glmark2-subset"), GL_SUBSET)
        sweep = base.scene_list("glmark2-sweep")
        self.assertEqual(len(sweep), 2)
        for line in GL_SUBSET + sweep:
            self.assertIn(line, default)
        self.assertEqual(base.scene_list("vkmark-default"), VK_DEFAULT)
        self.assertEqual(base.scene_list("vkmark-sweep"), ["effect2d:kernel=blur", "desktop"])

    def test_missing_list_is_a_workload_error(self):
        with self.assertRaises(base.WorkloadError):
            base.scene_list("no-such-list")


class CommandLines(WithShare):
    def test_glmark2_offscreen(self):
        step = "/var/log/t70pro-gpu/bench/r001/h-1/005-A-gl-2240-r1-a1"
        cmd = glmark2.command(PLAN["workloads"]["gl-2240"], step, mode("H"), PLAN)
        self.assertEqual(cmd.argv, [
            "glmark2-es2-wayland", "--off-screen", "-s", "2240x1400", "--frame-end", "finish",
            "--visual-config", "red=8:green=8:blue=8:alpha=8:buffer=32:depth=24:stencil=0:samples=0",
            "--results", "fps:cpu:shader", "-f", step + "/benchmarks.txt"])
        self.assertEqual(cmd.env, {})
        self.assertEqual(cmd.variant, "")
        self.assertTrue(cmd.offscreen)
        self.assertEqual(cmd.context, "session")
        self.assertEqual(cmd.timeout_s, 300)
        lines = cmd.files["benchmarks.txt"].splitlines()
        self.assertEqual(lines[0], "shading:shading=phong:duration=3.0")
        self.assertEqual(lines[1:], [s + ":duration=5.0" for s in GL_SUBSET])
        self.assertTrue(all(l and not l.startswith("#") for l in lines))
        self.assertEqual(cmd.preroll_start, r"^\[")
        self.assertEqual(cmd.timed_start, r"^\[.*FrameTime: ")

    def test_glmark2_on_the_panel(self):
        cmd = glmark2.command(PLAN["workloads"]["gl-drm"], "/x", mode("K", "headless"), PLAN)
        self.assertEqual(cmd.argv[:3], ["glmark2-es2-drm", "--visual-config",
                                        glmark2.VISUAL_CONFIG])
        self.assertNotIn("--off-screen", cmd.argv)
        self.assertNotIn("--frame-end", cmd.argv)
        self.assertNotIn("-s", cmd.argv)
        self.assertFalse(cmd.offscreen)
        self.assertEqual(cmd.context, "system")

    def test_vkmark_variants(self):
        cmd = vkmark.command(PLAN["workloads"]["vk-2240-equal"], "/x", mode("K"), PLAN)
        bench = ["-b", "shading:shading=phong:duration=3.0"]
        for s in VK_DEFAULT:
            bench += ["-b", s + ":duration=5.0"]
        self.assertEqual(cmd.argv, ["vkmark", "--winsys", "headless", "-s", "2240x1400",
                                    "-p", "mailbox", "--pixel-format", "B8G8R8A8_SRGB"] + bench)
        self.assertNotIn("-d", cmd.argv)
        self.assertEqual(cmd.env, {"MESA_VK_WSI_DEBUG": "sw,linear"})
        self.assertEqual(cmd.variant, "wsi=sw,linear")
        self.assertEqual(cmd.files, {})
        self.assertEqual(cmd.timed_start, r"^\[.*FPS: ")
        cmd = vkmark.command(PLAN["workloads"]["vk-2240-shipped"], "/x", mode("H"), PLAN)
        self.assertEqual(cmd.env, {})
        self.assertEqual(cmd.variant, "wsi=shipped")

    def test_unknown_variant_is_refused(self):
        spec = dict(PLAN["workloads"]["vk-2240-equal"], wsi="other")
        with self.assertRaises(base.WorkloadError):
            vkmark.command(spec, "/x", mode("H"), PLAN)

    def test_patterns_mark_the_untimed_scene_and_the_counted_part(self):
        import re
        header = "[shading] duration=3.0:shading=phong:"
        line = header + " FPS: 97 FrameTime: 10.322 ms (User: 2.168 ms, System: 0.413 ms) CpuBusy: 9%"
        self.assertTrue(re.search(glmark2.PREROLL_START, header))
        self.assertFalse(re.search(glmark2.TIMED_START, header))
        self.assertTrue(re.search(glmark2.TIMED_START, line))
        self.assertFalse(re.search(glmark2.TIMED_START, "    GL_RENDERER:    Mali-G57 MC2"))
        self.assertTrue(re.search(vkmark.TIMED_START, "[shading] duration=3.0:shading=phong: FPS: 614 FrameTime: 1.629 ms"))
        self.assertFalse(re.search(vkmark.TIMED_START, "    Device Name:    Mali-G57 MC2"))


class Glmark2Parser(WithShare):
    spec = PLAN["workloads"]["gl-2240"]

    def parse(self, sample, stack):
        return glmark2.parse(self.spec, self.step_with(sample), mode(stack), PLAN)

    def test_stack_h(self):
        p = self.parse("glmark2-h.txt", "H")
        self.assertTrue(p.ok, p.detail)
        self.assertEqual(p.renderer, {"api": "gles", "vendor": "ARM", "renderer": "Mali-G57 MC2",
                                      "version": "OpenGL ES 3.2 v1.r49p0-01eac0.c1a71ccca2acf211eb87c5db5322f569"})
        self.assertEqual(p.surface, {"size": "2240x1400", "frame_end": "finish",
                                     "config": "buf=32 r=8 g=8 b=8 a=8 depth=24 stencil=0 samples=0"})
        self.assertEqual([s["key"] for s in p.scenes], GL_SUBSET)
        first = p.scenes[0]
        self.assertEqual(first["status"], "ok")
        self.assertEqual(first["frame_ms"], 2.871)
        self.assertAlmostEqual(first["fps_lo"], 1000.0 / 2.8715, places=9)
        self.assertAlmostEqual(first["fps_hi"], 1000.0 / 2.8705, places=9)
        self.assertEqual(first["cpu_busy"], 10)
        self.assertEqual(first["shader_ms"], 3.75)
        self.assertEqual(p.voids, [])
        self.assertEqual(p.flags, [])

    def test_stack_k_and_the_other_stack(self):
        p = self.parse("glmark2-k.txt", "K")
        self.assertTrue(p.ok, p.detail)
        self.assertEqual(p.voids, [])
        p = self.parse("glmark2-k.txt", "H")
        self.assertEqual([v["rule"] for v in p.voids], ["unexpected_renderer"])
        p = self.parse("glmark2-h.txt", "K")
        self.assertEqual([v["rule"] for v in p.voids], ["unexpected_renderer"])

    def test_software_renderer(self):
        p = self.parse("glmark2-llvmpipe.txt", "K")
        self.assertTrue(p.ok)
        self.assertEqual([v["rule"] for v in p.voids], ["software_renderer"])
        p = self.parse("glmark2-llvmpipe.txt", "X")
        self.assertEqual(p.voids, [])

    def test_cut_off(self):
        p = self.parse("glmark2-cutoff.txt", "H")
        self.assertFalse(p.ok)
        self.assertIn("ends inside scene 7", p.detail)
        self.assertEqual([s["status"] for s in p.scenes[:6]], ["ok"] * 6)
        self.assertEqual(p.scenes[6]["status"], "failed")
        self.assertIsNone(p.scenes[6]["fps_lo"])
        self.assertEqual(len(p.scenes), 12)

    def test_failed_and_unsupported_scenes_have_reported(self):
        p = self.parse("glmark2-failed-scene.txt", "K")
        self.assertTrue(p.ok, p.detail)
        status = {s["key"]: s["status"] for s in p.scenes}
        self.assertEqual(status["terrain"], "failed")
        self.assertEqual(status["pulsar:quads=5:texture=false:light=false"], "unsupported")
        self.assertEqual(sum(1 for s in status.values() if s == "ok"), 10)

    def test_no_output(self):
        p = glmark2.parse(self.spec, self.step_with(None), mode("H"), PLAN)
        self.assertFalse(p.ok)
        self.assertEqual(p.detail, "no output file")

    def test_a_scene_count_that_is_not_the_list_is_not_ok(self):
        spec = dict(self.spec, scenes="glmark2-sweep")
        p = glmark2.parse(spec, self.step_with("glmark2-h.txt"), mode("H"), PLAN)
        self.assertFalse(p.ok)

    def test_swap_interval_flag(self):
        step = self.step_with("glmark2-h.txt")
        path = os.path.join(step, "stdout.txt")
        with open(path) as f:
            text = f.read()
        text = text.replace("    OpenGL Information\n", "** Failed to set swap interval. Results may "
                            "be bounded above by refresh rate.\n    OpenGL Information\n")
        with open(path, "w") as f:
            f.write(text)
        p = glmark2.parse(self.spec, step, mode("H"), PLAN)
        self.assertIn("swap_interval_not_set", p.flags)
        self.assertTrue(p.ok)


class VkmarkParser(WithShare):
    spec = PLAN["workloads"]["vk-2240-equal"]

    def parse(self, sample, stack):
        return vkmark.parse(self.spec, self.step_with(sample), mode(stack), PLAN)

    def test_stack_h(self):
        p = self.parse("vkmark-h.txt", "H")
        self.assertTrue(p.ok, p.detail)
        self.assertEqual(p.renderer["device"], "Wrapper(Mali-G57 MC2)")
        self.assertEqual(p.renderer["vendor_id"], "0x13B5")
        self.assertEqual(p.renderer["driver_version"], "209715200")
        self.assertEqual(p.surface, {"size": "2240x1400", "format": "B8G8R8A8_SRGB", "present": "mailbox"})
        self.assertEqual([s["key"] for s in p.scenes], VK_DEFAULT)
        first = p.scenes[0]
        self.assertEqual((first["fps_lo"], first["fps_hi"], first["frame_ms"]), (1630.0, 1631.0, None))
        self.assertEqual(p.voids, [])

    def test_stack_k_and_the_other_stack(self):
        self.assertEqual(self.parse("vkmark-k.txt", "K").voids, [])
        self.assertEqual([v["rule"] for v in self.parse("vkmark-k.txt", "H").voids],
                         ["unexpected_renderer"])
        self.assertEqual([v["rule"] for v in self.parse("vkmark-h.txt", "K").voids],
                         ["unexpected_renderer"])

    def test_software_renderer(self):
        p = self.parse("vkmark-lavapipe.txt", "K")
        self.assertEqual([v["rule"] for v in p.voids], ["software_renderer"])

    def test_cut_off(self):
        p = self.parse("vkmark-cutoff.txt", "K")
        self.assertFalse(p.ok)
        self.assertIn("scene 4", p.detail)

    def test_failed_scene(self):
        p = self.parse("vkmark-failed-scene.txt", "K")
        self.assertTrue(p.ok, p.detail)
        status = {s["key"]: s["status"] for s in p.scenes}
        self.assertEqual(status["effect2d:kernel=blur"], "failed")

    def test_unknown_scene_name(self):
        step = self.step_with("vkmark-k.txt")
        path = os.path.join(step, "stdout.txt")
        with open(path) as f:
            text = f.read()
        text = text.replace("[cube] duration=5.0: FPS: 1650 FrameTime: 0.606 ms\n",
                            "Warning: Skipping benchmark with invalid scene name 'cube'\n")
        with open(path, "w") as f:
            f.write(text)
        p = vkmark.parse(self.spec, step, mode("K"), PLAN)
        self.assertFalse(p.ok)
        self.assertIn("does not know the scene", p.detail)
        self.assertEqual(p.scenes[-1]["status"], "ok")


class Probe(WithShare):
    def test_one_probe_per_variant_of_this_boot(self):
        cmds = vkmark.inventory_commands(mode("H"), PLAN)
        self.assertEqual([c["name"] for c in cmds], ["vkmark-surface-shipped-headless",
                                                     "vkmark-surface-equal-headless"])
        shipped, equal = cmds
        self.assertEqual(shipped["argv"], ["vkmark", "--winsys", "headless", "-s", "64x64", "-p",
                                           "mailbox", "--pixel-format", "B8G8R8A8_SRGB", "-d",
                                           "-b", "clear:duration=0.5"])
        self.assertEqual(shipped["env"], {})
        self.assertEqual(equal["env"], {"MESA_VK_WSI_DEBUG": "sw,linear"})
        self.assertEqual(equal["named"], "B8G8R8A8_SRGB")
        self.assertEqual(equal["workloads"], ["vk-2240-equal", "vk-800-equal"])
        self.assertEqual(equal["context"], "session")
        cmds = vkmark.inventory_commands(mode("K", "headless"), PLAN)
        self.assertEqual([c["name"] for c in cmds], ["vkmark-surface-shipped-kms"])
        self.assertEqual(cmds[0]["argv"], ["vkmark", "--winsys", "kms", "-s", "64x64", "-d",
                                           "-b", "clear:duration=0.5"])
        self.assertIsNone(cmds[0]["named"])

    def test_two_formats_of_one_variant_get_two_names(self):
        plan = json.loads(json.dumps(PLAN))
        plan["workloads"]["vk-800-equal"]["pixel_format"] = "R8G8B8A8_UNORM"
        names = [c["name"] for c in vkmark.inventory_commands(mode("H"), plan)]
        self.assertEqual(len(names), len(set(names)))
        self.assertIn("vkmark-surface-equal-headless-r8g8b8a8unorm-mailbox", names)

    def test_probe_output(self):
        with open(os.path.join(SAMPLES, "vkmark-probe.txt")) as f:
            text = f.read()
        found = vkmark.parse_probe(text)
        self.assertEqual(found["available"], ["eB8G8R8A8Unorm", "eB8G8R8A8Srgb", "eR8G8B8A8Unorm"])
        self.assertEqual(found["selected"], "eB8G8R8A8Srgb")
        command = vkmark.inventory_commands(mode("H"), PLAN)[0]
        rec = workloads.probe_result(dict(command, kind="vkmark"), 0, text)
        self.assertTrue(rec["as_named"])
        self.assertEqual(rec["name"], "vkmark-surface-shipped-headless")
        rec = vkmark.probe_result(dict(command, named="R8G8B8A8_UNORM"), 0, text)
        self.assertFalse(rec["as_named"])
        self.assertIsNone(vkmark.probe_result(command, 1, "")["as_named"])

    def test_format_names(self):
        key = vkmark.format_key
        self.assertEqual(key("B8G8R8A8_SRGB"), key("B8G8R8A8Srgb"))
        self.assertEqual(key("B8G8R8A8_SRGB"), key("eB8G8R8A8Srgb"))
        self.assertEqual(key("E5B9G9R9_UFLOAT_PACK32"), key("E5B9G9R9UfloatPack32"))
        self.assertNotEqual(key("B8G8R8A8_SRGB"), key("B8G8R8A8Unorm"))


class Registry(WithShare):
    def test_kinds(self):
        self.assertIs(workloads.get("glmark2"), glmark2)
        self.assertIs(workloads.get("vkmark"), vkmark)
        with self.assertRaises(KeyError):
            workloads.get("no-such-kind")

    def test_register_checks_the_interface(self):
        with self.assertRaises(TypeError):
            workloads.register("broken", object())
        stub = types.SimpleNamespace(command=lambda *a: None, parse=lambda *a: None)
        workloads.register("stub-kind", stub)
        try:
            self.assertIs(workloads.get("stub-kind"), stub)
        finally:
            workloads._REGISTRY.pop("stub-kind", None)

    def test_inventory_commands_of_all_kinds(self):
        cmds = workloads.inventory_commands(mode("H"), PLAN)
        names = [c["name"] for c in cmds]
        self.assertIn("vkmark-surface-equal-headless", names)
        for c in cmds:
            self.assertTrue({"name", "argv", "env", "context", "timeout_s"} <= set(c))
        rec = workloads.probe_result({"name": "other", "kind": "glmark2"}, 3, "")
        self.assertEqual(rec, {"name": "other", "rc": 3})

    def test_workloads_in_use(self):
        self.assertEqual(base.workloads_in_use(PLAN, mode("K", "headless")), ["gl-drm", "vk-kms"])
        self.assertEqual(base.workloads_in_use(PLAN, mode("H"))[:2], ["gl-2240", "vk-2240-shipped"])
        self.assertEqual(set(base.workloads_in_use({"workloads": {"a": {}}}, mode("H"))), {"a"})


class FakePrograms(WithShare):
    """The fakes take the real command lines and print what the parsers read."""

    def setUp(self):
        super().setUp()
        self.root = os.path.join(self.tmp, "root")
        os.makedirs(os.path.join(self.root, "fake"))
        os.makedirs(os.path.join(self.root, "run/t70pro"))
        with open(os.path.join(self.root, "run/t70pro/gfx-mode"), "w") as f:
            f.write("kms\n")
        self.scenario({"scene_time_s": 0.01})

    def scenario(self, data):
        with open(os.path.join(self.root, "fake/scenario.json"), "w") as f:
            json.dump(data, f)

    def env(self, extra=None):
        env = dict(os.environ, T70_BENCH_ROOT=self.root, PYTHONDONTWRITEBYTECODE="1",
                   PATH=FAKEBIN + os.pathsep + os.environ.get("PATH", ""))
        env.pop("T70_BENCH_STACK", None)
        env.update(extra or {})
        return env

    def run_step(self, kind, name, extra_env=None):
        spec = PLAN["workloads"][name]
        step = tempfile.mkdtemp(dir=self.tmp)
        work = workloads.get(kind)
        cmd = work.command(spec, step, mode("K"), PLAN)
        for fname, text in cmd.files.items():
            with open(os.path.join(step, fname), "w") as f:
                f.write(text)
        env = self.env(cmd.env)
        env.update(extra_env or {})
        out = subprocess.run(cmd.argv, env=env, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, timeout=60)
        with open(os.path.join(step, "stdout.txt"), "wb") as f:
            f.write(out.stdout)
        return out.returncode, work.parse(spec, step, mode("K"), PLAN)

    def test_glmark2_fake_parses(self):
        rc, p = self.run_step("glmark2", "gl-2240")
        self.assertEqual(rc, 0)
        self.assertTrue(p.ok, p.detail)
        self.assertEqual(p.renderer["renderer"], "Mali-G57 MC2 (Panfrost)")
        self.assertEqual(p.surface["size"], "2240x1400")
        self.assertEqual(p.surface["config"], glmark2.SURFACE_CONFIG)
        self.assertEqual(p.voids, [])
        self.assertFalse(os.path.exists(os.path.join(self.root, "fake/gpu-busy")))

    def test_vkmark_fake_parses_and_follows_the_wsi_variable(self):
        self.scenario({"scene_time_s": 0.01, "wsi_gain": 2.0})
        rc, equal = self.run_step("vkmark", "vk-2240-equal")
        self.assertEqual(rc, 0)
        self.assertTrue(equal.ok, equal.detail)
        rc, shipped = self.run_step("vkmark", "vk-2240-shipped")
        self.assertTrue(shipped.ok, shipped.detail)
        self.assertAlmostEqual(equal.scenes[0]["fps_lo"] / shipped.scenes[0]["fps_lo"], 2.0, places=2)

    def test_unsupported_scene(self):
        self.scenario({"scene_time_s": 0.01, "unsupported_scene": "jellyfish"})
        rc, p = self.run_step("glmark2", "gl-2240")
        self.assertTrue(p.ok, p.detail)
        self.assertEqual({s["key"]: s["status"] for s in p.scenes}["jellyfish"], "unsupported")

    def test_fail_after_the_header(self):
        self.scenario({"scene_time_s": 0.01, "fail": "vkmark"})
        rc, p = self.run_step("vkmark", "vk-2240-equal")
        self.assertEqual(rc, 1)
        self.assertFalse(p.ok)

    def test_probe_selects_the_named_format_or_falls_back(self):
        argv = vkmark.inventory_commands(mode("H"), PLAN)[0]["argv"]
        out = subprocess.run(argv, env=self.env(), stdout=subprocess.PIPE, timeout=60).stdout.decode()
        self.assertEqual(vkmark.parse_probe(out)["selected"], "B8G8R8A8Srgb")
        self.scenario({"scene_time_s": 0.01, "vk_formats": ["R8G8B8A8Unorm", "B8G8R8A8Unorm"]})
        out = subprocess.run(argv, env=self.env(), stdout=subprocess.PIPE, timeout=60).stdout.decode()
        self.assertEqual(vkmark.parse_probe(out)["selected"], "R8G8B8A8Unorm")

    def test_scene_header_is_flushed_before_the_scene_ends(self):
        self.scenario({"scene_time_s": 0.6})
        proc = subprocess.Popen(["glmark2-es2-wayland", "-b", "shading:shading=phong:duration=3.0"],
                                env=self.env(), stdout=subprocess.PIPE)
        try:
            data = b""
            deadline = time.monotonic() + 20
            while b"[shading]" not in data and time.monotonic() < deadline:
                ready, _, _ = select.select([proc.stdout], [], [], 0.5)
                if ready:
                    data += os.read(proc.stdout.fileno(), 4096)
            self.assertIn(b"[shading] duration=3.0:shading=phong:", data)
            self.assertFalse(data.endswith(b"\n"))
            self.assertTrue(os.path.exists(os.path.join(self.root, "fake/gpu-busy")))
        finally:
            proc.communicate(timeout=20)
        self.assertFalse(os.path.exists(os.path.join(self.root, "fake/gpu-busy")))

    def test_unknown_option_is_refused(self):
        out = subprocess.run(["vkmark", "--winsys", "headless", "--no-such-option"],
                             env=self.env(), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             timeout=60)
        self.assertNotEqual(out.returncode, 0)


if __name__ == "__main__":
    unittest.main()
