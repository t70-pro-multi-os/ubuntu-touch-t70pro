#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
#
# The Halium 16 pieces of the system image, built from source as UBports'
# generic_arm64 CI job does: the GSI (halium_arm64, lunch
# lineage_halium_arm64-bp4a-userdebug) packed like its build-tarball.sh, and
# the UBports recovery on Halium 16, which the CI does not build yet.
#   host/build-halium.sh <Halium 16 tree> <output directory>
# Writes halium_halium_arm64.tar.xz (system/var/lib/lxc/android/
# android-rootfs.img, shrunk to its minimum) and ramdisk-recovery.img.
#
# The tree is a Halium 16 checkout (github.com/Halium/android halium-16.0,
# with the arm64 host changes of LineagePorts/android when built on arm64).
# The script puts in device/halium/halium_arm64 and, for bootable/recovery,
# the halium-16.0 port of halium_bootable_recovery, both pinned. The recovery
# comes from t70-pro-multi-os/halium_bootable_recovery: that port with
# "Apply update" back in the main menu (Apply from ADB, the SD card), since
# this port installs its builds as update.zip packages through the recovery.
# vendor/halium/libhybris comes from t70-pro-multi-os/libhybris: Halium's at
# the manifest's commit (7598b31) plus the HWC2 compat layer's layer z-order
# and changed composition types, which lomiri-system-compositor's overlay
# planes need (only used when those are switched on).
set -euo pipefail
tree="$(realpath "${1:?Halium 16 tree}")"
out="$(realpath -m "${2:?output directory}")"
device_rev=8dbc6dc51d521c8e0f89331148a3b13007f58c3c
recovery_rev=ca6bd774a1939b7014d7a5ece7398c1ebefe0ef6
libhybris_rev=36835bbceeee40837f0bdbae536803aed9202df8
mediaprovider_rev=d04629507175fed3b0bfd1ea060a376f9d454977

pin() {
    local dir="$1" url="$2" branch="$3" rev="$4"
    [ -d "$dir/.git" ] || git clone -q -b "$branch" "$url" "$dir"
    git -C "$dir" cat-file -e "$rev^{commit}" 2>/dev/null || git -C "$dir" fetch -q "$url" "$branch"
    git -C "$dir" checkout -q --detach "$rev"
}
pin "$tree/device/halium/halium_arm64" https://github.com/Halium/android_device_halium_halium_arm64 \
    halium-16.0 "$device_rev"
pin "$tree/bootable/recovery" https://github.com/t70-pro-multi-os/halium_bootable_recovery \
    t70pro "$recovery_rev"
pin "$tree/vendor/halium/libhybris" https://github.com/t70-pro-multi-os/libhybris \
    t70pro "$libhybris_rev"
# The GSI's framework needs MediaProvider's exported aconfig flags
# (mediaprovider_exported_aconfig_flag_lib), but the Halium manifest leaves
# packages/providers/* out. A local manifest keeps it in the repo checkout,
# also across repo syncs of other layouts in the same tree.
mkdir -p "$tree/.repo/local_manifests"
cat > "$tree/.repo/local_manifests/t70-gsi-extra.xml" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!-- T70 Pro: projects the Halium 16 GSI (lineage_halium_arm64) needs that
     the Halium manifest leaves out. Written by host/build-halium.sh. -->
<manifest>
  <project path="packages/providers/MediaProvider" name="LineageOS/android_packages_providers_MediaProvider" revision="$mediaprovider_rev" groups="pdk-cw-fs,pdk-fs" />
</manifest>
EOF
(cd "$tree" && repo sync -q -d packages/providers/MediaProvider)

cd "$tree"
if [ "$(uname -m)" = aarch64 ]; then
    # The arm64 host toolchain of LineagePorts' prepare-arm64-host.sh.
    export LLVM_PREBUILTS_VERSION=clang-r584948b LLVM_RELEASE_VERSION=22 \
        LLVM_BINDGEN_PREBUILTS_VERSION=clang-r584948b SKIP_ABI_CHECKS=true \
        THINLTO_USE_MLGO=false ALLOW_MISSING_DEPENDENCIES=true
fi
set +u
source build/envsetup.sh > /dev/null
lunch lineage_halium_arm64-bp4a-userdebug > /dev/null
set -u
m systemimage recoveryramdisk

product="$tree/out/target/product/halium_arm64"
rm -rf "$out/w"
mkdir -p "$out/w/partitions" "$out/w/system/var/lib/lxc/android"
rootfs="$out/w/system/var/lib/lxc/android/android-rootfs.img"
kind=$(file -b "$product/system.img")
if [[ $kind == *"Android sparse image"* ]]; then
    simg2img "$product/system.img" "$rootfs"
else
    cp "$product/system.img" "$rootfs"
fi
e2fsck -fy "$rootfs" || true
resize2fs -p -M "$rootfs"
chmod 755 "$out/w/system"
rm -f "$out/halium_halium_arm64.tar" "$out/halium_halium_arm64.tar.xz"
tar -cf "$out/halium_halium_arm64.tar" -C "$out/w" --owner=root --group=root partitions/ system/
xz --threads=0 -1 "$out/halium_halium_arm64.tar"
rm -rf "$out/w"
cp "$product/ramdisk-recovery.img" "$out/ramdisk-recovery.img"
ls -l "$out"
