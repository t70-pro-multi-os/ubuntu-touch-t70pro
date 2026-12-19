#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Build the T70 Pro kernel, all its modules (GKI and MediaTek vendor) and its
# device tree from source with Kleaf, from the t70pro-kleaf-manifest:
#   host/build-kleaf.sh [-u manifest URL] [-b branch] [-s | -n] [workspace]
# The workspace defaults to T70_KLEAF (host/paths.sh), whose dist dir
# ./build.sh takes. -s only runs repo init and sync; -n builds the workspace as it is,
# without them (for local changes to its projects in between). The last line
# printed is the dist dir; ./build.sh takes it from T70_KLEAF_DIST, which
# follows T70_KLEAF.
#
# The steps are the manifest's own: repo init and sync, t70/prepare-arm64-host.sh
# (arm64 host prebuilts where Kleaf looks for them), ./build_mgk_64_k612.sh.
# The prebuilts take clang r536225 and Rust 1.82.0 from host/build-kernel-clang.sh
# and host/prepare-kernel-rust.sh.
set -euo pipefail
here="$(cd -- "$(dirname -- "$0")/.." && pwd)"
. "$here/host/paths.sh"
manifest="${T70_KLEAF_MANIFEST:-https://git.hanast.dev/lexia/t70pro-kleaf-manifest.git}"
branch="${T70_KLEAF_BRANCH:-main}"
sync=1 build=1
while getopts u:b:sn opt; do
    case "$opt" in
        u) manifest="$OPTARG" ;;
        b) branch="$OPTARG" ;;
        s) build= ;;
        n) sync= ;;
        *) exit 2 ;;
    esac
done
shift $((OPTIND - 1))
ws="$(realpath -m "${1:-$T70_KLEAF}")"

mkdir -p "$ws"
cd "$ws"
if [ -n "$sync" ]; then
    repo init -q -u "$manifest" -b "$branch" --depth=1
    repo sync -q -c -j"$(nproc)" --force-sync
fi
[ -n "$build" ] || exit 0

case "$(uname -m)" in
    aarch64|arm64) ;;
    *)
        # Kleaf runs on x86_64 with Google's linux-x86 prebuilts, but the T70
        # manifest carries none: prepare-arm64-host.sh fetches and builds the
        # arm64 ones, and nothing sets up the x86_64 ones yet.
        echo "build-kleaf.sh: the T70 Kleaf manifest only prepares arm64 hosts; this host is $(uname -m)." >&2
        echo "An x86_64 build needs the kernel manifest's prebuilts projects (clang r536225, build-tools," >&2
        echo "kernel-build-tools, rust, clang-tools, ndk, the glibc sysroot) added to the workspace." >&2
        exit 1 ;;
esac

clang="$("$here/host/build-kernel-clang.sh" | tail -n 1)"
rust="$("$here/host/prepare-kernel-rust.sh" | tail -n 1)"
export T70_CLANG="$clang" T70_RUST="$rust"
export T70_LLVM_PROJECT="${T70_LLVM_PROJECT:-${T70_CLANG_WORK:-$T70_TOOLCHAINS/clang-build}/llvm-project}"

t70/prepare-arm64-host.sh
./build_mgk_64_k612.sh

# What the dist script leaves out: the kernel's lists of built-in modules, so
# that modprobe knows them on the Ubuntu side, and its KMI symbol list, the
# kernel symbols unsigned (vendor) modules may use, which tools/dlkm-modules.py
# checks them against.
dist="$ws/out/mgk_64_k612/dist"
gki="$(find "$ws/out/dist" -type d -name 'mgk_64_k612_kernel_aarch64.*' -not -name '*_kmi_*' | head -n 1)"
for f in "$gki/modules.builtin" "$gki/modules.builtin.modinfo" \
    "$ws"/bazel-bin/kernel_device_modules-6.12/mgk_64_k612_kernel_aarch64.*_raw_kmi_symbol_list/abi_symbollist.raw; do
    if [ -f "$f" ]; then cp "$f" "$dist/"; fi
done
echo "$dist"
