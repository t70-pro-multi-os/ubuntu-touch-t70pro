#!/usr/bin/env bash
# Build the Teclast T70 Pro device trees from source.
#
#   out/t70pro-mt6789.dtb    SoC base tree   (stock: vendor_boot DT table entry 0)
#   out/t70pro.dtbo          board overlay   (stock: dtbo.img entry 0)
#   out/t70pro-mt6789.L.dtb  base tree again with dtc -L (__local_fixups__);
#                            only compare.py uses it, to know which cells are phandles
#   out/t70pro-merged.dtb    base + overlay applied with fdtoverlay (sanity check)
#
# The base tree is onn's mt6789.dts with base/*.patch applied (copied to
# out/base-src first; the onn tree is not modified).  cpp/dtc flags are those of
# the kernel's dtbs rule, as in ../stock-modules/dtc-mtk.sh.
#
# Environment: KERNEL (android16-6.12 tree, for dt-bindings), MODULES (onn
# kernel_device_modules-6.12).
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
K=${KERNEL:-$HOME/t70pro-kernel}
M=${MODULES:-$HOME/mtk-src/onn-kernel_device_modules-6.12}
OUT=$HERE/out
rm -rf "$OUT"
mkdir -p "$OUT"

# cpp <src> <out.pre> <extra -I dirs...>: dirname(src) first, then the extra
# dirs, then the onn and kernel include paths.
pre() {
	local src=$1 pre=$2
	shift 2
	local inc=(-I "$(dirname "$src")")
	for d in "$@"; do inc+=(-I "$d"); done
	inc+=(-I "$M/arch/arm64/boot/dts" -I "$M/arch/arm64/boot/dts/mediatek" -I "$M/include"
	      -I "$K/include" -I "$K/scripts/dtc/include-prefixes" -I "$K/arch/arm64/boot/dts")
	cpp -nostdinc -undef -D__DTS__ -x assembler-with-cpp "${inc[@]}" "$src" -o "$pre"
}

# --- SoC base tree: onn mt6789.dts + patches --------------------------------
B=$OUT/base-src
for p in "$HERE"/base/0*.patch; do
	for f in $(sed -n 's#^+++ b/##p' "$p"); do
		[ -e "$B/$f" ] || { mkdir -p "$(dirname "$B/$f")"; cp "$M/$f" "$B/$f"; }
	done
	patch -d "$B" -p1 -s --no-backup-if-mismatch < "$p"
done
D=$B/arch/arm64/boot/dts
pre "$D/mediatek/mt6789.dts" "$OUT/base.pre" "$D" "$HERE/base"
dtc -q -@ -I dts -O dtb -o "$OUT/t70pro-mt6789.dtb" "$OUT/base.pre"
dtc -q -@ -L -I dts -O dtb -o "$OUT/t70pro-mt6789.L.dtb" "$OUT/base.pre"

# --- board overlay ----------------------------------------------------------
pre "$HERE/overlay/t70pro.dts" "$OUT/overlay.pre"
dtc -q -@ -I dts -O dtb -o "$OUT/t70pro.dtbo" "$OUT/overlay.pre"

# --- the overlay must apply to the base -------------------------------------
fdtoverlay -i "$OUT/t70pro-mt6789.dtb" -o "$OUT/t70pro-merged.dtb" "$OUT/t70pro.dtbo"

rm -f "$OUT"/*.pre
ls -l "$OUT"/*.dtb "$OUT"/*.dtbo
