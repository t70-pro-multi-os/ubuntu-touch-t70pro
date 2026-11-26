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
RUST_PATH="$("$here/host/prepare-kernel-rust.sh" | tail -n 1)"
export RUST_PATH
# Symbol CRCs from DWARF, stable as in the stock GKI build.
export KBUILD_GENDWARFKSYMS_STABLE=1

# halium-generic-adaptation-build-tools main, plus host pahole and Rust
# toolchain options (deviceinfo_kernel_host_pahole, RUST_PATH).
BUILD_TOOLS="${BUILD_TOOLS:-https://git.hanast.dev/lexia/halium-generic-adaptation-build-tools.git}"
BUILD_TOOLS_BRANCH="${BUILD_TOOLS_BRANCH:-t70pro}"
[ -d build ] || git clone -b "$BUILD_TOOLS_BRANCH" "$BUILD_TOOLS" build
./build/build.sh "${args[@]}"
