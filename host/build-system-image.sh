#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
#
# The system image (system.img, sparse, and rootfs.img in T70_OUT) from the
# device tarball with the build tools' own scripts, prepare-fake-ota.sh and
# system-image-from-ota.sh, fed the rootfs and Halium GSI built from source
# (host/build-rootfs.sh, host/build-halium.sh) instead of the CI downloads:
#   host/build-system-image.sh <ubuntu-touch-android9plus-rootfs-arm64.tar.gz> \
#       <halium_halium_arm64.tar.xz>
# Run after ./build.sh: the tools are the ones it put in its build tree
# (T70_DEVICE_WORK/tree/build, host/paths.sh), which they also run in.
set -euo pipefail
here="$(cd -- "$(dirname -- "$0")/.." && pwd)"
. "$here/host/paths.sh"
rootfs="$(realpath "${1:?rootfs tarball}")"
halium="$(realpath "${2:?Halium GSI tarball}")"
tree="$T70_DEVICE_WORK/tree"
ota="$T70_DEVICE_WORK/ota"
out="$T70_OUT"
[ -f "$out/device_t70pro.tar.xz" ] && [ -x "$tree/build/prepare-fake-ota.sh" ] ||
    { echo "Run ./build.sh first." >&2; exit 1; }
cd "$tree"
rm -rf "$ota"
mkdir -p "$ota"
# prepare-fake-ota.sh downloads only what is not there yet.
cp "$rootfs" "$ota/ubuntu-touch-android9plus-rootfs-arm64.tar.gz"
cp "$halium" "$ota/halium_halium_arm64.tar.xz"
./build/prepare-fake-ota.sh "$out/device_t70pro.tar.xz" "$ota"
./build/system-image-from-ota.sh "$ota/ubuntu_command" "$out"
rm -rf "$ota"
# The build tools drop the rootfs's xattrs (file capabilities: snapd's
# snap-confine, ping); put them back and make the sparse image again.
python3 -I "$here/tools/restore-xattrs.py" "$rootfs" "$out/rootfs.img"
img2simg "$out/rootfs.img" "$out/system.img"
ls -l "$out/system.img" "$out/rootfs.img"
