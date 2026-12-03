# runner_stubs: stand-ins for the conditions' and steps' modules in the runner's tests.
# SPDX-License-Identifier: GPL-3.0-or-later
"""A copy of the runner's modules with small stand-ins for the others.

The runner's tests must pass without the conditions' and steps' modules.
build(dir, package) writes a package named `package` into dir: the runner's
own files from the tree, and stand-ins that keep to the interfaces the
runner calls (modes, conditions, gates, state, workloads, compare). The
stand-ins read $T70_BENCH_ROOT/fake/stub.json:

  preflight          the list Conditions.preflight() returns
  gate_fail          that many gates in a row do not open
  gate_stop_boot     a closed gate carries stop_boot
  prepare_fail       {condition: code}: prepare() raises ConditionError(code)
  release_fail       release() reports the pin as not put back
  voids              [{"dir": regex, "rule": name, "stop_boot"?, "stop_block"?}]:
                     judge() returns them for steps whose directory matches
  methods            further pin methods next_method() hands out

The stand-in condition writes the pinned value into /sys/stub/pin of the
fake root (through the state file, as the real one does) and puts the value
from before back on release().
"""
import os
import shutil

MINE = ("__init__.py", "paths.py", "tools.py", "records.py", "kmsg.py", "plan.py", "runner.py",
        "launcher.py", "inventory.py", "trend.py")

MODES = r'''
import os
import pwd
from dataclasses import dataclass

from . import paths


@dataclass(frozen=True)
class Mode:
    stack: str
    session: str
    boot_id: str
    chip: str
    user: object
    uid: object
    gid: object


class ModeError(Exception):
    def __init__(self, detail):
        super().__init__(detail)
        self.detail = detail


def detect(plan):
    stack = os.environ.get("T70_BENCH_STACK") or ("K" if paths.read("/run/t70pro/gfx-mode") == "kms" else "H")
    if stack not in ("H", "K", "X"):
        raise ModeError("unknown stack %s" % stack)
    session = "headless" if paths.read("/run/t70pro/gpu-session") == "headless" else "lomiri"
    uid = os.getuid()
    user = pwd.getpwuid(uid).pw_name if session == "lomiri" else None
    return Mode(stack=stack, session=session, boot_id=paths.read("/proc/sys/kernel/random/boot_id", "") or "",
                chip="MT6789", user=user, uid=uid if user else None, gid=os.getgid() if user else None)


def shell_pids(mode):
    return {"lomiri": []}
'''

STATE = r'''
import json
import os
import signal
import types

from . import paths, records, tools


class ConditionError(Exception):
    def __init__(self, code, detail=""):
        super().__init__(code)
        self.code = code
        self.detail = detail


def _file():
    return os.path.join(paths.run_dir(), "applied.json")


def _boot():
    return paths.read("/proc/sys/kernel/random/boot_id", "") or ""


def entries():
    data = records.read_json(_file())
    if not isinstance(data, dict) or data.get("boot_id") != _boot():
        return []
    return list(data.get("entries") or [])


def _save(items):
    records.replace_json(_file(), {"schema": 1, "boot_id": _boot(), "runner_pid": os.getpid(), "entries": items})


def add(entry):
    items = entries()
    if any(e["id"] == entry["id"] for e in items):
        if entry["kind"] == "write":
            return
        items = [e for e in items if e["id"] != entry["id"]]
    items.append(dict(entry))
    _save(items)


def remove(entry_id):
    items = entries()
    left = [e for e in items if e["id"] != entry_id]
    if len(left) != len(items):
        _save(left)


def restore_one(e):
    if e["kind"] == "write":
        paths.write(e["path"], e["value"])
    elif e["kind"] == "kill":
        try:
            os.kill(int(e["pid"]), signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            pass
        try:
            os.waitpid(int(e["pid"]), 0)
        except (ChildProcessError, OSError):
            pass
    elif e["kind"] == "user_unit":
        tools.run_user(types.SimpleNamespace(uid=e.get("uid"), gid=None),
                       ["systemctl", "--user", "stop", e["unit"]], timeout=10)


def restore_all():
    failures = []
    for e in reversed(entries()):
        try:
            restore_one(e)
            remove(e["id"])
        except Exception as err:
            failures.append({"id": e["id"], "path": e.get("path"), "wanted": e.get("value"),
                             "found": None, "detail": str(err)})
    return failures
'''

CONDITIONS = r'''
import json
import os
import time

from . import paths, records, state
from .state import ConditionError

PIN = "/sys/stub/pin"


def scenario():
    return records.read_json(paths.root("/fake/stub.json")) or {}


def _counter(name):
    path = paths.root("/fake/stub-count-" + name)
    try:
        n = int(open(path).read())
    except (OSError, ValueError):
        n = 0
    with open(path, "w") as f:
        f.write(str(n + 1))
    return n


class Probe:
    def __init__(self, step_dir, pid, offscreen):
        self.step_dir = step_dir
        self.pid = pid
        self.offscreen = offscreen
        self.marks = {}

    def mark(self, name):
        self.marks.setdefault(name, time.monotonic())

    def end(self):
        records.write_once(os.path.join(self.step_dir, "sampler.csv"), "t_mono,mark\n%.3f,%s\n" % (
            time.monotonic(), ",".join(sorted(self.marks))))
        return {"window": {"go_mono": self.marks.get("go"), "timed_start_mono": self.marks.get("timed_start"),
                           "end_mono": time.monotonic(), "flags": [] if "timed_start" in self.marks else ["no_timed_start"]},
                "marks": sorted(self.marks, key=self.marks.get), "dir": os.path.basename(self.step_dir),
                "shell": {"gpu_kind": "engine_ns", "gpu_share": 0.0}, "pid": self.pid}


class Conditions:
    def __init__(self, plan, mode, boot_dir):
        self.plan, self.mode, self.boot_dir = plan, mode, boot_dir
        self.current = None
        self.before = None
        self.methods = list(scenario().get("methods") or [])

    def preflight(self):
        return list(scenario().get("preflight") or [])

    def describe(self, out_dir):
        return {"stub": True}

    def start_temps(self):
        return {"temps": {"gpu2": 40.0}, "battery": {"percent": 90}, "brightness": 100}

    def wait_for_start_temps(self, ref):
        return {"ok": True, "waited_s": 0.0, "now": self.start_temps()}

    def prepare(self, name):
        fail = (scenario().get("prepare_fail") or {}).get(name)
        if fail:
            raise ConditionError(fail, "stand-in refuses %s" % name)
        cond = self.plan["conditions"][name]
        value = str(cond["gpu"].get("mhz", cond["gpu"]["mode"]))
        self.before = paths.read(PIN)
        state.add({"id": "pin", "kind": "write", "path": PIN, "value": self.before})
        paths.write(PIN, value)
        self.current = name
        return {"condition": name, "title": cond.get("title", ""),
                "gpu": {"mode": cond["gpu"]["mode"], "method": "stub", "pinned_hz": None, "limit_hz": None},
                "cpu_floor": None, "dram_floor_hz": None, "k_profiling": None, "h_job_trace": None}

    def next_method(self):
        if not self.methods:
            return None
        return {"mode": "pin", "method": self.methods.pop(0), "pinned_hz": None, "limit_hz": None}

    def gate(self, offscreen):
        sc = scenario()
        if _counter("gate") < int(sc.get("gate_fail", 0)):
            return {"ok": False, "fail": ["idle"], "stop_boot": bool(sc.get("gate_stop_boot")),
                    "flags": [], "waited_s": 0.0}
        return {"ok": True, "fail": [], "flags": [], "waited_s": 0.0, "stop_boot": False}

    def begin(self, step_dir, pid, offscreen, panel_probe=True):
        return Probe(step_dir, pid, offscreen)

    def release(self):
        if self.current is None:
            return []
        self.current = None
        entry = next((e for e in state.entries() if e["id"] == "pin"), None)
        if entry is not None:
            paths.write(PIN, entry["value"])
            state.remove("pin")
        if scenario().get("release_fail"):
            return [{"id": "pin", "path": PIN, "wanted": self.before, "found": "x",
                     "detail": "stand-in keeps the pin"}]
        return []

    def close(self):
        return self.release()
'''

GATES = r'''
import re

from . import paths, records


def context(stack, condition, applied, offscreen, timed, measure=True, preroll_not_ok=False):
    applied = applied or {}
    gpu = applied.get("gpu") or {}
    return {"stack": stack, "condition": condition, "offscreen": bool(offscreen),
            "pinned_hz": gpu.get("pinned_hz"), "limit_hz": gpu.get("limit_hz"),
            "cpu_floor": applied.get("cpu_floor"), "cpu_top_khz": applied.get("cpu_top_khz"),
            "dram_floor_hz": applied.get("dram_floor_hz"), "timed": bool(timed),
            "measure": bool(measure), "preroll_not_ok": bool(preroll_not_ok)}


def evidence_flags(evidence, ctx, voids=None, rules=None):
    flags = set(((evidence or {}).get("window") or {}).get("flags") or [])
    shell = (evidence or {}).get("shell") or {}
    drawing = any(v.get("rule") == "shell_drawing" for v in voids or [])
    if (ctx or {}).get("offscreen") and "gpu_kind" in shell and shell["gpu_kind"] is None and not drawing:
        flags.add("shell_reading_indirect")
    return sorted(flags)


def judge(evidence, rules, ctx):
    sc = records.read_json(paths.root("/fake/stub.json")) or {}
    out = []
    for v in sc.get("voids") or []:
        if re.search(v["dir"], evidence.get("dir", "")):
            item = {"rule": v["rule"], "detail": "stand-in", "stop_boot": bool(v.get("stop_boot"))}
            if v.get("stop_block"):
                item["stop_block"] = True
            out.append(item)
    return out


def kernel_findings(lines, patterns):
    return {"gpu_errors": [], "safe_point": False}
'''

WORKLOADS = r'''
import os

from .base import Command, Parsed

_REGISTRY = {}
SCRIPT = ("printf '[pre] warm:'; sleep 0.05; printf ' FPS: 50 FrameTime: 20.000 ms\\n'; "
          "sleep 0.02; printf '[scene] s: FPS: 100 FrameTime: 10.000 ms\\n'")


class Stub:
    def command(self, spec, step_dir, mode, plan):
        script = "exec sleep 600" if spec.get("hang") else SCRIPT
        return Command(argv=["sh", "-c", script], env={"STUB_VAR": "1"}, timeout_s=int(spec.get("timeout_s", 10)),
                       offscreen=True, context=spec.get("context", "session"), variant="",
                       files={"benchmarks.txt": "s\n"}, preroll_start=r"^\[", timed_start=r"FrameTime: ")

    def parse(self, spec, step_dir, mode, plan):
        try:
            text = open(os.path.join(step_dir, "stdout.txt")).read()
        except OSError:
            text = ""
        ok = "[scene] s: FPS: 100 FrameTime: 10.000 ms" in text
        scenes = [{"key": "s", "name": "s", "status": "ok", "fps_lo": 1000 / 10.0005,
                   "fps_hi": 1000 / 9.9995, "frame_ms": 10.0, "cpu_busy": None, "shader_ms": None}] if ok else []
        return Parsed(ok=ok, detail="" if ok else "no scene line", renderer={"api": "gles", "renderer": "stub"},
                      surface={}, scenes=scenes, voids=list(spec.get("parse_voids") or []), flags=[])

    def inventory_commands(self, mode, plan):
        return [{"name": "stub-probe", "argv": ["sh", "-c", "echo probe"], "env": {}, "context": "session",
                 "timeout_s": 5}]


def register(kind, workload):
    _REGISTRY[kind] = workload


def get(kind):
    return _REGISTRY[kind]


def kinds():
    return sorted(_REGISTRY)


def inventory_commands(mode, plan):
    out = []
    for w in _REGISTRY.values():
        fn = getattr(w, "inventory_commands", None)
        if fn:
            out.extend(fn(mode, plan))
    return out


register("stubmark", Stub())
'''

BASE = r'''
from dataclasses import dataclass, field


@dataclass
class Command:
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
    ok: bool = False
    detail: str = ""
    renderer: dict = field(default_factory=dict)
    surface: dict = field(default_factory=dict)
    scenes: list = field(default_factory=list)
    voids: list = field(default_factory=list)
    flags: list = field(default_factory=list)
'''

COMPARE = r'''
import glob
import os

from . import records


class RoundError(Exception):
    pass


def main(round_dir, plan_path=None, rejudge=False, out_dir=None):
    if not os.path.isfile(os.path.join(round_dir, "plan.json")):
        raise RoundError("%s is no round" % round_dir)
    counts = {}
    for path in glob.glob(os.path.join(round_dir, "*", "[0-9][0-9][0-9]-*", "result.json")):
        res = records.read_json(path) or {}
        if res.get("phase") == "measure":
            counts[res.get("status")] = counts.get(res.get("status"), 0) + 1
    records.replace_text(os.path.join(out_dir or round_dir, "REPORT.txt"),
                         "".join("%s %d\n" % kv for kv in sorted(counts.items())))
    return 0
'''

STUBS = {"modes.py": MODES, "state.py": STATE, "conditions.py": CONDITIONS, "gates.py": GATES,
         "workloads/__init__.py": WORKLOADS, "workloads/base.py": BASE, "compare.py": COMPARE}
HEAD = "# Test stand-in.\n# SPDX-License-Identifier: GPL-3.0-or-later\n"


def build(lib, directory, package="gpubench"):
    """Writes the package into directory/package; returns directory."""
    pkg = os.path.join(directory, package)
    os.makedirs(os.path.join(pkg, "workloads"), exist_ok=True)
    for name in MINE:
        shutil.copyfile(os.path.join(lib, "gpubench", name), os.path.join(pkg, name))
    for name, text in STUBS.items():
        with open(os.path.join(pkg, name), "w", encoding="utf-8") as f:
            f.write(HEAD + text)
    return directory
