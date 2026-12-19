#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
#
# userdata.img in T70_OUT: an empty ext4 file system for the T70's userdata
# partition (sparse), with the encrypt feature:
#   host/build-userdata.sh
#
# deviceinfo has FilesystemEncryption: true, and Ubuntu Touch keeps the
# user's home under fscrypt once a passcode is set, which needs the ext4
# encrypt feature. The Halium initrd formats a wiped userdata without it
# (plain mke2fs -t ext4), so the install flashes this image instead. It is
# small; on first boot the initrd grows it to the partition
# (resize_userdata_if_needed). The initrd's e2fsprogs are 1.43.4, which know
# neither orphan_file nor metadata_csum_seed (newer mke2fs defaults): with
# them its resize2fs leaves the file system at this size.
set -euo pipefail
here="$(cd -- "$(dirname -- "$0")/.." && pwd)"
. "$here/host/paths.sh"
out="$T70_OUT"
size=2G
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
mkdir -p "$out"
mke2fs -q -F -t ext4 -m 0 -O encrypt,^orphan_file,^metadata_csum_seed -L userdata \
    "$work/userdata.raw" "$size"
dumpe2fs -h "$work/userdata.raw" 2> /dev/null | grep -q '^Filesystem features:.* encrypt'
img2simg "$work/userdata.raw" "$out/userdata.img"
ls -l "$out/userdata.img"
