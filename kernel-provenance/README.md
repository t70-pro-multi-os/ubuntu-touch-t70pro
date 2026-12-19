# How kernel sources without a GPL release were recovered

The kernel build itself takes everything from the Kleaf workspace
(t70pro-kleaf-manifest). These folders keep how some of those sources were
made, so the work can be checked or redone; none of it is read by a build.
Stock binaries (modules, device tree blobs) are not here: the scripts read
them from the stock V1.08 firmware. On the builder the files taken from it
(the stock dtb.0 and dtbo.0 with their decompiled forms, the dlkm images'
etc/) are in `~/out/t70pro-stock` (`T70_STOCK`), pinned by `stock.sha256`:
`cd ~/out/t70pro-stock && sha256sum -c <this dir>/stock.sha256`.

- `panel/`: the MIPI panel driver `panel-along_cyx_cv101wu_lh1038b`, which
  has no source release, rebuilt from the stock module until the rebuilt
  module is byte-identical (EXTRACTED.md has the evidence; `tools/` decodes the
  relocatable object and its data, `probe/` checks structure layouts against
  the GKI headers). The result is
  kernel_device_modules-6.12 drivers/gpu/drm/panel/panel-along_cyx_cv101wu_lh1038b.c.
- `dts/`: the T70 Pro device trees on MediaTek's onn 11 Core release, compared
  with the stock dtb.0 and dtbo.0 (`compare.py`). The result is in
  kernel_device_modules-6.12 arch/arm64/boot/dts/mediatek (t70pro.dts and the
  t70pro dtsi files).
- `stock-modules/`: matching the stock vendor modules to public sources by
  their symbols (`match.py`, `symmatch.py`, the module-sources.json result) and
  decompiling MediaTek device trees (`dtc-mtk.sh`).
