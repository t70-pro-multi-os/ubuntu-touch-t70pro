#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Build the Teclast T70 Pro boot images and device tarball with
# halium-generic-adaptation-build-tools:
#   ./extract-files.sh <stock V1.08 firmware .rar>   (once)
#   ./build.sh [-b workdir] [output directory]
set -e
here="$(cd -- "$(dirname -- "$0")" && pwd)"
BUILD_DIR=workdir
args=("$@")
while [ $# -gt 0 ]; do
    case "$1" in
    (-b) BUILD_DIR="$2"; shift;;
    esac
    shift
done
[ -f "$here/stock/dtb" ] || { echo "Run ./extract-files.sh with the stock V1.08 firmware first." >&2; exit 1; }

# The kernel needs the stock GKI's clang (r536225) so the stock vendor
# modules match its symbol CRCs, and Rust for rust_binder. The build tools
# fetch that clang on x86_64 hosts (deviceinfo); on arm64 hosts no prebuilt
# of this revision exists, so it is built from source and put where the
# build tools look first.
if [ "$(uname -m)" = aarch64 ]; then
    clang="$("$here/host/build-kernel-clang.sh" | tail -n 1)"
    mkdir -p "$BUILD_DIR/downloads/linux-arm64"
    ln -sfn "$clang" "$BUILD_DIR/downloads/linux-arm64/clang-r536225"
fi
# uMTP-Responder serves MTP for usb-moded's mtp modes (overlay
# etc/usb-moded); the Volla ports ship a binary of it, this port builds it.
umtprd_tag=umtprd-1.6.8
umtprd_commit=149efca9d5e236171e770938174a6064edbf44f7
if [ ! -x "$here/overlay/system/usr/bin/umtprd" ]; then
    umtprd_src="$here/$BUILD_DIR/downloads/uMTP-Responder"
    [ -d "$umtprd_src" ] || git clone -q --depth 1 -b "$umtprd_tag" \
        https://github.com/viveris/uMTP-Responder.git "$umtprd_src"
    [ "$(git -C "$umtprd_src" rev-parse HEAD)" = "$umtprd_commit" ] || {
        echo "uMTP-Responder $umtprd_tag is not $umtprd_commit" >&2; exit 1; }
    umtprd_cc=gcc
    [ "$(uname -m)" = aarch64 ] || umtprd_cc=aarch64-linux-gnu-gcc
    make -C "$umtprd_src" CC="$umtprd_cc"
    install -D -m 0755 "$umtprd_src/umtprd" "$here/overlay/system/usr/bin/umtprd"
fi

# The UBports recovery built on Halium 16 (bootable/recovery from the
# halium-16.0 port of halium_bootable_recovery, target recoveryramdisk of
# halium_arm64), in place of the Halium 14 one the build tools download.
if [ -n "${T70_RECOVERY_RAMDISK:-}" ]; then
    mkdir -p "$here/$BUILD_DIR/downloads"
    if ! cmp -s "$T70_RECOVERY_RAMDISK" "$here/$BUILD_DIR/downloads/ramdisk-recovery.img"; then
        cp "$T70_RECOVERY_RAMDISK" "$here/$BUILD_DIR/downloads/ramdisk-recovery.img"
    fi
fi

RUST_PATH="$("$here/host/prepare-kernel-rust.sh" | tail -n 1)"
export RUST_PATH
# Symbol CRCs from DWARF, stable as in the stock GKI build.
export KBUILD_GENDWARFKSYMS_STABLE=1

# halium-generic-adaptation-build-tools main, which builds natively on arm64
# hosts, with the GKI vendor module support of the branch the Halium 16
# reference port builds with (personal/notkit/build-kleaf-modules: extra
# kernel repositories, config fragments, external module trees), plus host
# pahole and Rust toolchain options (deviceinfo_kernel_host_pahole,
# RUST_PATH).
BUILD_TOOLS="${BUILD_TOOLS:-https://git.hanast.dev/lexia/halium-generic-adaptation-build-tools.git}"
BUILD_TOOLS_BRANCH="${BUILD_TOOLS_BRANCH:-t70pro}"
[ -d build ] || git clone -b "$BUILD_TOOLS_BRANCH" "$BUILD_TOOLS" build
./build/build.sh "${args[@]}"
