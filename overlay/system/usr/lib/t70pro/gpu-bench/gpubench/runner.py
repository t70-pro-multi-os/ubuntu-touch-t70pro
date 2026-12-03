# gpubench.runner: rounds, boots and steps, and the way back after any ending.
# SPDX-License-Identifier: GPL-3.0-or-later
"""The run.

A round is one comparison of the two stacks: the boots of the plan's
"order" (H1 in stack H, K1 in stack K, H2 in stack H again), each run by
"t70pro-gpu-bench run" on its own boot of the tablet. Its records are in
<log>/<round>/ (see records.py and the entry point's manual).

Within a boot: settings a stopped run left behind are put back and kit
units left running are stopped; the display is held on; the preflight;
the inventory; the start temperatures; then every block of the plan boot:
its condition is applied, its warm-ups run, its repetitions run round
robin, and the condition is put back.

Every step leaves its record before the next begins (records.py), so the
run can be resumed: a repetition is done when it has a valid result or
attempts_max attempts, and the runner continues with the first one that is
not. A step whose start has no end (the process or the tablet stopped) is
marked interrupted and tried again. A block that is resumed applies its
condition and runs its warm-ups again: both belong to the process.

A block whose condition cannot be applied is skipped for the rest of the
process, and every step of it still to run gets one attempt for it; the
boot then ends with exit 5, and a later run (another boot, or once the
cause is gone) tries those blocks again. A block stopped by a void rule
(the tablet got too hot) is tried again after the others; its remaining
steps get one attempt each, so the run always ends.

Signals SIGTERM, SIGINT and SIGHUP stop the running program, put every
setting back and end with exit 6. A SIGKILL or a restart of the tablet
leaves the state file, which the next start (or the transient unit's
ExecStopPost, "t70pro-gpu-bench restore") puts back.
"""
import contextlib
import dataclasses
import datetime
import fcntl
import os
import re
import signal
import sys
import time
import traceback

from . import SCHEMA
from . import conditions
from . import gates
from . import inventory
from . import kmsg
from . import launcher
from . import modes
from . import paths
from . import plan as planmod
from . import records
from . import state
from . import tools
from . import trend  # noqa: F401  (registers kmscube and vkcube)
from . import workloads

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_USAGE = 2
EXIT_NOT_HERE = 3
EXIT_PREFLIGHT = 4
EXIT_UNUSABLE = 5
EXIT_SIGNAL = 6
EXIT_NOT_RESTORED = 7

UNIT = "t70pro-gpu-bench.service"
UNIT_GLOB = "t70pro-gpu-bench-*.service"
TREND_ROUND = "trend"
TREND_BOOT = "KT"
INVENTORY_DIR = "000-inventory"
LOCK = "lock"
CLOCK_RULES = ("clock_not_held", "clock_unverified")
INDIRECT_FLAG = "shell_reading_indirect"
PSTORE_LIMIT = 16 << 20
STEP_DIR = re.compile(r"^(\d{3,})-")
ROUND_NAME = re.compile(r"^r(\d{3,})-\d{8}$")


class Stop(Exception):
    """Ends the command with an exit status and a sentence for the operator."""

    def __init__(self, code, message, event=None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.event = event


class Interrupted(BaseException):
    """A signal asked the run to end."""

    def __init__(self, signum):
        super().__init__(signum)
        self.signum = signum


class BlockStopped(Exception):
    """A void rule gave up the current condition for the rest of the block."""

    def __init__(self, rule, detail):
        super().__init__(rule)
        self.rule = rule
        self.detail = detail


def say(*lines):
    for line in lines:
        sys.stdout.write("%s\n" % line)
    sys.stdout.flush()


def utc_now():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _event(name, **kw):
    out = {"t_wall": utc_now(), "t_mono": round(time.monotonic(), 3), "event": name}
    out.update(kw)
    return out


def _wall_epoch(text):
    try:
        return datetime.datetime.strptime(text, "%Y-%m-%dT%H:%M:%S.%fZ").replace(
            tzinfo=datetime.timezone.utc).timestamp()
    except (TypeError, ValueError):
        return None


def _asdict(obj):
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        return dataclasses.asdict(obj)
    if isinstance(obj, dict):
        return dict(obj)
    return {"value": str(obj)}


# Signals -----------------------------------------------------------------

class Signals:
    """Turns SIGTERM, SIGINT and SIGHUP into Interrupted in the main thread.

    Inside critical() (writing a record) the exception waits until the
    record is complete. After the first one, further signals are noted and
    nothing more is raised, so the way back runs to its end.
    """

    SIGNALS = (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)

    def __init__(self):
        self.pending = None
        self.raised = False
        self.depth = 0
        self.old = {}

    def install(self):
        for sig in self.SIGNALS:
            self.old[sig] = signal.signal(sig, self._handler)

    def uninstall(self):
        for sig, handler in self.old.items():
            signal.signal(sig, handler)
        self.old = {}

    def _handler(self, signum, frame):
        if self.pending is None:
            self.pending = signum
        if self.depth == 0 and not self.raised:
            self.raised = True
            raise Interrupted(signum)

    @contextlib.contextmanager
    def critical(self):
        self.depth += 1
        try:
            yield
        finally:
            self.depth -= 1
        if self.depth == 0 and self.pending is not None and not self.raised:
            self.raised = True
            raise Interrupted(self.pending)


_NO_SIGNALS = Signals()


# Rounds -------------------------------------------------------------------

def current_round():
    text = None
    try:
        with open(os.path.join(paths.log_base(), "current"), encoding="utf-8") as f:
            text = f.read().strip()
    except OSError:
        return None
    name = text.splitlines()[0].strip() if text else ""
    if not name or "/" in name or name.startswith("."):
        return None
    return name if os.path.isdir(os.path.join(paths.log_base(), name)) else None


def round_dir(name):
    return os.path.join(paths.log_base(), name)


def new_round_name():
    base = paths.log_base()
    highest = 0
    try:
        for name in os.listdir(base):
            found = ROUND_NAME.match(name)
            if found:
                highest = max(highest, int(found.group(1)))
    except FileNotFoundError:
        pass
    return "r%03d-%s" % (highest + 1, time.strftime("%Y%m%d"))


def create_round(plan, text, name=None, make_current=True, sig=_NO_SIGNALS):
    """Makes a round directory with its plan; returns its name."""
    records.mkdirs(paths.log_base())
    name = name or new_round_name()
    rdir = round_dir(name)
    with sig.critical():
        records.mkdirs(rdir)
        records.write_once(os.path.join(rdir, "plan.json"), text)
        digest = planmod.sha256(text)
        records.write_once(os.path.join(rdir, "plan.sha256"), "%s  plan.json\n" % digest)
        records.append_json(os.path.join(rdir, "ROUND"), _event("round-start", round=name, plan_sha256=digest))
        if make_current:
            records.replace_text(os.path.join(paths.log_base(), "current"), name + "\n")
    return name


def load_round_plan(rdir):
    """(plan, text) stored in a round."""
    plan, text = planmod.load(os.path.join(rdir, "plan.json"))
    check_kinds(plan)
    return plan, text


def check_kinds(plan):
    for name, spec in plan["workloads"].items():
        try:
            workloads.get(spec["kind"])
        except KeyError:
            raise planmod.PlanError("workload %s: no workload of kind %s" % (name, spec["kind"]))


def round_events(rdir):
    return records.read_jsonl(os.path.join(rdir, "ROUND"))


def boots_done(events):
    return {ev.get("boot") for ev in events if ev.get("event") == "boot-done"}


def boot_dirs_of(events, boot):
    out = []
    for ev in events:
        if ev.get("event") == "boot-start" and ev.get("boot") == boot and ev.get("dir") not in out:
            out.append(ev.get("dir"))
    return out


def next_boot(plan, events):
    done = boots_done(events)
    for name in plan.get("order", []):
        if name not in done:
            return name
    return None


# Step history ---------------------------------------------------------------

class History:
    """Attempts and valid results of every step key of one plan boot."""

    def __init__(self):
        self.attempts = {}
        self.valid = set()
        self.statuses = {}

    def add_attempt(self, key):
        self.attempts[key] = self.attempts.get(key, 0) + 1

    def done(self, key, attempts_max):
        return key in self.valid or self.attempts.get(key, 0) >= attempts_max

    def note_result(self, key, status):
        self.statuses.setdefault(key, []).append(status)
        if status == "valid":
            self.valid.add(key)


def step_dirs(boot_dir):
    try:
        names = os.listdir(boot_dir)
    except FileNotFoundError:
        return []
    return sorted(n for n in names if STEP_DIR.match(n) and not n.startswith("000-")
                  and os.path.isdir(os.path.join(boot_dir, n)))


def read_history(boot_dirs, sig=_NO_SIGNALS, repair=True):
    """The History of the given boot directories.

    With repair, a start that has no end gets its line now: an "end" from
    its result.json when that parses (the process stopped between the two
    records), else "interrupted".
    """
    hist = History()
    for bdir in boot_dirs:
        lines = records.read_jsonl(os.path.join(bdir, "PROGRESS"))
        open_starts = {}
        for ev in lines:
            kind = ev.get("event")
            if kind == "start":
                hist.add_attempt(ev.get("key"))
                open_starts[(ev.get("dir"), ev.get("attempt"))] = ev
            elif kind in ("end", "interrupted"):
                open_starts.pop((ev.get("dir"), ev.get("attempt")), None)
            elif kind == "skip":
                hist.add_attempt(ev.get("key"))
        for name in step_dirs(bdir):
            res = records.read_json(os.path.join(bdir, name, "result.json"))
            if isinstance(res, dict) and res.get("key"):
                hist.note_result(res["key"], res.get("status"))
        if repair:
            for (dirname, attempt), ev in open_starts.items():
                res = records.read_json(os.path.join(bdir, str(dirname), "result.json"))
                with sig.critical():
                    if isinstance(res, dict) and res.get("key") == ev.get("key"):
                        records.append_json(os.path.join(bdir, "PROGRESS"), _event(
                            "end", seq=ev.get("seq"), dir=dirname, key=ev.get("key"), attempt=attempt,
                            status=res.get("status"), voids=[v.get("rule") for v in res.get("voids") or []],
                            late=True))
                    else:
                        records.append_json(os.path.join(bdir, "PROGRESS"), _event(
                            "interrupted", seq=ev.get("seq"), dir=dirname, key=ev.get("key"),
                            attempt=attempt, detail="found at resume: a start without an end"))
    return hist


# Locks and units ------------------------------------------------------------

class Lock:
    def __init__(self):
        self.fd = None

    def take(self):
        path = os.path.join(paths.run_dir(), LOCK)
        fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o644)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(fd)
            return False
        os.ftruncate(fd, 0)
        os.write(fd, ("%d\n" % os.getpid()).encode())
        self.fd = fd
        return True

    def release(self):
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None


def lock_held():
    """True when another process holds the run lock."""
    path = paths.root(paths.RUN_DIR + "/" + LOCK)
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError:
        return False
    try:
        fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        return False
    except OSError:
        return True
    finally:
        os.close(fd)


def stop_leftover_units(mode):
    if getattr(mode, "uid", None) is None:
        return None
    rc, out = tools.run_user(mode, ["systemctl", "--user", "stop", UNIT_GLOB], timeout=30)
    return rc


# Pstore -----------------------------------------------------------------

def previous_unclean(events, boot_id):
    """The last boot-start of another kernel boot that has no ending, or None."""
    last = None
    for ev in events:
        if ev.get("event") == "boot-start" and ev.get("boot_id") != boot_id:
            last = ev
        elif last is not None and ev.get("event") in ("boot-done", "boot-unusable", "boot-interrupted") \
                and ev.get("dir") == last.get("dir"):
            last = None
    return last


def copy_pstore(dest, since):
    """Copies what pstore kept of the previous boot into dest; returns the names."""
    copied, total = [], 0
    sources = [p for p in paths.glob("/sys/fs/pstore/*")]
    for directory in paths.glob("/var/lib/systemd/pstore/*"):
        try:
            if since is None or os.stat(paths.root(directory)).st_mtime >= since - 60:
                sources.extend(paths.glob(directory + "/*"))
        except OSError:
            continue
    for src in sources:
        real = paths.root(src)
        if not os.path.isfile(real):
            continue
        try:
            with open(real, "rb") as f:
                data = f.read(PSTORE_LIMIT - total)
        except OSError:
            continue
        if not data:
            continue
        data = kmsg.filter_private_bytes(data)
        if not data:
            continue
        records.mkdirs(dest)
        name = src.strip("/").replace("/", "_")
        try:
            records.write_once(os.path.join(dest, name), data, mode=records.PRIVATE_MODE)
        except FileExistsError:
            continue
        copied.append(src)
        total += len(data)
        if total >= PSTORE_LIMIT:
            break
    return copied


# The run --------------------------------------------------------------------

def boot_dir_name(mode, rdir, trend_run):
    base = "%s-%s" % (mode.stack.lower(), (mode.boot_id or "unknown").replace("-", "")[:8] or "unknown")
    if not trend_run:
        return base
    name, n = base, 1
    while os.path.exists(os.path.join(rdir, name)):
        n += 1
        name = "%sr%d" % (base, n)
    return name


class Run:
    """One run of a plan boot in this process."""

    def __init__(self, opts, sig, trend_run=False):
        self.opts = opts
        self.sig = sig
        self.trend_run = trend_run
        self.plan = None
        self.plan_text = None
        self.mode = None
        self.conds = None
        self.display = launcher.DisplayHold()
        self.rdir = None
        self.round = None
        self.boot = None
        self.bdir = None
        self.hist = None
        self.seq = 0
        self.current = None
        self.applied = None
        self.not_restored = []
        self.ended = False
        self.current_condition = None
        self.last_voids = []

    # records
    def progress(self, name, **kw):
        with self.sig.critical():
            records.append_json(os.path.join(self.bdir, "PROGRESS"), _event(name, **kw))

    def round_event(self, name, **kw):
        with self.sig.critical():
            records.append_json(os.path.join(self.rdir, "ROUND"), _event(name, **kw))

    def end_boot(self, name, detail, **kw):
        if self.ended or self.bdir is None:
            return
        self.ended = True
        try:
            self.round_event(name, boot=self.boot, dir=os.path.basename(self.bdir), detail=detail, **kw)
        except Interrupted:
            pass

    # selection
    def select_round(self):
        opts = self.opts
        if self.trend_run:
            self.round = TREND_ROUND
            self.rdir = round_dir(TREND_ROUND)
            if not os.path.exists(os.path.join(self.rdir, "plan.json")):
                plan, text = planmod.load(planmod.default_path())
                check_kinds(plan)
                if TREND_BOOT not in plan["boots"]:
                    raise Stop(EXIT_NOT_HERE, "the plan has no trend boot %s" % TREND_BOOT)
                create_round(plan, text, name=TREND_ROUND, make_current=False, sig=self.sig)
            self.plan, self.plan_text = load_round_plan(self.rdir)
            return
        name = current_round()
        fresh = getattr(opts, "new_round", False) or name is None
        if getattr(opts, "require_round", False) and name is None:
            raise Stop(EXIT_NOT_HERE, "there is no current round to resume; start one with "
                                      "t70pro-gpu-bench run --new-round")
        if not fresh and (getattr(opts, "plan", None) or getattr(opts, "skip", None)):
            raise Stop(EXIT_USAGE, "--plan and --skip choose the plan of a new round; add --new-round")
        if fresh:
            path = getattr(opts, "plan", None) or planmod.default_path()
            plan, text = planmod.load(path)
            check_kinds(plan)
            skipped = [s for s in (getattr(opts, "skip", None) or "").split(",") if s]
            if skipped:
                plan = planmod.skip(plan, skipped)
                planmod.validate(plan)
                text = planmod.dumps(plan)
            name = create_round(plan, text, sig=self.sig)
            say("new round %s (plan %s)" % (name, path))
        self.round = name
        self.rdir = round_dir(name)
        self.plan, self.plan_text = load_round_plan(self.rdir)

    def select_boot(self, events):
        plan, mode = self.plan, self.mode
        if self.trend_run:
            boot = TREND_BOOT
        elif getattr(self.opts, "boot", None):
            boot = self.opts.boot
            if boot not in plan["boots"]:
                raise Stop(EXIT_NOT_HERE, "the round's plan has no boot %s" % boot)
        else:
            boot = next_boot(plan, events)
            if boot is None:
                raise Stop(EXIT_NOT_HERE, "every boot of round %s is done; t70pro-gpu-bench compare "
                                          "reports it, run --new-round starts another" % self.round)
        spec = plan["boots"][boot]
        if spec["mode"] != mode.stack:
            raise Stop(EXIT_NOT_HERE, "the plan's next boot %s needs stack %s; this boot runs stack %s"
                       % (boot, spec["mode"], mode.stack))
        wanted = spec.get("session", "lomiri")
        if wanted != mode.session:
            raise Stop(EXIT_NOT_HERE, "boot %s needs the session %s; this boot's session is %s "
                       "(t70pro-gpu-mode session %s)" % (boot, wanted, mode.session, wanted))
        if mode.stack != "X" and not self.trend_run:
            for ev in events:
                if ev.get("event") == "boot-start" and ev.get("boot_id") == mode.boot_id \
                        and ev.get("boot") != boot:
                    raise Stop(EXIT_NOT_HERE, "boot %s needs a boot of the tablet of its own: %s ran in "
                               "this one" % (boot, ev.get("boot")))
        return boot

    # the steps
    def skip_line(self, step, code, detail, **kw):
        attempt = self.hist.attempts.get(step["key"], 0) + 1
        self.progress("skip", key=step["key"], attempt=attempt, code=code, detail=detail, **kw)
        self.hist.add_attempt(step["key"])

    def ctx(self, cmd, phase="measure", preroll_not_ok=False):
        return gates.context(self.mode.stack, self.current_condition, self.applied, cmd.offscreen,
                             bool(cmd.timed_start), measure=(phase == "measure"),
                             preroll_not_ok=preroll_not_ok)

    def attempt(self, step):
        """Runs one attempt of a step; returns its status."""
        spec, plan, mode = step["spec"], self.plan, self.mode
        attempt = self.hist.attempts.get(step["key"], 0) + 1
        seq = self.seq + 1
        tag = "w" if step["phase"] == "warmup" else "r%d" % step["rep"]
        dirname = "%03d-%s-%s-%s-a%d" % (seq, step["condition"], step["workload"], tag, attempt)
        step_dir = os.path.join(self.bdir, dirname)
        workload = workloads.get(spec["kind"])
        try:
            cmd = workload.command(spec, step_dir, mode, plan)
        except Exception as err:
            self.skip_line(step, "command", "%s: %s" % (type(err).__name__, err))
            return "skipped"

        gate = conditions_gate(self.conds, cmd.offscreen)
        if not gate.get("ok"):
            self.skip_line(step, ",".join(gate.get("fail") or []) or "gate",
                           "the gate before the step did not open", gate=gate)
            if gate.get("stop_boot"):
                raise Stop(EXIT_UNUSABLE, "gates closed in a row (%s): the boot cannot give further "
                           "results" % ",".join(gate.get("fail") or []), event="boot-unusable")
            return "skipped"

        self.seq = seq
        with self.sig.critical():
            records.mkdirs(step_dir)
            records.write_once(os.path.join(step_dir, "cmd"), "".join("%s\n" % a for a in cmd.argv))
            for name, text in sorted((cmd.files or {}).items()):
                if "/" in name or name.startswith("."):
                    raise ValueError("a workload file name must be a plain name: %r" % name)
                records.write_once(os.path.join(step_dir, name), text)
        launched = launcher.Launched(cmd, step_dir, seq, attempt, mode,
                                     plan.get("limit_extra_s", launcher.LIMIT_EXTRA_S), sig=self.sig)
        self.current = {"seq": seq, "dir": dirname, "key": step["key"], "attempt": attempt,
                        "launched": launched, "probe": None, "started": False}
        base = {"schema": SCHEMA, "key": step["key"], "attempt": attempt, "seq": seq, "dir": dirname,
                "round": self.round, "boot": self.boot, "boot_id": mode.boot_id, "mode": mode.stack,
                "chip": mode.chip, "condition": step["condition"], "phase": step["phase"],
                "workload": step["workload"], "kind": spec["kind"], "rep": step["rep"], "spec": spec,
                "cmd": {"argv": list(cmd.argv), "env": dict(cmd.env or {}), "variant": cmd.variant,
                        "offscreen": cmd.offscreen, "context": cmd.context, "timeout_s": cmd.timeout_s,
                        "timed_start": cmd.timed_start},
                "applied": self.applied, "gate": gate}
        hist_key = step["key"]
        try:
            try:
                launched.start(plan.get("uclamp_min"))
            except launcher.LaunchError as err:
                self.progress("start", seq=seq, dir=dirname, key=hist_key, attempt=attempt)
                self.hist.add_attempt(hist_key)
                self.current["started"] = True
                return self.finish(base, launched, None, None, failure="launch: %s" % err)
            self.progress("start", seq=seq, dir=dirname, key=hist_key, attempt=attempt)
            self.hist.add_attempt(hist_key)
            self.current["started"] = True
            records.kmsg("start %s/%s" % (os.path.basename(self.bdir), dirname))

            probe = self.conds.begin(step_dir, launched.pid, cmd.offscreen)
            self.current["probe"] = probe
            probe.mark("go")
            try:
                launched.go()
            except launcher.LaunchError as err:
                launched.stop()
                evidence = probe.end()
                self.current["probe"] = None
                return self.finish(base, launched, evidence, None, failure="start gate: %s" % err)
            launched.wait(probe.mark)
            evidence = probe.end()
            self.current["probe"] = None
        except BaseException as err:
            # The program never outlives its step: stopped, and its record
            # closed, before the conditions are put back.
            self._stop_current()
            if isinstance(err, Interrupted):
                self._note_interrupted(err.signum)
            raise
        try:
            parsed = workload.parse(spec, step_dir, mode, plan)
        except Exception as err:
            parsed = {"ok": False, "detail": "parser: %s: %s" % (type(err).__name__, err),
                      "renderer": {}, "surface": {}, "scenes": [], "voids": [], "flags": []}
        return self.finish(base, launched, evidence, parsed)

    def finish(self, base, launched, evidence, parsed, failure=None):
        """Judges a step, writes its result.json and PROGRESS end; returns its status."""
        cmd = launched.cmd
        evidence = evidence if isinstance(evidence, dict) else {}
        parsed_d = _asdict(parsed) if parsed is not None else {
            "ok": False, "detail": failure or "", "renderer": {}, "surface": {}, "scenes": [],
            "voids": [], "flags": []}
        voids, flags = [], []
        preroll_not_ok = "preroll_not_ok" in (parsed_d.get("flags") or [])
        ctx = self.ctx(cmd, phase=base.get("phase", "measure"), preroll_not_ok=preroll_not_ok)
        if evidence:
            for item in gates.judge(evidence, self.plan.get("void_rules", {}), ctx) or []:
                item = dict(item)
                if item.get("flag"):
                    flags.append(item.get("rule"))
                    continue
                item.setdefault("source", "conditions")
                voids.append(item)
        for item in parsed_d.get("voids") or []:
            item = dict(item)
            item.setdefault("source", "parser")
            voids.append(item)
        voids.extend(dict(v) for v in launched.voids)
        flags.extend(parsed_d.get("flags") or [])
        flags.extend(launched.flags)
        flags.extend((base.get("gate") or {}).get("flags") or [])
        flags.extend(gates.evidence_flags(evidence, ctx, voids, self.plan.get("void_rules", {})))
        flags.extend(evidence.get("flags") or [])
        for part in evidence.values():
            if isinstance(part, dict) and isinstance(part.get("flags"), list) and part is not evidence.get("window"):
                flags.extend(part["flags"])
        flags = list(dict.fromkeys(str(f) for f in flags if f))
        exit_rec = launched.result or {"rc": None, "timed_out": False, "signal": None}
        program_started = failure is None and launched.go_mono is not None
        ran = failure is None and exit_rec.get("rc") == 0 and not exit_rec.get("timed_out")
        if not ran or not parsed_d.get("ok"):
            status = "failed"
        elif voids:
            status = "void"
        else:
            status = "valid"
        failure_kind = "kit" if failure is not None else ("program" if status == "failed" else None)
        detail = failure or ("" if ran else "exit %s%s" % (exit_rec.get("rc"), ", time limit" if
                                                           exit_rec.get("timed_out") else ""))
        if not detail and not parsed_d.get("ok"):
            detail = parsed_d.get("detail") or "not parsed"
        launcher_rec = dict(launched.launcher_record())
        launcher_rec["program_started"] = program_started
        result = dict(base)
        result.update({"t": launched.times(), "exit": exit_rec, "launcher": launcher_rec,
                       "evidence": evidence, "parsed": parsed_d, "voids": voids, "flags": flags,
                       "status": status, "failure_kind": failure_kind, "detail": detail})
        cur = self.current or {}
        with self.sig.critical():
            records.write_json(os.path.join(self.bdir, base["dir"], "result.json"), result)
            self.progress("end", seq=base["seq"], dir=base["dir"], key=base["key"], attempt=base["attempt"],
                          status=status, voids=[v.get("rule") for v in voids])
        records.kmsg("end %s/%s %s" % (os.path.basename(self.bdir), base["dir"], status))
        self.hist.note_result(base["key"], status)
        if cur.get("dir") == base["dir"]:
            self.current = None
        say("%s %s%s" % (base["dir"], status, (" (" + ", ".join(v.get("rule", "") for v in voids) + ")")
                         if voids else (": " + detail if detail and status != "valid" else "")))
        for v in voids:
            if v.get("stop_boot"):
                raise Stop(EXIT_UNUSABLE, "%s: %s" % (v.get("rule"), v.get("detail", "")),
                           event="boot-unusable")
        for v in voids:
            if v.get("stop_block"):
                raise BlockStopped(v.get("rule"), v.get("detail", ""))
        self.last_voids = voids
        return status

    # blocks
    def run_block(self, block):
        """Runs a block's pending steps once; returns (code, detail) when its condition is unavailable."""
        attempts_max = self.plan.get("attempts_max", 3)
        pending = [s for s in block["steps"] if not self.hist.done(s["key"], attempts_max)]
        if not pending:
            return None
        cond = block["condition"]
        self.current_condition = cond
        try:
            self.applied = self.conds.prepare(cond)
        except conditions.ConditionError as err:
            self.progress("condition", condition=cond, skipped=True, code=err.code, detail=err.detail)
            for step in pending:
                self.skip_line(step, err.code, "condition %s not applied: %s" % (cond, err.detail))
            return (err.code, err.detail)
        self.progress("condition", condition=cond, applied=self.applied)
        try:
            for warm in block["warmups"]:
                self.warm_up(warm, attempts_max)
            for step in block["steps"]:
                while not self.hist.done(step["key"], attempts_max):
                    self.attempt(step)
        except BlockStopped as stop:
            self.progress("condition", condition=cond, skipped=True, code=stop.rule, detail=stop.detail)
            for step in block["steps"]:
                if not self.hist.done(step["key"], attempts_max):
                    self.skip_line(step, stop.rule, "the block was given up: %s" % stop.detail)
        finally:
            if self.applied is not None:
                self.release(cond)
        return None

    def warm_up(self, step, attempts_max):
        """A warm-up: repeated behind a new gate when the gate did not open, and with
        the next pin method when it shows that the clock was not held."""
        for _ in range(attempts_max):
            self.last_voids = []
            status = self.attempt(step)
            if status == "skipped":
                continue
            rules = {v.get("rule") for v in self.last_voids}
            if status == "void" and rules & set(CLOCK_RULES):
                method = self.conds.next_method()
                if isinstance(method, dict) and "gpu" in method:
                    self.applied = method
                elif isinstance(method, dict) and isinstance(self.applied, dict):
                    self.applied = dict(self.applied)
                    self.applied["gpu"] = method
                gpu = (method or {}).get("gpu", method) if isinstance(method, dict) else None
                self.progress("condition", condition=step["condition"], applied=self.applied,
                              next_method=(gpu or {}).get("method") if method is not None else None,
                              reason=sorted(rules & set(CLOCK_RULES)))
                if method is None:
                    return
                continue
            return

    def release(self, cond):
        failures = self.conds.release() or []
        self.applied = None
        if failures:
            self.not_restored.extend(failures)
        self.progress("released", condition=cond, not_restored=failures)
        if failures:
            raise Stop(EXIT_NOT_RESTORED, "settings of condition %s could not be put back" % cond,
                       event="boot-interrupted")

    # whole boot
    def start_temps(self, events):
        ref = None
        for ev in events:
            if ev.get("event") == "start-temps" and ev.get("temps") is not None:
                ref = ev
                break
        if ref is None or self.trend_run:
            now = self.conds.start_temps()
            self.round_event("start-temps", boot=self.boot, dir=os.path.basename(self.bdir), ok=True,
                             reference=None, **_temps_fields(now))
            return
        result = self.conds.wait_for_start_temps(
            {"temps": ref.get("temps"), "battery": ref.get("battery"), "brightness": ref.get("brightness")})
        now = result.get("now") or {}
        ok = bool(result.get("ok"))
        self.round_event("start-temps", boot=self.boot, dir=os.path.basename(self.bdir), ok=ok,
                         reference=ref.get("boot"), waited_s=result.get("waited_s"),
                         detail="" if ok else "the start temperatures of %s were not reached" % ref.get("boot"),
                         flags=[] if ok else ["start_temps_not_reached"], **_temps_fields(now))

    def inventory(self):
        out = os.path.join(self.bdir, INVENTORY_DIR)
        if records.read_json(os.path.join(out, "result.json")) is not None:
            return
        if os.path.exists(out):
            # An inventory cut off by a stop: kept under another name, made again.
            n = 1
            while os.path.exists(os.path.join(self.bdir, "inventory-incomplete-%d" % n)):
                n += 1
            os.rename(out, os.path.join(self.bdir, "inventory-incomplete-%d" % n))
        summary = inventory.run(out, self.mode, self.plan, self.plan_text, self.conds)
        self.progress("inventory", dir=INVENTORY_DIR, errors=summary.get("errors", []))

    def blocks_loop(self):
        attempts_max = self.plan.get("attempts_max", 3)
        blocks = planmod.blocks(self.plan, self.boot)
        unavailable = {}
        while True:
            todo = [b for b in blocks if b["index"] not in unavailable and
                    any(not self.hist.done(s["key"], attempts_max) for s in b["steps"])]
            if not todo:
                break
            for block in todo:
                problem = self.run_block(block)
                if problem:
                    unavailable[block["index"]] = (block["condition"],) + tuple(problem)
        pending = [s["key"] for b in blocks for s in b["steps"] if not self.hist.done(s["key"], attempts_max)]
        return unavailable, pending

    def execute(self):
        self.select_round()
        try:
            self.mode = modes.detect(self.plan)
        except modes.ModeError as err:
            raise Stop(EXIT_NOT_HERE, "the stack cannot be told: %s" % err.detail)
        events = round_events(self.rdir)
        self.boot = self.select_boot(events)
        stop_leftover_units(self.mode)

        name = boot_dir_name(self.mode, self.rdir, self.trend_run)
        self.bdir = os.path.join(self.rdir, name)
        new_dir = not os.path.isdir(self.bdir)
        records.mkdirs(self.bdir)
        previous = previous_unclean(events, self.mode.boot_id)
        if previous is not None and new_dir and not self.trend_run:
            copied = copy_pstore(os.path.join(self.bdir, "pstore-of-previous"), _wall_epoch(previous.get("t_wall")))
            self.round_event("pstore", boot=self.boot, dir=name, previous=previous.get("dir"), files=copied)
        resumed = any(ev.get("event") == "boot-start" and ev.get("boot") == self.boot for ev in events)
        self.round_event("boot-start", boot=self.boot, dir=name, boot_id=self.mode.boot_id,
                         mode=self.mode.stack, resumed=resumed, chip=self.mode.chip, session=self.mode.session)
        dirs = [self.bdir] if self.trend_run else \
            [os.path.join(self.rdir, d) for d in boot_dirs_of(events, self.boot) if d != name] + [self.bdir]
        self.hist = read_history(dirs, self.sig)
        existing = [int(STEP_DIR.match(n).group(1)) for n in step_dirs(self.bdir)]
        self.seq = max(existing) if existing else 0

        cpus = launcher.pin_little()
        display_flags = self.display.start(sig=self.sig)
        self.conds = conditions.Conditions(self.plan, self.mode, self.bdir)
        checks = self.conds.preflight() or []
        fails = [c for c in checks if c.get("level") == "fail"]
        forced = bool(fails) and getattr(self.opts, "force", False)
        self.progress("preflight", checks=checks, forced=forced, display=display_flags,
                      runner_cpus=cpus, user=self.mode.user)
        for c in checks:
            say("preflight %s %s: %s" % (c.get("level"), c.get("code"), c.get("detail", "")))
        if fails and not forced:
            safe = [c for c in fails if c.get("code") == "safe_point"]
            if safe:
                raise Stop(EXIT_UNUSABLE, "the GPU clock is at its safe point: " + safe[0].get("detail", ""),
                           event="boot-unusable")
            raise Stop(EXIT_PREFLIGHT, "preflight failed: " + ", ".join(c.get("code", "") for c in fails),
                       event="boot-interrupted")
        self.inventory()
        self.start_temps(events)
        unavailable, pending = self.blocks_loop()
        if unavailable:
            detail = "; ".join("%s: %s %s" % (c, code, d) for c, code, d in unavailable.values())
            raise Stop(EXIT_UNUSABLE, "conditions that could not be applied in this boot: " + detail,
                       event="boot-unusable")
        counts = {}
        for key in self.hist.statuses:
            last = self.hist.statuses[key][-1]
            counts[last] = counts.get(last, 0) + 1
        given_up = sorted(k for k in self.hist.attempts if "/measure/" in k and k not in self.hist.valid)
        self.end_boot("boot-done", "every step of %s is done" % self.boot, counts=counts, given_up=given_up)
        return EXIT_OK

    def run(self):
        """Executes the boot; returns the exit status after everything is put back."""
        code = EXIT_OK
        try:
            failures = state.restore_all() or []
            if failures:
                self.not_restored.extend(failures)
                for f in failures:
                    say("not put back from an earlier run: %s %s (wanted %s, found %s) %s" % (
                        f.get("id"), f.get("path"), f.get("wanted"), f.get("found"), f.get("detail", "")))
                if not getattr(self.opts, "force", False):
                    raise Stop(EXIT_NOT_RESTORED, "settings of an earlier run could not be put back")
                self.not_restored = []
            code = self.execute()
        except Interrupted as intr:
            code = EXIT_SIGNAL
            self._stop_current()
            self._note_interrupted(intr.signum)
            self.end_boot("boot-interrupted", "signal %s" % _signame(intr.signum))
            say("interrupted by %s" % _signame(intr.signum))
        except Stop as stop:
            code = stop.code
            self._stop_current()
            say(stop.message)
            if stop.event:
                self.end_boot(stop.event, stop.message)
        except planmod.PlanError as err:
            code = err.code
            say("plan: %s" % err.detail)
        except Exception:
            code = EXIT_ERROR
            self._stop_current()
            sys.stderr.write(traceback.format_exc())
            sys.stderr.flush()
            self.end_boot("boot-interrupted", "internal error: %s" % traceback.format_exc().strip().splitlines()[-1])
        finally:
            self._put_back()
        if self.not_restored:
            for f in self.not_restored:
                say("not put back: %s %s (wanted %s, found %s) %s" % (
                    f.get("id", ""), f.get("path", ""), f.get("wanted"), f.get("found"), f.get("detail", "")))
            code = EXIT_NOT_RESTORED
        if code == EXIT_OK and self.rdir:
            self.after_done()
        if self.rdir and os.path.isdir(self.rdir):
            say("round directory %s: %s" % (self.rdir, _size_text(_du(self.rdir))))
        return code

    def _note_interrupted(self, signum):
        """PROGRESS interrupted for the step that was running, once."""
        cur = self.current
        if not cur or not cur.get("started") or cur.get("noted"):
            return
        cur["noted"] = True
        try:
            self.progress("interrupted", seq=cur["seq"], dir=cur["dir"], key=cur["key"],
                          attempt=cur["attempt"], detail="signal %s" % _signame(signum))
        except Interrupted:
            pass

    def _stop_current(self):
        cur = self.current
        if not cur:
            return
        if cur.get("launched") is not None:
            try:
                cur["launched"].stop()
            except Exception:
                pass
        if cur.get("probe") is not None:
            probe = cur["probe"]
            cur["probe"] = None
            try:
                if hasattr(probe, "abort"):
                    probe.abort()
            except Exception:
                pass

    def _put_back(self):
        """Closes the conditions, ends the display hold and walks the state file."""
        # Teardown runs to its end: further signals are noted only.
        self.sig.raised = True
        if self.conds is not None:
            try:
                self.not_restored.extend(self.conds.close() or [])
            except Exception:
                sys.stderr.write(traceback.format_exc())
            self.conds = None
        try:
            self.display.stop()
        except Exception:
            sys.stderr.write(traceback.format_exc())
        try:
            launcher.clean_cache()
        except Exception:
            sys.stderr.write(traceback.format_exc())
        try:
            self.not_restored.extend(state.restore_all() or [])
        except Exception:
            sys.stderr.write(traceback.format_exc())
        seen, unique = set(), []
        for f in self.not_restored:
            k = (f.get("id"), f.get("path"))
            if k not in seen:
                seen.add(k)
                unique.append(f)
        self.not_restored = unique

    def after_done(self):
        if self.trend_run:
            show_status(None, trend_only=True, own=True)
            return
        try:
            from . import compare
            compare.main(self.rdir)
        except Exception as err:
            say("the report could not be written: %s: %s" % (type(err).__name__, err))
        show_status(self.round, own=True)


def _signame(signum):
    try:
        return signal.Signals(signum).name
    except ValueError:
        return str(signum)


def conditions_gate(conds, offscreen):
    gate = conds.gate(offscreen)
    return gate if isinstance(gate, dict) else {"ok": bool(gate)}


def _temps_fields(now):
    now = now or {}
    return {"temps": now.get("temps"), "battery": now.get("battery"), "brightness": now.get("brightness")}


def _du(path):
    total = 0
    for base, _, files in os.walk(path):
        for name in files:
            try:
                total += os.lstat(os.path.join(base, name)).st_size
            except OSError:
                pass
    return total


def _size_text(n):
    for unit in ("B", "KiB", "MiB", "GiB"):
        if n < 1024 or unit == "GiB":
            return ("%d %s" % (n, unit)) if unit == "B" else ("%.1f %s" % (n, unit))
        n /= 1024.0
    return str(n)


# Commands -----------------------------------------------------------------

def start_unit(opts, command, entry):
    """Starts "<entry> <command> --foreground ..." as the transient unit t70pro-gpu-bench."""
    if os.geteuid() != 0:
        say("t70pro-gpu-bench %s needs root" % command)
        return EXIT_PREFLIGHT
    rc, out = tools.run(["systemctl", "is-active", UNIT], timeout=20)
    if out.strip() in ("active", "activating", "deactivating", "reloading"):
        say("a run is active already (%s is %s); t70pro-gpu-bench status shows it" % (UNIT, out.strip()))
        return EXIT_PREFLIGHT
    tools.run(["systemctl", "reset-failed", UNIT], timeout=20)
    argv = ["systemd-run", "--collect", "--expand-environment=no", "--unit=" + UNIT[:-len(".service")],
            "-p", "KillMode=mixed", "-p", "TimeoutStopSec=120",
            "-p", 'ExecStopPost="%s" restore' % entry, entry, command, "--foreground"]
    if getattr(opts, "new_round", False):
        argv.append("--new-round")
    if getattr(opts, "plan", None):
        argv += ["--plan", os.path.abspath(opts.plan)]
    if getattr(opts, "skip", None):
        argv += ["--skip", opts.skip]
    if getattr(opts, "boot", None):
        argv += ["--boot", opts.boot]
    if getattr(opts, "force", False):
        argv.append("--force")
    rc, out = tools.run(argv, timeout=60)
    if out.strip():
        say(out.strip())
    if rc != 0:
        say("systemd-run failed with exit %d" % rc)
        return EXIT_ERROR
    say("started as %s. Follow it with: journalctl -u %s -f" % (UNIT, UNIT[:-len(".service")]),
        "Progress: t70pro-gpu-bench status. Stop: systemctl stop %s (settings are put back)." % UNIT)
    return EXIT_OK


def _need_root(command):
    if not paths.fake() and os.geteuid() != 0:
        say("t70pro-gpu-bench %s needs root" % command)
        return True
    return False


def cmd_run(opts, entry, trend_run=False):
    command = "trend" if trend_run else ("resume" if getattr(opts, "require_round", False) else "run")
    if _need_root(command):
        return EXIT_PREFLIGHT
    if not getattr(opts, "foreground", False) and not paths.fake():
        return start_unit(opts, command, entry)
    lock = Lock()
    if not lock.take():
        say("a run is active already (the lock %s is held)" % os.path.join(paths.run_dir(), LOCK))
        return EXIT_PREFLIGHT
    sig = Signals()
    sig.install()
    try:
        return Run(opts, sig, trend_run=trend_run).run()
    except Interrupted:
        sig.raised = True
        failures = state.restore_all() or []
        if failures:
            for f in failures:
                say("not put back: %s %s (wanted %s, found %s) %s" % (
                    f.get("id", ""), f.get("path", ""), f.get("wanted"), f.get("found"), f.get("detail", "")))
            return EXIT_NOT_RESTORED
        return EXIT_SIGNAL
    finally:
        sig.uninstall()
        lock.release()


def cmd_restore(opts):
    if _need_root("restore"):
        return EXIT_PREFLIGHT
    lock = Lock()
    if not lock.take():
        say("a run is active; stop it with systemctl stop %s (it puts its settings back)" % UNIT)
        return EXIT_PREFLIGHT
    try:
        failures = state.restore_all() or []
        try:
            plan = None
            name = current_round()
            if name:
                plan = records.read_json(os.path.join(round_dir(name), "plan.json"))
            mode = modes.detect(plan or {})
            stop_leftover_units(mode)
        except Exception as err:
            say("leftover units of the session not checked: %s" % err)
        for f in failures:
            say("not put back: %s %s (wanted %s, found %s) %s" % (
                f.get("id", ""), f.get("path", ""), f.get("wanted"), f.get("found"), f.get("detail", "")))
        if failures:
            return EXIT_NOT_RESTORED
        say("every setting the kit applied is back")
        return EXIT_OK
    finally:
        lock.release()


def cmd_inventory(opts):
    if _need_root("inventory"):
        return EXIT_PREFLIGHT
    lock = Lock()
    if not lock.take():
        say("a run is active; the inventory waits until it ends")
        return EXIT_PREFLIGHT
    conds = None
    try:
        name = current_round()
        if name:
            plan, text = load_round_plan(round_dir(name))
        else:
            plan, text = planmod.load(planmod.default_path())
        try:
            mode = modes.detect(plan)
        except modes.ModeError as err:
            say("the stack cannot be told: %s" % err.detail)
            return EXIT_NOT_HERE
        out = opts.dir or os.path.join(paths.log_base(), "inventory",
                                       "%s-%s" % (mode.stack.lower(), time.strftime("%Y%m%dT%H%M%S")))
        if os.path.exists(os.path.join(out, "result.json")):
            say("%s holds an inventory already" % out)
            return EXIT_USAGE
        records.mkdirs(out)
        conds = conditions.Conditions(plan, mode, None)
        summary = inventory.run(out, mode, plan, text, conds)
        say("inventory: %s" % out)
        for err in summary.get("errors", []):
            say("  not saved: %s" % err)
        return EXIT_OK
    except planmod.PlanError as err:
        say("plan: %s" % err.detail)
        return err.code
    finally:
        if conds is not None:
            conds.close()
        state.restore_all()
        lock.release()


def cmd_plan(opts):
    try:
        if getattr(opts, "plan", None):
            plan, _ = planmod.load(opts.plan)
        elif current_round():
            plan, _ = planmod.load(os.path.join(round_dir(current_round()), "plan.json"))
        else:
            plan, _ = planmod.load(planmod.default_path())
        check_kinds(plan)
    except planmod.PlanError as err:
        say("plan: %s" % err.detail)
        return err.code
    names = [opts.boot] if getattr(opts, "boot", None) else \
        list(plan.get("order", [])) + [b for b in plan["boots"] if b not in plan.get("order", [])]
    total = 0.0
    for name in names:
        if name not in plan["boots"]:
            say("the plan has no boot %s" % name)
            return EXIT_NOT_HERE
        say(planmod.describe(plan, name), "")
        if name in plan.get("order", []):
            total += planmod.estimate(plan, name)[1]
    if not getattr(opts, "boot", None):
        say("the round (%s) takes about %s of measuring" % (", ".join(plan.get("order", [])), planmod.hms(total)))
    return EXIT_OK


def cmd_compare(opts):
    from . import compare
    rdir = opts.round_dir
    if not rdir:
        name = current_round()
        if not name:
            say("there is no current round under %s" % paths.log_base())
            return EXIT_NOT_HERE
        rdir = round_dir(name)
    try:
        code = compare.main(rdir, plan_path=getattr(opts, "plan", None), rejudge=getattr(opts, "rejudge", False),
                            out_dir=getattr(opts, "out", None))
    except compare.RoundError as err:
        say("compare: %s" % err)
        return EXIT_NOT_HERE
    except OSError as err:
        say("compare: %s (try --out DIR to write the report elsewhere)" % (err.strerror or err))
        return EXIT_PREFLIGHT
    return code if getattr(opts, "exit_verdict", False) else EXIT_OK


def _last_lines(path, n):
    lines = records.read_jsonl(path)
    return lines[-n:]


def show_status(name, trend_only=False, own=False):
    """Prints the round's state: boots, running or not, last records, settings, next step, time left.

    own: called by the run itself as it ends (it still holds the lock).
    """
    out = []
    if not trend_only:
        name = name or current_round()
        if not name:
            out.append("no current round under %s; t70pro-gpu-bench run --new-round starts one" % paths.log_base())
        else:
            rdir = round_dir(name)
            plan = records.read_json(os.path.join(rdir, "plan.json")) or {}
            events = round_events(rdir)
            done = boots_done(events)
            out.append("round %s (%s)" % (name, rdir))
            sha = next((ev.get("plan_sha256") for ev in events if ev.get("event") == "round-start"), None)
            out.append("plan %s, sha256 %s" % (plan.get("name", "?"), sha))
            for boot in plan.get("order", []):
                dirs = boot_dirs_of(events, boot)
                last = [ev for ev in events if ev.get("boot") == boot and
                        ev.get("event") in ("boot-done", "boot-unusable", "boot-interrupted")]
                word = "done" if boot in done else ("started" if dirs else "not started")
                extra = (": %s %s" % (last[-1]["event"], last[-1].get("detail", ""))) if last and boot not in done else ""
                out.append("  %-4s stack %s  %s%s%s" % (boot, plan["boots"][boot]["mode"], word,
                                                        (" in " + ", ".join(dirs)) if dirs else "", extra))
            nxt = next_boot(plan, events) if plan else None
            if nxt:
                dirs = [os.path.join(rdir, d) for d in boot_dirs_of(events, nxt)]
                hist = read_history(dirs, repair=False)
                attempts_max = plan.get("attempts_max", 3)
                pending = [s for s in planmod.expand(plan, nxt)
                           if s["phase"] == "measure" and not hist.done(s["key"], attempts_max)]
                left = planmod.estimate(plan, nxt, {s["key"] for s in pending})[1]
                later = False
                for boot in plan.get("order", []):
                    if later:
                        left += planmod.estimate(plan, boot)[1]
                    later = later or boot == nxt
                out.append("next: boot %s (stack %s), step %s" % (
                    nxt, plan["boots"][nxt]["mode"], pending[0]["key"] if pending else "-"))
                out.append("time left, measuring only: about %s" % planmod.hms(left))
            else:
                out.append("every boot of the round is done; t70pro-gpu-bench compare writes the report")
            latest = None
            for ev in events:
                if ev.get("event") == "boot-start":
                    latest = ev.get("dir")
            if latest:
                out.append("last records of %s:" % latest)
                for ev in _last_lines(os.path.join(rdir, latest, "PROGRESS"), 6):
                    out.append("  %s %s %s %s" % (ev.get("t_wall", "")[:19], ev.get("event"),
                                                  ev.get("key") or ev.get("condition") or "",
                                                  ev.get("status") or ev.get("code") or ""))
    out.append("running: %s" % ("this run, ending" if own else ("yes" if lock_held() else "no")))
    try:
        entries = state.entries()
    except Exception as err:
        entries = []
        out.append("applied settings: not readable (%s)" % err)
    if entries:
        out.append("applied settings (put back by t70pro-gpu-bench restore):")
        for e in entries:
            out.append("  %s %s %s" % (e.get("id"), e.get("kind"), e.get("path") or e.get("unit") or e.get("pid") or ""))
    else:
        out.append("applied settings: none")
    trend_dir = round_dir(TREND_ROUND)
    if os.path.isdir(trend_dir):
        out.append("trend runs (mode K, never paired with mode H):")
        for name_ in sorted(os.listdir(trend_dir)):
            bdir = os.path.join(trend_dir, name_)
            if not os.path.isdir(bdir):
                continue
            values = []
            for step in step_dirs(bdir):
                res = records.read_json(os.path.join(bdir, step, "result.json")) or {}
                if res.get("phase") != "measure":
                    continue
                scenes = (res.get("parsed") or {}).get("scenes") or []
                fps = ""
                if len(scenes) == 1 and scenes[0].get("fps_lo"):
                    fps = " %.1f fps" % ((scenes[0]["fps_lo"] + scenes[0]["fps_hi"]) / 2.0)
                values.append("%s %s%s" % (res.get("workload"), res.get("status"), fps))
            out.append("  %s: %s" % (name_, "; ".join(values) or "no results"))
    say(*out)
    return EXIT_OK


def main(opts, entry):
    """Runs the command named by opts.command; returns the exit status."""
    command = opts.command
    try:
        if command in ("run", "resume"):
            if command == "resume":
                opts.require_round = True
            return cmd_run(opts, entry)
        if command == "trend":
            return cmd_run(opts, entry, trend_run=True)
        if command == "status":
            return show_status(None)
        if command == "plan":
            return cmd_plan(opts)
        if command == "inventory":
            return cmd_inventory(opts)
        if command == "restore":
            return cmd_restore(opts)
        if command == "compare":
            return cmd_compare(opts)
    except planmod.PlanError as err:
        say("plan: %s" % err.detail)
        return err.code
    say("unknown command %s" % command)
    return EXIT_USAGE
