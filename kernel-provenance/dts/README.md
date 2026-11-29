# Teclast T70 Pro device tree sources

Device tree source for the Teclast T70 Pro (MediaTek MT6789 / MT8781, board
`tb8781p1_64`, Android 16, GKI 6.12.38), built on MediaTek's public BSP from
the onn 11" Core GPL release (`kernel_device_modules-6.12`).  It compiles to
the same trees as the stock firmware:

| tree | stock blob | built from | result |
|---|---|---|---|
| SoC base | `dtb.0` (vendor_boot DT table) | onn `mt6789.dts` + 2 patches + battery files | **byte-identical** |
| board overlay | `dtbo.0` (dtbo.img) | `overlay/t70pro.dts` (+ cust.dtsi, touch, camera) | **0 real differences**; byte-identical except the place of one name in the strings block (see below) |

## Files

```
build.sh                  build everything into out/
compare.py                prove equivalence with the stock blobs
base/
  0001-mt6789-mediatek-baseline.patch   onn mt6789 -> MediaTek baseline Teclast used (no T70 content)
  0002-mt6789-t70pro-board.patch        T70 Pro board changes in the SoC tree
  mediatek/bat_setting/t70pro/          T70 Pro battery data (new files, used by 0002)
    mt6789_battery_prop.dtsi
    mt6789_battery_table.dtsi
    mt6789_battery_prop_dim2_ext.dtsi
overlay/
  t70pro.dts                            board overlay, written after tb8781p1_64.dts
  t70pro/cust.dtsi                      the DrvGen part (GPIO table, EINTs, SIM EINTs, keypad)
  mediatek/cust_mt6789_touch_t70pro.dtsi    after cust_mt6789_touch_1080x2400.dtsi
  mediatek/cust_mt6789_camera_t70pro.dtsi   after cust_mt6789_camera.dtsi + _camera_v4l2.dtsi
out/                                    generated (build.sh)
  t70pro-mt6789.dtb        SoC base tree
  t70pro.dtbo              board overlay
  t70pro-mt6789.L.dtb      base tree compiled with dtc -L (only for compare.py)
  t70pro-merged.dtb        base + overlay applied with fdtoverlay (applies cleanly)
  base-src/                the patched mt6789.dts and mt6366_mt6789.dtsi (read the full T70 SoC source here)
  compare/                 normalized `dtc -s` decompiles of mine and stock
```

## Build and check

```sh
./build.sh          # out/t70pro-mt6789.dtb, out/t70pro.dtbo, out/t70pro-merged.dtb
./compare.py        # runs build.sh, then compares; exit 0 = equivalent
```

Inputs (read only): `KERNEL` (default `~/t70pro-kernel`, dt-bindings),
`MODULES` (default `~/mtk-src/onn-kernel_device_modules-6.12`), `STOCK_DTS`
(default `~/t70-stock/dts`, only for compare.py).  cpp/dtc flags are the
kernel's dtbs rule (as in `~/t70-stock/dtc-mtk.sh`): `cpp -nostdinc -undef
-D__DTS__ -x assembler-with-cpp` with the onn and kernel include paths, then
`dtc -@`.  build.sh copies the two onn files the patches touch into
`out/base-src`, applies the patches there and compiles; the onn tree is not
modified.

To put it into the onn kernel tree instead: `patch -p1 < base/0001-*.patch`,
`patch -p1 < base/0002-*.patch`, copy `base/mediatek/bat_setting/t70pro/` to
`arch/arm64/boot/dts/mediatek/bat_setting/t70pro/`, `overlay/t70pro.dts` and
`overlay/mediatek/*` to `arch/arm64/boot/dts/mediatek/`, and
`overlay/t70pro/cust.dtsi` to wherever the build looks for
`<t70pro/cust.dtsi>` (DrvGen's output directory in a MediaTek build).

## Comparison result

`compare.py` output (2026-11-27):

```
== base: out/t70pro-mt6789.dtb vs ~/t70-stock/dts/dtb.0
   mine : 902 nodes, 4739 properties, 191988 bytes
   stock: 902 nodes, 4739 properties, 191988 bytes
   phandle cells compared by target path: 1466
   1. real differences: 0
      order-only differences (not counted): 0
   2. dtc -s diff lines after phandle renumbering: 0  (7446 lines each)
   3. byte-identical: yes
== overlay: out/t70pro.dtbo vs ~/t70-stock/dts/dtbo.0
   mine : 349 nodes, 935 properties, 43172 bytes
   stock: 349 nodes, 935 properties, 43172 bytes
   phandle cells compared by target path: 85
   1. real differences: 0
      order-only differences (not counted): 0
   2. dtc -s diff lines after phandle renumbering: 0  (1983 lines each)
   3. byte-identical: no
      byte-identical with both strings blocks in dtc layout: yes
      the only difference is where the strings block holds ['himax,stylus-func']
TOTAL: 0 real differences / dtc -s diff lines
```

How compare.py works:

- **Which cells are phandles** is not guessed.  An overlay carries
  `__local_fixups__`; for the base tree build.sh compiles the same source a
  second time with `dtc -L`, which adds `__local_fixups__`.  Those are exactly
  the `&label` references dtc resolved.  The stock cell at such a position must
  be a phandle of the node with the same path.
- **Check 1 (structural)**: both blobs are parsed; every node, property and
  value is compared, phandle cells by target node path, all other bytes
  exactly; `__fixups__` as label -> set of `path:property:offset`;
  `phandle` properties by presence.  Node/property order is reported apart.
- **Check 2 (`dtc -s`)**: phandles in both blobs are renumbered by the same
  rule (from the target path), both are decompiled with `dtc -s`, and the text
  is diffed.  The files are in `out/compare/`.
- **Check 3 (bytes)**: raw identity, and identity after rebuilding both
  strings blocks the way dtc lays them out.

The one byte-level difference in the overlay: `dtbo.0` was taken from a
dtbo.img in which `himax,stylus-func = <1>` (pen on) had been added to
`himax_ts@48`.  The original stock dtbo has no such property: in `dtbo.0` it
is the first property of its node and its name is the last entry of the
strings block, which is what libfdt's `fdt_setprop` does when it adds a new
property to an existing blob.  dtc instead stores the name at first use.  The
source keeps the property (first in the node, as intended) so the tree is
identical; only the strings block order differs, and compare.py shows that
reordering it makes the blobs identical.  Cross-check: the older
`~/teclast-t70pro/analysis/stock-fdt/effective.dtb` (stock base + stock
overlay) equals `out/t70pro-merged.dtb` except for exactly this one property.

A negative test was run: pointing one `pinctrl-0` of `&mtkfb` at the wrong
pin state gives 1 real difference and 2 `dtc -s` diff lines, so the
phandle-by-path comparison does catch wrong references.

## SoC base tree: the onn-vs-stock difference

Compiling onn's `mt6789.dts` unchanged and diffing its `dtc -s` output with
the stock `dtb.0` (phandle lines dropped) gives 463 differing lines.
compare.py reduces that to 230 real items (properties/nodes).  Classified:

| # | class | what | in |
|---|---|---|---|
| 96 | MediaTek snapshot drift | `pe5`: 48 properties named with `_` (stock) instead of `-` (onn), same values; stock ships no PE5 module | 0001 |
| 2 | MediaTek snapshot drift | `pd-adapter`: `force-cv` (the name `mtk_pd_adapter.c` and the stock module read) instead of onn's stale `force_cv` | 0001 |
| 1 | MediaTek snapshot drift | `clkbuf-ctrl`: `pmic-supply = <&mt6366_clkbuf>` instead of `<&pmic>` (as in the Xiaomi mt6789 snapshot) | 0001 |
| 2 | onn's own edit, undone | `mtk-leds/backlight`: max-brightness 255, no min-brightness (MediaTek default) | 0001 |
| 1 | onn's own edit, undone | `accdet`: `headset-eint-level-pol = <8>` (default in onn's own mt6366.dtsi) | 0001 |
| 2 | onn's own edit, undone | `mtk-gauge`: no battery-ID ADC channel (`<&auxadc 1>`, `"pmic_battery_id"`) | 0001 |
| 1 | onn's own edit, undone | `extcon_usb`: `mediatek,bypss-typec-sink = <1>` | 0001 |
| 1 | onn's own edit, undone | `mtk-ctd`: `bc12-sel-port0 = <MTK_CTD_BY_SUBPMIC>` | 0001 |
| 5 | onn's own edit, undone | `i2c7`: onn's `i2c_lcd_bias@3e` client and its bus properties | 0001 |
| 1 | T70 board | bootargs `log_buf_len=2M` | 0002 |
| 66 | T70 board | battery: `bat_setting/t70pro` (3-column, 100-point, 6-temperature profile; 2-D tables) and `charger = <&sc8989x_chg>` in `mtk-gauge` | 0002 + files |
| 7 | T70 board | i2c6: SouthChip SC89890H charger (`sc8989x_chg`, `usb_otg_vbus`) and Hynetek HUSB311 Type-C/PD (`husb311`) instead of MediaTek's `gate_ic@11` | 0002 |
| 9 | T70 board | `clock-frequency = <400000>` on all I2C buses (i2c7 already had it in onn) | 0002 |
| 8 | T70 board | nodes the overlay targets: `flashlights_cp2155`, `gpio-leds` (`leds`), `tkcore` (TrustKernel TEE), `otg_iddig` (node + label each) | 0002 |
| 26 | T70 board | charger wiring and tuning: `lk-charger`, `pe` disabled, `pdc`, `charger` (CVs, currents, no min/max-charge-temp values), `bc12-psy-port0`, `charger` links in extcon_usb and battery-manager | 0002 |
| 1 | T70 board | `rt5133@18` disabled (cameras use GPIO LDOs) | 0002 |
| 1 | T70 board | mt6366keys `home` key code 744 (0x2e8) | 0002 |

"Snapshot drift" and "onn's own edit" are both differences of the onn BSP,
not of the T70; they are split by evidence: for the onn edits the stock value
is MediaTek's default as found in onn's own `mt6366.dtsi` and/or in a second
public MediaTek snapshot (Xiaomi `mi-MTK_kernel_device_modules`, mt6789.dts),
while onn's value is unique to onn.  The patched result keeps onn's file
layout, so the property and node order (and so all phandle numbers) come out
exactly as in stock.

## Board overlay: fragment map

The order of `&label { }` blocks fixes the `fragment@N` numbers and the
phandle numbers, so it follows the stock blob exactly.

| fragment | target | source |
|---|---|---|
| 0-7 | chosen, reserved_memory (tkcore shared memory), mtkheap_region_svp/wfd, mtee_svp (MTEE, SVP), android, mtk_leds (PWM backlight), odm (along_hwinfo, led0, MH248 hall) | t70pro.dts |
| 8, 13-17 | mtkfb pins, mtkfb, dispsys_config, dsi0 (panel `cyx,cv101wu_lh1038b`), GPS pins, gps | t70pro.dts (as tb8781p1_64.dts, new panel1) |
| 9-12, 18-21 | charger, extcon_usb, mtk_gauge, mtk_ctd, accdet, pdc, pe2, disp_aal0 | t70pro.dts |
| 22-24 | i2c0 (himax_ts@48 with pen), spi0 (focaltech), ctp pins | mediatek/cust_mt6789_touch_t70pro.dtsi |
| 25-31 | pe, pe2, pe45 off; odm gpio-leds (RGB LED); i2c5 it6151_edp; i2c1 two aw882xx; sound | t70pro.dts |
| 32-42 | camera pins, kd_camera_hw1, i2c2/i2c4/i2c8 sensors and EEPROMs, thermal zones, lm3643 + v4l2 flash ports, camera AF, cp2155 flash | mediatek/cust_mt6789_camera_t70pro.dtsi |
| 43-51 | gpio_usage_mapping, gpio (`gpio_init_default`), EINTs (rt5133_eint, smart_pa, touch, dsi_te), md1 SIM hot-plug EINTs, keypad | t70pro/cust.dtsi |

## What had no counterpart in the onn sources

These are written as source (labels, macros, MediaTek's file layouts), but
their values could only come from the stock blobs:

- `overlay/t70pro/cust.dtsi`: DrvGen output.  The T70's `.dws` is not
  public; `gpio_init_default` (203 pins x 7 cells), the SIM GPIO mapping, the
  EINT and keypad values are the stock ones (EINT trigger types written with
  the irq.h macros).
- `base/mediatek/bat_setting/t70pro/*`: the T70 battery profile and tables,
  in the layout of MediaTek's `bat_setting/mt6789_battery_*.dtsi`.
- The SC89890H and HUSB311 nodes in 0002 (vendor driver bindings, no
  binding in the onn tree; written in the style of onn's `tcpc_config.dtsi`).
- Teclast-only overlay nodes: `along_hwinfo`, `hall_para`, `led@0`, panel1,
  `it6151_edp`, the aw882xx amplifiers, `tkcore`, gpio-leds, cp2155 flash,
  and the camera sensor list / GPIO LDO pins.

Nothing was taken over as a raw decompile: every value is in normal dts form,
pinmux values use `PINMUX_GPIOn__FUNC_*` from `mt6789-pinfunc.h`, and
references use labels recovered from `__symbols__`.

## Notes and open points

- The split of the 230 base items into "MediaTek drift" and "onn's own edit"
  is an inference (from onn's own dtsi defaults, the Xiaomi snapshot, and what
  the stock modules read); either way none of it is T70-specific.  The
  dropped `min-charge-temp`/`max-charge-temp` values are put in the board
  patch; they could also be an older MediaTek snapshot.
- Kept as in stock although they look like vendor slips: `charger`
  `max-charger-voltage = <1200000>` in the base (the overlay sets 10.5 V),
  `vbus-voltage;`/`vbus-current;` as empty booleans in `&extcon_usb`,
  `gpio-controller` on `husb311`, the HUSB311 `pd,id-vdo-data` with Richtek's
  vendor ID, `camera_af_hw_node` naming RT5133 supplies while rt5133 is
  disabled, and spi0's gt9896s pinctrl names around a focaltech client.
- The file split (touch/camera dtsi, cust.dtsi) and the comments are mine; the
  binary only fixes the order of blocks and properties, not Teclast's files.
- Column meanings of `gpio_init_default` are not documented in the kernel
  (no kernel driver parses it); values are copied as is.
