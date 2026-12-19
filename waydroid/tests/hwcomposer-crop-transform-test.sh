#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
#
# The hwcomposer's layer transform for the compositor, taken from the source
# as it is (with hardware-waydroid-hwcomposer-crop-per-transform.patch
# applied) and checked point by point against the two definitions it joins:
#   waydroid/tests/hwcomposer-crop-transform-test.sh <hardware/waydroid tree>
# - HWC (hwcomposer_defs.h): the source is flipped left to right (FLIP_H)
#   and top to bottom (FLIP_V), then turned 90 degrees clockwise (ROT_90).
# - wl_surface.set_buffer_transform: the client flipped the content left to
#   right (the flipped values), then turned it counter-clockwise; the
#   compositor applies the inverse. A wp_viewport source is in the surface's
#   coordinates, after that.
# For every HWC transform, the buffer transform must show each buffer point
# where HWC puts it, and rect_apply_transform must give the crop where the
# surface shows it, for crops that cover the buffer and crops that leave
# out rows or columns at any edge.
set -eu
hwc="$1/hwcomposer"
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
# A function from its first line to its closing brace at the same indent.
take() { awk -v start="$2" -v end="$3" 'index($0, start) == 1 {on = 1} on {print} on && $0 == end {exit}' "$1"; }
{
  cat <<'H'
#include <cinttypes>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
struct hwc_frect_t { float left, top, right, bottom; };
enum {
    HWC_TRANSFORM_FLIP_H = 1, HWC_TRANSFORM_FLIP_V = 2, HWC_TRANSFORM_ROT_90 = 4,
    HWC_TRANSFORM_ROT_180 = 3, HWC_TRANSFORM_ROT_270 = 7,
    HWC_TRANSFORM_FLIP_H_ROT_90 = 5, HWC_TRANSFORM_FLIP_V_ROT_90 = 6,
};
enum {
    WL_OUTPUT_TRANSFORM_NORMAL, WL_OUTPUT_TRANSFORM_90, WL_OUTPUT_TRANSFORM_180,
    WL_OUTPUT_TRANSFORM_270, WL_OUTPUT_TRANSFORM_FLIPPED, WL_OUTPUT_TRANSFORM_FLIPPED_90,
    WL_OUTPUT_TRANSFORM_FLIPPED_180, WL_OUTPUT_TRANSFORM_FLIPPED_270,
};
#define ALOGE(...) std::fprintf(stderr, __VA_ARGS__)
H
  take "$hwc/wayland-hwc.h" 'enum class BufferTransform' '};'
  take "$hwc/wayland-hwc.cpp" 'BufferTransform hwc_transform_to_buffer_transform(' '}'
  echo 'namespace {'
  take "$hwc/hwcomposer.cpp" '    hwc_frect_t rect_apply_transform(' '    }'
  echo '}'
  cat <<'M'
struct pt { double x, y; };
struct img { double w, h; };
static pt flip_h(pt p, img &s) { return {s.w - p.x, p.y}; }
static pt flip_v(pt p, img &s) { return {p.x, s.h - p.y}; }
static pt turn_cw(pt p, img &s) { pt q {s.h - p.y, p.x}; s = {s.h, s.w}; return q; }
/* Where HWC shows a point of a w x h buffer. */
static pt hwc_map(uint32_t t, pt p, img s) {
    if (t & HWC_TRANSFORM_FLIP_H) p = flip_h(p, s);
    if (t & HWC_TRANSFORM_FLIP_V) p = flip_v(p, s);
    if (t & HWC_TRANSFORM_ROT_90) p = turn_cw(p, s);
    return p;
}
/* Where the compositor shows it: the inverse of the client's flip and then
 * counter-clockwise turn, that is, the turn back clockwise and then the flip. */
static pt wl_map(int32_t v, pt p, img s) {
    for (int i = 0; i < (v & 3); i++) p = turn_cw(p, s);
    if (v & 4) p = flip_h(p, s);
    return p;
}
static int fails = 0;
int main() {
    const img buf {12, 7};
    const uint32_t all[] = {0, 1, 2, 3, 4, 5, 6, 7};
    const pt probes[] = {{0, 0}, {12, 0}, {0, 7}, {12, 7}, {1, 2}, {9.5, 6}, {3, 1}};
    for (uint32_t t : all) {
        const int32_t v = static_cast<int32_t>(hwc_transform_to_buffer_transform(t));
        for (const pt &p : probes) {
            const pt a = hwc_map(t, p, buf), b = wl_map(v, p, buf);
            if (std::fabs(a.x - b.x) > 1e-9 || std::fabs(a.y - b.y) > 1e-9) {
                std::printf("FAIL transform %u -> buffer transform %d: (%g,%g) HWC (%g,%g) compositor (%g,%g)\n",
                            t, v, p.x, p.y, a.x, a.y, b.x, b.y);
                fails++;
            }
        }
    }
    /* the whole buffer; a decoder's picture without padding rows at the
     * bottom or columns at the right; crops off every edge */
    const hwc_frect_t crops[] = {{0, 0, 12, 7}, {0, 0, 12, 5}, {0, 0, 10, 7}, {2, 0, 12, 7},
                                 {0, 1, 12, 7}, {1, 2, 9, 6}, {3, 1, 11, 4}};
    for (uint32_t t : all) {
        for (const auto &c : crops) {
            const pt a = hwc_map(t, {c.left, c.top}, buf), b = hwc_map(t, {c.right, c.bottom}, buf);
            const hwc_frect_t want {static_cast<float>(std::fmin(a.x, b.x)), static_cast<float>(std::fmin(a.y, b.y)),
                                    static_cast<float>(std::fmax(a.x, b.x)), static_cast<float>(std::fmax(a.y, b.y))};
            const hwc_frect_t got = rect_apply_transform(c, t, static_cast<float>(buf.w), static_cast<float>(buf.h));
            if (std::fabs(got.left - want.left) > 1e-4 || std::fabs(got.top - want.top) > 1e-4
                    || std::fabs(got.right - want.right) > 1e-4 || std::fabs(got.bottom - want.bottom) > 1e-4) {
                std::printf("FAIL transform %u crop (%g,%g,%g,%g): got (%g,%g,%g,%g), want (%g,%g,%g,%g)\n",
                            t, c.left, c.top, c.right, c.bottom, got.left, got.top, got.right, got.bottom,
                            want.left, want.top, want.right, want.bottom);
                fails++;
            }
        }
    }
    std::printf("%s: %d failed\n", fails ? "FAILED" : "PASSED", fails);
    return fails ? 1 : 0;
}
M
} > "$T/t.cpp"
c++ -std=c++17 -Wall -o "$T/t" "$T/t.cpp"
"$T/t"
