# gpubench.paths: where the kit finds the system's files and its own.
# SPDX-License-Identifier: GPL-3.0-or-later
"""Every system path the kit touches, behind one prefix.

T70_BENCH_ROOT is put in front of every absolute system path, so the whole
kit runs against a directory that imitates the tablet's /sys, /proc, /run,
/dev, /etc and /var. On the tablet the variable is empty and the paths are
the real ones. The variables are read at every call: a test changes them
between two cases without loading the modules again.

Functions that take a "path" take the system's own path ("/sys/..."), never
one that already carries the prefix; what glob() returns is in that form
too, so a result can be handed to read() or stored in a record and means
the same on the tablet and on a fake root.
"""
import glob as _glob
import os
import shutil

RUN_DIR = "/run/t70pro/gpu-bench"
KMSG = "/dev/kmsg"
GFX_MODE = "/run/t70pro/gfx-mode"
GPU_SESSION = "/run/t70pro/gpu-session"
BOOT_ID = "/proc/sys/kernel/random/boot_id"
DEFAULT_LIB = "/usr/lib/t70pro/gpu-bench"
DEFAULT_SHARE = "/usr/share/t70pro/gpu-bench"
DEFAULT_LOG = "/var/log/t70pro-gpu/bench"


def prefix():
    """The fake root's directory, or "" on the tablet."""
    return os.environ.get("T70_BENCH_ROOT", "").rstrip("/")


def root(path):
    """The place of an absolute system path: the prefix and the path."""
    if not path.startswith("/"):
        raise ValueError("not an absolute system path: %r" % (path,))
    return prefix() + path


def fake():
    """True when the kit runs against a fake root."""
    return bool(prefix())


def share(*parts):
    """A file of the kit's data directory (the plan, the scene lists)."""
    base = os.environ.get("T70_BENCH_SHARE") or root(DEFAULT_SHARE)
    return os.path.join(base, *parts)


def log_base():
    """The directory that holds every round's records."""
    return os.environ.get("T70_BENCH_LOG") or root(DEFAULT_LOG)


def run_dir():
    """The kit's run-time directory: lock, state file and start gates.

    It is created 0755 whatever the caller's umask is: the session user
    opens the start gates in it.
    """
    path = root(RUN_DIR)
    if not os.path.isdir(path):
        os.makedirs(path, 0o755, exist_ok=True)
        try:
            os.chmod(path, 0o755)
        except OSError:
            pass
    return path


def read_raw(path):
    """The text of a system file as it is, or None when it cannot be read."""
    try:
        with open(root(path), encoding="utf-8", errors="replace") as f:
            return f.read()
    except (OSError, ValueError):
        return None


def read(path, default=None):
    """The stripped text of a system file; default when it cannot be read."""
    text = read_raw(path)
    return default if text is None else text.strip()


def write(path, text):
    """Writes text and a newline to a system file that exists.

    The file is opened without creating it, as a kernel node is: a write to
    a node the system does not have fails on a fake root as it does on the
    tablet, instead of leaving a regular file behind that reads back what
    was written. OSError passes through.
    """
    fd = os.open(root(path), os.O_WRONLY | os.O_TRUNC)
    try:
        data = (str(text) + "\n").encode()
        while data:
            data = data[os.write(fd, data):]
    finally:
        os.close(fd)


def exists(path):
    return os.path.exists(root(path))


def free_mib(directory):
    """MiB free for files in a directory (a real path, the prefix included),
    from its nearest existing parent; None when nothing can be read."""
    path = os.path.abspath(directory)
    while not os.path.exists(path) and os.path.dirname(path) != path:
        path = os.path.dirname(path)
    try:
        st = os.statvfs(path)
    except OSError:
        return None
    return st.f_bavail * st.f_frsize / float(1 << 20)


def glob(pattern):
    """The system paths that match, sorted, without the prefix."""
    cut = len(prefix())
    return sorted(p[cut:] for p in _glob.glob(root(pattern)))


def rmtree_instance(path):
    """Removes a tracefs instance directory.

    tracefs removes an instance with every file in it on rmdir(), and
    refuses to remove its files one by one; on a fake root the instance is
    an ordinary directory with files in it and needs a recursive removal.
    This is the only call whose behaviour depends on the fake root. OSError
    passes through.
    """
    if fake():
        shutil.rmtree(root(path))
    else:
        os.rmdir(root(path))
