# gpubench.launcher: starts a workload where the shell's own apps run, and times it.
# SPDX-License-Identifier: GPL-3.0-or-later
"""Starting a workload.

Session context: the program is a transient unit of the session user's
manager,

  systemd-run --user --collect --wait --pipe --quiet
      --unit=t70pro-gpu-bench-<seq>-a<k> -p RuntimeMaxSec=<limit>
      -p TimeoutStopSec=5 [--setenv=K=V ...]
      /bin/sh -c 'read -r _ < "$0" && exec "$@"' <gate> <program ...>

so it gets the whole environment the session's apps get, in both stacks,
without the kit copying variables by name. System context (programs that
need the display for themselves, in a boot without a session): the same
shell line as root, with an explicit environment and nothing of libhybris.

The shell waits on a FIFO (the start gate) before it becomes the program.
While it waits, the kit sets its utilization clamp, which every thread the
program creates inherits, saves its environment as the program will see
it, and starts its own sampler; go() then opens the gate. The waiting shell
is the program's pid from its first instruction on.

Output: one stream (stderr into stdout), read as it arrives, written to
stdout.txt and flushed per read, synced every few seconds, so a run that is
killed keeps what the program printed. stdout.times has one line per output
line: seconds since go, three decimals. The two marks of a workload are
reported as their patterns first match: preroll_start also in a line that
is not finished yet (glmark2 prints a scene's name when the scene starts and
the rest of the line when it ends), timed_start in complete lines.

Time limit: the unit's own RuntimeMaxSec, and the kit's at the limit plus
20 s after go (the plan's limit_extra_s), which stops the unit. The step
then has rc 124.

The display: Ubuntu Touch suspends the tablet when the screen goes off.
DisplayHold keeps "repowerd-cli display on" running for the whole run,
which holds the screen on for as long as it lives.
"""
import contextlib
import datetime
import errno
import json
import os
import re
import select
import shutil
import signal
import subprocess
import time

from . import paths
from . import records
from . import state
from . import tools

UNIT_PREFIX = "t70pro-gpu-bench"
GATE_SCRIPT = 'read -r _ < "$0" && exec "$@"'
MAINPID_WAIT_S = 5.0
GO_WAIT_S = 10.0
LIMIT_EXTRA_S = 20
SYNC_S = 5.0
DRAIN_S = 15.0
STOP_TIMEOUT_S = 20
BACKLIGHT_WAIT_S = 5.0
MAX_STDOUT_BYTES = 32 * 1024 * 1024
UCLAMP_RULE = "uclamp_not_applied"
MESA_RUNTIME = "/usr/libexec/t70pro/mesa-runtime"
KMS_VULKAN = "/usr/libexec/t70pro/kms-vulkan"

_wide_affinity = None


class LaunchError(Exception):
    """The program could not be started or released at its gate."""


def utc_now():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def unit_name(seq, attempt):
    return "%s-%d-a%d.service" % (UNIT_PREFIX, seq, attempt)


def starttime(pid):
    """Field 22 of /proc/<pid>/stat (the process's start time), or None."""
    text = paths.read("/proc/%d/stat" % pid)
    if not text:
        return None
    try:
        return int(text.rsplit(")", 1)[1].split()[19])
    except (IndexError, ValueError):
        return None


# CPU placement ------------------------------------------------------------

def little_cpus():
    """CPUs of the cpufreq policy with the lowest cpuinfo_max_freq, or None."""
    best = None
    for policy in paths.glob("/sys/devices/system/cpu/cpufreq/policy*"):
        try:
            top = int(paths.read(policy + "/cpuinfo_max_freq", ""))
        except ValueError:
            continue
        text = paths.read(policy + "/related_cpus") or paths.read(policy + "/affected_cpus") or ""
        try:
            cpus = {int(c) for c in text.split()}
        except ValueError:
            continue
        if cpus and (best is None or top < best[0]):
            best = (top, cpus)
    return best[1] if best else None


def pin_little():
    """Moves the calling thread (and the threads it starts later) to the little cores.

    The sampler and the kit's helpers then never take time on a big core
    the workload runs on. Returns the CPUs, or None when nothing changed.
    """
    global _wide_affinity
    cpus = little_cpus()
    if not cpus:
        return None
    try:
        current = os.sched_getaffinity(0)
        wanted = cpus & current
        if not wanted or wanted == current:
            return None
        os.sched_setaffinity(0, wanted)
        _wide_affinity = current
        return sorted(wanted)
    except OSError:
        return None


class _WideAffinity:
    """Widens the calling thread's CPUs while a system-context program is forked.

    A child inherits the forking thread's CPU set; the workload must not be
    held on the little cores the kit keeps itself on.
    """

    def __enter__(self):
        self.narrow = None
        if _wide_affinity:
            try:
                self.narrow = os.sched_getaffinity(0)
                os.sched_setaffinity(0, _wide_affinity)
            except OSError:
                self.narrow = None
        return self

    def __exit__(self, *exc):
        if self.narrow:
            try:
                os.sched_setaffinity(0, self.narrow)
            except OSError:
                pass
        return False


# Environments -------------------------------------------------------------

def _fake_vars():
    return {k: v for k, v in os.environ.items() if k.startswith("T70_BENCH_")} if paths.fake() else {}


def _cache_dir(context, mode=None):
    """Per-boot shader cache directory under /run/t70pro/gpu-bench, removed at teardown."""
    name = "cache-system" if context == "system" else "cache-session"
    path = os.path.join(paths.run_dir(), name)
    try:
        os.makedirs(path, 0o700, exist_ok=True)
        os.chmod(path, 0o700)
        if context != "system" and os.geteuid() == 0 and mode is not None and getattr(mode, "uid", None) is not None:
            os.chown(path, int(mode.uid), int(mode.gid) if getattr(mode, "gid", None) is not None else -1)
    except OSError:
        pass
    return path


def clean_cache():
    """Removes the per-boot shader cache directories under /run/t70pro/gpu-bench."""
    base = paths.root(paths.RUN_DIR)
    for name in ("cache-system", "cache-session"):
        shutil.rmtree(os.path.join(base, name), ignore_errors=True)


def system_env():
    """The environment of a system-context program: Mesa only, no libhybris.

    XDG_RUNTIME_DIR and the shader cache are directories of the kit's own
    (0700) under /run, GBM uses its DRI backend, EGL loads only Mesa's
    vendor library, and Vulkan gets the variables of mode K's PanVK
    (kms-vulkan env prints none outside mode K).
    """
    xdg = os.path.join(paths.run_dir(), "xdg")
    try:
        os.makedirs(xdg, 0o700, exist_ok=True)
        os.chmod(xdg, 0o700)
    except OSError:
        pass
    cache = _cache_dir("system")
    env = {"PATH": os.environ.get("PATH") or tools.DEFAULT_PATH, "XDG_RUNTIME_DIR": xdg,
           "XDG_CACHE_HOME": cache, "MESA_SHADER_CACHE_DIR": cache, "GBM_BACKEND": "dri"}
    if tools.have(MESA_RUNTIME):
        rc, out = tools.run([paths.root(MESA_RUNTIME), "egl"], timeout=10)
        manifest = out.strip().rpartition("\n")[2]
        if rc == 0 and manifest.startswith("/") and manifest.endswith(".json"):
            env["__EGL_VENDOR_LIBRARY_FILENAMES"] = manifest
    if tools.have(KMS_VULKAN):
        rc, out = tools.run([paths.root(KMS_VULKAN), "env"], timeout=10)
        if rc == 0:
            for line in out.splitlines():
                line = line.strip()
                if "=" in line and not line.startswith("#"):
                    k, v = line.split("=", 1)
                    if re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", k):
                        env[k] = v
    env.update(_fake_vars())
    return env


def session_env_of_manager(mode):
    """The session user's manager's environment ({} when it cannot be read)."""
    rc, out = tools.run_user(mode, ["systemctl", "--user", "show-environment"], timeout=10)
    env = {}
    if rc == 0:
        for line in out.splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                env[k] = v
    return env


def _client_env(mode):
    env = tools.user_env(mode)
    env.update(_fake_vars())
    return env


def _check_session(mode):
    if getattr(mode, "uid", None) is None:
        raise LaunchError("the step runs in the session, and this boot has no session user")


# The display hold ---------------------------------------------------------

def backlight():
    """The highest backlight brightness, or None when there is no backlight file."""
    values = []
    for path in paths.glob("/sys/class/backlight/*/brightness") + \
            paths.glob("/sys/class/leds/lcd-backlight/brightness"):
        try:
            values.append(int(paths.read(path, "")))
        except ValueError:
            continue
    return max(values) if values else None


class DisplayHold:
    """repowerd-cli display on, kept running; its pid is a state entry."""

    ENTRY = "display"

    def __init__(self):
        self.proc = None
        self.flags = []

    def start(self, wait_s=BACKLIGHT_WAIT_S, sig=None):
        """Starts the hold and waits for the backlight to read above 0; returns flags."""
        program = tools.which("repowerd-cli")
        if not program:
            self.flags.append("no_display_hold")
            return self.flags
        guard = sig.critical() if sig is not None else contextlib.nullcontext()
        with guard:
            try:
                self.proc = subprocess.Popen([program, "display", "on"], stdin=subprocess.DEVNULL,
                                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                             start_new_session=True)
            except OSError:
                self.flags.append("no_display_hold")
                return self.flags
            state.add({"id": self.ENTRY, "kind": "kill", "pid": self.proc.pid,
                       "starttime": starttime(self.proc.pid), "session_leader": True})
        end = time.monotonic() + wait_s
        while time.monotonic() < end:
            level = backlight()
            if level is None or level > 0:
                break
            if self.proc.poll() is not None:
                self.flags.append("display_hold_ended")
                break
            time.sleep(0.1)
        else:
            self.flags.append("backlight_still_off")
        return self.flags

    def alive(self):
        return self.proc is not None and self.proc.poll() is None

    def stop(self):
        if self.proc is None:
            return
        if self.proc.poll() is None:
            try:
                os.killpg(self.proc.pid, signal.SIGTERM)
            except (ProcessLookupError, PermissionError):
                pass
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(self.proc.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    pass
                try:
                    self.proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    return
        state.remove(self.ENTRY)
        self.proc = None


# A workload ---------------------------------------------------------------

def _fifo(seq):
    path = os.path.join(paths.run_dir(), "gate.%d" % seq)
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass
    os.mkfifo(path, 0o644)
    os.chmod(path, 0o644)
    return path


class Launched:
    """A program waiting at its start gate, then running, then ended."""

    def __init__(self, cmd, step_dir, seq, attempt, mode, limit_extra_s=LIMIT_EXTRA_S, sig=None):
        self.cmd = cmd
        self.limit_extra_s = float(limit_extra_s)
        self.step_dir = step_dir
        self.seq = seq
        self.attempt = attempt
        self.mode = mode
        self.sig = sig
        self.context = cmd.context
        self.unit = None
        self.pid = None
        self.proc = None
        self.fifo = None
        self.entry = None
        self.user = None
        self.uclamp_min = None
        self.uclamp_readback = None
        self.voids = []
        self.flags = []
        self.env_source = None
        self.go_mono = None
        self.timed_start_mono = None
        self.preroll_start_mono = None
        self.end_mono = None
        self.start_wall = None
        self.result = None
        self.env_used = {}
        self.dropped_bytes = 0
        self._stopped = False

    # -- start
    def _start_session(self):
        _check_session(self.mode)
        self.unit = unit_name(self.seq, self.attempt)
        self.user = self.mode.user
        self.entry = "unit.%d" % self.seq
        state.add({"id": self.entry, "kind": "user_unit", "unit": self.unit, "uid": self.mode.uid})
        extra_env = {"MESA_SHADER_CACHE_DIR": _cache_dir("session", self.mode)}
        extra_env.update({k: str(v) for k, v in (self.cmd.env or {}).items()})
        self.env_used = extra_env
        argv = ["systemd-run", "--user", "--collect", "--wait", "--pipe", "--quiet",
                "--expand-environment=no", "--unit=" + self.unit[:-len(".service")],
                "-p", "RuntimeMaxSec=%d" % int(self.cmd.timeout_s), "-p", "TimeoutStopSec=5"]
        argv += ["--setenv=%s=%s" % (k, v) for k, v in sorted(extra_env.items())]
        argv += ["/bin/sh", "-c", GATE_SCRIPT, self.fifo] + [str(a) for a in self.cmd.argv]
        ident = tools.user_identity(self.mode)
        kwargs = {}
        if ident:
            kwargs = {"user": ident[0], "group": ident[1], "extra_groups": list(ident[2])}
        try:
            self.proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                         stderr=subprocess.STDOUT, env=_client_env(self.mode),
                                         start_new_session=True, **kwargs)
        except OSError as err:
            raise LaunchError("systemd-run: %s" % err.strerror)
        end = time.monotonic() + MAINPID_WAIT_S
        while True:
            rc, out = tools.run_user(self.mode, ["systemctl", "--user", "show", "-p", "MainPID",
                                                 "--value", self.unit], timeout=5)
            try:
                pid = int(out.strip().splitlines()[-1]) if rc == 0 and out.strip() else 0
            except ValueError:
                pid = 0
            if pid > 0:
                self.pid = pid
                return
            if self.proc.poll() is not None or time.monotonic() >= end:
                early = b""
                try:
                    early = self.proc.stdout.read1(4096) if self.proc.poll() is not None else b""
                except (OSError, ValueError):
                    pass
                raise LaunchError("the unit %s has no main process%s" % (
                    self.unit, (": " + early.decode("utf-8", "replace").strip()[-300:]) if early else ""))
            time.sleep(0.1)

    def _start_system(self):
        env = system_env()
        env.update({k: str(v) for k, v in (self.cmd.env or {}).items()})
        self.env_used = env
        self.user = "root" if os.geteuid() == 0 else str(os.geteuid())
        argv = ["/bin/sh", "-c", GATE_SCRIPT, self.fifo] + [str(a) for a in self.cmd.argv]
        guard = self.sig.critical() if self.sig is not None else contextlib.nullcontext()
        with guard:
            try:
                with _WideAffinity():
                    self.proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                                 stderr=subprocess.STDOUT, env=env, start_new_session=True)
            except OSError as err:
                raise LaunchError("/bin/sh: %s" % err.strerror)
            self.pid = self.proc.pid
            self.entry = "proc.%d" % self.seq
            state.add({"id": self.entry, "kind": "kill", "pid": self.pid,
                       "starttime": starttime(self.pid), "session_leader": True})

    def _uclamp(self, value):
        if value is None:
            return
        self.uclamp_min = int(value)
        rc, out = tools.run(["uclampset", "-m", str(self.uclamp_min), "-p", str(self.pid)], timeout=10)
        if rc != 0:
            self.voids.append({"rule": UCLAMP_RULE, "source": "launcher",
                               "detail": "uclampset -m %d -p %d: exit %d %s" % (
                                   self.uclamp_min, self.pid, rc, out.strip()[-200:])})
            return
        rc, out = tools.run(["uclampset", "-p", str(self.pid)], timeout=10)
        found = re.search(r"min:\s*(\d+)", out or "")
        self.uclamp_readback = int(found.group(1)) if found else None
        if self.uclamp_readback != self.uclamp_min:
            self.voids.append({"rule": UCLAMP_RULE, "source": "launcher",
                               "detail": "the waiting process reads uclamp min %s, not %d" % (
                                   self.uclamp_readback, self.uclamp_min)})

    def _save_env(self):
        raw = None
        try:
            with open(paths.root("/proc/%d/environ" % self.pid), "rb") as f:
                raw = f.read()
        except OSError:
            raw = None
        if raw:
            env = records.parse_environ(raw)
            header = "environment of pid %d as it waits at its start gate" % self.pid
            self.env_source = "process"
        elif self.context == "system":
            env = dict(self.env_used)
            header = ("the waiting process's environment could not be read; "
                      "this is the environment it was started with")
            self.env_source = "started_with"
        else:
            env = session_env_of_manager(self.mode)
            env.update(self.env_used)
            header = ("the waiting process's environment could not be read; this is the session "
                      "manager's environment with the step's own variables")
            self.env_source = "session_manager"
        records.write_once(os.path.join(self.step_dir, "env"),
                           records.env_text(records.redact_env(env), header),
                           mode=records.PRIVATE_MODE)

    def start(self, uclamp_min):
        self.fifo = _fifo(self.seq)
        try:
            if self.context == "system":
                self._start_system()
            else:
                self._start_session()
            self._uclamp(uclamp_min)
            self._save_env()
        except BaseException:
            self.stop()
            self._cleanup()
            raise
        return self

    # -- go
    def go(self):
        """Opens the start gate; LaunchError when the waiting process is gone."""
        end = time.monotonic() + GO_WAIT_S
        while True:
            try:
                fd = os.open(self.fifo, os.O_WRONLY | os.O_NONBLOCK)
                break
            except OSError as err:
                if err.errno not in (errno.ENXIO, errno.EINTR):
                    raise LaunchError("start gate %s: %s" % (self.fifo, err.strerror))
                if self.proc.poll() is not None or time.monotonic() >= end:
                    raise LaunchError("the program left before its start gate opened")
                time.sleep(0.005)
        try:
            os.write(fd, b"go\n")
        finally:
            os.close(fd)
        self.go_mono = time.monotonic()
        self.start_wall = utc_now()
        return self.go_mono

    # -- run
    def stop(self):
        """Stops the program: its unit in the session, its process group otherwise."""
        if self._stopped or self.proc is None:
            return
        self._stopped = True
        if self.context == "system":
            try:
                os.killpg(self.proc.pid, signal.SIGTERM)
            except (ProcessLookupError, PermissionError):
                pass
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(self.proc.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    pass
        elif self.unit:
            tools.run_user(self.mode, ["systemctl", "--user", "stop", self.unit], timeout=STOP_TIMEOUT_S)
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass

    def _kill_client(self):
        try:
            os.killpg(self.proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass

    def wait(self, on_event=None):
        """Reads the output until the program ends; returns the exit record.

        on_event(name) is called with "preroll_start" and "timed_start" when
        their patterns first match.
        """
        pre = re.compile(self.cmd.preroll_start) if self.cmd.preroll_start else None
        timed = re.compile(self.cmd.timed_start) if self.cmd.timed_start else None
        seen = set()

        def event(name):
            if name in seen:
                return
            seen.add(name)
            now = time.monotonic()
            if name == "timed_start":
                self.timed_start_mono = now
            elif name == "preroll_start":
                self.preroll_start_mono = now
            if on_event:
                try:
                    on_event(name)
                except Exception as err:  # a failed mark never stops the run
                    self.flags.append("mark_failed:%s:%s" % (name, type(err).__name__))

        out = open(os.path.join(self.step_dir, "stdout.txt"), "wb")
        times = open(os.path.join(self.step_dir, "stdout.times"), "w", encoding="ascii")
        for f in (out, times):
            try:
                os.fchmod(f.fileno(), records.FILE_MODE)
            except OSError:
                pass
        fd = self.proc.stdout.fileno()
        poller = select.poll()
        poller.register(fd, select.POLLIN | select.POLLHUP | select.POLLERR)
        go = self.go_mono if self.go_mono is not None else time.monotonic()
        limit_at = go + float(self.cmd.timeout_s) + self.limit_extra_s
        kill_at = None
        timed_out = False
        killed_client = False
        partial = b""
        written_bytes = 0
        truncated = False
        last_sync = time.monotonic()

        def line_done(raw, now, record_time=True):
            if record_time:
                times.write("%.3f\n" % (now - go))
            text = raw.decode("utf-8", "replace")
            if pre and "preroll_start" not in seen and pre.search(text):
                event("preroll_start")
            if timed and "timed_start" not in seen and timed.search(text):
                if pre and "preroll_start" not in seen:
                    event("preroll_start")
                event("timed_start")

        try:
            while True:
                now = time.monotonic()
                if not timed_out and now >= limit_at:
                    timed_out = True
                    self.flags.append("time_limit")
                    self.stop()
                    kill_at = time.monotonic() + DRAIN_S
                if kill_at is not None and now >= kill_at and not killed_client:
                    self._kill_client()
                    killed_client = True
                    kill_at = now + 5.0
                elif killed_client and kill_at is not None and now >= kill_at:
                    break
                horizon = kill_at if kill_at is not None else limit_at
                wait_ms = int(max(0.0, min(1.0, horizon - now)) * 1000) + 1
                ready = poller.poll(wait_ms)
                if ready:
                    try:
                        data = os.read(fd, 65536)
                    except OSError as err:
                        if err.errno == errno.EINTR:
                            continue
                        data = b""
                    if not data:
                        break
                    now = time.monotonic()
                    if not truncated:
                        room = MAX_STDOUT_BYTES - written_bytes
                        if len(data) <= room:
                            out.write(data)
                            written_bytes += len(data)
                        else:
                            if room > 0:
                                out.write(data[:room])
                                written_bytes += room
                            self.dropped_bytes += len(data) - max(room, 0)
                            truncated = True
                            self.flags.append("output_truncated")
                        out.flush()
                    else:
                        self.dropped_bytes += len(data)
                    partial += data
                    while b"\n" in partial:
                        raw, partial = partial.split(b"\n", 1)
                        line_done(raw, now, record_time=not truncated)
                    if truncated and len(partial) > 65536:
                        partial = partial[-4096:]
                    if partial and pre and "preroll_start" not in seen and \
                            pre.search(partial.decode("utf-8", "replace")):
                        event("preroll_start")
                    if not truncated:
                        times.flush()
                if time.monotonic() - last_sync >= SYNC_S:
                    for f in (out, times):
                        f.flush()
                        os.fsync(f.fileno())
                    last_sync = time.monotonic()
            if partial:
                line_done(partial, time.monotonic(), record_time=not truncated)
        finally:
            for f in (out, times):
                try:
                    f.flush()
                    os.fsync(f.fileno())
                finally:
                    f.close()
        self.end_mono = time.monotonic()
        try:
            rc = self.proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self._kill_client()
            killed_client = True
            try:
                rc = self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                rc = None
        try:
            self.proc.stdout.close()
        except (OSError, ValueError):
            pass
        sig = -rc if isinstance(rc, int) and rc < 0 else None
        if not timed_out and rc not in (0, None) and self.end_mono - go >= float(self.cmd.timeout_s) - 1.0:
            # The unit's own RuntimeMaxSec ended it.
            timed_out = True
            self.flags.append("unit_time_limit")
        if timed_out:
            rc = tools.TIMED_OUT
        elif rc is None:
            rc = -1
        elif rc < 0:
            rc = 128 + sig
        self.result = {"rc": rc, "timed_out": timed_out, "signal": sig}
        records.write_once(os.path.join(self.step_dir, "rc"), "%d\n" % rc)
        records.write_json(os.path.join(self.step_dir, "launch.json"), self.record())
        self._cleanup(keep_entry=killed_client and self.context != "system")
        return dict(self.result)

    def times(self):
        go = self.go_mono or 0.0
        return {"start_wall": self.start_wall, "go_mono": self.go_mono,
                "timed_start_mono": self.timed_start_mono, "end_mono": self.end_mono,
                "wall_s": round(self.end_mono - go, 3) if self.end_mono and self.go_mono else None}

    def record(self):
        out = {"unit": self.unit, "pid": self.pid, "user": self.user, "context": self.context,
               "uclamp_min": self.uclamp_min, "uclamp_readback": self.uclamp_readback,
               "env_source": self.env_source, "t": self.times(), "exit": self.result,
               "flags": list(self.flags)}
        if self.dropped_bytes:
            out["dropped_bytes"] = self.dropped_bytes
        return out

    def launcher_record(self):
        """The result's "launcher" object."""
        return {"unit": self.unit, "pid": self.pid, "user": self.user,
                "uclamp_min": self.uclamp_min, "uclamp_readback": self.uclamp_readback}

    def _cleanup(self, keep_entry=False):
        if self.proc is not None and self.proc.poll() is not None and self.proc.stdout:
            try:
                self.proc.stdout.close()
            except (OSError, ValueError):
                pass
        if self.fifo:
            try:
                os.unlink(self.fifo)
            except OSError:
                pass
        if self.entry and not keep_entry:
            if self.proc is None or self.proc.poll() is not None:
                state.remove(self.entry)


def start(cmd, step_dir, seq, attempt, mode, uclamp_min=None, limit_extra_s=LIMIT_EXTRA_S, sig=None):
    """Creates the program waiting at its start gate; returns a Launched."""
    return Launched(cmd, step_dir, seq, attempt, mode, limit_extra_s, sig=sig).start(uclamp_min)


def capture(argv, out_path, name, mode, context="session", env=None, timeout=60):
    """Runs an untimed helper program in a context and writes its output to out_path.

    For the inventory: no start gate, no clamp. Returns the exit status.
    """
    if context == "session" and getattr(mode, "uid", None) is not None:
        unit = "%s-%s" % (UNIT_PREFIX, re.sub(r"[^A-Za-z0-9_.-]", "-", name))
        entry = "unit.%s" % name
        state.add({"id": entry, "kind": "user_unit", "unit": unit + ".service", "uid": mode.uid})
        extra_env = {"MESA_SHADER_CACHE_DIR": _cache_dir("session", mode)}
        extra_env.update({k: str(v) for k, v in (env or {}).items()})
        full = ["systemd-run", "--user", "--collect", "--wait", "--pipe", "--quiet",
                "--expand-environment=no", "--unit=" + unit,
                "-p", "RuntimeMaxSec=%d" % int(timeout), "-p", "TimeoutStopSec=5"]
        full += ["--setenv=%s=%s" % (k, v) for k, v in sorted(extra_env.items())]
        full += [str(a) for a in argv]
        client = _client_env(mode)
        rc, out = tools.run(full, timeout=timeout + 10, env=client, user=tools.user_identity(mode))
        if rc == tools.TIMED_OUT:
            tools.run_user(mode, ["systemctl", "--user", "stop", unit + ".service"], timeout=STOP_TIMEOUT_S)
        state.remove(entry)
    else:
        full_env = system_env()
        full_env.update({k: str(v) for k, v in (env or {}).items()})
        with _WideAffinity():
            rc, out = tools.run([str(a) for a in argv], timeout=timeout, env=full_env)
    records.write_once(out_path, out if out.endswith("\n") or not out else out + "\n")
    return rc


def read_launch(step_dir):
    """The launch.json of a step directory, or None."""
    path = os.path.join(step_dir, "launch.json")
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None
