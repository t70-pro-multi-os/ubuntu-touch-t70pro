#!/usr/bin/env bash
# Compile a MediaTek dts of kernel_device_modules-6.12 the way the kernel's
# dtbs rule does: cpp with the kernel's and the device modules' includes, then
# dtc with symbols (-@) for overlays.  dtc-mtk.sh <dts> <out.dtb>
set -euo pipefail
K=${KERNEL:-$HOME/t70pro-kernel}; M=${MODULES:-$HOME/mtk-src/onn-kernel_device_modules-6.12}
src="$1" out="$2"
cpp -nostdinc -undef -D__DTS__ -x assembler-with-cpp \
    -I "$(dirname "$src")" -I "$M/arch/arm64/boot/dts" -I "$M/arch/arm64/boot/dts/mediatek" \
    -I "$M/include" -I "$K/include" -I "$K/scripts/dtc/include-prefixes" -I "$K/arch/arm64/boot/dts" \
    "$src" -o "$out.pre"
dtc -q -@ -I dts -O dtb -o "$out" "$out.pre"
rm -f "$out.pre"
