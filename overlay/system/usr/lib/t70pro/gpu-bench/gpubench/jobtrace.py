# gpubench.jobtrace: GPU job starts of every process but the workload (stack H).
# SPDX-License-Identifier: GPL-3.0-or-later
"""kbase's job-slot trace event in a private tracefs instance.

kbase built with gator support defines the trace event
mali:mali_job_slots_event, which fires on every change of a job slot with
the submitting process's tgid. Counting the job starts of the shell
processes (lomiri, lomiri-system-compositor) over a step shows whether the
shell drew while an off-screen workload ran, and the starts of every other
process show background GPU work. A Lomiri frame is at least two jobs
(vertex-tiler and fragment).

The kit uses an instance of its own (instances/t70pro-gpu-bench), so the
global trace buffer and other instances are not touched; removing the
instance (a state entry of kind rmdir) undoes everything done inside it.
The instance's clock is "mono", the clock of time.monotonic(), so event
times compare with the kit's marks.

Per step the event's filter drops the workload's own events in the kernel
(tgid != <workload pid>; stop events carry no context and tgid 0, so they
are dropped too), the buffer is cleared, and the event is enabled; at the
end of the step it is disabled and the buffer is read. What the workload
pays is the filter check per job.

Line format of the trace file:

  <comm>-<pid> [cpu] <flags> <seconds>.<micro>: mali_job_slots_event: gpu=<n> event=<e> tgid=<t> pid=<p> job_id=<j>

A start has e >> 24 == 1 (GATOR_JOB_SLOT_START; the slot is in bits 16-23).
"CPU:<n> [LOST <k> EVENTS]" lines, and a header whose entries-in-buffer is
below entries-written, mean events were lost: the counts are then a lower
bound only.
"""
import os
import re
import time

from . import paths
from . import state

CANDIDATES = ("/sys/kernel/tracing", "/sys/kernel/debug/tracing")
EVENT = "mali/mali_job_slots_event"
INSTANCE_NAME = "t70pro-gpu-bench"
ENTRY_ID = "trace.instance"
CLOCK = "mono"
GATOR_JOB_SLOT_START = 1
POLL_S = 0.02

_LINE = re.compile(r"\s(\d+\.\d+):\s+mali_job_slots_event:\s+gpu=(\d+)\s+event=(\d+)\s+"
                   r"tgid=(\d+)\s+pid=(\d+)\s+job_id=(\d+)")
_LOST = re.compile(r"CPU:\s*\d+\s+\[LOST\s+(\d+)\s+EVENTS\]")
_ENTRIES = re.compile(r"entries-in-buffer/entries-written:\s*(\d+)/(\d+)")


def find_tracefs():
    """The mounted tracefs: /sys/kernel/tracing, else /sys/kernel/debug/tracing."""
    for base in CANDIDATES:
        if paths.exists(base + "/instances"):
            return base
    return None


def probe():
    """{"tracefs", "event", "detail"}: whether the job trace can be made here."""
    base = find_tracefs()
    if base is None:
        return {"tracefs": None, "event": False, "detail": "no tracefs at %s" % " or ".join(CANDIDATES)}
    if not paths.exists("%s/events/%s" % (base, EVENT)):
        return {"tracefs": base, "event": False,
                "detail": "%s has no events/%s (kbase without gator support)" % (base, EVENT)}
    return {"tracefs": base, "event": True, "detail": "%s/events/%s" % (base, EVENT)}


def _wait_for(path, wait_s):
    end = time.monotonic() + wait_s
    while not paths.exists(path):
        if time.monotonic() >= end:
            return False
        time.sleep(POLL_S)
    return True


class JobTrace:
    """The kit's tracefs instance for one condition."""

    def __init__(self):
        self.info = probe()
        base = self.info["tracefs"]
        self.instance = "%s/instances/%s" % (base, INSTANCE_NAME) if base else None
        self.active = False
        self.detail = self.info["detail"]
        self.armed = False

    def _file(self, name):
        return "%s/%s" % (self.instance, name)

    def _event_file(self, name):
        return "%s/events/%s/%s" % (self.instance, EVENT, name)

    def descriptor(self, wanted):
        return {"wanted": wanted, "active": self.active, "event": EVENT,
                "tracefs": self.info["tracefs"], "detail": self.detail}

    def apply(self, wait_s):
        """Makes the instance with the event disabled and the clock set.

        The instance is entered in the state file before it is made. When
        the event or the clock does not show up in it, the instance is
        removed again and the trace stays inactive: the steps then have the
        indirect shell readings only, and the descriptor says why.
        """
        if not self.info["event"]:
            return self.descriptor(1)
        state.add({"id": ENTRY_ID, "kind": "rmdir", "path": self.instance})
        try:
            if paths.exists(self.instance):
                paths.rmtree_instance(self.instance)
            os.mkdir(paths.root(self.instance))
        except OSError as err:
            self.detail = "making %s failed: %s" % (self.instance, err.strerror)
            self.remove()
            return self.descriptor(1)
        if not _wait_for(self._event_file("enable"), wait_s):
            self.detail = "%s has no events/%s" % (self.instance, EVENT)
            self.remove()
            return self.descriptor(1)
        try:
            paths.write(self._file("trace_clock"), CLOCK)
        except OSError as err:
            self.detail = "setting trace_clock failed: %s" % err.strerror
            self.remove()
            return self.descriptor(1)
        if not _wait_for_text(self._file("trace_clock"), lambda t: "[%s]" % CLOCK in t, wait_s):
            self.detail = "trace_clock does not read [%s]" % CLOCK
            self.remove()
            return self.descriptor(1)
        self.active = True
        self.detail = "%s with clock %s" % (self.instance, CLOCK)
        return self.descriptor(1)

    def arm(self, pid):
        """Filter out the workload, clear the buffer, enable the event.

        Returns None when armed, else the reason it is not.
        """
        self.armed = False
        if not self.active or not paths.exists(self.instance):
            return "the job trace is not active"
        expr = "tgid != %d && tgid != 0" % int(pid) if pid else "tgid != 0"
        try:
            paths.write(self._event_file("enable"), "0")
            paths.write(self._event_file("filter"), expr)
            paths.write(self._file("trace"), "")
        except OSError as err:
            return "setting up the job trace failed: %s" % err.strerror
        found = paths.read(self._event_file("filter"), "") or ""
        if expr not in found:
            return "the event filter reads %r instead of %r" % (found, expr)
        try:
            paths.write(self._event_file("enable"), "1")
        except OSError as err:
            return "enabling the event failed: %s" % err.strerror
        self.armed = True
        return None

    def disarm(self):
        """Disables the event and returns the buffer's text (None when there is none)."""
        if not self.armed:
            return None
        self.armed = False
        try:
            paths.write(self._event_file("enable"), "0")
        except OSError:
            pass
        return paths.read_raw(self._file("trace"))

    def remove(self):
        """Removes the instance now; the state entry goes with it."""
        self.active = False
        self.armed = False
        if self.instance is None:
            return []
        return state.restore_all(only={ENTRY_ID})


def _wait_for_text(path, accept, wait_s):
    end = time.monotonic() + wait_s
    while True:
        text = paths.read(path)
        if text is not None and accept(text):
            return True
        if time.monotonic() >= end:
            return False
        time.sleep(POLL_S)


def parse(text):
    """{"starts": [(seconds, tgid)], "lost": bool, "lines": n} of a trace file's text."""
    starts, lost, lines = [], False, 0
    for line in (text or "").splitlines():
        if line.startswith("#"):
            entries = _ENTRIES.search(line)
            if entries and int(entries.group(1)) < int(entries.group(2)):
                lost = True
            continue
        if _LOST.search(line):
            lost = True
            continue
        found = _LINE.search(line)
        if not found:
            continue
        lines += 1
        if int(found.group(3)) >> 24 == GATOR_JOB_SLOT_START:
            starts.append((float(found.group(1)), int(found.group(4))))
    return {"starts": starts, "lost": lost, "lines": lines}


def count(parsed, t0, t1):
    """{tgid: job starts} with t0 <= time <= t1."""
    counts = {}
    for when, tgid in parsed["starts"]:
        if t0 <= when <= t1:
            counts[tgid] = counts.get(tgid, 0) + 1
    return counts
