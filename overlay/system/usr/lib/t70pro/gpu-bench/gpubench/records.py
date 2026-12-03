# gpubench.records: writes that survive a killed process and a forced restart.
# SPDX-License-Identifier: GPL-3.0-or-later
"""Durable records.

A run can end at any instruction: the kit is killed, the tablet restarts, or
its power goes. Every record is therefore written so that what is on disk
afterwards is either the whole record or nothing of it:

  write_once     a new file: written under a temporary name, synced, linked
                 to its name (which refuses an existing file: records are
                 never rewritten), and the directory synced.
  replace_*      the state file and the report: the same, but renamed over
                 the old file, so a reader sees the old or the new one.
  append_line    one line, one write() with O_APPEND, then fsync; the
                 directory is synced when the write created the file. A
                 file whose last line was cut off by a restart gets a line
                 break first, so the cut line stays alone and the new one
                 stays whole.

read_jsonl() drops a line that does not parse (a cut-off one, or one a
restart filled with zero bytes) and keeps every other.

Directories are 0755 and files 0644 whatever the caller's umask is: the
session user reads files the kit writes for its programs.
"""
import errno
import json
import os
import re
import time

from . import paths

FILE_MODE = 0o644
PRIVATE_MODE = 0o600
DIR_MODE = 0o755
KMSG = "/dev/kmsg"
TAG = "t70pro-gpu-bench"
_SECRET = re.compile(r"(?i)token|secret|passw|api_?key|cookie|auth")


def _fsync_dir(path):
    try:
        fd = os.open(path or ".", os.O_RDONLY | os.O_DIRECTORY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def _bytes(data):
    if isinstance(data, bytes):
        return data
    return str(data).encode("utf-8")


def _write_all(fd, data):
    view = memoryview(data)
    while view:
        view = view[os.write(fd, view):]


def mkdirs(path):
    """Creates a directory and its parents, 0755, each synced into its parent."""
    path = os.path.abspath(path)
    if os.path.isdir(path):
        return path
    parent = os.path.dirname(path)
    if parent != path:
        mkdirs(parent)
    try:
        os.mkdir(path, DIR_MODE)
    except FileExistsError:
        return path
    os.chmod(path, DIR_MODE)
    _fsync_dir(parent)
    return path


def _temp_file(path, data, mode=FILE_MODE):
    """A synced temporary file next to path, holding data; its name."""
    tmp = "%s.tmp.%d" % (path, os.getpid())
    try:
        os.unlink(tmp)
    except FileNotFoundError:
        pass
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
    try:
        os.fchmod(fd, mode)
        _write_all(fd, _bytes(data))
        os.fsync(fd)
    finally:
        os.close(fd)
    return tmp


def write_once(path, data, mode=FILE_MODE):
    """Writes a new record file; FileExistsError when the name is taken."""
    directory = os.path.dirname(os.path.abspath(path))
    if os.path.lexists(path):
        raise FileExistsError(errno.EEXIST, "record exists already", path)
    tmp = _temp_file(path, data, mode=mode)
    try:
        try:
            os.link(tmp, path)
        except FileExistsError:
            raise
        except OSError:
            # A file system without hard links: the check above has to do.
            if os.path.lexists(path):
                raise FileExistsError(errno.EEXIST, "record exists already", path)
            os.rename(tmp, path)
    finally:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
    _fsync_dir(directory)


def dumps(obj):
    return json.dumps(obj, sort_keys=True, indent=1, ensure_ascii=False, default=str) + "\n"


def write_json(path, obj, mode=FILE_MODE):
    """A new JSON record: sorted keys, indent 1."""
    write_once(path, dumps(obj), mode=mode)


def replace_text(path, text, mode=FILE_MODE):
    """Replaces a file atomically (state files and reports only)."""
    directory = os.path.dirname(os.path.abspath(path))
    tmp = _temp_file(path, text, mode=mode)
    try:
        os.replace(tmp, path)
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    _fsync_dir(directory)


def replace_json(path, obj, mode=FILE_MODE):
    replace_text(path, dumps(obj), mode=mode)


def append_line(path, text):
    """Appends one line and syncs it."""
    line = str(text).replace("\n", " ").rstrip("\r") + "\n"
    created = not os.path.lexists(path)
    fd = os.open(path, os.O_RDWR | os.O_APPEND | os.O_CREAT, FILE_MODE)
    try:
        if created:
            os.fchmod(fd, FILE_MODE)
        else:
            size = os.fstat(fd).st_size
            if size and os.pread(fd, 1, size - 1) != b"\n":
                line = "\n" + line
        _write_all(fd, line.encode("utf-8"))
        os.fsync(fd)
    finally:
        os.close(fd)
    if created:
        _fsync_dir(os.path.dirname(os.path.abspath(path)))


def append_json(path, obj):
    append_line(path, json.dumps(obj, sort_keys=True, ensure_ascii=False, default=str))


def read_json(path):
    """The parsed file, or None when it is missing or no valid JSON."""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def read_jsonl(path):
    """The JSON objects of a JSON-lines file; lines that do not parse are dropped."""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            text = f.read()
    except OSError:
        return []
    out = []
    for line in text.split("\n"):
        line = line.strip("\x00 \t\r")
        if not line:
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        if isinstance(obj, dict):
            out.append(obj)
    return out


def _fake_kmsg_line(text):
    """A record in /dev/kmsg's read format for a fake root, numbered after the last."""
    seq = 0
    try:
        with open(paths.root(KMSG), "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - 4096))
            tail = f.read().decode("utf-8", "replace").splitlines()
        for line in reversed(tail):
            head = line.split(";", 1)[0].split(",")
            if len(head) >= 3 and head[1].isdigit():
                seq = int(head[1]) + 1
                break
    except OSError:
        pass
    usec = int(time.monotonic() * 1e6)
    return "14,%d,%d,-;%s\n" % (seq, usec, text)


def kmsg(text):
    """Writes "t70pro-gpu-bench: <text>" into the kernel log; never raises.

    The kernel log is where a step start shows next to the GPU driver's own
    lines, and it survives in pstore when the tablet restarts. On a fake
    root /dev/kmsg is a regular file in the kernel's read format, and the
    line is appended in that format.
    """
    line = "%s: %s" % (TAG, str(text).replace("\n", " "))
    try:
        if paths.fake():
            data = _fake_kmsg_line(line)
            fd = os.open(paths.root(KMSG), os.O_WRONLY | os.O_APPEND)
        else:
            data = "<6>%s\n" % line
            fd = os.open(paths.root(KMSG), os.O_WRONLY)
        try:
            os.write(fd, data.encode("utf-8", "replace"))
        finally:
            os.close(fd)
    except Exception:
        pass


def redact_env(env):
    """A copy of env with the values of names that look like secrets replaced."""
    return {k: ("(redacted)" if _SECRET.search(k) else v) for k, v in (env or {}).items()}


def parse_environ(data):
    """{name: value} of a NUL-separated environment block (/proc/<pid>/environ)."""
    out = {}
    for item in _bytes(data).split(b"\x00"):
        if not item or b"=" not in item:
            continue
        k, v = item.split(b"=", 1)
        out[k.decode("utf-8", "replace")] = v.decode("utf-8", "replace")
    return out


def env_text(env, header=""):
    """NAME=value lines, sorted, with line breaks in values written as \\n."""
    lines = []
    if header:
        lines.append("# " + header)
    for k in sorted(env):
        lines.append("%s=%s" % (k, str(env[k]).replace("\\", "\\\\").replace("\n", "\\n")))
    return "\n".join(lines) + "\n"
