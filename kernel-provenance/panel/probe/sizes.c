// SPDX-License-Identifier: GPL-2.0
#include <linux/module.h>
#include <linux/backlight.h>
#include <linux/workqueue.h>
#include <drm/drm_mipi_dsi.h>
#include <drm/drm_panel.h>
#include <drm/drm_modes.h>
#include <drm/drm_connector.h>
#include "../mediatek/mediatek_v2/mtk_panel_ext.h"

struct mtk_panel_params probe_params;
struct mtk_panel_funcs probe_funcs;
struct drm_display_mode probe_mode;
struct drm_panel probe_panel;
struct delayed_work probe_dwork;
struct mipi_dsi_driver probe_driver;
struct mipi_dsi_device probe_dsi;
struct of_device_id probe_ofid;
struct drm_connector probe_conn;
struct backlight_device probe_bl;
struct drm_panel_funcs probe_pfuncs;
struct drm_display_info probe_dinfo;

const unsigned long probe_sizes[] = {
	sizeof(struct mtk_panel_params),
	sizeof(struct mtk_panel_funcs),
	sizeof(struct drm_display_mode),
	sizeof(struct drm_panel),
	sizeof(struct delayed_work),
	sizeof(struct mipi_dsi_driver),
	sizeof(struct of_device_id),
	offsetof(struct drm_connector, display_info),
	offsetof(struct mipi_dsi_device, lanes),
	offsetof(struct mipi_dsi_device, mode_flags),
	offsetof(struct backlight_device, ops),
	offsetof(struct device, of_node),
};
MODULE_LICENSE("GPL");
