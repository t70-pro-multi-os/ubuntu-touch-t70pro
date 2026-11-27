#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Build the Ubuntu Touch 26.04-1.x rootfs with UBports' rootfs-builder-debos
# recipe ubuntu-touch/ubuntu-touch-android9plus-rootfs.yaml, as its CI does:
#   host/build-rootfs.sh <output directory> [debos options...]
# Writes ubuntu-touch-android9plus-rootfs-arm64.tar.gz there. Extra apt
# repositories go in as debos -t additional_apt_repos:...
#
# The recipe adds the locales whose Lomiri translation is at least 70% done;
# T70_EXTRA_LOCALES (comma separated, default ko_KR) adds more whatever
# their coverage (Korean was at 58.8% in November 2026).
#
# The recipes come from a branch that also runs without fakemachine: with no
# /dev/kvm (e.g. in a VM) debos needs --disable-fakemachine and root.
set -euo pipefail
repo="${T70_ROOTFS_REPO:-https://git.hanast.dev/lexia/rootfs-builder-debos.git}"
rev=005dfaaae268675f0f1fbe41163a1b502c31f391
out="$(realpath -m "${1:?output directory}")"; shift
work="${T70_ROOTFS_WORK:-$HOME/.cache/t70pro/rootfs-builder-debos}"
[ -d "$work/.git" ] || git clone -q -b t70pro "$repo" "$work"
git -C "$work" cat-file -e "$rev^{commit}" 2>/dev/null || git -C "$work" fetch -q "$repo" t70pro
git -C "$work" checkout -q --detach "$rev"
mkdir -p "$out"
cd "$work"
args=(--artifactdir "$out" -t architecture:arm64 -t "extra_locales:${T70_EXTRA_LOCALES-ko_KR}" "$@"
    ubuntu-touch/ubuntu-touch-android9plus-rootfs.yaml)
if [ -e /dev/kvm ]; then
    exec debos "${args[@]}"
fi
exec sudo debos --disable-fakemachine "${args[@]}"
