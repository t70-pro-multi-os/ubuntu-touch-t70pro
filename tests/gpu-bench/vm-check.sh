#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
#
# The GPU bench kit against the real benchmark programs, in the Lomiri VM
# (a nested Lomiri session that renders with llvmpipe), before a round on the
# tablet. Run it as root inside the VM while the Lomiri session runs, from a
# checkout of this repository:
#
#   sh tests/gpu-bench/vm-check.sh [LOG_DIR]
#
# The kit runs from the checkout with T70_BENCH_STACK=X (no GPU clock
# control: no pin, no clock rules, a software renderer is expected) and
# tests/gpu-bench/plan-vm.json (one block, condition A, glmark2 and vkmark
# at 2240x1400 with 2 s scenes, small gates). It prints:
#
# 1. whether both parsers read the real programs' output, and whether every
#    scene of the two default lists is one the programs know (one run of each
#    list with 0.2 s scenes);
# 2. the shell's CPU share during 20 s of rest and during the glmark2 run,
#    and what the shell_drawing rule made of it: the answer to "does the
#    shell draw while glmark2 runs off-screen". The shell renders with
#    llvmpipe here, so its drawing shows directly as CPU time;
# 3. the formats the vkmark probe lists and selects, for both WSI variants;
# 4. whether /sys/kernel/debug/dri/*/state exists, and how many changes of
#    the planes' fb= ids the 1 Hz reading saw at rest and during the run.
#
# Records go to LOG_DIR (default: a new directory under /tmp), which is kept.
set -u
top=$(cd "$(dirname "$0")/../.." && pwd) || exit 1
[ "$(id -u)" = 0 ] || { echo "vm-check: run it as root in the VM (the kit's run directory is in /run)"; exit 2; }
log=${1:-$(mktemp -d /tmp/gpu-bench-vm.XXXXXX)}
mkdir -p "$log" || exit 1
export T70_BENCH_STACK=X
export T70_BENCH_LIB="$top/overlay/system/usr/lib/t70pro/gpu-bench"
export T70_BENCH_SHARE="$top/overlay/system/usr/share/t70pro/gpu-bench"
export T70_BENCH_LOG="$log"
export PYTHONDONTWRITEBYTECODE=1
unset T70_BENCH_ROOT
kit="python3 -B $top/overlay/system/usr/bin/t70pro-gpu-bench"
vmplan="$top/tests/gpu-bench/plan-vm.json"
echo "vm-check: records in $log"

echo "== 1. parsers and scene lists (0.2 s scenes)"
python3 -B - "$vmplan" "$log/lists" << 'END'
import json, os, subprocess, sys
sys.path.insert(0, os.environ["T70_BENCH_LIB"])
from gpubench import launcher, modes, records, workloads
plan = json.load(open(sys.argv[1]))
mode = modes.detect(plan)
for name, scenes in (("gl-2240", "glmark2-default"), ("vk-2240-shipped", "vkmark-default")):
    spec = dict(plan["workloads"][name], scenes=scenes, duration_s=0.2, preroll_s=0.2)
    step = os.path.join(sys.argv[2], name)
    records.mkdirs(step)
    w = workloads.get(spec["kind"])
    cmd = w.command(spec, step, mode, plan)
    for fname, text in cmd.files.items():
        records.write_once(os.path.join(step, fname), text)
    launched = launcher.start(cmd, step, 900 + len(name), 1, mode)
    launched.go()
    launched.wait()
    parsed = w.parse(spec, step, mode, plan)
    bad = [s["key"] for s in parsed.scenes if s["status"] != "ok"]
    print("%s with %s: parsed %s%s, %d scenes, surface size %s, renderer %s" % (
        spec["kind"], scenes, "ok" if parsed.ok else "NOT ok",
        "" if parsed.ok else " (%s)" % parsed.detail, len(parsed.scenes),
        (parsed.surface or {}).get("size"), parsed.renderer))
    print("  scenes not ok: %s" % (", ".join(bad) or "none"))
END

echo "== 2. the shell at rest (20 s), then a round of plan-vm.json"
python3 -B - << 'END'
import os, sys, time
sys.path.insert(0, os.environ["T70_BENCH_LIB"])
from gpubench import modes, paths
mode = modes.detect({})
pids = [p for ps in modes.shell_pids(mode).values() for p in ps]
tick = os.sysconf("SC_CLK_TCK")
def cpu():
    total = 0
    for pid in pids:
        text = paths.read("/proc/%d/stat" % pid) or ""
        fields = text.rsplit(")", 1)[-1].split()
        if len(fields) > 13:
            total += int(fields[11]) + int(fields[12])
    return total
a, t0 = cpu(), time.monotonic()
time.sleep(20)
b, t1 = cpu(), time.monotonic()
print("shell pids %s: CPU share of one CPU at rest %.4f" % (pids, (b - a) / tick / (t1 - t0)))
END
$kit run --new-round --plan "$vmplan" --foreground --force
python3 -B - "$log" << 'END'
import glob, json, os, sys
for path in sorted(glob.glob(os.path.join(sys.argv[1], "r*", "x-*", "[0-9][0-9][0-9]-*", "result.json"))):
    r = json.load(open(path))
    shell = (r.get("evidence") or {}).get("shell") or {}
    rules = [v["rule"] for v in r.get("voids") or []]
    surface = (r.get("parsed") or {}).get("surface") or {}
    print("%s %s: surface size %s, shell CPU share %s, panel fb changes %s, voids %s, shell_drawing %s" % (
        r["dir"], r["status"], surface.get("size"), shell.get("cpu_share"), shell.get("panel_fb_changes"),
        rules or "none", "HIT" if "shell_drawing" in rules else "not hit"))
END

echo "== 3. vkmark probe formats, both WSI variants"
python3 -B - "$vmplan" "$log/probes" << 'END'
import copy, json, os, sys
sys.path.insert(0, os.environ["T70_BENCH_LIB"])
from gpubench import launcher, modes, records, workloads
plan = json.load(open(sys.argv[1]))
both = copy.deepcopy(plan)
both["workloads"]["vk-equal"] = dict(plan["workloads"]["vk-2240-shipped"], wsi="equal")
both["boots"]["X1"]["blocks"][0]["items"].append(["vk-equal", 1])
mode = modes.detect(plan)
records.mkdirs(sys.argv[2])
for probe in workloads.inventory_commands(mode, both):
    out = os.path.join(sys.argv[2], probe["name"] + ".txt")
    rc = launcher.capture(probe["argv"], out, "vm-" + probe["name"], mode, env=probe.get("env") or {},
                          timeout=int(probe.get("timeout_s", 60)))
    entry = workloads.probe_result(probe, rc, open(out).read())
    print("%s: named %s, selected %s, available %s" % (
        probe["name"], entry.get("named"), entry.get("selected"), " ".join(entry.get("available") or [])))
END

echo "== 4. the panel's frame buffers in debugfs"
python3 -B - "$log" << 'END'
import csv, glob, os, re, sys, time
states = glob.glob("/sys/kernel/debug/dri/*/state")
print("state files: %s" % (", ".join(states) or "none"))
def fbs():
    out = []
    for path in states:
        try:
            text = open(path).read()
        except OSError:
            continue
        for block in text.split("plane["):
            if re.search(r"crtc=crtc", block):
                out += re.findall(r"fb=(\d+)", block)
    return ":".join(out)
if states:
    last, changes = fbs(), 0
    for _ in range(20):
        time.sleep(1)
        now = fbs()
        changes += now != last
        last = now
    print("fb= changes at rest, 20 readings at 1 Hz: %d" % changes)
for path in sorted(glob.glob(os.path.join(sys.argv[1], "r*", "x-*", "[0-9][0-9][0-9]-*", "sampler.csv"))):
    rows = list(csv.DictReader(open(path)))
    values = [r.get("panel_fb") for r in rows if r.get("panel_fb")]
    changes = sum(1 for a, b in zip(values, values[1:]) if a != b)
    print("%s: %d readings, %d fb= changes" % (os.path.basename(os.path.dirname(path)), len(values), changes))
END
