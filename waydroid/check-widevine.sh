#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
#
# What Widevine needs on the T70 under Ubuntu Touch, read only:
#   sudo sh check-widevine.sh            reads state, writes nothing
#   sudo sh check-widevine.sh --query    also asks the Widevine HAL which
#                                        security levels it supports, which
#                                        makes it load OEMCrypto (the CDM may
#                                        then create its files under
#                                        /data/vendor/mediadrm)
# It prints no keybox contents and no device identifiers: TEE storage is
# reported as present or absent with an entry count, and long hex strings and
# numbers in log lines are masked.
#
# The Widevine HAL is the stock vendor's: the APEX com.google.android.widevine
# (android.hardware.drm-service.widevine, AIDL IDrmFactory/widevine) loading
# liboemcrypto.so from com.mediatek.oemcrypto, which talks to the TrustKernel
# TEE (tkcore, teed, TAs in /vendor/app/t6) through /dev/drm_wv, /dev/gz_kree
# and /dev/teeperf; the keybox path is under /mnt/vendor/persist.
set -u
query=
[ "${1:-}" = --query ] && query=1
[ "$(id -u)" = 0 ] || { echo "run with sudo: it attaches to the Android container" >&2; exit 1; }

attach() { lxc-attach -n android -- /system/bin/sh -c "$1" 2>/dev/null; }
mask() { sed -E 's/[0-9A-Fa-f]{12,}/<hex>/g; s/[0-9]{9,}/<num>/g'; }

echo "== kernel modules (TrustKernel TEE, GenieZone)"
for m in tkcore tkcore_drv teeperf gz_main_mod gz_trusty_mod gz_tz_system gz_ipc_mod; do
    if grep -q "^$m " /proc/modules; then echo "$m loaded"; else echo "$m not loaded"; fi
done

echo "== device nodes"
for n in /dev/tkcoredrv /dev/tkcore_client /dev/tkcore_admin /dev/drm_wv /dev/gz_kree /dev/teeperf \
         /dev/dma_heap/mtk_svp_region /dev/dma_heap/mtk_svp_page-uncached \
         /dev/binder /dev/hwbinder /dev/anbox-binder /dev/anbox-hwbinder /dev/anbox-vndbinder; do
    if [ -e "$n" ]; then stat -c '%n %A %U:%G' "$n"; else echo "$n missing"; fi
done

echo "== boot and TEE state (an unlocked bootloader may cost L1)"
for p in ro.boot.verifiedbootstate ro.boot.vbmeta.device_state ro.boot.flash.locked \
         persist.vendor.mtk_keybox_enable persist.vendor.mtk_rpmb_disable \
         vendor.trustkernel.fs.state vendor.trustkernel.fs.mode; do
    printf '%s=%s\n' "$p" "$(attach "getprop $p")"
done

echo "== Android container: TEE daemon, DRM and codec services running"
attach 'ps -A -o NAME' | grep -E '^(teed|.*drm-service\.(widevine|clearkey).*|.*keymint.*trustkernel.*|.*media\.c2.*)$' | sort -u

echo "== Android container: vendor APEXes active"
attach 'ls -d /apex/com.google.android.widevine* /apex/com.mediatek.oemcrypto* 2>/dev/null'

echo "== host servicemanager: DRM and Codec2 services"
attach 'service list' | grep -oE 'android\.hardware\.(drm\.IDrmFactory|media\.c2\.IComponentStore)/[A-Za-z0-9_.-]+' | sort -u

echo "== TEE and DRM storage, present or absent (no contents)"
for d in /mnt/vendor/persist /mnt/vendor/persist/t6 /mnt/vendor/protect_f/tee /data/vendor/t6 /data/vendor/mediadrm; do
    r=$(attach "if [ -d $d ]; then ls $d | wc -l; else echo absent; fi")
    echo "$d: ${r:-unreadable}"
done

echo "== Waydroid"
if command -v waydroid > /dev/null; then
    waydroid status 2>/dev/null | grep -E '^(Session|Container|Vendor type)'
    [ -f /var/lib/waydroid/waydroid.cfg ] && grep -E '^(vendor_type|system_ota|vendor_ota|images_path) ' /var/lib/waydroid/waydroid.cfg
    for f in /var/lib/waydroid/host-permissions /var/lib/waydroid/overlay/vendor/etc/vintf/manifest/manifest_host.xml; do
        [ -e "$f" ] && echo "$f present"
    done
else
    echo "waydroid not installed"
fi

if [ -n "$query" ]; then
    echo "== Widevine IDrmFactory.getSupportedCryptoSchemes (transaction 3)"
    echo "   per mime type: minLevel, maxLevel; 1-2 = L3 (software), 3-4 = L2, 5 = L1 (HW_SECURE_ALL)"
    attach 'service call android.hardware.drm.IDrmFactory/widevine 3' | mask
fi

echo "== Widevine and OEMCrypto log lines (identifiers masked)"
attach 'logcat -d -b main,system' \
    | grep -iE 'oemcrypto|wvcdm|widevine|falling back to l3|root of trust|security level|tkcore|teed' \
    | grep -viE 'device.?id|serial|imei|token' | mask | tail -40
