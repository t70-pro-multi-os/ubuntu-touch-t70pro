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
vulkan_generator=/usr/lib/systemd/user-environment-generators/66-t70-kms-vulkan
profile=/etc/profile.d/t70pro-kms-vulkan.sh
mkdir -p "$root$libexec" "$root${generator%/*}" "$root/bin"
mkdir -p "$root${profile%/*}"
for script in "$libexec/mesa-runtime" "$libexec/kms-vulkan" \
    "$libexec/kms-greeter" "$libexec/mesa-lomiri" "$libexec/gpu-panfrost-libs" \
    "$libexec/gfx-mode" "$generator" "$vulkan_generator" "$profile"; do
    sed -e "s|/usr/libexec/t70pro|$root$libexec|g" \
        -e "s|/usr/bin/python3|$(command -v python3)|g" \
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
printf '#!/bin/sh\nexit 1\n' > "$root/bin/mountpoint"
printf '#!/bin/sh\nprintf "%%s\\n" "$*">>"%s"\n' "$root/mount.log" > "$root/bin/mount"
chmod +x "$root/bin/"* "$root$libexec/kms-planes"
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

session_loader_paths() {
    {
        "$root$generator"
        "$root$vulkan_generator"
    } | grep -E '^(LD_LIBRARY_PATH|__EGL_VENDOR_LIBRARY_FILENAMES|VK_DRIVER_FILES|VK_ICD_FILENAMES)=' || true
}

lomiri_egl() {
    "$root$libexec/mesa-lomiri" printenv __EGL_VENDOR_LIBRARY_FILENAMES
}

diagnostic_vulkan() {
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
expect '' "$(session_loader_paths)"
expect '' "$(lomiri_egl)"
expect '' "$(diagnostic_vulkan)"
printf 'kms\n' > "$root/run/t70pro/gfx-mode"
expect '' "$(session_loader_paths)"
expect "$std_egl" "$(lomiri_egl)"
expect '' "$(diagnostic_vulkan)"

manifest "$std_icd"
expect "$std_icd" "$(diagnostic_vulkan)"
manifest "$arch_icd"
expect "$arch_icd" "$(diagnostic_vulkan)"
manifest "$legacy_icd"
expect "$legacy_icd" "$(diagnostic_vulkan)"
expect "$legacy_icd" "$("$root$libexec/kms-vulkan" run printenv VK_ICD_FILENAMES)"

# An installation under /usr/local is found when /usr has no Mesa manifest.
rm "$std_egl"
manifest "$local_egl"
expect "$local_egl" "$(lomiri_egl)"

# Custom paths cover a distro-specific filename or a private install prefix.
custom_egl=$root/opt/mesa/share/mesa-egl.json
custom_icd=$root/opt/mesa/share/mesa-vulkan.json
custom_lib=$root/opt/mesa/lib64
manifest "$custom_egl"
manifest "$custom_icd"
mkdir -p "$custom_lib"
: > "$custom_lib/libEGL_mesa.so.0"
mkdir -p "$root/etc/t70pro"
printf 'MESA_EGL_MANIFEST=%s\nPANVK_MANIFEST=%s\nMESA_LIB_DIR=%s\n' "$custom_egl" "$custom_icd" "$custom_lib" \
    > "$root/etc/t70pro/mesa-runtime.conf"
export LD_LIBRARY_PATH="$root/inherited"
expect '' "$(session_loader_paths)"
expect "$custom_egl" "$(lomiri_egl)"
expect "$custom_lib:$LD_LIBRARY_PATH" "$("$root$libexec/mesa-lomiri" printenv LD_LIBRARY_PATH)"
expect 'PAN_I_WANT_A_BROKEN_VULKAN_DRIVER=1' "$("$root$vulkan_generator" | grep '^PAN_I_WANT_')"
expect 'unset,unset,unset,1' "$(sh -c '
    . "$1"
    printf "%s,%s,%s,%s" "${__EGL_VENDOR_LIBRARY_FILENAMES-unset}" \
        "${VK_DRIVER_FILES-unset}" "${VK_ICD_FILENAMES-unset}" \
        "${PAN_I_WANT_A_BROKEN_VULKAN_DRIVER-unset}"
' sh "$root$profile")"
expect "$custom_egl" "$("$root$libexec/kms-greeter" printenv __EGL_VENDOR_LIBRARY_FILENAMES)"
expect "$custom_lib:$LD_LIBRARY_PATH" "$("$root$libexec/kms-greeter" printenv LD_LIBRARY_PATH)"
expect "$custom_icd" "$(diagnostic_vulkan)"
expect "$custom_lib:$LD_LIBRARY_PATH" "$("$root$libexec/kms-vulkan" run printenv LD_LIBRARY_PATH)"
expect 'unset,unset,unset' "$(env VK_ADD_DRIVER_FILES=old VK_LOADER_DRIVERS_DISABLE='*' \
    VK_LOADER_DRIVERS_SELECT=old "$root$libexec/kms-vulkan" run sh -c \
    'printf "%s,%s,%s" "${VK_ADD_DRIVER_FILES-unset}" "${VK_LOADER_DRIVERS_DISABLE-unset}" "${VK_LOADER_DRIVERS_SELECT-unset}"')"

printf 'hwc\n' > "$root/run/t70pro/gfx-mode"
expect '' "$(session_loader_paths)"
expect '' "$(lomiri_egl)"
expect "$LD_LIBRARY_PATH" "$("$root$libexec/mesa-lomiri" printenv LD_LIBRARY_PATH)"
expect '' "$(diagnostic_vulkan)"
expect '' "$("$root$vulkan_generator")"
printf 'kbase\n' > "$root/run/t70pro/gpu-mode"
"$root$libexec/gpu-panfrost-libs" >/dev/null
test ! -e "$root/mount.log"
printf 'kms\n' > "$root/run/t70pro/gfx-mode"
printf 'panfrost\n' > "$root/run/t70pro/gpu-mode"

blob_icd="${arch_icd%/*}/hybris_vulkan_wrapper.aarch64.json"
printf '{"ICD":{"library_path":"libvulkan_wrapper.so"}}\n' > "$blob_icd"
printf '{"ICD":{"library_path":"../lib64/libvulkan_panfrost.so"}}\n' > "$custom_icd"
"$root$libexec/gpu-panfrost-libs" >/dev/null
staging="$root/run/t70pro/panfrost-libs${arch_icd%/*}"
test -f "$staging/${custom_icd##*/}"
test ! -e "$staging/${blob_icd##*/}"
test -f "$blob_icd"
grep -F -- "--bind $staging ${arch_icd%/*}" "$root/mount.log" >/dev/null
expect "${custom_icd%/*}/../lib64/libvulkan_panfrost.so" "$(python3 -c '
import json, sys
with open(sys.argv[1]) as manifest:
    print(json.load(manifest)["ICD"]["library_path"])
' "$staging/${custom_icd##*/}")"
rm "$custom_lib/libEGL_mesa.so.0"
expect '' "$(session_loader_paths)"
expect "$LD_LIBRARY_PATH" "$("$root$libexec/kms-greeter" printenv LD_LIBRARY_PATH 2>/dev/null)"
rm "$custom_icd"
expect '' "$(diagnostic_vulkan)"

echo 'Mesa runtime paths passed'
