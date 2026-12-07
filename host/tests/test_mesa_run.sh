#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
set -eu

host=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)
launcher=$host/mesa-run
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
work=$(CDPATH='' cd -- "$work" && pwd -P)
glvnd="$work/glvnd prefix"
standalone="$work/standalone"
relocated="$work/moved"

write_manifest() {
    printf '{"ICD":{"library_path":"%s"}}\n' "$2" > "$1"
}

stage_panvk() {
    mkdir -p "$1/$2" "$1/share/vulkan/icd.d"
    touch "$1/$2/libvulkan_panfrost.so"
    write_manifest "$1/share/vulkan/icd.d/panfrost_icd.json" "$3"
}

expect_failure() {
    message=$1
    shift
    status=0
    "$launcher" "$@" > "$work/error.log" 2>&1 || status=$?
    [ "$status" -eq 2 ]
    grep -Fq "$message" "$work/error.log"
}

stage_panvk "$glvnd" lib64 "$glvnd/lib64/libvulkan_panfrost.so"
mkdir -p "$glvnd/share/glvnd/egl_vendor.d" "$glvnd/lib64/dri" "$glvnd/lib64/gbm"
touch "$glvnd/lib64/libEGL_mesa.so.0" "$glvnd/lib64/libGLX_mesa.so.0"
write_manifest "$glvnd/share/glvnd/egl_vendor.d/50_mesa.json" libEGL_mesa.so.0

export VK_DRIVER_FILES=/old/driver.json VK_ICD_FILENAMES=/old/legacy.json
export VK_LOADER_DRIVERS_SELECT=old VK_LOADER_DRIVERS_DISABLE='*'
export __EGL_VENDOR_LIBRARY_FILENAMES=/old/egl.json __GLX_VENDOR_LIBRARY_NAME=old
export MESA_LOADER_DRIVER_OVERRIDE=old LIBGL_ALWAYS_SOFTWARE=1
export LIBGL_DRIVERS_PATH=/old/dri GBM_BACKENDS_PATH=/old/gbm
export DISPLAY=:37 WAYLAND_DISPLAY=fixture-wayland
export LD_LIBRARY_PATH=/old/libraries
"$launcher" --prefix "$glvnd" --driver zink -- env > "$work/glvnd.env"
grep -Fxq 'MESA_LOADER_DRIVER_OVERRIDE=zink' "$work/glvnd.env"
grep -Fxq '__GLX_VENDOR_LIBRARY_NAME=mesa' "$work/glvnd.env"
grep -Fxq "VK_DRIVER_FILES=$glvnd/share/vulkan/icd.d/panfrost_icd.json" "$work/glvnd.env"
grep -Fxq "LD_LIBRARY_PATH=$glvnd/lib64:/old/libraries" "$work/glvnd.env"
grep -Fxq "LIBGL_DRIVERS_PATH=$glvnd/lib64/dri" "$work/glvnd.env"
grep -Fxq "GBM_BACKENDS_PATH=$glvnd/lib64/gbm" "$work/glvnd.env"
grep -Fxq 'DISPLAY=:37' "$work/glvnd.env"
grep -Fxq 'WAYLAND_DISPLAY=fixture-wayland' "$work/glvnd.env"
if grep -Eq '^(VK_LOADER_DRIVERS_SELECT|VK_LOADER_DRIVERS_DISABLE|LIBGL_ALWAYS_SOFTWARE)=' "$work/glvnd.env"; then
    exit 1
fi
[ "$__GLX_VENDOR_LIBRARY_NAME" = old ]
[ "$VK_LOADER_DRIVERS_DISABLE" = '*' ]

expect_failure 'the prefix must be an absolute path' --prefix '' -- true

stage_panvk "$standalone" lib '../../../lib/libvulkan_panfrost.so'
touch "$standalone/lib/libEGL.so.1"
"$launcher" --prefix "$standalone" -- env > "$work/standalone.env"
grep -Fxq "LD_LIBRARY_PATH=$standalone/lib:/old/libraries" "$work/standalone.env"
if grep -Eq '^(__EGL_VENDOR_LIBRARY_FILENAMES|__GLX_VENDOR_LIBRARY_NAME|MESA_LOADER_DRIVER_OVERRIDE|LIBGL_DRIVERS_PATH)=' "$work/standalone.env"; then
    exit 1
fi

for provider in t70-mesa t70-mesa-alpine; do
    root="$work/installed-$provider"
    installed="$root/opt/$provider"
    stage_panvk "$installed" lib '../../../lib/libvulkan_panfrost.so'
    touch "$installed/lib/libEGL.so.1"
    mkdir -p "$installed/bin" "$root/usr/bin"
    cp "$launcher" "$installed/bin/mesa-run"
    ln -s "../../opt/$provider/bin/mesa-run" "$root/usr/bin/t70-mesa-run"
    (
        PATH="$root/usr/bin:$PATH"
        t70-mesa-run -- env > "$work/installed.env"
    )
    grep -Fxq "LD_LIBRARY_PATH=$installed/lib:/old/libraries" "$work/installed.env"
    grep -Fxq "VK_DRIVER_FILES=$installed/share/vulkan/icd.d/panfrost_icd.json" "$work/installed.env"
done

stage_panvk "$relocated" lib64 "$glvnd/lib64/libvulkan_panfrost.so"
expect_failure 'does not select the library installed under' --prefix "$relocated" -- true
write_manifest "$relocated/share/vulkan/icd.d/panfrost_icd.json" '../../../lib64/libvulkan_panfrost.so'
rm "$relocated/lib64/libvulkan_panfrost.so"
ln -s "$glvnd/lib64/libvulkan_panfrost.so" "$relocated/lib64/libvulkan_panfrost.so"
expect_failure 'does not select the library installed under' --prefix "$relocated" -- true

mkdir -p "$glvnd/lib"
touch "$glvnd/lib/libvulkan_panfrost.so"
expect_failure 'multiple PanVK library directories' --prefix "$glvnd" -- true

printf '%s\n' 'Installed launchers, stale selectors, standalone EGL, escaped ICD targets, mixed prefixes, and parent environment passed.'
