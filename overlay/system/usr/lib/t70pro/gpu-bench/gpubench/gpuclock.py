# gpubench.gpuclock: the GPU clock of each stack: table, read, pin, evidence.
# SPDX-License-Identifier: GPL-3.0-or-later
"""The GPU clock of both stacks behind one interface.

Stack H (gpufreq and GED) counts in table indexes, 0 being the top point,
and prints kHz; stack K (devfreq) counts in Hz. Everything this module hands
out is in Hz, with tables ordered from the top point down, so that a
frequency means the same thing in the records of both stacks.

Pin methods:

  H fix            fix_target_opp_index: gpufreq sets DVFS_FIX_OPP (bit 0x4
                   of DVFSState) and skips every commit with another key,
                   so neither GED nor the heat and battery limiters move the
                   clock while it is in force.
  H ged            GED's floor and ceiling both at one index: scaling keeps
                   running inside a range of one point.
  H ged_floor      GED's floor at index 0: the GPU runs at its top point
                   whenever it runs; limits of heat still apply.
  K devfreq        max_freq and min_freq at one frequency.
  K devfreq_floor  min_freq at the table top; devfreq never lets the lowest
                   frequency pass the highest it allows, so the GPU runs at
                   its limit.

A pin never raises a limit: on K a frequency above max_freq is refused.

Every write is a recorded change (state.write); the way back is the value
read before the first write. On K the user's min_freq is not readable (the
file shows the effective range), so the way back is the stored floor setting
that /usr/libexec/t70pro/gpu-floor applies.

Evidence of where the clock was is the kernel's own time at each frequency:
opp_logs on H (GPU-busy time at the point gpufreq last committed), trans_stat
on K (powered time at the point devfreq committed). Both name the committed
point; the measured clock comes from gpufreq_status on H (FmeterFreq, the
clock meter against the 26 MHz reference) and from panfrost's cycle counters
on K.

gpufreq_status is printed by two gpufreq trees with different spellings
([GPU-LimitC] CeilingIndex or [PPM Ceiling] LimitIndex, Con1Freq or OutFreq,
DVFSState under [Common-Status] or [Power State]); the parser accepts both.
Reading the file makes the driver run its clock meter while the GPU is
powered, a short busy wait with interrupts off, so it is read only where a
moment of the driver's time does not count: in the inventory, after a pin,
once per step during the untimed scene and at the end of a step.
"""
import os
import re
import time

from . import modes
from . import paths
from . import state
from .state import ConditionError

H_DIR = "/proc/gpufreqv2"
H_TABLE = H_DIR + "/gpu_working_opp_table"
H_STATUS = H_DIR + "/gpufreq_status"
H_LIMITS = H_DIR + "/limit_table"
H_FIX = H_DIR + "/fix_target_opp_index"
GED = "/sys/kernel/ged/hal"
GED_NOW = GED + "/current_freqency"
GED_LOAD = GED + "/gpu_utilization"
GED_OPP_LOGS = GED + "/opp_logs"
GED_BOOST = GED + "/custom_boost_gpu_freq"
GED_UPBOUND = GED + "/custom_upbound_gpu_freq"
GED_DCS = GED + "/dcs_mode"
H_CORE_MASK = "/sys/class/misc/mali0/device/core_mask"
H_IS_GPU_LIMIT = "/sys/kernel/thermal/is_gpu_limit"
K_MAX_PARAM = "/sys/module/panfrost/parameters/devfreq_max_mhz"
K_PLATFORM = "/sys/bus/platform/devices"
GPU_FLOOR = "/usr/libexec/t70pro/gpu-floor"
COOLING = "/sys/class/thermal/cooling_device*"

DVFS_FIX_OPP = 0x4
GED_FLOOR_NONE = 999
GED_CEILING_NONE = 0

DEFAULT_METHODS = {"H": {"pin": ["fix", "ged"], "top": ["ged_floor", "fix"]},
                   "K": {"pin": ["devfreq"], "top": ["devfreq_floor"]}}


def _int(text, base=10):
    try:
        return int(str(text).strip(), base)
    except (TypeError, ValueError):
        return None


def _first_line_int(text):
    if not text:
        return None
    words = text.split("\n", 1)[0].split()
    return _int(words[0]) if words else None


def parse_h_table(text):
    """The working table in Hz, row order: the row number is the index."""
    return [int(khz) * 1000 for khz in re.findall(r"^\[\s*\d+\]\s*freq:\s*(\d+)", text or "", re.M)]


def normal_tag(tag):
    """A gpufreq_status tag in one spelling: runs of '-' and spaces as one space, upper case."""
    return re.sub(r"[-\s]+", " ", tag).strip().upper()


def status_fields(text):
    """{normalised tag: {key: value}} of gpufreq_status; lines of one tag are merged."""
    tags = {}
    for line in (text or "").splitlines():
        found = re.match(r"^\[([^\]]+)\]\s+(.*)$", line.strip())
        if not found:
            continue
        fields = tags.setdefault(normal_tag(found.group(1)), {})
        for pair in found.group(2).split(", "):
            if ":" not in pair:
                continue
            key, value = pair.split(":", 1)
            key = key.strip()
            if key and " " not in key:
                fields.setdefault(key, value.strip())
    return tags


def parse_h_status(text):
    """The fields of gpufreq_status the kit uses; None for each one not found.

    Frequencies come back in Hz. FmeterFreq and the programmed clock read 0
    while the GPU is not powered (or the meter is absent); fmeter_khz keeps
    the printed figure and fmeter_hz is None for a 0.
    """
    tags = status_fields(text)
    opp = tags.get("GPU OPP", {})
    real = tags.get("GPU REALOPP", {})
    segment = tags.get("GPU SEGMENT", {})
    ceiling = tags.get("GPU LIMITC") or tags.get("PPM CEILING") or {}
    floor = tags.get("GPU LIMITF") or tags.get("PPM FLOOR") or {}
    out = {"index": _int(opp.get("Index")), "hz": None,
           "fmeter_khz": _int(real.get("FmeterFreq")), "fmeter_hz": None, "programmed_hz": None,
           "segment": _int(segment.get("SegmentID")), "points": _int(segment.get("WorkingOPPNum")),
           "ceiling_index": _int(ceiling.get("CeilingIndex", ceiling.get("LimitIndex"))),
           "ceiling_limiter": _int(ceiling.get("Limiter")),
           "floor_index": _int(floor.get("FloorIndex", floor.get("LimitIndex"))),
           "floor_limiter": _int(floor.get("Limiter")),
           "dvfs_state": None}
    khz = _int(opp.get("Freq"))
    out["hz"] = khz * 1000 if khz is not None else None
    if out["fmeter_khz"]:
        out["fmeter_hz"] = out["fmeter_khz"] * 1000
    programmed = _int(real.get("Con1Freq", real.get("OutFreq")))
    if programmed:
        out["programmed_hz"] = programmed * 1000
    dvfs = tags.get("COMMON STATUS", {}).get("DVFSState")
    if dvfs is None:
        for fields in tags.values():
            if "DVFSState" in fields:
                dvfs = fields["DVFSState"]
                break
    if dvfs is not None:
        out["dvfs_state"] = _int(dvfs, 0)
    return out


def parse_h_limit_table(text):
    """The rows of limit_table as dicts keyed by the header's column names."""
    rows = []
    columns = None
    for line in (text or "").splitlines():
        words = line.split()
        if not words:
            continue
        if words[0].startswith("["):
            columns = [w.strip("[]") for w in words]
            continue
        if columns and len(words) == len(columns):
            row = {}
            for name, value in zip(columns, words):
                number = _int(value)
                row[name] = number if number is not None else value
            rows.append(row)
    return rows


def parse_h_limiters(text):
    """{limiter id: name} from limit_table."""
    return {row["id"]: str(row.get("name")) for row in parse_h_limit_table(text)
            if isinstance(row.get("id"), int)}


def parse_h_fix(text):
    """The fixed index, -1 when the fix is off, None when the text says neither."""
    if text is None:
        return None
    found = re.search(r"fix (?:GPU )?OPP index: (-?\d+)", text)
    if found:
        return int(found.group(1))
    if "disabled" in text:
        return -1
    return None


def parse_h_opp_logs(text):
    """Busy milliseconds per table row, in row order; None when not supported.

    Rows are taken by position: the MHz column is a rounded label.
    """
    if not text or "Not Supported" in text:
        return None
    rows = re.findall(r"^[* ]\s*\d+\s+(\d+)\s*$", text, re.M)
    return [int(ms) for ms in rows] if rows else None


def parse_k_trans_stat(text):
    """{Hz: powered milliseconds} from trans_stat; None when not supported.

    The last number of a row is the time. The marker in front of a row is
    not used: it does not follow the current frequency.
    """
    if not text or "Not Supported" in text:
        return None
    times = {}
    for line in text.splitlines():
        found = re.match(r"\s*\*?\s*(\d+):((?:\s+\d+)+)\s*$", line)
        if found:
            times[int(found.group(1))] = int(found.group(2).split()[-1])
    return times or None


def parse_h_cores(mask_text, dcs_text):
    """The shader cores in use as one cell: the mask, and with the vendor's
    core scaling on, the number of cores it keeps powered."""
    mask = None
    in_use = re.search(r"in use core mask\s*:\s*(0x[0-9A-Fa-f]+)", mask_text or "")
    if in_use:
        mask = in_use.group(1)
    else:
        slots = re.findall(r"Current core mask \(JS\d+\)\s*:\s*(0x[0-9A-Fa-f]+)", mask_text or "")
        if slots:
            mask = slots[0] if len(set(slots)) == 1 else "/".join(slots)
    cores = re.search(r"Current in use core num:\s*(\d+)", dcs_text or "")
    if mask is None and not cores:
        return None
    return "%s%s" % (mask or "", ":" + cores.group(1) if cores else "")


def _cooling_active(name):
    """True while a cooling device whose type has name in it reads a state above 0."""
    for device in paths.glob(COOLING):
        if name in (paths.read(device + "/type", "") or ""):
            if (_int(paths.read(device + "/cur_state")) or 0) > 0:
                return True
    return False


def _section(path, text=None):
    if text is None:
        text = paths.read_raw(path)
    return "== %s ==\n%s\n" % (path, text.rstrip("\n") if text is not None else "(not readable)")


def _writable(path):
    return os.access(paths.root(path), os.W_OK)


class Clock:
    """A machine without GPU clock control: nothing to read, nothing to pin."""

    stack = "X"
    tis_kind = None

    def table(self):
        return []

    def top_hz(self):
        table = self.table()
        return table[0] if table else None

    def limit_hz(self):
        return None

    def now(self):
        """{"hz", "index", "load", "min_hz", "max_hz"}; None for what the stack has not."""
        return {"hz": None, "index": None, "load": None, "min_hz": None, "max_hz": None}

    def time_in_state(self):
        """{Hz: ms} of the kernel's own count, None when it keeps none."""
        return None

    def status_text(self):
        """The raw status of the clock driver, or None (H only)."""
        return None

    def status(self, text=None):
        """The parsed status with the ceiling's limiter named, or None (H only)."""
        return None

    def cores(self):
        return None

    def missing(self):
        """What keeps this stack's clock from being read and pinned."""
        return []

    def snapshot(self, status_text=None):
        return "no GPU clock control on this machine\n"

    def methods(self, plan, gmode):
        if gmode == "as_is":
            return ["as_is"]
        configured = (plan or {}).get("pin_methods", {}).get(self.stack, {})
        return list(configured.get(gmode) or DEFAULT_METHODS.get(self.stack, {}).get(gmode, []))

    def check(self, hz):
        """The table frequency a pin at hz means; ConditionError when it cannot be pinned."""
        raise ConditionError("no_clock_control", "this machine has no GPU clock control")

    def descriptor(self, gmode, method, pinned_hz, limit_hz):
        table = self.table()
        return {"mode": gmode, "method": method, "pinned_hz": pinned_hz,
                "index": table.index(pinned_hz) if pinned_hz in table else None,
                "top_hz": table[0] if table else None, "limit_hz": limit_hz, "table_hz": table}

    def as_is(self, gmode="as_is"):
        return self.descriptor(gmode, "as_is", None, self.limit_hz())

    def apply(self, gmode, method, hz, wait_s):
        """Applies one method; returns (descriptor, [state.Touched])."""
        return self.as_is(gmode), []


class HClock(Clock):
    stack = "H"
    tis_kind = "active_ms"

    def __init__(self):
        self._table = None

    def table(self):
        if not self._table:
            self._table = parse_h_table(paths.read(H_TABLE, ""))
        return list(self._table)

    def limit_hz(self):
        return self.top_hz()

    def now(self):
        out = Clock.now(self)
        words = (paths.read(GED_NOW, "") or "").split()
        if len(words) >= 2:
            out["index"] = _int(words[0])
            khz = _int(words[1])
            out["hz"] = khz * 1000 if khz is not None else None
        load = (paths.read(GED_LOAD, "") or "").split()
        if load:
            out["load"] = _int(load[0])
        return out

    def time_in_state(self):
        rows = parse_h_opp_logs(paths.read(GED_OPP_LOGS))
        if rows is None:
            return None
        table = self.table()
        times = {}
        for position, ms in enumerate(rows):
            key = table[position] if position < len(table) else "row%d" % position
            times[key] = ms
        return times

    def status_text(self):
        return paths.read_raw(H_STATUS)

    def status(self, text=None):
        """One reading of gpufreq_status (text, when given, is that reading),
        with the ceiling's limiter named from limit_table."""
        if text is None:
            text = self.status_text()
        out = parse_h_status(text)
        names = parse_h_limiters(paths.read(H_LIMITS, ""))
        out["ceiling_limiter_name"] = names.get(out["ceiling_limiter"])
        return out

    def cores(self):
        return parse_h_cores(paths.read(H_CORE_MASK), paths.read(GED_DCS))

    def missing(self):
        problems = []
        if not self.table():
            problems.append("%s gives no table" % H_TABLE)
        for path in (H_FIX, GED_BOOST):
            if not paths.exists(path):
                problems.append("%s is missing" % path)
            elif not _writable(path):
                problems.append("%s is not writable" % path)
        return problems

    def snapshot(self, status_text=None):
        if status_text is None:
            status_text = self.status_text()
        return _section(H_STATUS, status_text) + "".join(
            _section(p) for p in (H_LIMITS, GED_OPP_LOGS, GED_NOW, H_FIX, GED_BOOST, GED_UPBOUND,
                                  H_CORE_MASK, GED_DCS))

    def check(self, hz):
        if hz not in self.table():
            raise ConditionError("no_such_point", "%d Hz is not a point of %s" % (hz, H_TABLE))
        return hz

    def _fix(self, index, wait_s):
        before = paths.read(H_FIX)
        prior = parse_h_fix(before)
        if prior is None:
            prior = -1
        entry = {"id": "gpu.fix", "kind": "write", "path": H_FIX, "value": str(prior),
                 "expect": "disabled" if prior == -1 else "index: %d" % prior}
        touched = [state.Touched("gpu.fix", H_FIX, before,
                                 lambda b, n: (parse_h_fix(b) if parse_h_fix(b) is not None else -1)
                                 == parse_h_fix(n))]
        state.write(entry, H_FIX, index, lambda text: parse_h_fix(text) == index, wait_s)

        def fixed(text):
            found = parse_h_status(text)
            if found["index"] != index:
                return False
            return found["dvfs_state"] is None or bool(found["dvfs_state"] & DVFS_FIX_OPP)

        state.read_back(H_STATUS, fixed, wait_s,
                        "after fixing index %d (Index and DVFSState bit 0x4 expected)" % index)
        return touched

    def _ged_idle(self, lowest, wait_s):
        """Waits until GED's boost reads the table's lowest index and upbound reads 0."""
        poll_s = wait_s if paths.fake() else max(wait_s, 3.0)
        end = time.monotonic() + poll_s
        while True:
            boost = _first_line_int(paths.read(GED_BOOST))
            upbound = _first_line_int(paths.read(GED_UPBOUND))
            boost_ok = boost in (lowest, GED_FLOOR_NONE)
            upbound_ok = upbound is None or upbound == GED_CEILING_NONE
            if boost_ok and upbound_ok:
                return {"boost": boost, "upbound": upbound}
            if time.monotonic() >= end:
                raise ConditionError(
                    "ged_busy", "GED holds a setting already (boost %s, expected %d; upbound %s, expected 0)"
                    % (boost, lowest, upbound))
            time.sleep(state.POLL_S)

    def _ged(self, path, entry_id, index, restore_val, expect_val, wait_s):
        entry = {"id": entry_id, "kind": "write", "path": path, "value": str(restore_val),
                 "expect": str(expect_val), "first_line": True}
        touched = state.Touched(entry_id, path, str(expect_val),
                                lambda b, n: _first_line_int(n) in (_int(b), restore_val))
        state.write(entry, path, index, lambda text: _first_line_int(text) == index, wait_s)
        return touched

    def apply(self, gmode, method, hz, wait_s):
        table = self.table()
        if not table:
            raise ConditionError("no_table", "%s gives no table" % H_TABLE)
        if method == "as_is":
            return self.as_is(gmode), []
        if gmode == "top":
            hz = table[0]
        if hz not in table:
            raise ConditionError("no_such_point", "%d Hz is not a point of %s" % (hz, H_TABLE))
        index = table.index(hz)
        lowest = len(table) - 1
        limit = self.limit_hz()
        ged_before = None
        if method == "fix":
            touched = self._fix(index, wait_s)
        elif method == "ged":
            ged_before = self._ged_idle(lowest, wait_s)
            touched = [self._ged(GED_BOOST, "gpu.ged_boost", index, GED_FLOOR_NONE, lowest, wait_s),
                       self._ged(GED_UPBOUND, "gpu.ged_upbound", index, GED_CEILING_NONE, GED_CEILING_NONE, wait_s)]
        elif method == "ged_floor":
            if index != 0:
                raise ConditionError("no_such_method", "ged_floor holds the top point only")
            ged_before = self._ged_idle(lowest, wait_s)
            touched = [self._ged(GED_BOOST, "gpu.ged_boost", 0, GED_FLOOR_NONE, lowest, wait_s)]
        else:
            raise ConditionError("no_such_method", "stack H has no pin method %s" % method)
        desc = self.descriptor(gmode, method, hz, limit)
        if ged_before is not None:
            desc["ged_before"] = ged_before
        return desc, touched


class KClock(Clock):
    stack = "K"
    tis_kind = "powered_ms"

    def __init__(self, devfreq=None):
        self.devfreq = devfreq or modes.panfrost_devfreq() or modes.DEVFREQ_DEFAULT
        self.device = self.devfreq.rsplit("/", 1)[1]
        self._table = None

    def _file(self, name):
        return self.devfreq + "/" + name

    def profiling_path(self):
        return "%s/%s/profiling" % (K_PLATFORM, self.device)

    def table(self):
        if not self._table:
            words = (paths.read(self._file("available_frequencies"), "") or "").split()
            self._table = sorted({int(w) for w in words if w.isdigit()}, reverse=True)
        return list(self._table)

    def limit_hz(self):
        return _int(paths.read(self._file("max_freq")))

    def now(self):
        out = Clock.now(self)
        out["hz"] = _int(paths.read(self._file("cur_freq")))
        out["min_hz"] = _int(paths.read(self._file("min_freq")))
        out["max_hz"] = _int(paths.read(self._file("max_freq")))
        return out

    def time_in_state(self):
        return parse_k_trans_stat(paths.read(self._file("trans_stat")))

    def missing(self):
        problems = []
        if not self.table():
            problems.append("%s gives no table" % self._file("available_frequencies"))
        for name in ("min_freq", "max_freq"):
            if not paths.exists(self._file(name)):
                problems.append("%s is missing" % self._file(name))
            elif not _writable(self._file(name)):
                problems.append("%s is not writable" % self._file(name))
        return problems

    def snapshot(self, status_text=None):
        names = ("available_frequencies", "cur_freq", "min_freq", "max_freq", "governor", "trans_stat")
        return "".join(_section(p) for p in [self._file(n) for n in names] + [K_MAX_PARAM, self.profiling_path()])

    def check(self, hz):
        if hz not in self.table():
            raise ConditionError("no_such_point",
                                 "%d Hz is not in %s" % (hz, self._file("available_frequencies")))
        limit = self.limit_hz()
        if limit is not None and hz > limit:
            raise ConditionError("above_limit", "%d Hz is above the highest frequency allowed now, %d Hz"
                                 % (hz, limit))
        return hz

    def as_is(self, gmode="as_is"):
        now = self.now()
        held = now["max_hz"] if now["max_hz"] is not None and now["min_hz"] == now["max_hz"] else None
        return self.descriptor(gmode, "as_is", held, now["max_hz"])

    def _range_touched(self):
        """The effective range as read before the pin, and how each end counts as back.

        The highest frequency may read lower than before while the GPU's own
        cooling device holds a state above 0: that is heat, not a setting
        the kit left behind. The lowest then reads no higher than the
        highest.
        """
        min_path, max_path = self._file("min_freq"), self._file("max_freq")

        def max_same(before, now):
            b, n = _int(before), _int(now)
            if b is None or n is None:
                return b == n
            return n == b or (n < b and _cooling_active(self.device))

        def min_same(before, now):
            b, n = _int(before), _int(now)
            ceiling = _int(paths.read(max_path))
            if b is None or n is None or ceiling is None:
                return b == n
            return n == min(b, ceiling)

        return [state.Touched("gpu.min_freq", min_path, paths.read(min_path), min_same),
                state.Touched("gpu.max_freq", max_path, paths.read(max_path), max_same)]

    def _floor_entry(self):
        return {"id": "gpu.min_freq", "kind": "command", "argv": [GPU_FLOOR],
                "fallback": {"kind": "write", "path": self._file("min_freq"), "value": "0"}}

    def apply(self, gmode, method, hz, wait_s):
        table = self.table()
        if not table:
            raise ConditionError("no_table", "%s gives no table" % self._file("available_frequencies"))
        if method == "as_is":
            return self.as_is(gmode), []
        limit = self.limit_hz()
        if method == "devfreq":
            hz = self.check(hz)
            touched = self._range_touched()
            # The floor entry is entered first: entries go back newest first,
            # so the user limit on the highest frequency is lifted before the
            # stored floor is applied again.
            state.add(self._floor_entry())
            state.write({"id": "gpu.max_freq", "kind": "write", "path": self._file("max_freq"), "value": "0"},
                        self._file("max_freq"), hz, lambda text: _int(text) == hz, wait_s)
            state.write(self._floor_entry(), self._file("min_freq"), hz,
                        lambda text: _int(text) == hz, wait_s)
            return self.descriptor(gmode, method, hz, limit), touched
        if method == "devfreq_floor":
            if limit is None:
                raise ConditionError("no_table", "%s is not readable" % self._file("max_freq"))
            touched = self._range_touched()[:1]
            state.write(self._floor_entry(), self._file("min_freq"), table[0],
                        lambda text: _int(text) == limit, wait_s)
            return self.descriptor(gmode, method, limit, limit), touched
        raise ConditionError("no_such_method", "stack K has no pin method %s" % method)


def for_mode(mode):
    """The clock of the mode's stack."""
    if mode.stack == "H":
        return HClock()
    if mode.stack == "K":
        return KClock()
    return Clock()
