# gpubench.trend: the mode K trend workloads that drive the display themselves.
# SPDX-License-Identifier: GPL-3.0-or-later
"""Workloads of the mode K trend boot: kmscube and vkcube.

Both take the KMS display for themselves, so they run in a boot without a
session (t70pro-gpu-mode session headless), as root, with Mesa's
environment (launcher.system_env). Root is needed because a headless boot
has no login session or logind seat to grant DRM master access on
/dev/dri/card*. Their results follow mode K from one image to the next;
they are never paired with a mode H result, because mode H has no free KMS
display to run them on.

kmscube -D <card> -c <frames> prints "Rendered <n> frames in <s> sec (<fps>
fps)"; the value is n over s, and s carries the rounding of its printed
decimals. vkcube --wsi display --c <frames> prints no rate; its value is the
frame count over the program's wall time from the start gate to its end,
which includes its start-up. Both present to the display, so the panel's
refresh bounds both values; the record says so ("vsync": true).

The KMS card is the DRM card whose driver is not panfrost (MediaTek's
display controller).
"""
import json
import os
import re

from . import paths
from . import workloads
from .workloads.base import Command, Parsed

RENDERED = re.compile(r"Rendered (\d+) frames in ([0-9]+(?:\.([0-9]+))?) sec \(([0-9.]+) fps\)")
GL_RENDERER = re.compile(r'^\s*renderer:\s*"(.*)"\s*$', re.M)
GL_VENDOR = re.compile(r'^\s*vendor:\s*"(.*)"\s*$', re.M)
GL_VERSION = re.compile(r'^\s*version:\s*"(.*)"\s*$', re.M)
VK_GPU = re.compile(r"^Selected GPU \d+:\s*(.*?)(?:,\s*type:.*)?$", re.M)


class TrendError(ValueError):
    """A trend step cannot be built on this tablet."""


def kms_card():
    """/dev/dri/cardN of the display controller, or None."""
    for card in paths.glob("/sys/class/drm/card[0-9]*"):
        name = card.rsplit("/", 1)[1]
        if "-" in name:
            continue
        try:
            driver = os.path.basename(os.readlink(paths.root(card + "/device/driver")).rstrip("/"))
        except OSError:
            continue
        if driver != "panfrost":
            return "/dev/dri/" + name
    return None


def _output(step_dir):
    try:
        with open(os.path.join(step_dir, "stdout.txt"), encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def _launch(step_dir):
    try:
        with open(os.path.join(step_dir, "launch.json"), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _frames(spec, default):
    try:
        frames = int(spec.get("frames", default))
    except (TypeError, ValueError):
        raise TrendError("frames must be a whole number")
    if frames < 1:
        raise TrendError("frames must be at least 1")
    return frames


def check_renderer(name, api, mode, plan):
    """(voids, flags) of the renderer check, with the patterns of plan["expected"]."""
    expected = plan.get("expected", {})
    if not name:
        return [], ["renderer_unknown"]
    stack = getattr(mode, "stack", "X")
    software = expected.get("software")
    if stack != "X" and software and re.search(software, name):
        return [{"rule": "software_renderer", "detail": "%s renders in software" % name}], []
    wanted = expected.get(stack, {}).get(api)
    if wanted and not re.search(wanted, name):
        return [{"rule": "unexpected_renderer",
                 "detail": "%s is not the %s renderer of stack %s (%s)" % (name, api, stack, wanted)}], []
    return [], []


def _scene(name, lo, hi, frame_ms):
    return {"key": name, "name": name, "status": "ok", "fps_lo": lo, "fps_hi": hi,
            "frame_ms": frame_ms, "cpu_busy": None, "shader_ms": None}


class Kmscube:
    """kmscube on the KMS card, a fixed number of frames."""

    def command(self, spec, step_dir, mode, plan):
        card = kms_card()
        if card is None:
            raise TrendError("no DRM card of the display controller")
        frames = _frames(spec, 600)
        return Command(argv=["kmscube", "-D", card, "-c", str(frames)], env={},
                       timeout_s=int(spec.get("timeout_s", frames // 20 + 60)), offscreen=False,
                       context="system", variant="", files={}, preroll_start="", timed_start="")

    def parse(self, spec, step_dir, mode, plan):
        text = _output(step_dir)
        renderer = {"api": "gles"}
        for key, pattern in (("renderer", GL_RENDERER), ("vendor", GL_VENDOR), ("version", GL_VERSION)):
            found = pattern.findall(text)
            renderer[key] = found[-1] if found else None
        voids, flags = check_renderer(renderer["renderer"], "gles", mode, plan)
        surface = {"vsync": True, "frames": _frames(spec, 600)}
        found = RENDERED.search(text)
        if not found:
            return Parsed(ok=False, detail="no \"Rendered ... frames\" line", renderer=renderer,
                          surface=surface, scenes=[], voids=voids, flags=flags)
        n = int(found.group(1))
        sec = float(found.group(2))
        half = 0.5 * 10 ** -len(found.group(3) or "")
        if n < 1 or sec - half <= 0:
            return Parsed(ok=False, detail="kmscube reports %d frames in %s s" % (n, found.group(2)),
                          renderer=renderer, surface=surface, scenes=[], voids=voids, flags=flags)
        scene = _scene("kmscube", n / (sec + half), n / (sec - half), sec * 1000.0 / n)
        return Parsed(ok=True, detail="", renderer=renderer, surface=surface, scenes=[scene],
                      voids=voids, flags=flags)


class Vkcube:
    """vkcube on the display through VK_KHR_display, a fixed number of frames."""

    def command(self, spec, step_dir, mode, plan):
        frames = _frames(spec, 300)
        return Command(argv=["vkcube", "--wsi", "display", "--c", str(frames)], env={},
                       timeout_s=int(spec.get("timeout_s", frames // 20 + 60)), offscreen=False,
                       context="system", variant="", files={}, preroll_start="", timed_start="")

    def parse(self, spec, step_dir, mode, plan):
        text = _output(step_dir)
        found = VK_GPU.findall(text)
        renderer = {"api": "vulkan", "device": found[-1] if found else None,
                    "vendor_id": None, "driver_version": None}
        voids, flags = check_renderer(renderer["device"], "vulkan", mode, plan)
        frames = _frames(spec, 300)
        surface = {"vsync": True, "frames": frames, "value": "frames over wall time"}
        launch = _launch(step_dir)
        wall = (launch.get("t") or {}).get("wall_s")
        rc = (launch.get("exit") or {}).get("rc")
        if rc != 0 or not wall:
            return Parsed(ok=False, detail="vkcube ended with %s after %s s" % (rc, wall),
                          renderer=renderer, surface=surface, scenes=[], voids=voids, flags=flags)
        # The wall time is stored to the millisecond.
        lo, hi = frames / (wall + 0.0005), frames / max(wall - 0.0005, 1e-6)
        scene = _scene("vkcube", lo, hi, wall * 1000.0 / frames)
        return Parsed(ok=True, detail="", renderer=renderer, surface=surface, scenes=[scene],
                      voids=voids, flags=flags)


workloads.register("kmscube", Kmscube())
workloads.register("vkcube", Vkcube())
