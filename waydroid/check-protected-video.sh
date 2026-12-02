#!/bin/sh
# Read-only checks for Widevine L1 video in Waydroid, run on the tablet while
# a protected stream plays (Netflix in HD, or ExoPlayer's Widevine samples):
#   sudo sh check-protected-video.sh > protected-video.txt 2>&1
# Changes nothing: dumpsys, getprop, logcat -d and log reads only. Prints no
# device identifiers (the DRM dump is filtered to levels and plugin names).
#
# What answers which question:
#  1. the DRM plugin in use and its security level (L1 = HW_SECURE_*);
#  2. whether the decoder is a secure one (resource manager: secure-codec);
#  3. whether the video layer's buffer is protected (gralloc usage bit
#     0x4000, GRALLOC_USAGE_PROTECTED) and how it is composed;
#  4. whether Waydroid's hwcomposer gave it its own subsurface;
#  5. whether Lomiri and the system compositor passed it to an overlay plane.

w() { waydroid shell -- "$@" 2>&1; }

echo "== 0. switches"
w getprop persist.waydroid.protected_overlay
ls -l /var/lib/lomiri-system-compositor/hwc2-device-composition 2>&1

echo "== 1. DRM plugins and security level"
w dumpsys media.drm | grep -iE "plugin|securityLevel|security level|HW_SECURE|SW_SECURE|widevine|clearkey|open sessions|mSecurityLevel" | head -40
w dumpsys android.hardware.drm.IDrmFactory/widevine 2>/dev/null | grep -iE "level|version|plugin" | head -20

echo "== 2. codecs in use (secure decoder = secure-codec)"
w dumpsys media.resource_manager | grep -iE "secure|codec|type" | head -40
w dumpsys media.player | grep -iE "secure|c2\.|omx\.|decoder" | head -30

echo "== 3. layers: protected buffers and composition"
# GraphicBufferAllocator list: usage column; 0x4000 set = protected
w dumpsys SurfaceFlinger | grep -iE "GraphicBufferAllocator|usage|protected|secure" | head -60
w dumpsys SurfaceFlinger | grep -iE "Composition|DEVICE|CLIENT|SurfaceView|BLAST" | head -40

echo "== 4. Waydroid hwcomposer"
w logcat -d -b main -b system | grep -iE "hwcomposer|protected|wlegl" | tail -40

echo "== 5. Lomiri and the system compositor"
journalctl -b --no-pager 2>/dev/null | grep -iE "Client buffer pass-through|passed-through|overlay planes|HWC2 device composition|acquire_imported_native_buffer" | tail -20
grep -rhiE "Client buffer pass-through|HWC2 device composition|overlay planes|passed-through|wp_viewport" /var/log/lightdm/ 2>/dev/null | tail -20
