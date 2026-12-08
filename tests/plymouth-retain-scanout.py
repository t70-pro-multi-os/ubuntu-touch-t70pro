#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Exercise the applied Plymouth retention code with replaceable DRM state."""

import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory


DEFINITIONS = r"""
#include <assert.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define DRM_IOCTL_MODE_CLOSEFB 0x400864d0
#define ply_trace(...) ((void) 0)

typedef struct { uint32_t buffer_id; } drmModeCrtc;
typedef struct { int device_fd; } ply_renderer_backend_t;
typedef struct { uint32_t scan_out_buffer_id, controller_id; } ply_renderer_head_t;
typedef struct {
    ply_renderer_backend_t *backend;
    bool is_mapped;
    void *module_handle;
} ply_renderer_t;
typedef struct { ply_renderer_t *renderer; ply_renderer_head_t *head; } ply_pixel_display_t;
typedef struct { ply_pixel_display_t *display; } ply_list_node_t;
typedef struct { ply_list_node_t *first; } ply_list_t;
typedef struct {
    int mode;
    bool should_retain_splash, is_shown;
    ply_list_t *device_manager;
} state_t;
struct drm_mode_closefb { uint32_t fb_id, pad; };

static drmModeCrtc crtc = {42};
static int ioctls, old_driver;
static bool have_crtc = true;

static drmModeCrtc *drmModeGetCrtc(int fd, uint32_t id) {
    assert(fd == 5 && id == 7);
    return have_crtc ? &crtc : 0;
}
static void drmModeFreeCrtc(drmModeCrtc *value) { assert(value == &crtc); }
static int drmIoctl(int fd, unsigned long command, struct drm_mode_closefb *request) {
    assert(fd == 5 && command == DRM_IOCTL_MODE_CLOSEFB);
    assert(request->fb_id == 42 && request->pad == 0);
    ++ioctls;
    return old_driver ? -1 : 0;
}

static ply_list_t *ply_device_manager_get_pixel_displays(ply_list_t *manager) { return manager; }
static ply_list_node_t *ply_list_get_first_node(ply_list_t *list) { return list->first; }
static ply_list_node_t *ply_list_get_next_node(ply_list_t *list, ply_list_node_t *node) {
    assert(list->first == node);
    return 0;
}
static ply_pixel_display_t *ply_list_node_get_data(ply_list_node_t *node) { return node->display; }
static ply_renderer_t *ply_pixel_display_get_renderer(ply_pixel_display_t *d) { return d->renderer; }
static ply_renderer_head_t *ply_pixel_display_get_renderer_head(ply_pixel_display_t *d) { return d->head; }
"""

LOOKUP = r"""
static void (*ply_module_look_up_function(void *module, const char *name))
        (ply_renderer_backend_t *, ply_renderer_head_t *) {
    assert(name);
    return module ? ply_renderer_backend_retain_head : 0;
}
"""

CASES = r"""
int main(void) {
    ply_renderer_backend_t backend = {5};
    ply_renderer_head_t head = {42, 7};
    ply_renderer_t renderer = {&backend, true, &backend};
    ply_pixel_display_t display = {&renderer, &head};
    ply_list_node_t node = {&display};
    ply_list_t displays = {&node};
    state_t state = {PLY_BOOT_SPLASH_MODE_BOOT_UP, true, true, &displays};

    retain_boot_scanout(&state);
    assert(ioctls == 1);
    old_driver = true;
    retain_boot_scanout(&state);
    assert(ioctls == 2);

    state.should_retain_splash = false;
    retain_boot_scanout(&state);
    state.should_retain_splash = true;
    state.mode = PLY_BOOT_SPLASH_MODE_SHUTDOWN;
    retain_boot_scanout(&state);
    state.mode = PLY_BOOT_SPLASH_MODE_BOOT_UP;
    state.is_shown = false;
    retain_boot_scanout(&state);
    state.is_shown = true;
    crtc.buffer_id = 43;
    retain_boot_scanout(&state);
    crtc.buffer_id = 42;
    have_crtc = false;
    retain_boot_scanout(&state);
    have_crtc = true;
    head.scan_out_buffer_id = 0;
    retain_boot_scanout(&state);
    head.scan_out_buffer_id = 42;
    renderer.is_mapped = false;
    retain_boot_scanout(&state);
    renderer.is_mapped = true;
    renderer.module_handle = 0;
    retain_boot_scanout(&state);
    assert(ioctls == 2);
}
"""


def extract(source, declaration):
    start = source.index(declaration)
    return source[start:source.index("\n}", start) + 2]


def main(tree):
    daemon = (tree / "src/main.c").read_text()
    assert "retain_boot_scanout (state);\n\n        ply_trace (\"cleaning up devices\");" in daemon
    renderer = (tree / "src/libply-splash-core/ply-renderer.c").read_text()
    plugin = (tree / "src/libply-splash-core/ply-boot-splash-plugin.h").read_text()
    enum_end = "} ply_boot_splash_mode_t;"
    modes = plugin[plugin.index("typedef enum"):plugin.index(enum_end) + len(enum_end)]
    drm = (tree / "src/plugins/renderers/drm/plugin.c").read_text()
    with TemporaryDirectory(prefix="t70-plymouth-test.") as temporary:
        source = Path(temporary) / "test.c"
        executable = Path(temporary) / "test"
        source.write_text("\n".join((
            modes, DEFINITIONS, extract(drm, "void\nply_renderer_backend_retain_head ("), LOOKUP,
            extract(renderer, "void\nply_renderer_retain_head ("),
            extract(daemon, "static void\nretain_boot_scanout ("), CASES,
        )))
        subprocess.run([os.environ.get("CC", "cc"), "-std=c11", "-Wall", "-Wextra",
                        "-Werror", source, "-o", executable], check=True)
        subprocess.run([executable], check=True)
    print("Retained boot scanout, ordinary quit, shutdown, hidden splash and KMS fallback passed")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
