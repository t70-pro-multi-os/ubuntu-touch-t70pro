# gpubench.workloads.glmark2: glmark2's command line and the reading of its output
# SPDX-License-Identifier: GPL-3.0-or-later
"""glmark2 as a workload: one process runs an untimed scene and then the
scenes of a list, each for a fixed time.

    <binary> --off-screen -s <size> --frame-end finish
        --visual-config red=8:green=8:blue=8:alpha=8:buffer=32:depth=24:stencil=0:samples=0
        --results fps:cpu:shader -f <step directory>/benchmarks.txt

The render target is named, not left to the driver: glmark2 otherwise takes
the EGL configuration that scores best, which differs between drivers.
Off-screen frames end with glFinish, so a frame is counted when the GPU has
drawn it. The scenes come from a file because glmark2 takes every non-empty
line of it as a benchmark; the file therefore has no comments.

The first scene of the file is not counted. It runs in the same process,
right before the counted scenes, so a frequency governor has reached the
frequency it gives this load when the first counted scene starts.

A scene's value is its frame time, which glmark2 prints with three decimals:
t ms stands for [t - 0.0005, t + 0.0005]. The FPS number of the same line is
the frame rate rounded up to a whole number, and the score is a mean of
whole numbers: neither is read. The values are taken from the program's
output; the command asks glmark2 for no results file.

The Surface Config line describes the window's EGL configuration. An
off-screen run draws into a framebuffer object of the size printed as
Surface Size; glmark2 derives its colour and depth formats from that
configuration and from what the driver supports, and prints them only in
its debug output.
"""
import os
import re

from gpubench.workloads import base

VISUAL = (("red", 8), ("green", 8), ("blue", 8), ("alpha", 8),
          ("buffer", 32), ("depth", 24), ("stencil", 0), ("samples", 0))
VISUAL_CONFIG = ":".join("%s=%d" % kv for kv in VISUAL)
# The same configuration as glmark2 prints it.
SURFACE_CONFIG = "buf=32 r=8 g=8 b=8 a=8 depth=24 stencil=0 samples=0"
RESULTS = "fps:cpu:shader"
BENCHMARK_FILE = "benchmarks.txt"
# Half of the last printed digit of a frame time, in ms.
FRAME_MS_HALF_STEP = 0.0005

# glmark2 writes "[scene] options:" when a scene starts; the first complete
# scene line is the end of the untimed scene.
PREROLL_START = r"^\["
TIMED_START = r"^\[.*FrameTime: "

_FPS = re.compile(r"FPS: (\d+) FrameTime: (\S+) ms")
_CPU = re.compile(r"\(User: (\S+) ms, System: (\S+) ms\) CpuBusy: (-?\d+)%")
_SHADER = re.compile(r"ShaderCompTime: (\S+) ms")
_UNSUPPORTED = re.compile(r"\bUnsupported\b")
_SETUP_FAILED = re.compile(r"\bSet up failed\b")


def _benchmarks(spec):
    scenes, duration, preroll, preroll_s = base.need(
        spec, "scenes", "duration_s", "preroll", "preroll_s")
    keys = base.scene_list(scenes)
    return [base.benchmark(preroll, preroll_s)] + [base.benchmark(k, duration) for k in keys], keys


def command(spec, step_dir, mode, plan):
    """The command of 'spec'. An entry without "offscreen": true draws into
    the window the flavour gives it: no --off-screen, and the frame ends the
    way the flavour ends it (a buffer swap)."""
    binary, timeout_s = base.need(spec, "binary", "timeout_s")
    benchmarks, _ = _benchmarks(spec)
    offscreen = spec.get("offscreen") is True
    argv = [binary]
    if offscreen:
        argv.append("--off-screen")
    if spec.get("size"):
        argv += ["-s", str(spec["size"])]
    if offscreen:
        argv += ["--frame-end", "finish"]
    argv += ["--visual-config", VISUAL_CONFIG, "--results", RESULTS,
             "-f", os.path.join(step_dir, BENCHMARK_FILE)]
    return base.Command(
        argv=argv, env={}, timeout_s=int(timeout_s), offscreen=offscreen,
        context=spec.get("context", "session"), variant="",
        files={BENCHMARK_FILE: "\n".join(benchmarks) + "\n"},
        preroll_start=PREROLL_START, timed_start=TIMED_START)


def _number(text):
    try:
        value = float(text)
    except ValueError:
        return None
    return value if value == value and value not in (float("inf"), float("-inf")) else None


def scene_result(body):
    """A scene's values from the output after its header, or None when the
    scene did not report. A frame time at or below half of its last digit
    has no upper end and is no value."""
    m = _FPS.search(body)
    if m is None:
        if _SETUP_FAILED.search(body):
            return {"status": "failed"}
        if _UNSUPPORTED.search(body):
            return {"status": "unsupported"}
        return None
    frame_ms = _number(m.group(2))
    if frame_ms is None or frame_ms <= FRAME_MS_HALF_STEP:
        return {"status": "failed"}
    result = {"status": "ok", "frame_ms": frame_ms,
              "fps_lo": 1000.0 / (frame_ms + FRAME_MS_HALF_STEP),
              "fps_hi": 1000.0 / (frame_ms - FRAME_MS_HALF_STEP)}
    cpu = _CPU.search(body)
    if cpu:
        result["cpu_busy"] = int(cpu.group(3))
    shader = _SHADER.search(body)
    if shader:
        result["shader_ms"] = _number(shader.group(1))
    return result


def parse(spec, step_dir, mode, plan):
    """What stdout.txt of the step says. A missing or cut-off file gives a
    record with ok false and what is there."""
    parsed = base.Parsed()
    try:
        benchmarks, keys = _benchmarks(spec)
    except base.WorkloadError as e:
        parsed.detail = str(e)
        return parsed
    text = base.read_output(step_dir)
    if text is None:
        parsed.detail = "no output file"
        return parsed

    head = base.head_of(text)
    renderer = base.header_value(head, "GL_RENDERER")
    if renderer:
        parsed.renderer = {"api": "gles", "vendor": base.header_value(head, "GL_VENDOR"),
                           "renderer": renderer, "version": base.header_value(head, "GL_VERSION")}
    offscreen = spec.get("offscreen") is True
    size = (base.header_value(head, "Surface Size") or "").split(" ")[0]
    config = base.header_value(head, "Surface Config")
    if size or config:
        parsed.surface = {"size": size or None, "config": config,
                          "frame_end": "finish" if offscreen else "default"}
    if "Failed to set swap interval" in text:
        parsed.flags.append("swap_interval_not_set")
    if size and spec.get("size") and size != str(spec["size"]):
        parsed.flags.append("surface_size_not_requested")
    if config and config != SURFACE_CONFIG:
        parsed.flags.append("surface_config_not_requested")

    parsed.scenes, problems, flags = base.match_scenes(text, benchmarks, keys, scene_result)
    parsed.flags += flags
    if not renderer:
        problems.insert(0, "no GL_RENDERER line")
    if not base.has_score(text):
        problems.append("no score line: the program did not run to its end")
    parsed.ok = not problems
    parsed.detail = base.summarize(problems)
    parsed.voids = base.check_renderer(parsed.renderer, mode.stack, plan.get("expected") or {})
    return parsed
