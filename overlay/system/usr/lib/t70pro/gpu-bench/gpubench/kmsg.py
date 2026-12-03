# gpubench.kmsg: the kernel log, read as it comes, per step and for the whole boot.
# SPDX-License-Identifier: GPL-3.0-or-later
"""Kernel log follower.

/dev/kmsg hands out one record per read, "prio,seq,usec,flags;text", from
the oldest record still in the kernel's buffer; continuation lines (" KEY=
value") follow a record and are not used. A reader that falls behind gets
EPIPE once and continues with the oldest record left. On a fake root the
file is a regular file with one record per line.

The follower keeps every record's sequence number and drops a record whose
number it has had already, so a second follower of the same boot (a resumed
run) does not repeat what the first wrote. With a boot log path (stack H,
whose kernel log has no service of its own) every record is appended to
that file, synced every SYNC_S seconds and kept below MAX_BYTES; the file
holds records in the kernel's own form, so the next follower finds the
sequence number it ended at.

Per step, mark() gives the current position and since(mark) the records
after it. Records are held in memory only while a mark is out.
"""
import errno
import os
import re
import stat
import threading
import time

from . import paths
from . import records

KMSG = "/dev/kmsg"
SYNC_S = 5.0
MAX_BYTES = 64 * 1024 * 1024
POLL_S = 0.25
KEEP_IDLE = 2000

_RECORD = re.compile(r"^(\d+),(\d+),(\d+),[^;]*;(.*)$")
# Records carrying the kernel command line, boot arguments, serial numbers or
# network MAC addresses are kept out of boot logs and pstore copies.
_PRIVATE = re.compile(r"(?i)^Kernel command line:|androidboot\.|serialno|([0-9a-f]{2}:){5}[0-9a-f]{2}")


def is_private(text):
    """True when a log line holds boot arguments, a serial number or a MAC address."""
    return bool(_PRIVATE.search(text or ""))


def filter_private_bytes(data):
    """Drops lines matching _PRIVATE from a log or pstore byte buffer."""
    lines = data.splitlines(keepends=True)
    kept = []
    for raw in lines:
        if not is_private(raw.decode("utf-8", "replace")):
            kept.append(raw)
    return b"".join(kept)


def parse_record(line):
    """(seq, usec, prio, text) of one record line, or None."""
    found = _RECORD.match(line.rstrip("\n"))
    if not found:
        return None
    return int(found.group(2)), int(found.group(3)), int(found.group(1)), found.group(4)


def format_line(record):
    """One record as a readable line: "[seconds] text"."""
    seq, usec, prio, text = record
    return "[%5d.%06d] %s" % (usec // 1000000, usec % 1000000, text)


def _last_seq(path):
    """The highest sequence number in a boot log file, or -1."""
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - 65536))
            tail = f.read().decode("utf-8", "replace")
    except OSError:
        return -1
    best = -1
    for line in tail.splitlines():
        record = parse_record(line)
        if record:
            best = max(best, record[0])
    return best


class Follower:
    """Reads the kernel log in a thread; see the module text."""

    def __init__(self, log_path=None, watch=None):
        self.log_path = log_path
        self.watch = re.compile(watch) if watch else None
        self.watched = []
        self._lock = threading.RLock()
        self._records = []
        self._marks = 0
        self._seq = -1
        self._fd = None
        self._regular = False
        self._partial = ""
        self._stop = threading.Event()
        self._thread = None
        self._log = None
        self._log_seq = -1
        self._log_bytes = 0
        self._log_full = False
        self._last_sync = time.monotonic()
        self.error = None
        self._open()
        if log_path:
            self._open_log()

    def _open(self):
        try:
            self._fd = os.open(paths.root(KMSG), os.O_RDONLY | os.O_NONBLOCK)
            self._regular = stat.S_ISREG(os.fstat(self._fd).st_mode)
        except OSError as err:
            self._fd = None
            self.error = "%s: %s" % (KMSG, err.strerror)

    def _open_log(self):
        try:
            self._log_seq = _last_seq(self.log_path)
            fd = os.open(self.log_path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, records.PRIVATE_MODE)
            os.fchmod(fd, records.PRIVATE_MODE)
            self._log = os.fdopen(fd, "a", encoding="utf-8", errors="replace")
            self._log_bytes = self._log.tell()
        except OSError as err:
            self._log = None
            self.error = "%s: %s" % (self.log_path, err.strerror)

    def start(self):
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="kmsg", daemon=True)
            self._thread.start()
        return self

    def stop(self):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(5)
            self._thread = None
        with self._lock:
            self.poll()
            self._sync(force=True)
            if self._log is not None:
                self._log.close()
                self._log = None
            if self._fd is not None:
                os.close(self._fd)
                self._fd = None

    def _run(self):
        while not self._stop.is_set():
            try:
                self.poll()
            except Exception as err:  # the follower never ends the run
                self.error = "%s: %s" % (type(err).__name__, err)
            self._stop.wait(POLL_S)

    def _lines(self):
        """New raw lines from the device or the regular file."""
        out = []
        if self._fd is None:
            return out
        if self._regular:
            while True:
                chunk = os.read(self._fd, 65536)
                if not chunk:
                    break
                self._partial += chunk.decode("utf-8", "replace")
            if "\n" in self._partial:
                complete, self._partial = self._partial.rsplit("\n", 1)
                out = [line for line in complete.split("\n") if line and not line.startswith(" ")]
            return out
        while True:
            try:
                chunk = os.read(self._fd, 8192)
            except BlockingIOError:
                break
            except OSError as err:
                if err.errno == errno.EPIPE:
                    continue
                if err.errno == errno.EAGAIN:
                    break
                raise
            if not chunk:
                break
            out.append(chunk.decode("utf-8", "replace").split("\n", 1)[0])
        return out

    def poll(self):
        """Reads what has come; returns the number of new records."""
        with self._lock:
            new = 0
            for line in self._lines():
                record = parse_record(line)
                if record is None or record[0] <= self._seq:
                    continue
                self._seq = record[0]
                new += 1
                if self.watch and self.watch.search(record[3]):
                    self.watched.append(format_line(record))
                self._records.append(record)
                if not self._marks and len(self._records) > KEEP_IDLE:
                    del self._records[:len(self._records) - KEEP_IDLE]
                self._append_log(record)
            self._sync()
            return new

    def _append_log(self, record):
        if self._log is None or self._log_full or record[0] <= self._log_seq:
            return
        if is_private(record[3]):
            self._log_seq = record[0]
            return
        line = "%d,%d,%d,-;%s\n" % (record[2], record[0], record[1], record[3])
        if self._log_bytes + len(line) > MAX_BYTES:
            line = "%d,%d,%d,-;t70pro-gpu-bench: the boot log stops at %d bytes\n" % (
                record[2], record[0], record[1], MAX_BYTES)
            self._log_full = True
        self._log.write(line)
        self._log_bytes += len(line.encode("utf-8", "replace"))
        self._log_seq = record[0]

    def _sync(self, force=False):
        if self._log is None:
            return
        if force or time.monotonic() - self._last_sync >= SYNC_S:
            try:
                self._log.flush()
                os.fsync(self._log.fileno())
            except OSError as err:
                self.error = "%s: %s" % (self.log_path, err.strerror)
            self._last_sync = time.monotonic()

    def mark(self):
        """The current position, after reading what has come; hold it until release(mark)."""
        with self._lock:
            self.poll()
            self._marks += 1
            return self._seq

    def since(self, mark):
        """The records after a mark, after reading what has come."""
        with self._lock:
            self.poll()
            return [r for r in self._records if r[0] > mark]

    def release(self, mark):
        with self._lock:
            self._marks = max(0, self._marks - 1)
            if not self._marks and len(self._records) > KEEP_IDLE:
                del self._records[:len(self._records) - KEEP_IDLE]
