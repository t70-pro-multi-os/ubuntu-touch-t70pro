#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
#
# The units of a built root file system, checked for ordering cycles as the
# tablet would load them:
#   tests/image-units-check.sh [rootfs.img]     (default T70_OUT's)        (needs sudo: loop mount)
#
# systemd breaks an ordering cycle by dropping a start job of its choice. On
# this port everything hangs off lxc-android-config.service, which
# sysinit.target waits for, so a unit with default dependencies (after
# sysinit.target) that is also ordered before the container, or before
# anything else of early boot, closes a cycle, and the job that goes may be
# the container's or systemd-udev-trigger's. The mode K test VM cannot see
# this: it masks the container.
#
# This asks systemd itself, with the image as root: "systemd-analyze verify"
# builds the start transaction of the targets a boot reaches and reports the
# cycles it finds. Generators do not run, so the per-boot units of
# t70pro-gpu-mode are not part of it. Exit status 1 on a cycle.
set -euo pipefail
here="$(cd -- "$(dirname -- "$0")/.." && pwd)"
. "$here/host/paths.sh"
img="${1:-$T70_OUT/rootfs.img}"
[ -f "$img" ] || { echo "image-units-check: no $img" >&2; exit 2; }
m=$(mktemp -d)
cleanup() { sudo umount "$m" 2> /dev/null || true; rmdir "$m" 2> /dev/null || true; }
trap cleanup EXIT
sudo mount -o loop,ro "$img" "$m"
out=$(sudo systemd-analyze --root="$m" verify multi-user.target graphical.target 2>&1 || true)
n=$(grep -c "Found ordering cycle" <<<"$out" || true)
if [ "$n" -gt 0 ]; then
    grep -E "Found ordering cycle|deleted to break ordering cycle" <<<"$out"
    echo "image-units-check: $n ordering cycle(s) in $img"
    exit 1
fi
echo "image-units-check: no ordering cycle in $img"
