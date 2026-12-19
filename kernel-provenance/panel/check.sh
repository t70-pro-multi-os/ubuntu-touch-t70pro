#!/usr/bin/env bash
# Rebuild the reconstructed driver out of tree and compare it with the stock
# module.  Output: build/compare.txt, build/{stock,rebuilt}.dis
set -euo pipefail
cd "$(dirname "$0")"
. ../../host/paths.sh
B=$T70_TOOLCHAINS/clang-r536225/bin
K=build/panel-along_cyx_cv101wu_lh1038b.ko
S=stock/panel-along_cyx_cv101wu_lh1038b.ko
# CRCs of the mtk_panel_ext exports, taken from the stock module's
# __versions, so modpost resolves them and records depends=mtk_panel_ext
python3 tools/versions.py "$S" --symvers mtk_panel_ext find_panel_ctx \
    mtk_panel_detach mtk_panel_ext_create mtk_panel_remove \
    mtk_panel_tch_handle_reg > build/mtk_panel_ext.symvers
./kbuild.sh build modules
python3 tools/compare.py "$S" "$K" | tee build/compare.txt
if diff <(python3 tools/versions.py "$S") <(python3 tools/versions.py "$K") > build/versions.diff; then
    echo "modversions (__versions CRCs of all 40 imports): identical" | tee -a build/compare.txt
else
    echo "modversions differ, see build/versions.diff" | tee -a build/compare.txt
fi
for x in stock:$S rebuilt:$K; do
    $B/llvm-objdump -dr --no-show-raw-insn "${x#*:}" | sed 1,3d > "build/${x%%:*}.dis"
done
if diff -u build/stock.dis build/rebuilt.dis > build/disasm.diff; then
    echo "objdump -dr of all code sections: identical" | tee -a build/compare.txt
else
    echo "objdump -dr differs, see build/disasm.diff" | tee -a build/compare.txt
fi
