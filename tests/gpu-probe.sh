#!/bin/bash
# GPU paths on the T70 Pro, read-only: pushes a probe bundle (built by
# tests/gpu-probe/build.sh) to a fresh directory under /tmp on the tablet,
# runs tests/gpu-probe/device.sh there as phablet, prints its report and
# removes the directory. Nothing is installed or changed and nothing is
# drawn: the probes use a role-less Wayland surface and an unmapped X window.
# Needs a running Lomiri session (unlocked or locked) and adb.
#
#   tests/gpu-probe.sh <bundle dir> [--visible]   (about 3 MB over USB)
# --visible then also runs visible.sh, which opens test windows on screen for
# a few seconds each (vkcube, es2gears through Zink).
set -euo pipefail
[ $# -ge 1 ] && [ -f "$1/device.sh" ] || { sed -n '2,11p' "$0"; exit 1; }
bundle=$1 visible=${2:-}
adb get-state > /dev/null
dir=$(adb shell 'mktemp -d /tmp/t70-gpu-probe.XXXXXX' | tr -d '\r')
case "$dir" in /tmp/t70-gpu-probe.*) ;; *) echo "mktemp on the tablet failed: $dir" >&2; exit 1 ;; esac
trap 'adb shell "rm -rf $dir" || echo "remove $dir on the tablet by hand" >&2' EXIT
echo "bundle: $(du -sh "$bundle" | cut -f1) to $dir"
adb push "$bundle"/* "$dir/" > /dev/null
adb shell "chmod -R u+x $dir/bin && sh $dir/device.sh" | tr -d '\r'
if [ "$visible" = --visible ]; then
    echo "== visible checks: watch the tablet screen"
    adb shell "sh $dir/visible.sh" | tr -d '\r'
fi
