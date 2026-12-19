#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Build Android clang r536225 (clang 19.0.1, the T70 Pro stock GKI's compiler)
# from source on an arm64 host; no native arm64 prebuilt of this revision
# exists. The kernel tree asks for this revision (CLANG_VERSION in
# build.config.constants); host/build-kleaf.sh hands it to the Kleaf
# workspace's prebuilts, and the patched source (lld) with it.
#   host/build-kernel-clang.sh [prefix]     (default T70_TOOLCHAINS/clang-r536225)
# Sources: llvm-project fc57f88f0074 and the patches toolchain/llvm_android
# 43ef7af1325b selects for r536225 (PATCHES.json: platform android, version
# range), applied in order as external/toolchain-utils' patch_manager does.
set -euo pipefail
here="$(cd -- "$(dirname -- "$0")/.." && pwd)"
. "$here/host/paths.sh"
llvm_rev=fc57f88f007497a4ead0ec8607ac66e1847b02d6
android_rev=43ef7af1325b43e13d926d74a89741d4ace5fcf8
svn=536225
prefix="${1:-$T70_TOOLCHAINS/clang-r$svn}"
[[ -x "$prefix/bin/clang" ]] && { echo "$prefix"; exit 0; }
work="${T70_CLANG_WORK:-$T70_TOOLCHAINS/clang-build}"
mkdir -p "$work"
cd "$work"
if [[ ! -d llvm_android/.git ]]; then
    git init -q llvm_android
    git -C llvm_android fetch -q --depth 1 https://android.googlesource.com/toolchain/llvm_android "$android_rev"
    git -C llvm_android checkout -q FETCH_HEAD
fi
if [[ ! -d llvm-project/.git ]]; then
    git init -q llvm-project
    git -C llvm-project fetch -q --depth 1 https://github.com/llvm/llvm-project "$llvm_rev"
    git -C llvm-project checkout -q FETCH_HEAD
    python3 - llvm_android/patches llvm-project "$svn" <<'PY'
import json, subprocess, sys
from pathlib import Path
patches, source, svn = Path(sys.argv[1]), Path(sys.argv[2]), int(sys.argv[3])
applied = []
for entry in json.loads((patches / "PATCHES.json").read_text()):
    if "android" not in entry.get("platforms", ["android"]):
        continue
    span = entry.get("version_range") or {}
    start, until = span.get("from"), span.get("until")
    if (start is not None and svn < start) or (until is not None and svn >= until):
        continue
    subprocess.run(["patch", "-p1", "--quiet", "-i", str((patches / entry["rel_patch_path"]).resolve())],
                   cwd=source, check=True)
    applied.append(entry["rel_patch_path"])
(source / ".t70-applied-patches").write_text("".join(p + "\n" for p in applied))
print(f"applied {len(applied)} patches")
PY
fi
# The host GCC 15 rejects parts of LLVM 19; build it with the host clang.
# libstdc++ 15 no longer pulls in <cstdint> through other headers, which
# LLVM 19 relied on: include it for every C++ file instead of editing the source.
cmake -G Ninja -S llvm-project/llvm -B build \
    -DCMAKE_C_COMPILER="${CC:-clang}" -DCMAKE_CXX_COMPILER="${CXX:-clang++}" \
    -DCMAKE_CXX_FLAGS="-include cstdint" \
    -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX="$prefix" \
    -DLLVM_ENABLE_PROJECTS="clang;lld" -DLLVM_TARGETS_TO_BUILD="AArch64;ARM;BPF;X86" \
    -DLLVM_ENABLE_ASSERTIONS=OFF -DLLVM_INCLUDE_TESTS=OFF -DLLVM_INCLUDE_BENCHMARKS=OFF \
    -DLLVM_INCLUDE_EXAMPLES=OFF -DLLVM_ENABLE_LIBXML2=OFF -DLLVM_ENABLE_ZSTD=OFF \
    -DLLVM_VERSION_PATCH=1 -DLLVM_VERSION_SUFFIX= \
    -DCLANG_VENDOR="Android (T70 source build, based on r$svn)" > cmake.log
ninja -C build install > ninja.log
echo "$prefix"
