# gpubench.inventory: what this boot is, saved before its first step.
# SPDX-License-Identifier: GPL-3.0-or-later
"""The inventory step.

Two results can be compared only when the software under them is known.
The inventory saves, each as its own file in 000-inventory/: the kernel
version, the OS release, the versions of the packages the two stacks are
made of, the session manager's environment (every program of a step gets
it), what EGL, Vulkan and the Wayland compositor offer to a program of the
session, the untimed format probes of the workloads, the clock and limit
state of the GPU (Conditions.describe), the memory, the Qt and Mir variables
of the shell, and the files of each stack that decide how it draws. Then
result.json with a summary.

It never saves the kernel command line, bootconfig, serial numbers,
network addresses or anything of the modem: the records are meant to be
copied off the tablet.
"""
import os
import re
import stat
import time

from . import launcher
from . import modes
from . import paths
from . import plan as planmod
from . import records
from . import tools
from . import workloads

PACKAGES = ("mesa-libgallium", "libegl-mesa0", "libhybris", "hybris-vulkan",
            "mesa-vulkan-panvk-v9", "qtmir-qt5-mir2", "lomiri", "lomiri-system-compositor",
            "glmark2-es2-wayland", "vkmark", "repowerd")
SHELL_VARS = re.compile(r"^(QSG_|QT_|MIR_)")
HWC2_FILE = "/var/lib/lomiri-system-compositor/hwc2-device-composition"
GED_PARAM = "/sys/module/ged/parameters/gpu_opp_logs_enable"
TRACEFS = ("/sys/kernel/tracing", "/sys/kernel/debug/tracing")
JOB_EVENT = "events/mali/mali_job_slots_event"
AVAILABLE = re.compile(r"Available surface format\s+(\S+)")
SELECTED = re.compile(r"Selected swapchain format\s+(\S+)")


def _copy(out_dir, name, system_path, summary):
    text = paths.read_raw(system_path)
    if text is None:
        summary["missing"].append(system_path)
        return None
    records.write_once(os.path.join(out_dir, name), text)
    summary["files"].append(name)
    return text


def _save(out_dir, name, text, summary, mode=records.FILE_MODE):
    records.write_once(os.path.join(out_dir, name), text if text.endswith("\n") else text + "\n",
                       mode=mode)
    summary["files"].append(name)


def _environ(pid):
    try:
        with open(paths.root("/proc/%d/environ" % pid), "rb") as f:
            return records.parse_environ(f.read())
    except OSError:
        return None


def _process_cmdline(comm):
    """The command line of the first process with that kernel name, or None."""
    for path in paths.glob("/proc/[0-9]*/comm"):
        if paths.read(path) != comm[:15]:
            continue
        raw = paths.read_raw(path[:-len("comm")] + "cmdline")
        if raw:
            return " ".join(a for a in raw.split("\x00") if a)
    return None


def _probe_record(probe, rc, text):
    """{"name", "rc"} of a probe, with the formats a vkmark probe printed."""
    entry = {"name": probe.get("name"), "rc": rc}
    named = probe.get("named")
    available = AVAILABLE.findall(text)
    selected = SELECTED.findall(text)
    if named is not None or available or selected:
        entry.update({"named": named, "available": available,
                      "selected": selected[-1] if selected else None})
        for key in ("wsi", "winsys", "present"):
            if key in probe:
                entry[key] = probe[key]
    return entry


def _ls_l(system_dir):
    lines = []
    for name in sorted(os.listdir(paths.root(system_dir))):
        path = os.path.join(paths.root(system_dir), name)
        try:
            st = os.lstat(path)
        except OSError:
            continue
        kind = stat.filemode(st.st_mode)
        dev = ""
        if stat.S_ISCHR(st.st_mode) or stat.S_ISBLK(st.st_mode):
            dev = "%d, %d" % (os.major(st.st_rdev), os.minor(st.st_rdev))
        lines.append("%s %s:%s %s %s" % (kind, st.st_uid, st.st_gid, dev or st.st_size, name))
    return "\n".join(lines) + "\n"


def _context(mode):
    return "session" if getattr(mode, "uid", None) is not None else "system"


def run(out_dir, mode, plan, plan_text, conds):
    """Writes the inventory into out_dir (created) and returns its summary."""
    started = time.monotonic()
    records.mkdirs(out_dir)
    summary = {"schema": 1, "kind": "inventory", "stack": mode.stack, "session": mode.session,
               "chip": mode.chip, "boot_id": mode.boot_id, "user": mode.user,
               "files": [], "missing": [], "errors": [], "probes": [], "packages": {},
               "plan_sha256": planmod.sha256(plan_text), "t_wall": launcher.utc_now()}
    context = _context(mode)

    def guarded(what, fn):
        try:
            fn()
        except Exception as err:  # one missing piece never costs the rest
            summary["errors"].append("%s: %s: %s" % (what, type(err).__name__, err))

    guarded("version", lambda: _copy(out_dir, "proc-version.txt", "/proc/version", summary))
    guarded("os-release", lambda: _copy(out_dir, "os-release.txt", "/etc/os-release", summary))
    guarded("meminfo", lambda: _copy(out_dir, "meminfo.txt", "/proc/meminfo", summary))

    def packages():
        rc, out = tools.run(["dpkg-query", "-W"] + list(PACKAGES), timeout=30)
        _save(out_dir, "packages.txt", out, summary)
        for line in out.splitlines():
            parts = line.split("\t")
            if len(parts) == 2 and parts[0].split(":")[0] in PACKAGES:
                summary["packages"][parts[0].split(":")[0]] = parts[1]
    guarded("packages", packages)

    def session_env():
        if getattr(mode, "uid", None) is None:
            return
        env = launcher.session_env_of_manager(mode)
        _save(out_dir, "session-environment.txt",
              records.env_text(records.redact_env(env), "systemctl --user show-environment"), summary,
              mode=records.PRIVATE_MODE)
    guarded("session environment", session_env)

    tools_list = [("eglinfo", ["eglinfo", "-B"], 60), ("vulkaninfo", ["vulkaninfo", "--summary"], 60)]
    if tools.have("wayland-info") and context == "session":
        tools_list.append(("wayland-info", ["wayland-info"], 30))
    for name, argv, limit in tools_list:
        def one(name=name, argv=argv, limit=limit):
            rc = launcher.capture(argv, os.path.join(out_dir, name + ".txt"), "inv-" + name, mode,
                                  context=context, timeout=limit)
            summary["files"].append(name + ".txt")
            summary.setdefault("rc", {})[name] = rc
        guarded(name, one)

    def probes():
        for probe in workloads.inventory_commands(mode, plan):
            name = probe["name"]
            path = os.path.join(out_dir, name + ".txt")
            rc = launcher.capture(probe["argv"], path, "inv-" + name, mode,
                                  context=probe.get("context", context) if context == "session" else "system",
                                  env=probe.get("env") or {}, timeout=int(probe.get("timeout_s", 60)))
            summary["files"].append(name + ".txt")
            with open(path, encoding="utf-8", errors="replace") as f:
                text = f.read()
            reader = getattr(workloads, "probe_result", None)
            entry = reader(probe, rc, text) if callable(reader) else None
            if not isinstance(entry, dict):
                entry = _probe_record(probe, rc, text)
            summary["probes"].append(entry)
    guarded("probes", probes)

    def describe():
        records.write_json(os.path.join(out_dir, "describe.json"), conds.describe(out_dir))
        summary["files"].append("describe.json")
    guarded("describe", describe)

    def shell_env():
        pids = modes.shell_pids(mode).get("lomiri") or []
        for pid in pids:
            env = _environ(pid)
            if env is None:
                continue
            chosen = {k: v for k, v in env.items() if SHELL_VARS.match(k)}
            _save(out_dir, "lomiri-environment.txt",
                  records.env_text(records.redact_env(chosen), "QSG_, QT_ and MIR_ variables of pid %d" % pid),
                  summary, mode=records.PRIVATE_MODE)
            return
        summary["missing"].append("lomiri environment")
    guarded("shell environment", shell_env)

    if mode.stack == "H":
        def stack_h():
            h = {"hwc2_device_composition": paths.exists(HWC2_FILE)}
            cmdline = _process_cmdline("Xwayland")
            if cmdline:
                _save(out_dir, "xwayland-cmdline.txt", cmdline, summary)
            h["xwayland"] = cmdline is not None
            tracefs = next((t for t in TRACEFS if paths.exists(t + "/" + JOB_EVENT) or
                            paths.exists(t + "/instances")), None)
            h["tracefs"] = tracefs
            h["job_event"] = bool(tracefs and paths.exists(tracefs + "/" + JOB_EVENT))
            h["gpu_opp_logs_enable"] = paths.read(GED_PARAM)
            summary["h"] = h
        guarded("stack H", stack_h)
    elif mode.stack == "K":
        def stack_k():
            if paths.exists("/dev/dri"):
                _save(out_dir, "dev-dri.txt", _ls_l("/dev/dri"), summary)
            text = paths.read_raw("/proc/interrupts") or ""
            lines = [line for line in text.splitlines() if "panfrost" in line or "13000000.gpu" in line]
            _save(out_dir, "interrupts-gpu.txt", "\n".join(lines), summary)
        guarded("stack K", stack_k)

    def plan_copy():
        records.write_once(os.path.join(out_dir, "plan.json"), plan_text)
        summary["files"].append("plan.json")
    guarded("plan", plan_copy)

    summary["t_end_wall"] = launcher.utc_now()
    summary["duration_s"] = round(time.monotonic() - started, 3)
    records.write_json(os.path.join(out_dir, "result.json"), summary)
    return summary
