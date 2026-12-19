#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Build the Teclast T70 Pro boot images and device tarball with
# halium-generic-adaptation-build-tools, from the kernel, modules and device
# tree host/build-kleaf.sh builds:
#   host/build-kleaf.sh                    (once, and when the kernel changes)
#   ./build.sh [-b workdir] [output directory]
# T70_KLEAF_DIST names a Kleaf dist dir other than deviceinfo's.
# T70_RECOVERY_OTA_CERT and T70_RECOVERY_OTA_CERT_SHA256 select the one
# public certificate trusted by the recovery built in this invocation.
set -e
here="$(cd -- "$(dirname -- "$0")" && pwd)"
BUILD_DIR=workdir
args=("$@")
while [ $# -gt 0 ]; do
    case "$1" in
    (-b) BUILD_DIR="$2"; shift;;
    esac
    shift
done

t70_ota_work=
if [ -n "${T70_RECOVERY_OTA_CERT:-}${T70_RECOVERY_OTA_CERT_SHA256:-}" ]; then
    : "${T70_RECOVERY_OTA_CERT:?Set the recovery OTA public certificate}"
    : "${T70_RECOVERY_OTA_CERT_SHA256:?Set the SHA-256 of the certificate in DER form}"
    t70_ota_work=$(mktemp -d)
    trap 'rm -rf -- "$t70_ota_work"' EXIT
    python3 -I "$here/tools/make-recovery-ota-trust.py" \
        "$T70_RECOVERY_OTA_CERT" "$T70_RECOVERY_OTA_CERT_SHA256" "$t70_ota_work/otacerts.zip"
fi

# The kernel, every module and the device tree come from the Kleaf dist; the
# build tools take it as a prebuilt kernel (deviceinfo_kernel_prebuilt_dir).
if [ -n "${T70_KLEAF_DIST:-}" ]; then
    KERNEL_PREBUILT_DIR="$(realpath "$T70_KLEAF_DIST")"
    export KERNEL_PREBUILT_DIR
fi
dist="${KERNEL_PREBUILT_DIR:-$here/$(. "$here/deviceinfo" && echo "$deviceinfo_kernel_prebuilt_dir")}"
[ -f "$dist/Image.lz4" ] || {
    echo "No Kleaf dist in $dist: run host/build-kleaf.sh, or set T70_KLEAF_DIST." >&2; exit 1; }
if compgen -G "$here/vendor-ramdisk-overlay/lib/modules/*.ko" > /dev/null; then
    echo "vendor-ramdisk-overlay/lib/modules has .ko files; it takes only the module lists." >&2
    exit 1
fi

# The second stage modules: system_dlkm and vendor_dlkm as on stock, in the
# Halium overlay store, for the Android container's init.insmod.sh; and
# gpu-sched and panfrost for the panfrost GPU mode (t70pro-gpu-mode), outside
# both, loaded only by /usr/libexec/t70pro/gpu-panfrost, with that mode's
# vendor_dlkm lists for the container (without the MediaTek GPU stack,
# modules/panfrost.vendor_dlkm.exclude), bound by gpu-panfrost-android.
python3 -I "$here/tools/dlkm-modules.py" "$dist" "$here/overlay/system/usr/share/halium-overlay" \
    "$here/overlay/system/usr/lib/t70pro/panfrost"

# uMTP-Responder serves MTP for usb-moded's mtp modes (overlay
# etc/usb-moded); the Volla ports ship a binary of it, this port builds it.
umtprd_tag=umtprd-1.6.8
umtprd_commit=149efca9d5e236171e770938174a6064edbf44f7
if [ ! -x "$here/overlay/system/usr/bin/umtprd" ]; then
    umtprd_src="$here/$BUILD_DIR/downloads/uMTP-Responder"
    [ -d "$umtprd_src" ] || git clone -q --depth 1 -b "$umtprd_tag" \
        https://github.com/viveris/uMTP-Responder.git "$umtprd_src"
    [ "$(git -C "$umtprd_src" rev-parse HEAD)" = "$umtprd_commit" ] || {
        echo "uMTP-Responder $umtprd_tag is not $umtprd_commit" >&2; exit 1; }
    umtprd_cc=gcc
    [ "$(uname -m)" = aarch64 ] || umtprd_cc=aarch64-linux-gnu-gcc
    make -C "$umtprd_src" CC="$umtprd_cc"
    install -D -m 0755 "$umtprd_src/umtprd" "$here/overlay/system/usr/bin/umtprd"
fi

# The kernel's static user-mode helper (CONFIG_STATIC_USERMODEHELPER_PATH in
# the kernel's t70pro-halium.config): runs systemd-coredump for crash dumps
# and refuses every other helper call, from tools/usermode-helper.
umh_cc=gcc
[ "$(uname -m)" = aarch64 ] || umh_cc=aarch64-linux-gnu-gcc
mkdir -p "$here/overlay/system/usr/libexec/t70pro"
"$umh_cc" -O2 -Wall -Wextra -Werror -static -o "$here/overlay/system/usr/libexec/t70pro/usermode-helper" \
    "$here/tools/usermode-helper/usermode-helper.c"

# Waydroid's T70 files: the hwcomposer and the Mesa vendor image paired with
# the Waydroid system image, Waydroid build outputs pinned by
# waydroid/t70pro-extra.sha256. The build stops when they are missing.
"$here/waydroid/stage-t70pro-extra.sh" "$here/overlay/system"

# The UBports recovery built on Halium 16 (bootable/recovery from the
# halium-16.0 port of halium_bootable_recovery, target recoveryramdisk of
# halium_arm64), in place of the Halium 14 one the build tools download.
if [ -n "${T70_RECOVERY_RAMDISK:-}" ]; then
    mkdir -p "$here/$BUILD_DIR/downloads"
    if ! cmp -s "$T70_RECOVERY_RAMDISK" "$here/$BUILD_DIR/downloads/ramdisk-recovery.img"; then
        cp "$T70_RECOVERY_RAMDISK" "$here/$BUILD_DIR/downloads/ramdisk-recovery.img"
    fi
fi

# halium-generic-adaptation-build-tools main, which builds natively on arm64
# hosts, with the GKI vendor module support of the branch the Halium 16
# reference port builds with (personal/notkit/build-kleaf-modules), plus
# deviceinfo_kernel_prebuilt_dir for a kernel built elsewhere.
BUILD_TOOLS="${BUILD_TOOLS:-https://git.hanast.dev/lexia/halium-generic-adaptation-build-tools.git}"
BUILD_TOOLS_BRANCH="${BUILD_TOOLS_BRANCH:-t70pro}"
[ -d build ] || git clone -b "$BUILD_TOOLS_BRANCH" "$BUILD_TOOLS" build
if [ -n "$t70_ota_work" ]; then
    mkdir "$t70_ota_work/build"
    (set -o pipefail; git -C build archive HEAD | tar -xf - -C "$t70_ota_work/build")
    git -C "$t70_ota_work/build" apply "$here/patches/adaptation-tools/0001-install-recovery-ota-trust.patch"
    T70_RECOVERY_OTA_TRUST_ZIP="$t70_ota_work/otacerts.zip" "$t70_ota_work/build/build.sh" "${args[@]}"
else
    ./build/build.sh "${args[@]}"
fi
