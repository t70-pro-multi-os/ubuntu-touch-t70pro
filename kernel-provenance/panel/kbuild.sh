#!/usr/bin/env bash
# Build an out-of-tree kbuild directory against the configured T70 GKI tree.
# usage: kbuild.sh <dir> [targets...]
set -euo pipefail
dir=$(readlink -f "$1"); shift
extra=()
# Module.symvers lines for the vendor mtk_panel_ext exports (made by check.sh)
[ -f "$dir/mtk_panel_ext.symvers" ] && extra=("KBUILD_EXTRA_SYMBOLS=$dir/mtk_panel_ext.symvers")
aosp=~/teclast-t70pro-ubuntu-touch/build-tools
# CONFIG_MODULE_SIG_PROTECT= : with the protected-module list enabled, the
# Android modpost rewrites $O/.vmlinux.protected-exports.c from the modules it
# sees, i.e. an empty list for an M= build, which changes the next vmlinux
# link of ~/t70pro-kernel-out.  Clearing the make variable only drops
# modpost's -p option; C compilation (autoconf.h) is unaffected.
exec make -C ~/t70pro-kernel O=$HOME/t70pro-kernel-out ARCH=arm64 \
    "LLVM=$aosp/clang-r536225/bin/" "HOSTCC=$aosp/host-clang" \
    KBUILD_MODPOST_WARN=1 CONFIG_MODULE_SIG_PROTECT= "${extra[@]}" M="$dir" "$@"
