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
#    and the GL_VERSION failure without the libtls-padding preload.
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
echo
echo "== done"
