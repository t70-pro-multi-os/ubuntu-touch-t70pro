# gpubench.state: what the kit has changed on the tablet, and the way back.
# SPDX-License-Identifier: GPL-3.0-or-later
"""The applied-state file and the writes that go through it.

Every run-time setting the kit changes is entered in one file before the
change is made, and the entry says how to put the setting back. The file is
replaced atomically on every change, so a run that is killed at any point
leaves either the entry of a change that was not made yet (putting that back
is harmless) or the entry of a change that was made (putting that back is
needed). The next start, a signal and the "restore" command all walk the
same entries.

The file is in the run directory, which is empty after every boot, and it
carries the boot id: every setting the kit touches is run-time state of the
kernel and ends with the boot, so a file of another boot id has nothing to
put back and is deleted.

Entry kinds:

  write      {"id", "kind": "write", "path", "value", "expect", "first_line"}
             writes value to path. With "expect" the file must then read
             that text as a whole word (in its first line only when
             "first_line" is true), and a file that reads it already is
             back without a write: an entry made before a write the
             kernel refused names a setting that never changed. A path
             that no longer exists has no setting to put back.
  command    {"id", "kind": "command", "argv", "fallback"}
             runs one of ALLOWED_COMMANDS; when the program is missing or
             fails, "fallback" (a write entry without an id) is used.
  kill       {"id", "kind": "kill", "pid", "starttime"}
             ends that process when it still is the one that was started
             (the start time in its stat line is compared).
  user_unit  {"id", "kind": "user_unit", "unit", "uid"}
             stops a unit of the kit in that user's manager.
  rmdir      {"id", "kind": "rmdir", "path"}
             removes a tracefs instance the kit made (paths.rmtree_instance);
             a path that does not exist is back already.

Paths in entries are stored without the fake-root prefix.
"""
import errno
import os
import pwd
import re
import signal
import threading
import time

from . import paths
from . import records
from . import tools

SCHEMA = 1
FILE = "applied.json"
BOOT_ID = "/proc/sys/kernel/random/boot_id"
ALLOWED_COMMANDS = (["/usr/libexec/t70pro/gpu-floor"],)
UNIT_PREFIX = "t70pro-gpu-bench"
POLL_S = 0.02
# A value is read back every POLL_S until it matches; the limit only
# matters when it does not, so it is generous (a loaded machine running a
# fake root answers late).
RESTORE_WAIT_S = 3.0
KILL_WAIT_S = 3.0

_lock = threading.RLock()


class ConditionError(Exception):
    """A condition cannot be applied: code names the reason, detail the fact."""

    def __init__(self, code, detail=""):
        super().__init__("%s: %s" % (code, detail) if detail else code)
        self.code = code
        self.detail = detail


def boot_id():
    return paths.read(BOOT_ID, "") or ""


def file_path():
    return os.path.join(paths.run_dir(), FILE)


def _load(readonly=False):
    """The entries of this boot, oldest first.

    A file of another boot is deleted (unless readonly). A file that is no
    JSON object cannot name anything to put back; it is moved aside (unless
    readonly) so that it is reported once and not at every start.
    """
    path = file_path()
    if not os.path.exists(path):
        return [], None
    data = records.read_json(path)
    if not isinstance(data, dict) or not isinstance(data.get("entries"), list):
        if readonly:
            return [], {"id": "state-file", "kind": "file", "path": path,
                        "wanted": "a list of entries", "found": "not readable",
                        "detail": "the state file could not be read"}
        aside = path + ".unreadable"
        try:
            os.replace(path, aside)
        except OSError:
            pass
        return [], {"id": "state-file", "kind": "file", "path": aside,
                    "wanted": "a list of entries", "found": "not readable",
                    "detail": "the state file could not be read; whatever it named is not put back"}
    if data.get("boot_id") != boot_id():
        if not readonly:
            try:
                os.unlink(path)
            except OSError:
                pass
        return [], None
    return [e for e in data["entries"] if isinstance(e, dict) and e.get("id")], None


def _save(entries):
    records.replace_json(file_path(), {"schema": SCHEMA, "boot_id": boot_id(),
                                       "runner_pid": os.getpid(), "entries": entries})


def entries():
    with _lock:
        return [dict(e) for e in _load(readonly=True)[0]]


def add(entry):
    """Enters a change that is about to be made.

    The first write, command or rmdir entry of an id stays: it holds the
    value from before the kit touched the setting, and a later entry of the
    same id would hold a value the kit wrote itself. Process and unit
    entries name the newest process or unit of their id.
    """
    if not entry.get("id") or entry.get("kind") not in _KINDS:
        raise ValueError("not a state entry: %r" % (entry,))
    with _lock:
        current = _load()[0]
        for i, old in enumerate(current):
            if old["id"] == entry["id"]:
                if entry["kind"] in ("write", "command", "rmdir"):
                    return
                del current[i]
                break
        current.append(dict(entry))
        _save(current)


def remove(entry_id):
    with _lock:
        current = _load()[0]
        left = [e for e in current if e["id"] != entry_id]
        if len(left) != len(current):
            _save(left)


def expected(text, entry):
    """True when the file's text shows what the entry expects."""
    want = entry.get("expect")
    if want is None:
        return True
    if text is None:
        return False
    if entry.get("first_line"):
        text = text.split("\n", 1)[0]
    return re.search(r"(?<![\w.-])" + re.escape(str(want)) + r"(?![\w.])", text) is not None


def _restore_write(entry, wait_s):
    path = entry.get("path", "")
    value = str(entry.get("value", ""))
    if not paths.exists(path):
        return None
    if entry.get("expect") is not None and expected(paths.read(path), entry):
        return None
    try:
        paths.write(path, value)
    except OSError as err:
        return {"path": path, "wanted": value, "found": paths.read(path),
                "detail": "writing failed: %s" % err.strerror}
    if entry.get("expect") is None:
        return None
    end = time.monotonic() + wait_s
    while True:
        found = paths.read(path)
        if expected(found, entry):
            return None
        if time.monotonic() >= end:
            return {"path": path, "wanted": str(entry["expect"]), "found": found,
                    "detail": "the file does not read the expected value after writing %s" % value}
        time.sleep(POLL_S)


def _restore_command(entry, wait_s):
    argv = list(entry.get("argv") or [])
    if argv not in [list(a) for a in ALLOWED_COMMANDS]:
        return {"path": " ".join(argv), "wanted": "one of the kit's own restore commands", "found": "",
                "detail": "not a command the kit runs"}
    rc, out = tools.run([paths.root(argv[0])] + argv[1:], timeout=20)
    if rc == 0:
        return None
    fallback = entry.get("fallback")
    if isinstance(fallback, dict) and fallback.get("kind") == "write":
        return _restore_write(fallback, wait_s)
    return {"path": argv[0], "wanted": "exit status 0", "found": "exit status %d" % rc,
            "detail": (out or "").strip()[-200:]}


def stat_starttime(pid):
    """Field 22 of the process's stat line; None when there is no such line."""
    text = paths.read("/proc/%d/stat" % pid)
    if not text:
        return None
    try:
        return int(text.rsplit(")", 1)[1].split()[19])
    except (IndexError, ValueError):
        return None


def _alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _restore_kill(entry, wait_s):
    try:
        pid = int(entry.get("pid"))
    except (TypeError, ValueError):
        return None
    if pid <= 1:
        return None
    want = entry.get("starttime")
    if want is None and not paths.fake():
        return {"path": "pid %d" % pid, "wanted": "ended", "found": "unknown start time",
                "detail": "the entry has no start time: refusing to signal a pid that may be reused"}
    now = stat_starttime(pid)
    if now is None and not paths.fake():
        return None
    if want is not None and now is not None and int(want) != now:
        return None
    if not _alive(pid):
        return None
    group = bool(entry.get("session_leader"))
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            if group:
                os.killpg(pid, sig)
            else:
                os.kill(pid, sig)
        except ProcessLookupError:
            return None
        except PermissionError as err:
            return {"path": "pid %d" % pid, "wanted": "ended", "found": "running",
                    "detail": "signal refused: %s" % err.strerror}
        end = time.monotonic() + KILL_WAIT_S
        while time.monotonic() < end:
            try:
                done, _ = os.waitpid(pid, os.WNOHANG)
                if done == pid:
                    return None
            except ChildProcessError:
                pass
            except OSError as err:
                if err.errno != errno.ECHILD:
                    raise
            if not _alive(pid):
                return None
            time.sleep(POLL_S)
    return {"path": "pid %d" % pid, "wanted": "ended", "found": "running",
            "detail": "the process did not end"}


def _user_mode(uid):
    from . import modes
    try:
        who = pwd.getpwuid(uid)
        name, gid = who.pw_name, who.pw_gid
    except KeyError:
        name, gid = str(uid), uid
    return modes.Mode(stack="X", session="lomiri", boot_id=boot_id(), chip="unknown",
                      user=name, uid=uid, gid=gid)


def _restore_user_unit(entry, wait_s):
    unit = str(entry.get("unit", ""))
    if not unit.startswith(UNIT_PREFIX):
        return {"path": unit, "wanted": "a unit of the kit", "found": "",
                "detail": "not a unit the kit stops"}
    try:
        mode = _user_mode(int(entry.get("uid")))
    except (TypeError, ValueError):
        return {"path": unit, "wanted": "stopped", "found": "", "detail": "the entry names no user"}
    tools.run_user(mode, ["systemctl", "--user", "stop", unit], timeout=20)
    rc, out = tools.run_user(mode, ["systemctl", "--user", "is-active", unit], timeout=20)
    if rc == 0 and (out or "").strip() == "active":
        return {"path": unit, "wanted": "stopped", "found": "active", "detail": "the unit is still active"}
    return None


def _restore_rmdir(entry, wait_s):
    path = str(entry.get("path", ""))
    if not path.startswith("/sys/") or "/instances/" not in path:
        return {"path": path, "wanted": "a tracefs instance of the kit", "found": "",
                "detail": "not a directory the kit removes"}
    if not paths.exists(path):
        return None
    try:
        paths.rmtree_instance(path)
    except OSError as err:
        return {"path": path, "wanted": "removed", "found": "present",
                "detail": "removing failed: %s" % err.strerror}
    if paths.exists(path):
        return {"path": path, "wanted": "removed", "found": "present", "detail": "the instance is still there"}
    return None


_RESTORERS = {"write": _restore_write, "command": _restore_command,
              "kill": _restore_kill, "user_unit": _restore_user_unit,
              "rmdir": _restore_rmdir}
_KINDS = tuple(_RESTORERS)


def restore_all(only=None, wait_s=RESTORE_WAIT_S):
    """Puts back every entry, newest first, and returns the failures.

    An entry leaves the file when its setting is back; a failed one stays,
    so a later call tries it again. Each failure names the entry, the path
    and both values. With only (a collection of ids) the other entries are
    left alone: a condition that ends puts back its own settings and not the
    ones that last for the whole run.
    """
    failures = []
    with _lock:
        current, problem = _load()
        if problem:
            failures.append(problem)
        for entry in reversed(list(current)):
            if only is not None and entry["id"] not in only:
                continue
            restorer = _RESTORERS.get(entry.get("kind"))
            if restorer is None:
                failure = {"path": "", "wanted": "", "found": "", "detail": "unknown kind of entry"}
            else:
                try:
                    failure = restorer(entry, wait_s)
                except Exception as err:  # one entry never keeps the others from going back
                    failure = {"path": str(entry.get("path", "")), "wanted": "", "found": "",
                               "detail": "%s: %s" % (type(err).__name__, err)}
            if failure is None:
                current = [e for e in current if e["id"] != entry["id"]]
                _save(current)
            else:
                failure = dict(failure)
                failure["id"] = entry["id"]
                failure["kind"] = entry.get("kind")
                failures.append(failure)
    return failures


def read_back(path, accept, wait_s, what=""):
    """The file's text once accept(text) holds; ConditionError("readback") when the time is up."""
    end = time.monotonic() + wait_s
    while True:
        text = paths.read(path)
        if text is not None and accept(text):
            return text
        if time.monotonic() >= end:
            raise ConditionError("readback", "%s reads %r%s" % (path, text, (" " + what) if what else ""))
        time.sleep(POLL_S)


def write(entry, path, value, accept, wait_s):
    """One recorded change: the entry, then the write, then the read-back.

    The entry is in the file before the kernel sees the write. The read-back
    is polled, because a driver may apply a value a moment after it took it.
    """
    add(entry)
    try:
        paths.write(path, str(value))
    except OSError as err:
        raise ConditionError("write", "writing %s to %s: %s" % (value, path, err.strerror))
    return read_back(path, accept, wait_s, "after writing %s" % value)


class Touched:
    """A file the kit wrote, with what it read before the first write.

    same(before, now) decides whether the file is back; the default compares
    the stripped texts.
    """

    def __init__(self, entry_id, path, before, same=None):
        self.entry_id = entry_id
        self.path = path
        self.before = before
        self._same = same or (lambda before, now: before == now)

    def differs(self, wait_s=RESTORE_WAIT_S):
        """None when the file reads as before; else the difference."""
        end = time.monotonic() + wait_s
        while True:
            now = paths.read(self.path)
            if self._same(self.before, now):
                return None
            if time.monotonic() >= end:
                return {"id": self.entry_id, "kind": "compare", "path": self.path,
                        "wanted": self.before, "found": now,
                        "detail": "the file does not read what it read before the condition"}
            time.sleep(POLL_S)
