# gpubench.tools: the external programs the kit runs, each with a time limit.
# SPDX-License-Identifier: GPL-3.0-or-later
"""Running external programs.

Every program the kit starts outside the launcher goes through run(): its
output (stderr merged into stdout) comes back as text, and it has a time
limit after which the program and everything it started are killed, so no
helper can hold a run up. The program runs in a session of its own, which
is what lets the limit reach its children too.

run_user() runs a program as the session user with the two variables a
user manager's clients need (XDG_RUNTIME_DIR and the session bus address).
When the kit itself does not run as root, there is no user to switch to and
the program runs as the caller.
"""
import os
import pwd
import shutil
import signal
import subprocess

from . import paths

MISSING = 127
TIMED_OUT = 124
KILL_GRACE_S = 2.0
DEFAULT_PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"


def _kill_group(proc):
    """Ends the program's session: SIGTERM, then SIGKILL after a grace time."""
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(proc.pid, sig)
        except (ProcessLookupError, PermissionError):
            pass
        try:
            proc.wait(timeout=KILL_GRACE_S)
            return
        except subprocess.TimeoutExpired:
            continue


def _decode(data):
    return (data or b"").decode("utf-8", "replace")


def run(argv, timeout=20, env=None, user=None):
    """(rc, output) of a program; rc 127 when it is missing, 124 at the limit.

    env, when given, is the program's whole environment. user is a tuple
    (uid, gid, groups) to run as; None runs as the caller. Output that came
    before a time limit is kept.
    """
    argv = [str(a) for a in argv]
    kwargs = {}
    if user is not None:
        uid, gid, groups = user
        kwargs.update(user=uid, group=gid, extra_groups=list(groups))
    try:
        proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, env=env, start_new_session=True,
                                **kwargs)
    except FileNotFoundError:
        return MISSING, "%s: not found" % argv[0]
    except PermissionError as err:
        return 126, "%s: %s" % (argv[0], err.strerror)
    except OSError as err:
        return MISSING, "%s: %s" % (argv[0], err.strerror)
    try:
        out, _ = proc.communicate(timeout=timeout)
        return proc.returncode, _decode(out)
    except subprocess.TimeoutExpired:
        _kill_group(proc)
        try:
            out, _ = proc.communicate(timeout=KILL_GRACE_S)
        except (subprocess.TimeoutExpired, ValueError):
            out = b""
        return TIMED_OUT, _decode(out) + "\n(time limit of %gs reached)" % timeout
    finally:
        if proc.poll() is None:
            _kill_group(proc)


def user_identity(mode):
    """(uid, gid, groups) to switch to for the session user, or None.

    None when the kit does not run as root (it cannot switch) or when the
    session user is the caller already.
    """
    uid = getattr(mode, "uid", None)
    if uid is None or os.geteuid() != 0 or uid == os.geteuid():
        return None
    gid = getattr(mode, "gid", None)
    gid = uid if gid is None else gid
    try:
        name = pwd.getpwuid(uid).pw_name
        groups = os.getgrouplist(name, gid)
    except (KeyError, OSError):
        groups = [gid]
    return uid, gid, groups


def user_env(mode):
    """The environment a client of the session user's manager needs."""
    uid = getattr(mode, "uid", None)
    env = {"PATH": os.environ.get("PATH") or DEFAULT_PATH, "LANG": "C.UTF-8"}
    if uid is None:
        uid = os.geteuid()
    runtime = paths.root("/run/user/%d" % uid)
    env["XDG_RUNTIME_DIR"] = runtime
    env["DBUS_SESSION_BUS_ADDRESS"] = "unix:path=%s/bus" % runtime
    try:
        who = pwd.getpwuid(uid)
        env["HOME"] = who.pw_dir
        env["USER"] = env["LOGNAME"] = who.pw_name
    except KeyError:
        pass
    for name in ("T70_BENCH_ROOT",):
        if os.environ.get(name):
            env[name] = os.environ[name]
    return env


def run_user(mode, argv, timeout=20):
    """run() as the session user, with the user manager's client variables."""
    return run(argv, timeout=timeout, env=user_env(mode), user=user_identity(mode))


def have(name):
    """True when the program exists: an absolute path under the root, else on PATH."""
    if name.startswith("/"):
        path = paths.root(name)
        return os.path.isfile(path) and os.access(path, os.X_OK)
    return shutil.which(name) is not None


def which(name):
    """The program's path on PATH, or None."""
    return shutil.which(name)
