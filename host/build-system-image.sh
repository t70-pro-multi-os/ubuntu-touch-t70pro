#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
#
# The system image (out/system.img, sparse, and out/rootfs.img) from the
# device tarball with the build tools' own scripts, prepare-fake-ota.sh and
# system-image-from-ota.sh, fed the rootfs and Halium GSI built from source
# (host/build-rootfs.sh, host/build-halium.sh) instead of the CI downloads:
#   host/build-system-image.sh <ubuntu-touch-android9plus-rootfs-arm64.tar.gz> \
#       <halium_halium_arm64.tar.xz>
# Run after ./build.sh, from the port's top directory.
set -euo pipefail
here="$(cd -- "$(dirname -- "$0")/.." && pwd)"
rootfs="$(realpath "${1:?rootfs tarball}")"
halium="$(realpath "${2:?Halium GSI tarball}")"
cd "$here"
[ -f out/device_t70pro.tar.xz ] || { echo "Run ./build.sh first." >&2; exit 1; }
rm -rf ota
mkdir ota
# prepare-fake-ota.sh downloads only what is not there yet.
cp "$rootfs" ota/ubuntu-touch-android9plus-rootfs-arm64.tar.gz
cp "$halium" ota/halium_halium_arm64.tar.xz
./build/prepare-fake-ota.sh out/device_t70pro.tar.xz ota
./build/system-image-from-ota.sh ota/ubuntu_command out
rm -rf ota
# The build tools drop the rootfs's xattrs (file capabilities: snapd's
# snap-confine, ping); put them back and make the sparse image again.
python3 -I tools/restore-xattrs.py "$rootfs" out/rootfs.img
img2simg out/rootfs.img out/system.img
ls -l out/system.img out/rootfs.img
