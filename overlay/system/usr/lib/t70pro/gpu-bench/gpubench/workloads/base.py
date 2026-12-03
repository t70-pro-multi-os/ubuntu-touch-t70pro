# gpubench.workloads.base: the records a workload exchanges with the runner
# SPDX-License-Identifier: GPL-3.0-or-later
"""What a workload hands the runner (Command), what it reads back from the
program's output (Parsed), and what the glmark2 and vkmark workloads share:
scene lists, the scene lines of the output, and the renderer check.

Both programs come from the same author and log the same way: a scene's
"[name] options:" is written and flushed when the scene starts, and the rest
of that line when it ends. A scene of the output is therefore a header and
whatever follows it up to the next header; a header with nothing after it is
a scene the program did not finish.

The scenes of a run are fixed by a list file, one scene per line as the
program takes it. That line is the scene's key in every record and report.
The program prints a scene differently (its options in alphabetical order,
the duration among them), so scenes are matched to the list by position and
the printed name is only checked against the list's.
"""
import os
import re
from dataclasses import dataclass, field

from gpubench import paths

SOFTWARE_RENDERER = "software_renderer"
UNEXPECTED_RENDERER = "unexpected_renderer"
RENDERER_RULES = (SOFTWARE_RENDERER, UNEXPECTED_RENDERER)

# A scene header at the start of a line. Scene names start with a letter;
# bracketed time stamps of other loggers do not.
_HEADER = (r"^\[(?P<name>[A-Za-z][A-Za-z0-9_-]*)\] (?P<title>\S*)")
# vkmark's line for a benchmark whose scene it does not know. It stands where
# the scene's line would have been.
_SKIPPED = r"^(?:Warning: )?Skipping benchmark with invalid scene name(?: '(?P<bad>[^'\n]*)')?"
_TOKEN = re.compile(_HEADER + "|" + _SKIPPED, re.M)
_SCORE = re.compile(r"^\s*(?:glmark2|vkmark) Score: (\d+)", re.M)


class WorkloadError(ValueError):
    """A workload's plan entry or scene list cannot be used."""


@dataclass
class Command:
    """One program start, the same in both stacks.

    env holds only what this workload adds; in the "session" context the
    program gets it on top of the whole environment of the session user's
    manager, in the "system" context it is the program's environment.
    preroll_start is searched in the output as it arrives, also in a line
    that is not finished; timed_start is matched against complete lines.
    """
    argv: list
    env: dict = field(default_factory=dict)
    timeout_s: int = 300
    offscreen: bool = True
    context: str = "session"
    variant: str = ""
    files: dict = field(default_factory=dict)
    preroll_start: str = ""
    timed_start: str = ""


@dataclass
class Parsed:
    """What a program's output says about one run.

    ok means the program ran to its end and every scene of the list
    reported; a scene that reported "unsupported" or "failed" has reported.
    scenes has one entry per line of the scene list, in the list's order;
    the untimed first scene is not in it.
    """
    ok: bool = False
    detail: str = ""
    renderer: dict = field(default_factory=dict)
    surface: dict = field(default_factory=dict)
    scenes: list = field(default_factory=list)
    voids: list = field(default_factory=list)
    flags: list = field(default_factory=list)


def need(spec, *names):
    """The named entries of a workload's plan entry; all must be there."""
    missing = [n for n in names if spec.get(n) in (None, "")]
    if missing:
        raise WorkloadError("the workload's plan entry lacks " + ", ".join(missing))
    return [spec[n] for n in names]


def seconds(value):
    """A duration as both programs read it: decimal, at least one decimal."""
    text = "%.3f" % float(value)
    text = text.rstrip("0")
    return text + "0" if text.endswith(".") else text


def scene_list(name):
    """The scenes of list file <name>.txt, in order.

    Lines starting with # and empty lines are no scenes. A line carries no
    duration: the workload adds it, and two durations on one line would make
    the printed scene differ from the list's.
    """
    path = paths.share("scenes", name + ".txt")
    try:
        with open(path, encoding="utf-8") as f:
            lines = f.read().splitlines()
    except OSError as e:
        raise WorkloadError("scene list %s: %s" % (name, e.strerror or e)) from None
    scenes = []
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if "duration=" in line or " " in line:
            raise WorkloadError("scene list %s: not a scene without duration: %s" % (name, line))
        scenes.append(line)
    if not scenes:
        raise WorkloadError("scene list %s is empty" % name)
    if len(set(scenes)) != len(scenes):
        raise WorkloadError("scene list %s names a scene twice" % name)
    return scenes


def benchmark(scene, duration):
    """A scene of a list with its duration, as the programs take it."""
    return "%s:duration=%s" % (scene, seconds(duration))


def read_output(step_dir):
    """The program's output of a step, or None when there is none."""
    try:
        with open(os.path.join(step_dir, "stdout.txt"), "rb") as f:
            data = f.read()
    except OSError:
        return None
    return data.decode("utf-8", "replace").replace("\r\n", "\n").replace("\r", "\n")


def head_of(text):
    """The output before the first scene: the program's own header."""
    m = _TOKEN.search(text)
    return text[:m.start()] if m else text


def header_value(head, label):
    """The value of a "Label: value" line of the header, or None."""
    m = re.search(r"^[ \t]*%s:[ \t]*(.*?)[ \t]*$" % re.escape(label), head, re.M)
    return m.group(1) if m else None


def has_score(text):
    """Both programs print their score last: its line means the run ended."""
    return _SCORE.search(text) is not None


def scene_tokens(text):
    """The scenes of the output in order.

    Each is {"name", "printed", "options", "body", "skipped"}: body is the
    output between this scene's header and the next one, where the scene's
    result is; skipped marks vkmark's line for a scene it does not know.
    """
    matches = list(_TOKEN.finditer(text))
    tokens = []
    for i, m in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        if m.group("name") is None:
            tokens.append({"name": m.group("bad") or "", "printed": m.group(0).strip(),
                           "options": set(), "body": "", "skipped": True})
            continue
        title = m.group("title")
        if title.endswith(":"):
            title = title[:-1]
        tokens.append({"name": m.group("name"),
                       "printed": "[%s] %s" % (m.group("name"), title),
                       "options": set(title.split(":")),
                       "body": text[m.end():end], "skipped": False})
    return tokens


def _empty_scene(key):
    return {"key": key, "name": "", "status": "failed", "fps_lo": None, "fps_hi": None,
            "frame_ms": None, "cpu_busy": None, "shader_ms": None}


def match_scenes(text, benchmarks, keys, result_of):
    """Match the scenes of the output to the benchmarks asked for.

    benchmarks are the descriptions given to the program, the untimed scene
    first; keys are the list lines of the others. result_of(body) returns
    the scene's values, or None when the body holds no result.

    Returns (scenes, problems, flags). A benchmark and a scene of the output
    belong together when they are at the same position and the printed name
    is the benchmark's. A benchmark without a scene at its position did not
    report: the next benchmark is tried against the same scene, so one
    unknown scene name does not shift every scene after it. Any problem
    means the run is not a complete one.
    """
    tokens = scene_tokens(text)
    scenes, problems, flags = [], [], []
    j = 0
    for i, desc in enumerate(benchmarks):
        label = "the untimed scene" if i == 0 else "scene %d (%s)" % (i, keys[i - 1])
        row = _empty_scene(keys[i - 1]) if i else _empty_scene("")
        token = tokens[j] if j < len(tokens) else None
        want = desc.split(":", 1)[0]
        if token is not None and token["skipped"]:
            j += 1
            row["name"] = token["printed"]
            problems.append("%s: the program does not know the scene" % label)
        elif token is not None and token["name"] == want:
            j += 1
            row["name"] = token["printed"]
            result = result_of(token["body"])
            if result is None:
                problems.append("the output ends inside %s" % label)
            else:
                row.update(result)
                asked = set(desc.split(":")[1:])
                if not asked <= token["options"] and "scene_options_not_echoed" not in flags:
                    flags.append("scene_options_not_echoed")
        elif token is None:
            problems.append("%s did not report" % label)
        else:
            problems.append("%s did not report (the output has %s there)" % (label, token["printed"]))
        if i:
            scenes.append(row)
        elif row["status"] != "ok" and "preroll_not_ok" not in flags:
            flags.append("preroll_not_ok")
    if j < len(tokens):
        problems.append("%d scene line(s) of the output are not in the list, the first %s"
                        % (len(tokens) - j, tokens[j]["printed"]))
    return scenes, problems, flags


def workloads_in_use(plan, mode):
    """The names of the plan's workloads that a boot of this mode runs, in
    the order of the plan's boots and blocks.

    A boot of the plan is this mode's when its stack is the mode's (any
    stack on X, the machine without GPU clock control) and its session is
    the mode's ("lomiri" unless the boot names another). A plan whose boots
    name none of this mode's gives every workload of the plan.
    """
    stack = getattr(mode, "stack", None)
    session = getattr(mode, "session", None) or "lomiri"
    names = []
    for boot in (plan.get("boots") or {}).values():
        if not isinstance(boot, dict):
            continue
        if stack != "X" and boot.get("mode") != stack:
            continue
        if (boot.get("session") or "lomiri") != session:
            continue
        for block in boot.get("blocks") or []:
            items = block.get("items") if isinstance(block, dict) else None
            for item in items if isinstance(items, list) else []:
                name = item[0] if isinstance(item, (list, tuple)) and item else item
                if isinstance(name, str) and name not in names:
                    names.append(name)
    if not names:
        names = list((plan.get("workloads") or {}).keys())
    return names


def summarize(problems, limit=4):
    """Problems as one sentence; the first few name themselves."""
    if len(problems) <= limit:
        return "; ".join(problems)
    return "; ".join(problems[:limit]) + "; and %d more" % (len(problems) - limit)


def check_renderer(renderer, stack, expected):
    """The void rules a renderer falls under.

    A software renderer draws on the CPU, so its numbers say nothing about
    either GPU driver: void, except on stack X, which has no GPU. A renderer
    that is not the stack's own (the other driver, another GPU) is void as
    well. A software renderer is reported as that alone: it is the more
    exact reason. A run without a renderer line gets no rule here: it is not
    a complete run.
    """
    api = renderer.get("api")
    name = renderer.get("renderer") if api == "gles" else renderer.get("device")
    if not name:
        return []
    software = expected.get("software")
    stack_pattern = (expected.get(stack) or {}).get(api)
    try:
        if stack != "X" and software and re.search(software, name):
            return [{"rule": SOFTWARE_RENDERER,
                     "detail": "%s draws on the CPU" % name}]
        if stack_pattern and not re.search(stack_pattern, name):
            return [{"rule": UNEXPECTED_RENDERER,
                     "detail": "%s is not stack %s's %s renderer (%s)"
                               % (name, stack, api, stack_pattern)}]
    except re.error as e:
        return [{"rule": UNEXPECTED_RENDERER,
                 "detail": "the plan's renderer pattern does not compile: %s" % e}]
    return []
