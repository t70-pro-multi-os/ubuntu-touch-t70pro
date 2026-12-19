# panel-along_cyx_cv101wu_lh1038b: values taken from the stock binary

Input: `panel-along_cyx_cv101wu_lh1038b.ko` of the stock V1.08 vendor_boot's first stage modules
(copied unchanged to `stock/`; arm64 ELF relocatable, 98936 bytes,
built with the same clang as the T70 kernel: "Android (12833971 ...) clang 19.0.1 b3a530ec").

Locations are given as `section+offset` (file is relocatable, so section
offsets are the addresses `llvm-objdump -dr` prints). Function-relative
evidence is `function @ .text+addr`. Struct field offsets were taken from
DWARF of a probe object built with the same GKI headers (`~/t70pro-kernel`,
configured in `~/t70pro-kernel-out`) and the onn
`kernel_device_modules-6.12` headers (`probe/`, `tools/extract.sh`); the
probe confirms sizeof(mtk_panel_params)=0x10918, sizeof(mtk_panel_funcs)=0x200,
sizeof(drm_display_mode)=0x78, sizeof(drm_panel)=0x78,
sizeof(delayed_work)=0x68, sizeof(mipi_dsi_driver)=0xc8,
sizeof(of_device_id)=0xc8, all equal to the stock object sizes.
Data objects were decoded with relocations applied (`tools/extract.py`,
output in `build/extracted-data.txt`).

Final cross-check: the rebuilt module is byte-identical to the stock one in
every code and data section and in every relocation (see `build/compare.txt`),
so each line below is also confirmed by recompilation.

## 1. Module metadata (`.modinfo`)

| value | location |
|---|---|
| `author=shaohua deng <shaohua.deng@mediatek.com>` | .modinfo+0x0f |
| `description=JDI NT36672E VDO 120HZ AMOLED Panel Driver` | .modinfo+0x3f |
| `license=GPL v2` | .modinfo+0x76 |
| `name=panel_along_cyx_cv101wu_lh1038b` | .modinfo+0x85 |
| `depends=mtk_panel_ext` (only the 5 mtk_panel_ext symbols are imported from a vendor module) | .modinfo+0xaa |
| `alias=of:N*T*Ccyx,cv101wu_lh1038b`, `...C*` | .modinfo+0xc0, +0xe2 |
| `built_with=DDK` (added by the Bazel DDK rule, not by the source) | .modinfo+0x00 |
| `vermagic=6.12.38-android16-5-maybe-dirty-4k ...` (build environment) | .modinfo+0x106 |

## 2. Driver registration

| item | value | location |
|---|---|---|
| `jdi_driver.driver.name` | "panel-along_cyx_cv101wu_lh1038b" | .data+0x00 -> .rodata.str1.1+0xb3 |
| `jdi_driver.driver.owner` | THIS_MODULE | .data+0x10 |
| `jdi_driver.driver.of_match_table` | jdi_of_match | .data+0x28 |
| `jdi_driver.probe` / `.remove` | jdi_probe / jdi_remove | .data+0xb0 / +0xb8 |
| of_match[0].compatible | "cyx,cv101wu_lh1038b" (name, type, data empty) | .rodata+0x40 (entry at .rodata+0x0) |
| of_match[1] | all-zero sentinel | .rodata+0xc8 |
| registration | `module_mipi_dsi_driver`: init_module calls mipi_dsi_driver_register_full(&jdi_driver, THIS_MODULE), cleanup_module calls mipi_dsi_driver_unregister | .init.text+0x4, .exit.text+0x4 |

## 3. drm_panel_funcs `jdi_drm_funcs` (.rodata+0x190, const)

| field | value | location |
|---|---|---|
| prepare | jdi_prepare (.text+0x608) | .rodata+0x190 |
| enable | jdi_enable (.text+0x6d4) | .rodata+0x198 |
| disable | jdi_disable (.text+0x778) | .rodata+0x1a0 |
| unprepare | jdi_unprepare (.text+0x83c) | .rodata+0x1a8 |
| get_modes | jdi_get_modes (.text+0x8bc) | .rodata+0x1b0 |
| get_orientation, get_timings, debugfs_init | NULL | .rodata+0x1b8..0x1cf |

## 4. Display timing: `default_mode` (.rodata+0x1d0, const struct drm_display_mode)

Only one mode exists (.rodata ends at 0x248 = 0x1d0 + 0x78).

| field | value | derived | location |
|---|---|---|---|
| clock | 232464 kHz | 2320 x 1670 x 60 / 1000 | .rodata+0x1d0 |
| hdisplay | 2240 | | .rodata+0x1d4 |
| hsync_start | 2280 | HFP 40 | .rodata+0x1d6 |
| hsync_end | 2288 | HSA 8 | .rodata+0x1d8 |
| htotal | 2320 | HBP 32 | .rodata+0x1da |
| hskew | 0 | | .rodata+0x1dc |
| vdisplay | 1400 | | .rodata+0x1de |
| vsync_start | 1630 | VFP 230 | .rodata+0x1e0 |
| vsync_end | 1638 | VSA 8 | .rodata+0x1e2 |
| vtotal | 1670 | VBP 32 | .rodata+0x1e4 |
| vscan, flags, crtc_*, width_mm, height_mm, type, name | 0 | | .rodata+0x1e6..0x247 |

Refresh: 232464000 / (2320 x 1670) = 60.000 Hz exactly.

## 5. `jdi_get_modes` (.text+0x8bc)

| value | evidence |
|---|---|
| duplicates `default_mode` only | .text+0x8d4 (`.rodata+0x1d0`), drm_mode_duplicate @ +0x8dc |
| `mode->type = 0x48` = DRM_MODE_TYPE_DRIVER \| DRM_MODE_TYPE_PREFERRED | .text+0x8ec/0x8f8 (`strb w8,[x20,#0x3e]`) |
| `connector->display_info.width_mm = 302` | .text+0x900 (`mov x8,#0x12e`), store @ +0x914 to connector+0xd8 |
| `connector->display_info.height_mm = 188` | .text+0x90c (`movk x8,#0xbc,lsl #32`), same 64-bit store (connector+0xdc) |
| `connector->display_info.bpc = 11` | .text+0x904 (`mov w9,#0xb`), store @ +0x910 to connector+0xe0 |
| returns 1 | .text+0x908 |
| failure: `dev_info(connector->dev->dev, "failed to add mode %ux%ux@%u\n", 2240, 1400, drm_mode_vrefresh(&default_mode))`, returns -ENOMEM (-12) | .text+0x928..0x958 (constants 0x8c0/0x578 folded in), string .rodata.str1.1+0x370 |

## 6. MIPI DSI link (jdi_probe)

| field | value | evidence |
|---|---|---|
| dsi->lanes | 4 | .text+0x1a8/0x1b0: 64-bit store of 4 to dsi+0x3b4 (lanes), which also writes format=0 at dsi+0x3b8 |
| dsi->format | MIPI_DSI_FMT_RGB888 (0) | same store |
| dsi->mode_flags | 5 = MIPI_DSI_MODE_VIDEO \| MIPI_DSI_MODE_VIDEO_SYNC_PULSE (no BURST, no LPM, no EOT/clock flags) | .text+0x1b4, store @ +0x1cc to dsi+0x3c0 |
| channel, hs_rate, lp_rate, dsc | not written by this driver (channel comes from the DT `reg` via the DSI core) | no stores |

## 7. `ext_params` (.data+0x2c8, struct mtk_panel_params, 0x10918 bytes, not const)

All 67864 bytes were walked field by field; exactly 6 leaves are non-zero
and no padding byte is non-zero.

| field (offset in struct) | value | location |
|---|---|---|
| pll_clk (+0x004) | 733 | .data+0x2cc |
| data_rate (+0x008) | 1466 (Mbps/lane, = 2 x pll_clk) | .data+0x2d0 |
| lcm_esd_check_table[0].cmd (+0xa50) | 0x0A | .data+0xd18 |
| lcm_esd_check_table[0].count (+0xa51) | 1 | .data+0xd19 |
| lcm_esd_check_table[0].para_list[0] (+0xa52) | 0x9C | .data+0xd1a |
| lcm_degree (+0xd20) | 270 | .data+0xfe8 |

Fields that are therefore zero (behaviourally relevant): cust_esd_check = 0
and esd_check_enable = 0 (ESD check off; the table above is never used),
ssc_enable = 0, ssc_range = 0, lane_swap_en = 0, is_cphy = 0, output_mode = 0
(single port, no DSC), dsc_params all 0, physical_width_um /
physical_height_um = 0, vfp_low_power = 0, dyn (MIPI hopping) all 0,
dyn_fps (switch_en, cmd tables) all 0, lfr_enable = 0, phy_timcon all 0
(driver computes D-PHY timings from data_rate), corner pattern / round
corner unset, lp_perline_en = 0, wait_sof_before_dec_vfp = 0, all
callbacks/pointers NULL (no relocations inside .data+0x2c8..0x10bdf).

## 8. `ext_funcs` (.data+0xc8, struct mtk_panel_funcs, 0x200 bytes)

| field | value | location |
|---|---|---|
| reset | panel_ext_reset (.text+0xed4) | .data+0x100 (struct +0x38) |
| ata_check | panel_ata_check (.text+0xf48) | .data+0x108 (struct +0x40) |
| everything else (set_backlight_cmdq, ext_param_set/get, mode_switch, panel_init/deinit, ...) | NULL | no other relocations in .data+0xc8..0x2c7 |

`panel_ata_check` (.text+0xf48): `mov w0,#1; ret` -> returns 1.

`panel_ext_reset(panel, on)` (.text+0xed4): pr_info("%s\n", "panel_ext_reset")
(.rodata.str1.1+0x3fd/+0x147), then lcm_gpio_set(ctx->reset_gpio, on)
(reset_gpio = panel+0xc0 = ctx+0xc8, .text+0xf00), returns 0.

## 9. Driver context `struct jdi` (devm_kzalloc size 0x150)

Offsets from the code (`ctx` = panel - 8, `panel` = ctx + 8):

| offset | field | evidence |
|---|---|---|
| 0x000 | struct device *dev | jdi_probe .text+0x1a4 (`str x21,[x0]`), jdi_dcs_write .text+0x24 |
| 0x008 | struct drm_panel panel (0x78) | drm_panel_init(x20+8) .text+0x3a4 |
| 0x080 | struct backlight_device *backlight | .text+0x458, jdi_enable .text+0x710 (panel+0x78) |
| 0x088 | gpio "bl_power" | .text+0x248 |
| 0x090 | gpio "edp_en" | .text+0x270 |
| 0x098 | gpio "edp_rst" | .text+0x298 |
| 0x0a0 | gpio "vdd33" | .text+0x2c0 |
| 0x0a8 | gpio "vdd18" | .text+0x2e8 |
| 0x0b0 | gpio "vdd12" | .text+0x310 |
| 0x0b8 | gpio "avdd" | .text+0x338 |
| 0x0c0 | gpio "avee" | .text+0x360 |
| 0x0c8 | gpio "reset" | .text+0x388 |
| 0x0d0 | bool prepared | strh 0x101 @ .text+0x3b0; jdi_prepare panel+0xc8 |
| 0x0d1 | bool enabled | same strh; jdi_enable panel+0xc9 |
| 0x0d8 | struct workqueue_struct *power_wq | .text+0x4a0 (`stp x0,x8,[x20,#0xd8]`) |
| 0x0e0 | struct delayed_work power_work (0x68) | INIT_DELAYED_WORK .text+0x490..0x4c8 |
| 0x148 | unsigned int gate_ic | .text+0x1dc |
| 0x14c | int error | jdi_dcs_write .text+0x4/+0x80; prepare/unprepare `str wzr,[x19,#0x144]` |

`allocation`: devm_kmalloc(dev, 0x150, 0xdc0 = GFP_KERNEL | __GFP_ZERO) at .text+0x184..0x190.

## 10. Probe logic `jdi_probe` (.text+0xf8)

1. pr_info("%s+ panel-along_cyx_cv101wu_lh1038b\n", "jdi_probe") - .text+0x118..0x134 (strings +0x26d, +0x2e3).
2. "Current LCM" check (DT graph only; no bootargs, no lcm name string, no
   LK property is read - no such imports exist):
   `dsi_node = of_get_parent(dev->of_node)` (.text+0x13c);
   if dsi_node: `endpoint = of_graph_get_next_endpoint(dsi_node, NULL)` (+0x148);
   if endpoint: `remote_node = of_graph_get_remote_port_parent(endpoint)` (+0x154);
   NULL -> pr_info("No panel connected,skip probe lcm\n") (+0x15c, str +0x122) and return -ENODEV (-19, +0x168);
   else pr_info("device node name:%s\n", remote_node->name) (+0x578..0x588, str +0x84).
   If `remote_node != dev->of_node` (+0x174..0x17c): pr_info("%s+ skip probe due to not current lcm\n", "jdi_probe") (+0x428, str +0x1bf), return -ENODEV (+0x43c).
   In the stock DTBO the DSI `ports/port/endpoint` points at panel1@0
   (this panel); panel2@0 ("truly,td4330,cmd") would be skipped.
3. ctx = devm_kzalloc(dev, 0x150); NULL -> -ENOMEM (+0x1e4).
4. mipi_dsi_set_drvdata(dsi, ctx) (dsi+0xa0, +0x19c); ctx->dev = dev; DSI settings of section 6.
5. `of_property_read_u32(np, "gate-ic", &value)` (+0x1b8..0x1d0, str +0x0); ret < 0 -> value = 0 (+0x1ec), else ctx->gate_ic = value (+0x1dc). gate_ic is never used afterwards.
6. `of_parse_phandle(np, "backlight", 0)` = __of_parse_phandle_with_args(np, "backlight", NULL, 0, 0, &args) (+0x1f0..0x22c, str +0x2d9); if found:
   printk("panel-along_cyx_cv101wu_lh1038b backlight is not null probe\n") (no log level, +0x444, str +0x38e);
   ctx->backlight = of_find_backlight_by_node(np) (+0x454/0x458); NULL -> return -EPROBE_DEFER (-517, +0x460).
   (of_node_put is an inline no-op here: CONFIG_OF_DYNAMIC is off.)
   The stock panel node has no `backlight` property, so ctx->backlight stays NULL.
7. GPIOs, in this order, each `devm_gpiod_get_optional(dev, con_id, flags)`; on
   NULL or error only `pr_info("can't get panel ... gpio: %ld\n", PTR_ERR(gpio))`
   is printed and probe continues (the value is stored either way):

| # | con_id (str) | flags | ctx field | call | error message (str) | DTBO (panel1@0) |
|---|---|---|---|---|---|---|
| 1 | "bl_power" (+0x31d) | GPIOD_OUT_HIGH (7) | +0x88 | +0x240 | "can't get panel bl_power gpio" (+0x008) @ +0x4e8 | GPIO15 |
| 2 | "edp_en" (+0x316) | GPIOD_OUT_HIGH (7) | +0x90 | +0x268 | "can't get panel edp_en_gpio gpio" (+0x2ed) @ +0x4f8 | GPIO37 |
| 3 | "edp_rst" (+0x3ee) | GPIOD_ASIS (0) | +0x98 | +0x290 | "can't get panel edp_rst_gpio gpio" (+0x221) @ +0x508 | GPIO43 |
| 4 | "vdd33" (+0x0f0) | GPIOD_ASIS | +0xa0 | +0x2b8 | "can't get panel vdd33 gpio" (+0x294) @ +0x518 | GPIO49 |
| 5 | "vdd18" (+0x0fc) | GPIOD_ASIS | +0xa8 | +0x2e0 | "can't get panel vdd18 gpio" (+0x035) @ +0x528 | GPIO155 |
| 6 | "vdd12" (+0x0f6) | GPIOD_ASIS | +0xb0 | +0x308 | "can't get panel vdd12 gpio" (+0x326) @ +0x538 | GPIO36 |
| 7 | "avdd" (+0x3cb) | GPIOD_ASIS | +0xb8 | +0x330 | "can't get panel avdd gpio" (+0x24b) @ +0x548 | GPIO3 |
| 8 | "avee" (+0x349) | GPIOD_ASIS | +0xc0 | +0x358 | "can't get panel avee gpio" (+0x34e) @ +0x558 | GPIO153 |
| 9 | "reset" (+0x188) | GPIOD_ASIS | +0xc8 | +0x380 | "can't get panel reset gpio" (+0x18e) @ +0x568 | GPIO85 |

   (DTBO column: `~/out/t70pro-stock/dts/dtbo.0.dts` fragment@15 panel1@0, all
   flags 0 = active high.) So at probe bl_power and edp_en are driven high,
   the other lines keep the state LK left.
8. ctx->prepared = ctx->enabled = true (strh 0x101 @ +0x3b0; panel assumed lit by LK).
9. drm_panel_init(&ctx->panel, dev, &jdi_drm_funcs, DRM_MODE_CONNECTOR_DSI = 16) (+0x39c..0x3b4); drm_panel_add (+0x3bc).
10. ret = mipi_dsi_attach(dsi) (+0x3c4); ret < 0 -> drm_panel_remove(&ctx->panel) (+0x3d0), continue.
11. mtk_panel_tch_handle_reg(&ctx->panel) (+0x3d8).
12. ret = mtk_panel_ext_create(dev, &ext_params (.data+0x2c8), &ext_funcs (.data+0xc8), &ctx->panel) (+0x3dc..0x3f4); ret < 0 -> return ret (+0x3f8).
13. ctx->power_wq = alloc_workqueue("%s", 0x6000a, 1, "jdi-workqueue") (+0x468..0x48c, strs +0x157/+0xd3);
    0x6000a = WQ_UNBOUND | WQ_MEM_RECLAIM | __WQ_ORDERED | __WQ_LEGACY = `create_singlethread_workqueue("jdi-workqueue")`.
14. INIT_DELAYED_WORK(&ctx->power_work, jdi_power_delay_work) (+0x490..0x4c8: data = WORK_DATA_INIT 0xfffffffe00000, entry list, func, init_timer_key(&timer, delayed_work_timer_fn, TIMER_IRQSAFE 0x200000, NULL, NULL)).
15. pr_info("%s- panel-along_cyx_cv101wu_lh1038b\n", "jdi_probe") (+0x4cc, str +0x1ee); return ret (from mtk_panel_ext_create).

## 11. `jdi_remove` (.text+0x598)

ctx = mipi_dsi_get_drvdata(dsi) (+0x5ac); ext_ctx = find_panel_ctx(&ctx->panel)
(+0x5b8); if (ctx->power_wq) destroy_workqueue(ctx->power_wq) (+0x5bc..0x5cc);
mipi_dsi_detach(dsi) (+0x5d4); drm_panel_remove(&ctx->panel) (+0x5dc);
mtk_panel_detach(ext_ctx) (+0x5e4); mtk_panel_remove(ext_ctx) (+0x5ec).
The delayed work is not cancelled here.

## 12. GPIO helper `lcm_gpio_set` (inlined everywhere)

`if (gpio) { pr_info("%s,level=%d\n", "lcm_gpio_set", level); gpiod_direction_output(gpio, level); }`
- NULL test only (`cbnz`, no IS_ERR test), e.g. .text+0xb4..0xec,
strings .rodata.str1.1+0x3df / +0x115. 18 inlined copies: jdi_power_delay_work, jdi_prepare, panel_ext_reset and 15 in lcm_power_ctrl (see build/strings.txt).

## 13. Power sequence `lcm_power_ctrl(ctx, enable)` (.text+0x960, local, 0x50c bytes)

Entry: pr_info("%s enable=%d\n", "lcm_power_ctrl", enable) (+0x978..0x98c, str +0x58).

Delay encoding: `__const_udelay(x)` with x = usecs x 0x10c7 (udelay/mdelay of
asm-generic/delay.h; mdelay(n) for n > MAX_UDELAY_MS=5 is a loop of
udelay(1000)): 0x418958 = 1000 us, 0x147aeb8 = 5000 us, 0x8312b0 = 2000 us.
All waits are busy-waits (no msleep/usleep_range calls exist).

Power on (`enable != 0`, .text+0xb90):

| step | action | evidence |
|---|---|---|
| 1 | pr_info("%s enable\n") | +0xb90 (str +0x2cc) |
| 2 | edp_rst = 1 | +0xba4 -> +0xd40..0xd60 |
| 3 | mdelay(2) | +0xbac (0x8312b0) |
| 4 | avdd = 1 | +0xbb8 -> +0xd68..0xd88 |
| 5 | vdd18 = 1 | +0xd8c/+0xbc0 -> +0xd94..0xdb4 |
| 6 | vdd33 = 1 | +0xdb8/+0xbc8 -> +0xdc0..0xde0 |
| 7 | avee = 1 | +0xde4/+0xbd0 -> +0xdec..0xe0c |
| 8 | vdd12 = 1 | +0xe10/+0xbd8 -> +0xe18..0xe38 |
| 9 | edp_rst = 0 | +0xe3c/+0xbe0 -> +0xe44..0xe64 |

No waits between steps 4-9.

Power off (`enable == 0`, .text+0x994):

| step | action | evidence |
|---|---|---|
| 1 | pr_info("%s disable\n") | +0x994 (str +0x1b1) |
| 2 | edp_en = 0 | +0x9a8 -> +0xbf8..0xc18 |
| 3 | mdelay(50) | +0x9b0..0x9c4 (loop, counter -50) |
| 4 | bl_power = 0 | +0x9c8 -> +0xc20..0xc40 |
| 5 | mdelay(10) | +0x9d0..0xa44 (10 x udelay(1000) unrolled) |
| 6 | edp_rst = 0 | +0xa48 -> +0xc48..0xc68 |
| 7 | vdd12 = 0 | +0xc6c/+0xa50 -> +0xc74..0xc94 |
| 8 | avee = 0 | +0xc98/+0xa58 -> +0xca0..0xcc0 |
| 9 | mdelay(10) | +0xa60..0xad4 |
| 10 | vdd33 = 0 | +0xad8 -> +0xcc8..0xce8 |
| 11 | mdelay(5) | +0xae0 (0x147aeb8) |
| 12 | vdd18 = 0 | +0xaec -> +0xcf0..0xd10 |
| 13 | mdelay(10) | +0xaf4..0xb68 |
| 14 | avdd = 0 | +0xb6c -> +0xd18..0xd38 |
| 15 | mdelay(510) | +0xb74..0xb88 (loop, counter -510 = 0x...fe02) |

The reset GPIO is not part of this sequence (only `panel_ext_reset` drives it).

## 14. drm_panel callbacks

`jdi_prepare` (.text+0x608):
1. pr_info("%s,ctx->prepared=%d+\n", "jdi_prepare", ctx->prepared) (+0x628..0x638, strs +0x9b/+0x215).
2. `if (ctx && ctx->prepared) return 0;` (+0x63c `cbz x20` on ctx, +0x640/0x644 re-load and test).
3. lcm_power_ctrl(ctx, 1) (+0x66c).
4. lcm_gpio_set(ctx->bl_power_gpio, 1) (+0x670..0x698).
5. jdi_panel_init(ctx): only pr_info("%s\n", "jdi_panel_init") (+0x69c..0x6ac, str +0x3d0) - **no DCS/generic commands are sent; there is no init table in the module.**
6. ctx->error = 0; ctx->prepared = true (+0x6c0/+0x6c4).
7. pr_info("%s-\n", "jdi_prepare") (+0x6b0/+0x6c8, str +0x3f6); return 0.

`jdi_enable` (.text+0x6d4):
1. `if (ctx->enabled) return 0;` (+0x6d4..0x6e0).
2. pr_info("%s+\n", "jdi_enable") (+0x6f4..0x70c).
3. if ctx->backlight: printk("jdi_enable backlight is not null\n") (no level, +0x750, str +0x15a); backlight->props.power = FB_BLANK_UNBLANK (0) (+0x760); backlight_update_status() (+0x768, out-of-line copy of the header inline at .text+0xe6c).
4. queue_delayed_work(ctx->power_wq, &ctx->power_work, 125 jiffies) = queue_delayed_work_on(WORK_CPU_UNBOUND=32, ...) (+0x71c..0x730); 125 jiffies = msecs_to_jiffies(500) at CONFIG_HZ=250.
5. ctx->enabled = true (+0x738); return 0.

`jdi_power_delay_work(work)` (.text+0x8c, global): printk("%s +\n", "jdi_power_delay_work") (no level, +0xa0..0xb0, strs +0x1e8/+0x2b7); lcm_gpio_set(ctx->edp_en_gpio, 1) (ctx->edp_en = work - 0x50, +0xb4). So edp_en goes high 500 ms after enable.

`jdi_disable` (.text+0x778):
1. `if (!ctx->enabled) return 0;` (+0x778..0x788).
2. pr_info("%s+\n", "jdi_disable") (+0x79c..0x7b4, str +0x17c).
3. if ctx->backlight: props.power = FB_BLANK_POWERDOWN (4) (+0x7c4/0x7c8); backlight_update_status inlined (+0x7cc..0x80c).
4. cancel_delayed_work_sync(&ctx->power_work) (+0x814..0x81c).
5. ctx->enabled = false (+0x820); return 0.

`jdi_unprepare` (.text+0x83c):
1. pr_info("%s,ctx->prepared=%d+\n", "jdi_unprepare", ctx->prepared) (+0x84c..0x864, str +0x40e).
2. `if (!ctx->prepared) return 0;` (+0x868..0x874).
3. jdi_panel_sleep_in(ctx): only pr_info("%s\n", "jdi_panel_sleep_in") (+0x888..0x89c, str +0x102) - no sleep-in/display-off commands.
4. lcm_power_ctrl(ctx, 0) (+0x8a8).
5. ctx->error = 0; ctx->prepared = false (+0x8ac/+0x8b0); return 0.

Backlight: no backlight command table and no `set_backlight_cmdq`; with the
stock DT (no `backlight` phandle) the panel driver never touches the
backlight device. Brightness is handled by the PWM led node
(`mediatek,lcd-backlight`, fragment@6/@7), the only backlight-related lines
here are bl_power (off in unprepare, on in prepare) and edp_en.

## 15. `jdi_dcs_write(ctx, data, len)` (.text+0x4, global, unused)

`if (ctx->error < 0) return;` (+0x4/+0x8); first byte < 0xB0 ->
mipi_dsi_dcs_write_buffer, else mipi_dsi_generic_write (`cmp w8,#0xaf; b.hi`,
+0x30/+0x38); on error `dev_info(ctx->dev, "error %zd writing seq: %ph\n",
ret, data)` (+0x60..0x7c, str +0x68) and ctx->error = ret (+0x80).
There is no caller and no `.rodata` byte array that could be a command table:
.rodata holds only the of_match table, jdi_drm_funcs and default_mode.

## 16. External interfaces not used

- No import of `aw37501_write_bytes` (panel-aw37501-i2c.ko exports it but
  nothing in this module calls it; that module's probe writes no register).
  The bias rails are only switched through the avdd/avee GPIOs.
- No import from lcm_it6151_i2c.ko; the IT6151 eDP bridge is programmed by
  that module on its own.
- No regulator API, no pinctrl, no backlight registration, no mode_switch /
  dyn-fps, no readback.

## 17. All strings (.rodata.str1.1, 0x41c bytes) and their users

(`\001` + digit is the printk level prefix; `\0016` = KERN_INFO, i.e. pr_info.)

```
0x000  "gate-ic"                                     jdi_probe@.text+0x1b8
0x008  "\0016can't get panel bl_power gpio: %ld\n"   jdi_probe@.text+0x4e8
0x02e  "\0016%s+\n"                                  jdi_enable@.text+0x6f4, jdi_disable@.text+0x79c
0x035  "\0016can't get panel vdd18 gpio: %ld\n"      jdi_probe@.text+0x528
0x058  "\0016%s enable=%d\n"                         lcm_power_ctrl@.text+0x978
0x068  "error %zd writing seq: %ph\n"                jdi_dcs_write@.text+0x68
0x084  "\0016device node name:%s\n"                  jdi_probe@.text+0x580
0x09b  "\0016%s,ctx->prepared=%d+\n"                 jdi_prepare@.text+0x628, jdi_unprepare@.text+0x854
0x0b3  "panel-along_cyx_cv101wu_lh1038b"             jdi_driver@.data+0x0
0x0d3  "jdi-workqueue"                               jdi_probe@.text+0x474
0x0e1  "lcm_power_ctrl"                              lcm_power_ctrl (3x)
0x0f0  "vdd33"                                       jdi_probe@.text+0x2a8
0x0f6  "vdd12"                                       jdi_probe@.text+0x2f8
0x0fc  "vdd18"                                       jdi_probe@.text+0x2d0
0x102  "jdi_panel_sleep_in"                          jdi_unprepare@.text+0x890
0x115  "lcm_gpio_set"                                18 inlined lcm_gpio_set copies
0x122  "\0016No panel connected,skip probe lcm\n"    jdi_probe@.text+0x15c
0x147  "panel_ext_reset"                             panel_ext_reset@.text+0xef4
0x157  "%s"                                          jdi_probe@.text+0x468 (workqueue name fmt)
0x15a  "jdi_enable backlight is not null\n"          jdi_enable@.text+0x750
0x17c  "jdi_disable"                                 jdi_disable@.text+0x7a4
0x188  "reset"                                       jdi_probe@.text+0x370
0x18e  "\0016can't get panel reset gpio: %ld\n"      jdi_probe@.text+0x568
0x1b1  "\0016%s disable\n"                           lcm_power_ctrl@.text+0x994
0x1bf  "\0016%s+ skip probe due to not current lcm\n" jdi_probe@.text+0x428
0x1e8  "%s +\n"                                      jdi_power_delay_work@.text+0xa0
0x1ee  "\0016%s- panel-along_cyx_cv101wu_lh1038b\n"  jdi_probe@.text+0x4cc
0x215  "jdi_prepare"                                 jdi_prepare@.text+0x630, +0x6b8
0x221  "\0016can't get panel edp_rst_gpio gpio: %ld\n" jdi_probe@.text+0x508
0x24b  "\0016can't get panel avdd gpio: %ld\n"       jdi_probe@.text+0x548
0x26d  "\0016%s+ panel-along_cyx_cv101wu_lh1038b\n"  jdi_probe@.text+0x118
0x294  "\0016can't get panel vdd33 gpio: %ld\n"      jdi_probe@.text+0x518
0x2b7  "jdi_power_delay_work"                        jdi_power_delay_work@.text+0xa8
0x2cc  "\0016%s enable\n"                            lcm_power_ctrl@.text+0xb90
0x2d9  "backlight"                                   jdi_probe@.text+0x1f4
0x2e3  "jdi_probe"                                   jdi_probe@.text+0x124, +0x430, +0x4d4
0x2ed  "\0016can't get panel edp_en_gpio gpio: %ld\n" jdi_probe@.text+0x4f8
0x316  "edp_en"                                      jdi_probe@.text+0x258
0x31d  "bl_power"                                    jdi_probe@.text+0x230
0x326  "\0016can't get panel vdd12 gpio: %ld\n"      jdi_probe@.text+0x538
0x349  "avee"                                        jdi_probe@.text+0x348
0x34e  "\0016can't get panel avee gpio: %ld\n"       jdi_probe@.text+0x558
0x370  "failed to add mode %ux%ux@%u\n"              jdi_get_modes@.text+0x940
0x38e  "panel-along_cyx_cv101wu_lh1038b backlight is not null probe\n" jdi_probe@.text+0x444
0x3cb  "avdd"                                        jdi_probe@.text+0x320
0x3d0  "jdi_panel_init"                              jdi_prepare@.text+0x6a4
0x3df  "\0016%s,level=%d\n"                          18 inlined lcm_gpio_set copies
0x3ee  "edp_rst"                                     jdi_probe@.text+0x280
0x3f6  "\0016%s-\n"                                  jdi_prepare@.text+0x6b0
0x3fd  "\0016%s\n"                                   jdi_prepare@.text+0x69c, jdi_unprepare@.text+0x888, panel_ext_reset@.text+0xeec
0x403  "jdi_enable"                                  jdi_enable@.text+0x6fc
0x40e  "jdi_unprepare"                               jdi_unprepare@.text+0x85c
```

The full per-reference listing is regenerated by `tools/extract.sh` into
`build/strings.txt`.
