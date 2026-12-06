#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# Exercise the session and greeter entry points with isolated manifest paths.
set -eu

repo=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)
overlay=$repo/overlay/system
root=$(mktemp -d)
trap 'rm -rf "$root"' EXIT

libexec=/usr/libexec/t70pro
generator=/usr/lib/systemd/user-environment-generators/65-t70-gfx-mode
mkdir -p "$root$libexec" "$root${generator%/*}" "$root/bin"
for script in "$libexec/mesa-runtime" "$libexec/kms-vulkan" \
    "$libexec/kms-greeter" "$libexec/gfx-mode" "$generator"; do
    sed -e "s|/usr/libexec/t70pro|$root$libexec|g" \
        -e "s|/usr/share/t70pro|$overlay/usr/share/t70pro|g" \
        -e "s|/usr/share/glvnd|$root/usr/share/glvnd|g" \
        -e "s|/usr/share/vulkan|$root/usr/share/vulkan|g" \
        -e "s|/usr/share/mesa-vulkan-panvk-v9|$root/usr/share/mesa-vulkan-panvk-v9|g" \
        -e "s|/usr/local/share|$root/usr/local/share|g" \
        -e "s|/etc/glvnd|$root/etc/glvnd|g" \
        -e "s|/etc/vulkan|$root/etc/vulkan|g" \
        -e "s|/etc/t70pro|$root/etc/t70pro|g" \
        -e "s|/run/t70pro|$root/run/t70pro|g" "$overlay$script" > "$root$script"
    chmod +x "$root$script"
done
printf '#!/bin/sh\necho aarch64\n' > "$root/bin/uname"
printf '#!/bin/sh\nexit 0\n' > "$root$libexec/kms-planes"
chmod +x "$root/bin/uname" "$root$libexec/kms-planes"
export PATH="$root/bin:$PATH"

expect() {
    if [ "$1" != "$2" ]; then
        printf 'Expected <%s>, got <%s>\n' "$1" "$2" >&2
        exit 1
    fi
}

manifest() {
    mkdir -p "${1%/*}"
    printf '{}\n' > "$1"
}

session_egl() {
    "$root$generator" | sed -n 's/^__EGL_VENDOR_LIBRARY_FILENAMES=//p'
}

session_vulkan() {
    "$root$libexec/kms-vulkan" env | sed -n 's/^VK_DRIVER_FILES=//p'
}

std_egl=$root/usr/share/glvnd/egl_vendor.d/50_mesa.json
local_egl=$root/usr/local/share/glvnd/egl_vendor.d/50_mesa.json
std_icd=$root/usr/share/vulkan/icd.d/panfrost_icd.json
arch_icd=$root/usr/share/vulkan/icd.d/panfrost_icd.aarch64.json
other_icd=$root/usr/share/vulkan/icd.d/panfrost_icd.x86_64.json
legacy_icd=$root/usr/share/mesa-vulkan-panvk-v9/icd.d/panfrost_icd.aarch64.json
manifest "$std_egl"
manifest "$other_icd"
mkdir -p "$root/run/t70pro"

# H leaves both loader settings alone, even with a Mesa installation.
expect '' "$(session_egl)"
expect '' "$(session_vulkan)"
printf 'kms\n' > "$root/run/t70pro/gfx-mode"
expect "$std_egl" "$(session_egl)"
expect '' "$(session_vulkan)"

manifest "$std_icd"
expect "$std_icd" "$(session_vulkan)"
manifest "$arch_icd"
expect "$arch_icd" "$(session_vulkan)"
manifest "$legacy_icd"
expect "$legacy_icd" "$(session_vulkan)"
expect "$legacy_icd" "$("$root$libexec/kms-vulkan" run printenv VK_ICD_FILENAMES)"

# An installation under /usr/local is found when /usr has no Mesa manifest.
rm "$std_egl"
manifest "$local_egl"
expect "$local_egl" "$(session_egl)"

# Custom paths cover a distro-specific filename or a private install prefix.
custom_egl=$root/opt/mesa/share/mesa-egl.json
custom_icd=$root/opt/mesa/share/mesa-vulkan.json
manifest "$custom_egl"
manifest "$custom_icd"
mkdir -p "$root/etc/t70pro"
printf 'MESA_EGL_MANIFEST=%s\nPANVK_MANIFEST=%s\n' "$custom_egl" "$custom_icd" \
    > "$root/etc/t70pro/mesa-runtime.conf"
expect "$custom_egl" "$(session_egl)"
expect "$custom_egl" "$("$root$libexec/kms-greeter" printenv __EGL_VENDOR_LIBRARY_FILENAMES)"
expect "$custom_icd" "$(session_vulkan)"
rm "$custom_icd"
expect '' "$(session_vulkan)"

echo 'Mesa runtime paths passed'
