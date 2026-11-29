#!/bin/sh
# Runs on the tablet as phablet, from the bundle directory tests/gpu-probe.sh
# pushed (a mktemp directory under /tmp, removed afterwards). Changes nothing:
# no installs, no settings; every cache and log a probe could write goes into
# the bundle directory, core dumps are off, and nothing is drawn on screen.
#
# What it shows:
#  - whether the session has the libhybris TLS setup (libtls-padding preload,
#    surplus static TLS);
#  - the Vulkan device the t70pro-vulkan ICD gives (installed, and the
#    candidate in the bundle if there is one), the features Zink checks, and
#    whether its Wayland and X11 swapchains work (a role-less wl_surface and
#    an unmapped X window: never shown);
#  - what Mesa's GLX picks on Xwayland with and without LIBGL_KOPPER_DRI2
#    (llvmpipe or Zink on the Mali GPU), and what EGL gives per platform;
#  - whether GTK 4's gl, vulkan and cairo renderers work in the session,
#    and the GL_VERSION failure without the libtls-padding preload;
#  - the GPU as its kernel driver names it (kbase gpuinfo), the GPU
#    properties Waydroid gives Android, and which GPU provider each snap's
#    gpu-2404/gpu-2604/graphics-core22 plug uses, with what such a snap sees;
#  - what WebGL gets in headless Chrome (a throw-away profile in the bundle
#    directory, no network), as installed and with ANGLE on Vulkan;
#  - the Wayland globals Lomiri offers for client buffers, and the Vulkan
#    Wayland swapchain per WSI path (import into wl_shm, copy into wl_shm,
#    linux-dmabuf) for the installed ICD and a candidate, and Zink on Wayland
#    through a candidate Mesa EGL that tries Zink without a DRM render node.
#    visible.sh (tests/gpu-probe.sh <bundle> --visible) puts test windows on
#    screen.
B=$(cd "$(dirname "$0")" && pwd)
ulimit -c 0
uid=$(id -u)
export XDG_RUNTIME_DIR=/run/user/$uid DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/$uid/bus

# The session's environment (what Lomiri gives apps).
eval "$(systemctl --user show-environment 2>/dev/null | grep -E '^(LD_PRELOAD|GLIBC_TUNABLES|HYBRIS_LD_LIBRARY_PATH|WAYLAND_DISPLAY|DISPLAY|XAUTHORITY|LIBGL_KOPPER_DRI2)=' | sed 's/^/export /')"
export XDG_CACHE_HOME="$B/cache" MESA_SHADER_CACHE_DISABLE=true
export WRAPPER_LOG_LEVEL=error WRAPPER_LOG_FILE=stdout
mkdir -p "$XDG_CACHE_HOME"
h() { echo; echo "== $*"; }
run() { timeout 60 "$@" 2>&1 | grep -vE '^\s*$' | head -40; }
glx() { run env "$@" "$B/bin/glxinfo" -B | grep -E "Accelerated|OpenGL renderer|OpenGL version|core profile version|ES profile version|rror|fail"; }
cand=
[ -f "$B/candidate/libvulkan_wrapper.so" ] && cand="$B/candidate/icd.json" &&
    printf '{"file_format_version":"1.0.0","ICD":{"library_path":"%s","api_version":"1.3.303"}}\n' \
        "$B/candidate/libvulkan_wrapper.so" > "$cand"

h "session"
echo "LD_PRELOAD=$LD_PRELOAD"
echo "GLIBC_TUNABLES=$GLIBC_TUNABLES"
echo "LIBGL_KOPPER_DRI2=${LIBGL_KOPPER_DRI2:-(unset)} WAYLAND_DISPLAY=$WAYLAND_DISPLAY DISPLAY=$DISPLAY"
dpkg-query -W -f='${Package} ${Version}\n' t70pro-vulkan libgl1-mesa-dri libgtk-4-1 libhybris xwayland 2>/dev/null

h "Vulkan: installed ICD"
run env -u DISPLAY -u WAYLAND_DISPLAY "$B/bin/vulkaninfo" --summary
run "$B/bin/t70-vk-probe"
if [ -n "$cand" ]; then
    h "Vulkan: candidate ICD from the bundle"
    run env VK_DRIVER_FILES="$cand" "$B/bin/t70-vk-probe"
fi

h "GLX on Xwayland ($DISPLAY)"
echo "-- as the session has it"
glx
echo "-- LIBGL_KOPPER_DRI2=1, installed ICD"
glx LIBGL_KOPPER_DRI2=1
if [ -n "$cand" ]; then
    echo "-- LIBGL_KOPPER_DRI2=1, candidate ICD"
    glx LIBGL_KOPPER_DRI2=1 VK_DRIVER_FILES="$cand"
fi

h "EGL per platform (glvnd: libhybris first, then Mesa)"
for p in wayland x11 surfaceless; do
    echo "-- $p"
    run "$B/bin/eglinfo" -B -p $p | grep -E "EGL vendor|EGL driver|renderer|version string|eglInitialize|failed" | head -6
done

h "GTK 4 renderers in the session environment"
run "$B/bin/t70-gtk-probe"
h "GTK 4 GL without the libtls-padding preload (as from a plain adb shell)"
run env LD_PRELOAD= "$B/bin/t70-gtk-probe" gl
h "Wayland globals Lomiri offers (buffer paths)"
if [ -x "$B/bin/wayland-info" ]; then
    "$B/bin/wayland-info" 2>&1 | grep -E "interface: '(wl_shm|zwp_linux_dmabuf_v1|android_wlegl|wp_presentation|wp_fifo_manager_v1|wp_commit_timing_manager_v1|wp_linux_drm_syncobj_manager_v1|wp_viewporter|xdg_wm_base)'" |
        sed "s/^ *//" | sort -u
    "$B/bin/wayland-info" 2>&1 | sed -n "/interface: 'wl_shm'/,/interface:/p" | grep -oE "format[^,]*" | sort -u | head -12 | tr '\n' ' '; echo
fi
journalctl --user -b --no-pager 2>/dev/null | grep -m4 -E "linux-dmabuf|Failed to bind EGL Display" | cut -c1-200

h "Vulkan Wayland swapchain, per WSI path (errors from the ICD's WSI shown)"
for icd in installed ${cand:+candidate}; do
    [ $icd = candidate ] && set -- env VK_DRIVER_FILES="$cand" || set -- env
    echo "-- $icd ICD, CPU path as shipped"
    run "$@" WRAPPER_LOG_LEVEL=error "$B/bin/t70-vk-probe" | grep -E "Wayland|wl_shm|Failed|failed|RESULT"
    echo "-- $icd ICD, copy into wl_shm (no host-memory import)"
    run "$@" WRAPPER_LOG_LEVEL=error WSI_DEBUG=noshm "$B/bin/t70-vk-probe" | grep -E "Wayland|Failed|failed|RESULT"
    echo "-- $icd ICD, GPU buffers (WRAPPER_HW_WSI=1: linux-dmabuf)"
    run "$@" WRAPPER_LOG_LEVEL=error WRAPPER_HW_WSI=1 "$B/bin/t70-vk-probe" | grep -E "Wayland|Failed|failed|RESULT"
done

h "Zink on Wayland through Mesa without a DRM render node"
if [ -f "$B/candidate-mesa/libEGL_mesa.so.0" ]; then
    printf '{"file_format_version":"1.0.0","ICD":{"library_path":"%s"}}\n' \
        "$B/candidate-mesa/libEGL_mesa.so.0" > "$B/candidate-mesa/egl.json"
    for icd in installed ${cand:+candidate}; do
        echo "-- patched Mesa EGL, $icd ICD"
        [ $icd = candidate ] && set -- env VK_DRIVER_FILES="$cand" || set -- env
        run "$@" __EGL_VENDOR_LIBRARY_FILENAMES="$B/candidate-mesa/egl.json" \
            LD_LIBRARY_PATH="$B/candidate-mesa${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}" WRAPPER_LOG_LEVEL=error \
            "$B/bin/eglinfo" -B -p wayland | grep -E "EGL driver name|profile renderer|profile version|eglInitialize|Failed|failed" | head -6
    done
else
    echo "(no candidate Mesa in the bundle: the installed Mesa never picks Zink without a render node)"
fi

h "GPU as the kernel names it"
for f in /sys/class/misc/mali0/device/gpuinfo /sys/class/kgsl/kgsl-3d0/gpu_model; do
    [ -r "$f" ] && echo "$f: $(cat "$f")"
done
ls /dev/dri 2>&1 | tr '\n' ' '; echo

h "Waydroid: GPU properties given to Android"
grep -E "^(ro\.hardware\.(egl|gralloc|vulkan)|gralloc\.gbm\.device|ro\.opengles\.version|debug\.hwui\.renderer)=" \
    /var/lib/waydroid/waydroid.prop 2>&1 | head -8
echo "(the renderer Android really uses needs root:"
echo " sudo waydroid shell -- sh -c 'dumpsys SurfaceFlinger | grep -m2 -E \"GLES|RenderEngine\"')"

h "Snaps: GPU providers"
snap list 2>/dev/null | awk 'NR > 1 && $1 ~ /^(mesa-|hybris-)/ {print $1, $2, $3}'
snap connections 2>/dev/null | awk 'NR == 1 || $2 ~ /:(gpu-2404|gpu-2604|graphics-core22)$/'
for s in neofetch-desktop telegram-desktop; do
    snap list "$s" > /dev/null 2>&1 || continue
    echo "-- inside $s"
    timeout 60 snap run --shell "$s" -c '
        ls -ld /linkerconfig /android 2>&1 | head -2
        echo "HYBRIS_LD_LIBRARY_PATH=${HYBRIS_LD_LIBRARY_PATH:-(unset)}"
        if command -v glxinfo > /dev/null; then glxinfo -B 2>&1 | grep -E "OpenGL renderer|rror" | head -2
        else echo "(no glxinfo in this snap)"; fi' 2>&1 | head -8
done

h "Chrome WebGL (headless, throw-away profile)"
chrome=
for c in google-chrome-stable google-chrome; do
    p=$(command -v $c 2>/dev/null) || continue
    case $p in /snap/*) continue ;; esac
    chrome=$p; break
done
if [ -n "$chrome" ]; then
    echo "$chrome: $("$chrome" --version 2>/dev/null)"
    webgl() {
        tag=$1; shift
        timeout 60 "$chrome" --headless=new --no-first-run --disable-background-networking \
            --disable-component-update --disable-breakpad --disable-crash-reporter \
            --user-data-dir="$B/chrome-$tag" --ignore-gpu-blocklist --enable-webgl "$@" \
            --dump-dom "file://$B/webgl.html" 2>/dev/null | grep -o 'T70WEBGL[^<]*' | head -1
    }
    echo "-- as installed: $(webgl default)"
    echo "-- ANGLE on Vulkan: $(webgl vulkan --use-angle=vulkan --enable-features=Vulkan,DefaultANGLEVulkan,VulkanFromANGLE)"
else
    echo "(Google Chrome not installed; the Chromium snap is a core26 snap: see Snaps)"
fi

echo
echo "== done"
