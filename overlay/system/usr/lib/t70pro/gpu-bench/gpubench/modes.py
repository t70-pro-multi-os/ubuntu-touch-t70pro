# gpubench.modes: which graphics stack this boot runs, and who the shell is.
# SPDX-License-Identifier: GPL-3.0-or-later
"""Stack detection.

A boot runs one of two graphics stacks:

  H  the vendor driver: gpufreq and GED own the GPU clock, Lomiri draws
     through a system compositor on Android's composer.
  K  panfrost: devfreq owns the GPU clock, Lomiri's own Mir drives KMS.

The boot's stack file says which one was asked for; the drivers that are
loaded say which one is there. Both must agree, because every clock file the
kit reads and writes belongs to one stack only, and a pin written to the
wrong one would report success while the GPU runs unpinned.

T70_BENCH_STACK names the stack without looking: H and K for a root that has
that stack's files, X for a machine that has no GPU clock control at all.
"""
import os
import pwd
import re
from dataclasses import dataclass

from . import paths

GFX_MODE = "/run/t70pro/gfx-mode"
SESSION = "/run/t70pro/gpu-session"
BOOT_ID = "/proc/sys/kernel/random/boot_id"
DEVFREQ_DEFAULT = "/sys/class/devfreq/13000000.gpu"
H_TABLE = "/proc/gpufreqv2/gpu_working_opp_table"
H_STATUS = "/proc/gpufreqv2/gpufreq_status"
GED = "/sys/kernel/ged/hal"

# The kernel keeps 15 characters of a process name.
SHELL_COMM = "lomiri"
COMPOSITOR_COMM = "lomiri-system-c"

CHIP_BY_H_POINTS = {38: "MT6789", 45: "MT6789T"}
CHIP_BY_K_POINTS = {12: "MT6789", 14: "MT6789T"}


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
    """The stack files and the drivers disagree; detail says how."""

    def __init__(self, detail):
        super().__init__(detail)
        self.detail = detail


def panfrost_devfreq():
    """The devfreq device panfrost drives, or None."""
    others = [p for p in paths.glob("/sys/class/devfreq/*") if p != DEVFREQ_DEFAULT]
    for candidate in [DEVFREQ_DEFAULT] + others:
        try:
            driver = os.readlink(paths.root(candidate + "/device/driver"))
        except OSError:
            continue
        if os.path.basename(driver.rstrip("/")) == "panfrost":
            return candidate
    return None


def pids_named(*names):
    """{name: [pid, ...]} of the processes whose kernel name is one of names."""
    found = {name: [] for name in names}
    for comm in paths.glob("/proc/[0-9]*/comm"):
        name = paths.read(comm)
        if name in found:
            try:
                found[name].append(int(comm.split("/")[2]))
            except ValueError:
                continue
    for pids in found.values():
        pids.sort()
    return found


def _ids_of(pid):
    """(uid, gid) of a process from its status file; (None, None) when unreadable."""
    text = paths.read("/proc/%d/status" % pid, "") or ""
    uid = re.search(r"^Uid:\s+(\d+)", text, re.M)
    gid = re.search(r"^Gid:\s+(\d+)", text, re.M)
    return (int(uid.group(1)) if uid else None, int(gid.group(1)) if gid else None)


def _chip(stack):
    if stack == "H":
        status = paths.read(H_STATUS, "") or ""
        found = re.search(r"WorkingOPPNum:\s*(\d+)", status)
        if found:
            points = int(found.group(1))
        else:
            points = len(re.findall(r"^\[\d+\]\s*freq:", paths.read(H_TABLE, "") or "", re.M))
        return CHIP_BY_H_POINTS.get(points, "unknown")
    if stack == "K":
        devfreq = panfrost_devfreq() or DEVFREQ_DEFAULT
        points = len((paths.read(devfreq + "/available_frequencies", "") or "").split())
        return CHIP_BY_K_POINTS.get(points, "unknown")
    return "unknown"


def _session_user(plan, session):
    """(name, uid, gid) of the session user; Nones without a session."""
    wanted = (plan or {}).get("user", "auto")
    if wanted not in (None, "", "auto"):
        try:
            who = pwd.getpwnam(str(wanted))
        except KeyError:
            raise ModeError("the plan names the user %s, which this system does not have" % wanted)
        return who.pw_name, who.pw_uid, who.pw_gid
    if session != "lomiri":
        return None, None, None
    for pid in pids_named(SHELL_COMM)[SHELL_COMM]:
        uid, gid = _ids_of(pid)
        if uid is None:
            continue
        try:
            name = pwd.getpwuid(uid).pw_name
        except KeyError:
            name = str(uid)
        return name, uid, gid if gid is not None else uid
    return None, None, None


def detect(plan):
    """The Mode of this boot.

    Raises ModeError when the stack file names a stack whose drivers are not
    there. A forced stack is taken as given.
    """
    forced = os.environ.get("T70_BENCH_STACK", "")
    if forced:
        if forced not in ("H", "K", "X"):
            raise ModeError("T70_BENCH_STACK is %r; it takes H, K or X" % forced)
        stack = forced
    else:
        stack = "K" if paths.read(GFX_MODE, "") == "kms" else "H"
        if stack == "K":
            if not paths.exists("/sys/module/panfrost") or panfrost_devfreq() is None:
                raise ModeError("%s reads kms, but panfrost with a devfreq device is not loaded" % GFX_MODE)
        elif not paths.exists(H_TABLE) or not paths.exists(GED):
            raise ModeError("%s does not read kms, but %s or %s is missing: the vendor GPU driver is not loaded"
                            % (GFX_MODE, H_TABLE, GED))
    session = "headless" if paths.read(SESSION, "") == "headless" else "lomiri"
    user, uid, gid = _session_user(plan, session)
    return Mode(stack=stack, session=session, boot_id=paths.read(BOOT_ID, "") or "",
                chip=_chip(stack), user=user, uid=uid, gid=gid)


def shell_pids(mode):
    """The processes that draw the shell: Lomiri, and on H its system compositor."""
    if mode.stack == "H":
        found = pids_named(SHELL_COMM, COMPOSITOR_COMM)
        return {"lomiri": found[SHELL_COMM], "lomiri-system-compositor": found[COMPOSITOR_COMM]}
    return {"lomiri": pids_named(SHELL_COMM)[SHELL_COMM]}
