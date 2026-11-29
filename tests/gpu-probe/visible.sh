#!/bin/sh
# On-screen GPU checks on the tablet, as phablet, from the probe bundle
# directory: tests/gpu-probe.sh <bundle> --visible runs it after device.sh.
# Each test opens a window for a few seconds; watch the screen. Changes
# nothing.
#  1. vkcube through the Vulkan ICD's Wayland swapchain (installed ICD, then
#     the candidate if the bundle has one).
#  2. es2gears through Zink on Wayland with the bundle's candidate Mesa EGL
#     (Zink without a DRM render node), installed and candidate ICD.
B=$(cd "$(dirname "$0")" && pwd)
uid=$(id -u)
export XDG_RUNTIME_DIR=/run/user/$uid
eval "$(systemctl --user show-environment 2>/dev/null | grep -E '^(LD_PRELOAD|GLIBC_TUNABLES|HYBRIS_LD_LIBRARY_PATH|WAYLAND_DISPLAY)=' | sed 's/^/export /')"
export XDG_CACHE_HOME="$B/cache" MESA_SHADER_CACHE_DISABLE=true WRAPPER_LOG_LEVEL=error
mkdir -p "$XDG_CACHE_HOME"
ulimit -c 0
echo "== vkcube, installed ICD (300 frames)"
timeout 30 "$B/bin/vkcube" --wsi wayland --c 300 2>&1 | tail -3
if [ -f "$B/candidate/icd.json" ]; then
    echo "== vkcube, candidate ICD (300 frames)"
    VK_DRIVER_FILES="$B/candidate/icd.json" timeout 30 "$B/bin/vkcube" --wsi wayland --c 300 2>&1 | tail -3
fi
if [ -f "$B/candidate-mesa/libEGL_mesa.so.0" ]; then
    printf '{"file_format_version":"1.0.0","ICD":{"library_path":"%s"}}\n' \
        "$B/candidate-mesa/libEGL_mesa.so.0" > "$B/candidate-mesa/egl.json"
    for icd in installed candidate; do
        if [ $icd = candidate ]; then
            [ -f "$B/candidate/icd.json" ] || continue
            set -- env VK_DRIVER_FILES="$B/candidate/icd.json"
        else
            set -- env
        fi
        echo "== es2gears through Zink on Wayland, patched Mesa EGL, $icd ICD (10 s)"
        "$@" __EGL_VENDOR_LIBRARY_FILENAMES="$B/candidate-mesa/egl.json" \
            LD_LIBRARY_PATH="$B/candidate-mesa${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}" \
            timeout 10 "$B/bin/es2gears_wayland" 2>&1 | grep -E "frames|rror|failed" | head -3
    done
fi
echo "== done"
