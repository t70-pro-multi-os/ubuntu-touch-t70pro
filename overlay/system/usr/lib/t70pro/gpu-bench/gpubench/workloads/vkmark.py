# gpubench.workloads.vkmark: vkmark's command line and the reading of its output
# SPDX-License-Identifier: GPL-3.0-or-later
"""vkmark as a workload: one process runs an untimed scene and then the
scenes of a list, each for a fixed time.

    <binary> --winsys <winsys> -s <size> -p <present> --pixel-format <format>
        -b <untimed scene>:duration=<s> -b <scene>:duration=<s> ...

The swapchain's pixel format and present mode are named, not left to the
driver. vkmark takes a format name it does not know as "choose the best"
without a message, and prints the format it used only with -d. A counted
run never gets -d: with it vkmark loads the validation layer when one is
installed and adds a debug messenger, which is work inside the timed loop.
The surface of a result is therefore the request, and a separate short run
with -d that is not counted (inventory_commands) records which format each
variant gets; compare sets a line void when that is not the named one.

Every swapchain goes through the driver's window-system code, also the
headless one. The two stacks do not have the same code there, so a workload
names a variant ("wsi" in its plan entry, the variables in the plan's
"wsi_env"), the variant is part of the result, and results of different
variants are never set against each other across stacks.

vkmark prints whole frames per second and derives the frame time it prints
from that number: a value n stands for the interval [n, n + 1). A scene that
reports 0 has no lower end and is no value.
"""
import re

from gpubench.workloads import base

# vkmark writes "[scene] options:" when a scene starts; the first complete
# scene line is the end of the untimed scene.
PREROLL_START = r"^\["
TIMED_START = r"^\[.*FPS: "

PROBE_SCENE = "clear:duration=0.5"
PROBE_SIZE = "64x64"
PROBE_TIMEOUT_S = 60

_FPS = re.compile(r"FPS: (\d+) FrameTime: \S+ ms")
_EXCEPTION = re.compile(r"Failed with exception: (.*)")


def _benchmarks(spec):
    scenes, duration, preroll, preroll_s = base.need(
        spec, "scenes", "duration_s", "preroll", "preroll_s")
    keys = base.scene_list(scenes)
    return [base.benchmark(preroll, preroll_s)] + [base.benchmark(k, duration) for k in keys], keys


def wsi_variant(name, plan):
    """The environment and the report label of WSI variant 'name'.

    The label names what the driver is told (the value of
    MESA_VK_WSI_DEBUG) and the variant's own name when it is told nothing.
    """
    table = plan.get("wsi_env") or {}
    if name not in table:
        raise base.WorkloadError("no WSI variant %r in the plan's wsi_env" % (name,))
    env = {str(k): str(v) for k, v in table[name].items()}
    return env, "wsi=" + (env.get("MESA_VK_WSI_DEBUG") or name)


def command(spec, step_dir, mode, plan):
    """The command of 'spec'. Size, present mode and pixel format are given
    when the entry has them; without them vkmark takes the window system's
    own (the display's mode on KMS)."""
    binary, winsys, timeout_s = base.need(spec, "binary", "winsys", "timeout_s")
    benchmarks, _ = _benchmarks(spec)
    env, variant = wsi_variant(spec.get("wsi", "shipped"), plan)
    argv = [binary, "--winsys", str(winsys)]
    if spec.get("size"):
        argv += ["-s", str(spec["size"])]
    if spec.get("present"):
        argv += ["-p", str(spec["present"])]
    if spec.get("pixel_format"):
        argv += ["--pixel-format", str(spec["pixel_format"])]
    for b in benchmarks:
        argv += ["-b", b]
    return base.Command(
        argv=argv, env=env, timeout_s=int(timeout_s), offscreen=spec.get("offscreen") is True,
        context=spec.get("context", "session"), variant=variant, files={},
        preroll_start=PREROLL_START, timed_start=TIMED_START)


def scene_result(body):
    """A scene's values from the output after its header, or None when the
    scene did not report."""
    m = _FPS.search(body)
    if m is None:
        return {"status": "failed"} if _EXCEPTION.search(body) else None
    fps = int(m.group(1))
    if fps < 1:
        return {"status": "failed"}
    return {"status": "ok", "fps_lo": float(fps), "fps_hi": float(fps + 1)}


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
    device = base.header_value(head, "Device Name")
    if device:
        parsed.renderer = {"api": "vulkan", "device": device,
                           "vendor_id": base.header_value(head, "Vendor ID"),
                           "device_id": base.header_value(head, "Device ID"),
                           "driver_version": base.header_value(head, "Driver Version")}
    parsed.surface = {"size": spec.get("size"), "format": spec.get("pixel_format"),
                      "present": spec.get("present")}

    parsed.scenes, problems, flags = base.match_scenes(text, benchmarks, keys, scene_result)
    parsed.flags += flags
    if not device:
        problems.insert(0, "no Device Name line")
    if not base.has_score(text):
        problems.append("no score line: the program did not run to its end")
    parsed.ok = not problems
    parsed.detail = base.summarize(problems)
    parsed.voids = base.check_renderer(parsed.renderer, mode.stack, plan.get("expected") or {})
    return parsed


def format_key(name):
    """A pixel format name in the form two spellings of one format share.

    vkmark compares names after removing "_" and upper-casing them, so
    B8G8R8A8_SRGB, b8g8r8a8_srgb and B8G8R8A8Srgb are one format. vulkan-hpp
    prints a format with or without a leading "e" (eB8G8R8A8Srgb); a leading
    lower-case "e" before a capital letter or a digit is that prefix.
    """
    if not name:
        return ""
    name = str(name).strip()
    if len(name) > 1 and name[0] == "e" and (name[1].isupper() or name[1].isdigit()):
        name = name[1:]
    return name.replace("_", "").upper()


def variant_key(spec):
    """What a probe stands for: (wsi, winsys, pixel_format, present)."""
    return (spec.get("wsi") or "shipped", spec.get("winsys"),
            spec.get("pixel_format"), spec.get("present"))


def inventory_commands(mode, plan):
    """One short run with -d per distinct (wsi, winsys, pixel_format,
    present) of the vkmark workloads that a boot of this mode runs.

    The probe names the same format and present mode as the counted runs and
    has the variant's environment. Its "Available surface format" lines say
    what the surface offers and its "Selected swapchain format" line which
    format vkmark took. vkmark turns a format name it does not know into its
    own choice without a message, and a run without -d does not print the
    format it used: the probe is the record that the named format is the
    one drawn into. These runs are not counted.

    Each entry: {"name", "argv", "env", "context", "timeout_s", "wsi",
    "winsys", "named", "present", "workloads"}; "named" is the format the
    counted runs name (None when they name none).
    """
    workloads = plan.get("workloads") or {}
    variants = {}
    for name in base.workloads_in_use(plan, mode):
        spec = workloads.get(name)
        if not isinstance(spec, dict) or spec.get("kind") != "vkmark":
            continue
        key = variant_key(spec)
        entry = variants.setdefault(key, {"binary": spec.get("binary") or "vkmark",
                                          "context": spec.get("context") or "session",
                                          "workloads": []})
        entry["workloads"].append(name)

    taken = {}
    for key in variants:
        short = "vkmark-surface-%s-%s" % (key[0], key[1])
        taken[short] = taken.get(short, 0) + 1
    commands = []
    for key, entry in variants.items():
        wsi, winsys, pixel_format, present = key
        name = "vkmark-surface-%s-%s" % (wsi, winsys)
        if taken[name] > 1:
            name += "-%s-%s" % (format_key(pixel_format).lower() or "any", present or "any")
        env, _ = wsi_variant(wsi, plan)
        argv = [entry["binary"], "--winsys", str(winsys), "-s", PROBE_SIZE]
        if present:
            argv += ["-p", str(present)]
        if pixel_format:
            argv += ["--pixel-format", str(pixel_format)]
        argv += ["-d", "-b", PROBE_SCENE]
        commands.append({
            "name": name, "argv": argv, "env": env, "context": entry["context"],
            "timeout_s": PROBE_TIMEOUT_S, "wsi": wsi, "winsys": winsys,
            "named": pixel_format, "present": present, "workloads": entry["workloads"]})
    return commands


_AVAILABLE = re.compile(r"Available surface format (\S+)")
_SELECTED = re.compile(r"Selected swapchain format (\S+)")


def parse_probe(text):
    """The formats of a probe's output: {"available": [...], "selected"}."""
    text = text or ""
    selected = _SELECTED.findall(text)
    return {"available": _AVAILABLE.findall(text),
            "selected": selected[-1] if selected else None}


def probe_result(command, rc, text):
    """The inventory's record of a probe: {"name", "named", "selected",
    "available", "rc", "wsi", "winsys", "present", "as_named"}. as_named is
    true when the selected format is the named one, false when it is
    another, None when the probe names no format or printed none."""
    found = parse_probe(text)
    named = command.get("named")
    as_named = None
    if named and found["selected"]:
        as_named = format_key(found["selected"]) == format_key(named)
    return {"name": command.get("name"), "named": named, "selected": found["selected"],
            "available": found["available"], "rc": rc, "wsi": command.get("wsi"),
            "winsys": command.get("winsys"), "present": command.get("present"),
            "as_named": as_named}
