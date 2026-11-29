// SPDX-License-Identifier: GPL-2.0
/*
 * Copyright (c) 2019 MediaTek Inc.
 *
 * Panel driver for the CYX CV101WU / LH1038B panel of the Teclast T70 Pro
 * (MT6789).  The panel is an eDP panel behind an ITE IT6151 MIPI-DSI to eDP
 * bridge; the bridge registers are programmed over I2C by the separate
 * lcm_it6151_i2c module, so this driver sends no DCS commands.  It only
 * sequences the panel/bridge power GPIOs, describes the DSI link (4 lanes,
 * RGB888, sync-pulse video mode) and the 2240x1400@60 timing for
 * mediatek_drm, and registers the mtk_panel_ext hooks.
 *
 * Reconstructed to behave exactly like the stock DDK-built
 * panel-along_cyx_cv101wu_lh1038b.ko (6.12.38-android16-5); it is derived
 * from MediaTek's panel-alpha-jdi-nt36672e-vdo-120hz.c, which is why the
 * jdi_* names, module author and description are kept as in the stock
 * module.  Every value below is listed with its location in the stock
 * binary in EXTRACTED.md.
 */

#include <linux/backlight.h>
#include <drm/drm_mipi_dsi.h>
#include <drm/drm_panel.h>
#include <drm/drm_modes.h>
#include <linux/delay.h>
#include <drm/drm_connector.h>
#include <drm/drm_device.h>

#include <linux/gpio/consumer.h>
#include <linux/workqueue.h>

#include <video/mipi_display.h>

#include <linux/module.h>
#include <linux/of_platform.h>
#include <linux/of_graph.h>
#include <linux/platform_device.h>

#define CONFIG_MTK_PANEL_EXT
#if defined(CONFIG_MTK_PANEL_EXT)
#include "../mediatek/mediatek_v2/mtk_panel_ext.h"
#endif

/* 2240x1400, 60 Hz; htotal 2320, vtotal 1670 */
#define FRAME_WIDTH		(2240)
#define HFP			(40)
#define HSA			(8)
#define HBP			(32)
#define FRAME_HEIGHT		(1400)
#define VFP			(230)
#define VSA			(8)
#define VBP			(32)
#define HTOTAL			(FRAME_WIDTH + HFP + HSA + HBP)
#define VTOTAL			(FRAME_HEIGHT + VFP + VSA + VBP)
#define VREFRESH		(60)
#define PIXEL_CLOCK		(HTOTAL * VTOTAL * VREFRESH / 1000)	/* kHz */

#define PHYSICAL_WIDTH_MM	(302)
#define PHYSICAL_HEIGHT_MM	(188)

#define PLL_CLK			(733)
#define DATA_RATE		(1466)

struct jdi {
	struct device *dev;
	struct drm_panel panel;
	struct backlight_device *backlight;
	struct gpio_desc *bl_power_gpio;
	struct gpio_desc *edp_en_gpio;
	struct gpio_desc *edp_rst_gpio;
	struct gpio_desc *vdd33_gpio;
	struct gpio_desc *vdd18_gpio;
	struct gpio_desc *vdd12_gpio;
	struct gpio_desc *avdd_gpio;
	struct gpio_desc *avee_gpio;
	struct gpio_desc *reset_gpio;
	bool prepared;
	bool enabled;

	struct workqueue_struct *power_wq;
	struct delayed_work power_work;

	unsigned int gate_ic;

	int error;
};

#define jdi_dcs_write_seq(ctx, seq...)                                         \
	({                                                                     \
		const u8 d[] = { seq };                                        \
		BUILD_BUG_ON_MSG(ARRAY_SIZE(d) > 64,                           \
				 "DCS sequence too big for stack");            \
		jdi_dcs_write(ctx, d, ARRAY_SIZE(d));                          \
	})

#define jdi_dcs_write_seq_static(ctx, seq...)                                  \
	({                                                                     \
		static const u8 d[] = { seq };                                 \
		jdi_dcs_write(ctx, d, ARRAY_SIZE(d));                          \
	})

static inline struct jdi *panel_to_jdi(struct drm_panel *panel)
{
	return container_of(panel, struct jdi, panel);
}

/*
 * Both are global (not static) in the stock module; jdi_dcs_write has no
 * caller because the panel needs no DCS initialisation.
 */
void jdi_dcs_write(struct jdi *ctx, const void *data, size_t len);
void jdi_power_delay_work(struct work_struct *work);

void jdi_dcs_write(struct jdi *ctx, const void *data, size_t len)
{
	struct mipi_dsi_device *dsi = to_mipi_dsi_device(ctx->dev);
	ssize_t ret;
	char *addr;

	if (ctx->error < 0)
		return;

	addr = (char *)data;
	if ((int)*addr < 0xB0)
		ret = mipi_dsi_dcs_write_buffer(dsi, data, len);
	else
		ret = mipi_dsi_generic_write(dsi, data, len);
	if (ret < 0) {
		dev_info(ctx->dev, "error %zd writing seq: %ph\n", ret, data);
		ctx->error = ret;
	}
}

static void lcm_gpio_set(struct gpio_desc *gpio, int level)
{
	if (gpio) {
		pr_info("%s,level=%d\n", __func__, level);
		gpiod_direction_output(gpio, level);
	}
}

/*
 * Power sequence of the eDP panel and the IT6151 bridge.  The stock module
 * uses busy-wait mdelay() for every wait.
 */
static void lcm_power_ctrl(struct jdi *ctx, int enable)
{
	pr_info("%s enable=%d\n", __func__, enable);

	if (enable) {
		pr_info("%s enable\n", __func__);
		lcm_gpio_set(ctx->edp_rst_gpio, 1);
		mdelay(2);
		lcm_gpio_set(ctx->avdd_gpio, 1);
		lcm_gpio_set(ctx->vdd18_gpio, 1);
		lcm_gpio_set(ctx->vdd33_gpio, 1);
		lcm_gpio_set(ctx->avee_gpio, 1);
		lcm_gpio_set(ctx->vdd12_gpio, 1);
		lcm_gpio_set(ctx->edp_rst_gpio, 0);
	} else {
		pr_info("%s disable\n", __func__);
		lcm_gpio_set(ctx->edp_en_gpio, 0);
		mdelay(50);
		lcm_gpio_set(ctx->bl_power_gpio, 0);
		mdelay(10);
		lcm_gpio_set(ctx->edp_rst_gpio, 0);
		lcm_gpio_set(ctx->vdd12_gpio, 0);
		lcm_gpio_set(ctx->avee_gpio, 0);
		mdelay(10);
		lcm_gpio_set(ctx->vdd33_gpio, 0);
		mdelay(5);
		lcm_gpio_set(ctx->vdd18_gpio, 0);
		mdelay(10);
		lcm_gpio_set(ctx->avdd_gpio, 0);
		mdelay(510);
	}
}

/* Runs 500 ms after jdi_enable(): turn the eDP side on. */
void jdi_power_delay_work(struct work_struct *work)
{
	struct jdi *ctx = container_of(work, struct jdi, power_work.work);

	printk("%s +\n", __func__);
	lcm_gpio_set(ctx->edp_en_gpio, 1);
}

static void jdi_panel_init(struct jdi *ctx)
{
	pr_info("%s\n", __func__);
}

static void jdi_panel_sleep_in(struct jdi *ctx)
{
	pr_info("%s\n", __func__);
}

static int jdi_disable(struct drm_panel *panel)
{
	struct jdi *ctx = panel_to_jdi(panel);

	if (!ctx->enabled)
		return 0;

	pr_info("%s+\n", __func__);

	if (ctx->backlight) {
		ctx->backlight->props.power = FB_BLANK_POWERDOWN;
		backlight_update_status(ctx->backlight);
	}

	cancel_delayed_work_sync(&ctx->power_work);

	ctx->enabled = false;

	return 0;
}

static int jdi_unprepare(struct drm_panel *panel)
{
	struct jdi *ctx = panel_to_jdi(panel);

	pr_info("%s,ctx->prepared=%d+\n", __func__, ctx->prepared);

	if (!ctx->prepared)
		return 0;

	jdi_panel_sleep_in(ctx);
	lcm_power_ctrl(ctx, 0);

	ctx->error = 0;
	ctx->prepared = false;

	return 0;
}

static int jdi_prepare(struct drm_panel *panel)
{
	struct jdi *ctx = panel_to_jdi(panel);

	pr_info("%s,ctx->prepared=%d+\n", __func__, ctx->prepared);

	if (ctx && ctx->prepared)
		return 0;

	lcm_power_ctrl(ctx, 1);
	lcm_gpio_set(ctx->bl_power_gpio, 1);

	jdi_panel_init(ctx);

	ctx->error = 0;
	ctx->prepared = true;

	pr_info("%s-\n", __func__);

	return 0;
}

static int jdi_enable(struct drm_panel *panel)
{
	struct jdi *ctx = panel_to_jdi(panel);

	if (ctx->enabled)
		return 0;

	pr_info("%s+\n", __func__);

	if (ctx->backlight) {
		printk("jdi_enable backlight is not null\n");
		ctx->backlight->props.power = FB_BLANK_UNBLANK;
		backlight_update_status(ctx->backlight);
	}

	queue_delayed_work(ctx->power_wq, &ctx->power_work, msecs_to_jiffies(500));

	ctx->enabled = true;

	return 0;
}

static const struct drm_display_mode default_mode = {
	.clock = PIXEL_CLOCK,
	.hdisplay = FRAME_WIDTH,
	.hsync_start = FRAME_WIDTH + HFP,
	.hsync_end = FRAME_WIDTH + HFP + HSA,
	.htotal = FRAME_WIDTH + HFP + HSA + HBP,
	.vdisplay = FRAME_HEIGHT,
	.vsync_start = FRAME_HEIGHT + VFP,
	.vsync_end = FRAME_HEIGHT + VFP + VSA,
	.vtotal = FRAME_HEIGHT + VFP + VSA + VBP,
};

#if defined(CONFIG_MTK_PANEL_EXT)
static struct mtk_panel_params ext_params = {
	.pll_clk = PLL_CLK,
	.data_rate = DATA_RATE,
	.lcm_esd_check_table[0] = {
		.cmd = 0x0A, .count = 1, .para_list[0] = 0x9C,
	},
	.lcm_degree = 270,
};

static int panel_ext_reset(struct drm_panel *panel, int on)
{
	struct jdi *ctx = panel_to_jdi(panel);

	pr_info("%s\n", __func__);
	lcm_gpio_set(ctx->reset_gpio, on);

	return 0;
}

static int panel_ata_check(struct drm_panel *panel)
{
	/* Customer test by own ATA tool */
	return 1;
}

static struct mtk_panel_funcs ext_funcs = {
	.reset = panel_ext_reset,
	.ata_check = panel_ata_check,
};
#endif

static int jdi_get_modes(struct drm_panel *panel,
			 struct drm_connector *connector)
{
	struct drm_display_mode *mode;

	mode = drm_mode_duplicate(connector->dev, &default_mode);
	if (!mode) {
		dev_info(connector->dev->dev, "failed to add mode %ux%ux@%u\n",
			 default_mode.hdisplay, default_mode.vdisplay,
			 drm_mode_vrefresh(&default_mode));
		return -ENOMEM;
	}

	drm_mode_set_name(mode);
	mode->type = DRM_MODE_TYPE_DRIVER | DRM_MODE_TYPE_PREFERRED;
	drm_mode_probed_add(connector, mode);

	connector->display_info.width_mm = PHYSICAL_WIDTH_MM;
	connector->display_info.height_mm = PHYSICAL_HEIGHT_MM;
	/* the stock module stores 11 here (connector+0xe0) */
	connector->display_info.bpc = 11;

	return 1;
}

static const struct drm_panel_funcs jdi_drm_funcs = {
	.disable = jdi_disable,
	.unprepare = jdi_unprepare,
	.prepare = jdi_prepare,
	.enable = jdi_enable,
	.get_modes = jdi_get_modes,
};

static int jdi_probe(struct mipi_dsi_device *dsi)
{
	struct device *dev = &dsi->dev;
	struct device_node *dsi_node, *remote_node = NULL, *endpoint = NULL;
	struct jdi *ctx;
	struct device_node *backlight;
	unsigned int value;
	int ret;

	pr_info("%s+ panel-along_cyx_cv101wu_lh1038b\n", __func__);

	/*
	 * Only bind when the first endpoint of the DSI host points at this
	 * panel node (the DTBO lists several candidate panels).
	 */
	dsi_node = of_get_parent(dev->of_node);
	if (dsi_node) {
		endpoint = of_graph_get_next_endpoint(dsi_node, NULL);
		if (endpoint) {
			remote_node = of_graph_get_remote_port_parent(endpoint);
			if (!remote_node) {
				pr_info("No panel connected,skip probe lcm\n");
				return -ENODEV;
			}
			pr_info("device node name:%s\n", remote_node->name);
		}
	}
	if (remote_node != dev->of_node) {
		pr_info("%s+ skip probe due to not current lcm\n", __func__);
		return -ENODEV;
	}

	ctx = devm_kzalloc(dev, sizeof(struct jdi), GFP_KERNEL);
	if (!ctx)
		return -ENOMEM;

	mipi_dsi_set_drvdata(dsi, ctx);

	ctx->dev = dev;
	dsi->lanes = 4;
	dsi->format = MIPI_DSI_FMT_RGB888;
	dsi->mode_flags = MIPI_DSI_MODE_VIDEO | MIPI_DSI_MODE_VIDEO_SYNC_PULSE;

	ret = of_property_read_u32(dev->of_node, "gate-ic", &value);
	if (ret < 0)
		value = 0;
	else
		ctx->gate_ic = value;

	backlight = of_parse_phandle(dev->of_node, "backlight", 0);
	if (backlight) {
		printk("panel-along_cyx_cv101wu_lh1038b backlight is not null probe\n");
		ctx->backlight = of_find_backlight_by_node(backlight);
		of_node_put(backlight);

		if (!ctx->backlight)
			return -EPROBE_DEFER;
	}

	ctx->bl_power_gpio = devm_gpiod_get_optional(dev, "bl_power", GPIOD_OUT_HIGH);
	if (IS_ERR_OR_NULL(ctx->bl_power_gpio))
		pr_info("can't get panel bl_power gpio: %ld\n",
			PTR_ERR(ctx->bl_power_gpio));

	ctx->edp_en_gpio = devm_gpiod_get_optional(dev, "edp_en", GPIOD_OUT_HIGH);
	if (IS_ERR_OR_NULL(ctx->edp_en_gpio))
		pr_info("can't get panel edp_en_gpio gpio: %ld\n",
			PTR_ERR(ctx->edp_en_gpio));

	ctx->edp_rst_gpio = devm_gpiod_get_optional(dev, "edp_rst", GPIOD_ASIS);
	if (IS_ERR_OR_NULL(ctx->edp_rst_gpio))
		pr_info("can't get panel edp_rst_gpio gpio: %ld\n",
			PTR_ERR(ctx->edp_rst_gpio));

	ctx->vdd33_gpio = devm_gpiod_get_optional(dev, "vdd33", GPIOD_ASIS);
	if (IS_ERR_OR_NULL(ctx->vdd33_gpio))
		pr_info("can't get panel vdd33 gpio: %ld\n",
			PTR_ERR(ctx->vdd33_gpio));

	ctx->vdd18_gpio = devm_gpiod_get_optional(dev, "vdd18", GPIOD_ASIS);
	if (IS_ERR_OR_NULL(ctx->vdd18_gpio))
		pr_info("can't get panel vdd18 gpio: %ld\n",
			PTR_ERR(ctx->vdd18_gpio));

	ctx->vdd12_gpio = devm_gpiod_get_optional(dev, "vdd12", GPIOD_ASIS);
	if (IS_ERR_OR_NULL(ctx->vdd12_gpio))
		pr_info("can't get panel vdd12 gpio: %ld\n",
			PTR_ERR(ctx->vdd12_gpio));

	ctx->avdd_gpio = devm_gpiod_get_optional(dev, "avdd", GPIOD_ASIS);
	if (IS_ERR_OR_NULL(ctx->avdd_gpio))
		pr_info("can't get panel avdd gpio: %ld\n",
			PTR_ERR(ctx->avdd_gpio));

	ctx->avee_gpio = devm_gpiod_get_optional(dev, "avee", GPIOD_ASIS);
	if (IS_ERR_OR_NULL(ctx->avee_gpio))
		pr_info("can't get panel avee gpio: %ld\n",
			PTR_ERR(ctx->avee_gpio));

	ctx->reset_gpio = devm_gpiod_get_optional(dev, "reset", GPIOD_ASIS);
	if (IS_ERR_OR_NULL(ctx->reset_gpio))
		pr_info("can't get panel reset gpio: %ld\n",
			PTR_ERR(ctx->reset_gpio));

	ctx->prepared = true;
	ctx->enabled = true;

	drm_panel_init(&ctx->panel, dev, &jdi_drm_funcs, DRM_MODE_CONNECTOR_DSI);

	drm_panel_add(&ctx->panel);

	ret = mipi_dsi_attach(dsi);
	if (ret < 0)
		drm_panel_remove(&ctx->panel);

#if defined(CONFIG_MTK_PANEL_EXT)
	mtk_panel_tch_handle_reg(&ctx->panel);
	ret = mtk_panel_ext_create(dev, &ext_params, &ext_funcs, &ctx->panel);
	if (ret < 0)
		return ret;
#endif

	ctx->power_wq = create_singlethread_workqueue("jdi-workqueue");
	INIT_DELAYED_WORK(&ctx->power_work, jdi_power_delay_work);

	pr_info("%s- panel-along_cyx_cv101wu_lh1038b\n", __func__);

	return ret;
}

static void jdi_remove(struct mipi_dsi_device *dsi)
{
	struct jdi *ctx = mipi_dsi_get_drvdata(dsi);
#if defined(CONFIG_MTK_PANEL_EXT)
	struct mtk_panel_ctx *ext_ctx = find_panel_ctx(&ctx->panel);
#endif

	if (ctx->power_wq)
		destroy_workqueue(ctx->power_wq);

	mipi_dsi_detach(dsi);
	drm_panel_remove(&ctx->panel);
#if defined(CONFIG_MTK_PANEL_EXT)
	mtk_panel_detach(ext_ctx);
	mtk_panel_remove(ext_ctx);
#endif
}

static const struct of_device_id jdi_of_match[] = {
	{
	    .compatible = "cyx,cv101wu_lh1038b",
	},
	{}
};

MODULE_DEVICE_TABLE(of, jdi_of_match);

static struct mipi_dsi_driver jdi_driver = {
	.probe = jdi_probe,
	.remove = jdi_remove,
	.driver = {
		.name = "panel-along_cyx_cv101wu_lh1038b",
		.owner = THIS_MODULE,
		.of_match_table = jdi_of_match,
	},
};

module_mipi_dsi_driver(jdi_driver);

MODULE_AUTHOR("shaohua deng <shaohua.deng@mediatek.com>");
MODULE_DESCRIPTION("JDI NT36672E VDO 120HZ AMOLED Panel Driver");
MODULE_LICENSE("GPL v2");
