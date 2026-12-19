#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Build the Teclast T70 Pro boot images and device tarball with
# halium-generic-adaptation-build-tools, from the kernel, modules and device
# tree host/build-kleaf.sh builds:
#   host/build-kleaf.sh                    (once, and when the kernel changes)
#   ./build.sh [-o output directory]       (default T70_OUT, host/paths.sh)
# The checkout is only read. The build runs in T70_DEVICE_WORK/tree, made
# afresh each time from the checkout's tracked files as the working tree has
# them; the generated overlay files (the second stage modules, umtprd, the
# user-mode helper, Waydroid's T70 files) go into that copy, the build tools
# at the commit pinned below into its build/, and their downloads into
# T70_DEVICE_WORK/workdir, which is kept between builds.
# T70_KLEAF_DIST names a Kleaf dist dir other than T70_KLEAF's.
# T70_RECOVERY_OTA_CERT and T70_RECOVERY_OTA_CERT_SHA256 select the one
# public certificate trusted by the recovery built in this invocation.
set -e
here="$(cd -- "$(dirname -- "$0")" && pwd)"
. "$here/host/paths.sh"
out="$T70_OUT"
while getopts o: opt; do
    case "$opt" in
    o) out="$OPTARG" ;;
    *) echo "usage: $0 [-o output directory]" >&2; exit 2 ;;
    esac
done
shift $((OPTIND - 1))
[ $# -eq 0 ] || { echo "usage: $0 [-o output directory]" >&2; exit 2; }
tree="$T70_DEVICE_WORK/tree"
workdir="$T70_DEVICE_WORK/workdir"

# halium-generic-adaptation-build-tools main, which builds natively on arm64
# hosts, with the GKI vendor module support of the branch the Halium 16
# reference port builds with (personal/notkit/build-kleaf-modules), plus
# deviceinfo_kernel_prebuilt_dir for a kernel built elsewhere and the
# recovery OTA trust store (T70_RECOVERY_OTA_TRUST_ZIP), from the t70pro
# branch of the fork; T70_BUILD_TOOLS_DIR is a checkout of it.
BUILD_TOOLS="${BUILD_TOOLS:-https://git.hanast.dev/lexia/halium-generic-adaptation-build-tools.git}"
build_tools_rev=f382874548bdcd7e95bc10a47e341f203fb97de5
if [ ! -d "$T70_BUILD_TOOLS_DIR/.git" ]; then
    git clone -q -b t70pro "$BUILD_TOOLS" "$T70_BUILD_TOOLS_DIR"
fi
git -C "$T70_BUILD_TOOLS_DIR" cat-file -e "$build_tools_rev^{commit}" 2>/dev/null ||
    git -C "$T70_BUILD_TOOLS_DIR" fetch -q "$BUILD_TOOLS" t70pro
git -C "$T70_BUILD_TOOLS_DIR" cat-file -e "$build_tools_rev^{commit}" || {
    echo "$T70_BUILD_TOOLS_DIR has no build tools commit $build_tools_rev" >&2; exit 1; }

# The build tree. git stash create commits the uncommitted changes to
# tracked files without touching the checkout; untracked files stay out.
rm -rf "$tree"
mkdir -p "$tree/build" "$workdir/downloads" "$out"
src_rev="$(git -C "$here" stash create)"
(set -o pipefail
 git -C "$here" archive "${src_rev:-HEAD}" | tar -xf - -C "$tree"
 git -C "$T70_BUILD_TOOLS_DIR" archive "$build_tools_rev" | tar -xf - -C "$tree/build")

if [ -n "${T70_RECOVERY_OTA_CERT:-}${T70_RECOVERY_OTA_CERT_SHA256:-}" ]; then
    : "${T70_RECOVERY_OTA_CERT:?Set the recovery OTA public certificate}"
    : "${T70_RECOVERY_OTA_CERT_SHA256:?Set the SHA-256 of the certificate in DER form}"
    python3 -I "$tree/tools/make-recovery-ota-trust.py" \
        "$T70_RECOVERY_OTA_CERT" "$T70_RECOVERY_OTA_CERT_SHA256" "$T70_DEVICE_WORK/otacerts.zip"
    export T70_RECOVERY_OTA_TRUST_ZIP="$T70_DEVICE_WORK/otacerts.zip"
else
    rm -f "$T70_DEVICE_WORK/otacerts.zip"
    unset T70_RECOVERY_OTA_TRUST_ZIP
fi

# The kernel, every module and the device tree come from the Kleaf dist; the
# build tools take it as a prebuilt kernel (KERNEL_PREBUILT_DIR, in place of
# deviceinfo_kernel_prebuilt_dir).
dist="$(realpath -m "$T70_KLEAF_DIST")"
[ -f "$dist/Image.lz4" ] || {
    echo "No Kleaf dist in $dist: run host/build-kleaf.sh, or set T70_KLEAF_DIST." >&2; exit 1; }
export KERNEL_PREBUILT_DIR="$dist"
if compgen -G "$tree/vendor-ramdisk-overlay/lib/modules/*.ko" > /dev/null; then
    echo "vendor-ramdisk-overlay/lib/modules has .ko files; it takes only the module lists." >&2
    exit 1
fi

# The second stage modules: system_dlkm and vendor_dlkm as on stock, in the
# Halium overlay store, for the Android container's init.insmod.sh; and
# gpu-sched and panfrost for the panfrost GPU mode (t70pro-gpu-mode), outside
# both, loaded only by /usr/libexec/t70pro/gpu-panfrost, with that mode's
# vendor_dlkm lists for the container (without the MediaTek GPU stack,
# modules/panfrost.vendor_dlkm.exclude), bound by gpu-panfrost-android.
python3 -I "$tree/tools/dlkm-modules.py" "$dist" "$tree/overlay/system/usr/share/halium-overlay" \
    "$tree/overlay/system/usr/lib/t70pro/panfrost"

# uMTP-Responder serves MTP for usb-moded's mtp modes (overlay
# etc/usb-moded); the Volla ports ship a binary of it, this port builds it.
umtprd_tag=umtprd-1.6.8
umtprd_commit=149efca9d5e236171e770938174a6064edbf44f7
umtprd_src="$workdir/downloads/uMTP-Responder"
[ -d "$umtprd_src" ] || git clone -q --depth 1 -b "$umtprd_tag" \
    https://github.com/viveris/uMTP-Responder.git "$umtprd_src"
[ "$(git -C "$umtprd_src" rev-parse HEAD)" = "$umtprd_commit" ] || {
    echo "uMTP-Responder $umtprd_tag is not $umtprd_commit" >&2; exit 1; }
umtprd_cc=gcc
[ "$(uname -m)" = aarch64 ] || umtprd_cc=aarch64-linux-gnu-gcc
make -C "$umtprd_src" CC="$umtprd_cc"
install -D -m 0755 "$umtprd_src/umtprd" "$tree/overlay/system/usr/bin/umtprd"

# The kernel's static user-mode helper (CONFIG_STATIC_USERMODEHELPER_PATH in
# the kernel's t70pro-halium.config): runs systemd-coredump for crash dumps
# and refuses every other helper call, from tools/usermode-helper.
umh_cc=gcc
[ "$(uname -m)" = aarch64 ] || umh_cc=aarch64-linux-gnu-gcc
mkdir -p "$tree/overlay/system/usr/libexec/t70pro"
"$umh_cc" -O2 -Wall -Wextra -Werror -static -o "$tree/overlay/system/usr/libexec/t70pro/usermode-helper" \
    "$tree/tools/usermode-helper/usermode-helper.c"

# Waydroid's T70 files: the hwcomposer and the Mesa vendor image paired with
# the Waydroid system image, Waydroid build outputs pinned by
# waydroid/t70pro-extra.sha256. The build stops when they are missing.
"$tree/waydroid/stage-t70pro-extra.sh" "$tree/overlay/system"

# The UBports recovery built on Halium 16 (bootable/recovery from the
# halium-16.0 port of halium_bootable_recovery, target recoveryramdisk of
# halium_arm64), in place of the Halium 14 one the build tools download.
if [ -n "${T70_RECOVERY_RAMDISK:-}" ]; then
    if ! cmp -s "$T70_RECOVERY_RAMDISK" "$workdir/downloads/ramdisk-recovery.img"; then
        cp "$T70_RECOVERY_RAMDISK" "$workdir/downloads/ramdisk-recovery.img"
    fi
fi

cd "$tree"
./build/build.sh -b "$workdir" -o "$out"
