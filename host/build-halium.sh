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
# vendor/securevideoblit is lexia/secure-video-blit at the commit of
# host/private-sources.sh, the one host/build-debs.sh builds the client
# packages from (both sides speak one protocol version), read from the mirror
# that script keeps on this machine. Its securevideoblitd, the blitter
# service that converts protected video for the display's planes in graphics
# mode K, goes into the system image as system_ext/bin/hw/securevideoblitd
# with system_ext/etc/init/securevideoblitd.rc. No product file names it
# (halium_arm64 is upstream's), so the build takes it as CUSTOM_MODULES, and
# the image is checked for both files before it is packed. The service is
# disabled in its init script: the container starts it when the host sets
# sys.securevideoblit.enable (t70pro-kms-planes.service).
# Soong reads every Android.bp it finds in the tree, whatever the product,
# and no manifest knows vendor/securevideoblit, so no sync of another layout
# takes it away. Outside a run of this script the checkout therefore has a
# .find-ignore file, at which Soong's search for sources turns back: the
# other products built from this tree (waydroid/build-images.sh) do not read
# its modules.
set -euo pipefail
here="$(cd -- "$(dirname -- "$0")/.." && pwd)"
tree="$(realpath "${1:?Halium 16 tree}")"
out="$(realpath -m "${2:?output directory}")"
# Read before the tree is touched: a mirror without the pinned commit stops
# the run here, and the last line it prints is the command that fills it.
securevideoblit_url=$("$here/host/private-sources.sh" path secure-video-blit)
securevideoblit_rev=$("$here/host/private-sources.sh" rev secure-video-blit)
securevideoblit_files="system_ext/bin/hw/securevideoblitd system_ext/etc/init/securevideoblitd.rc"
device_rev=8dbc6dc51d521c8e0f89331148a3b13007f58c3c
recovery_rev=ca6bd774a1939b7014d7a5ece7398c1ebefe0ef6
libhybris_rev=36835bbceeee40837f0bdbae536803aed9202df8
mediaprovider_rev=d04629507175fed3b0bfd1ea060a376f9d454977

# pin <directory> <URL> <branch> <commit>. Without a branch the commit itself
# is fetched: a mirror of host/private-sources.sh serves its pinned commit
# from whichever branch has it.
pin() {
    local dir="$1" url="$2" branch="$3" rev="$4"
    if [ -n "$branch" ]; then
        [ -d "$dir/.git" ] || git clone -q -b "$branch" "$url" "$dir"
        git -C "$dir" cat-file -e "$rev^{commit}" 2>/dev/null || git -C "$dir" fetch -q "$url" "$branch"
    else
        [ -d "$dir/.git" ] || git init -q "$dir"
        git -C "$dir" cat-file -e "$rev^{commit}" 2>/dev/null || git -C "$dir" fetch -q "$url" "$rev"
    fi
    git -C "$dir" checkout -q --detach "$rev"
}
# However this run ends, Soong does not find vendor/securevideoblit after it.
securevideoblit_hide() {
    [ ! -d "$tree/vendor/securevideoblit" ] || : > "$tree/vendor/securevideoblit/.find-ignore"
}
trap securevideoblit_hide EXIT
pin "$tree/device/halium/halium_arm64" https://github.com/Halium/android_device_halium_halium_arm64 \
    halium-16.0 "$device_rev"
pin "$tree/bootable/recovery" https://github.com/t70-pro-multi-os/halium_bootable_recovery \
    t70pro "$recovery_rev"
pin "$tree/vendor/halium/libhybris" https://github.com/t70-pro-multi-os/libhybris \
    t70pro "$libhybris_rev"
pin "$tree/vendor/securevideoblit" "$securevideoblit_url" "" "$securevideoblit_rev"
# Program full NV12 tiles while retaining the visible crop from the client.
tile_patch="$here/patches/secure-video-blit/0003-pass-padded-nv12-tile-geometry-to-mdp.patch"
if ! git -C "$tree/vendor/securevideoblit" apply --check --reverse "$tile_patch"; then
    git -C "$tree/vendor/securevideoblit" apply "$tile_patch"
fi
rm -f "$tree/vendor/securevideoblit/.find-ignore"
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
m CUSTOM_MODULES=securevideoblitd systemimage recoveryramdisk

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
for f in $securevideoblit_files; do
    # debugfs ends with 0 whatever it finds: a file's stat names its type.
    stat=$(debugfs -R "stat /system/$f" "$rootfs" 2> /dev/null)
    if ! grep -q "Type: regular" <<< "$stat"; then
        echo "build-halium: the system image has no /system/$f" >&2
        exit 1
    fi
done
resize2fs -p -M "$rootfs"
chmod 755 "$out/w/system"
rm -f "$out/halium_halium_arm64.tar" "$out/halium_halium_arm64.tar.xz"
tar -cf "$out/halium_halium_arm64.tar" -C "$out/w" --owner=root --group=root partitions/ system/
xz --threads=0 -1 "$out/halium_halium_arm64.tar"
rm -rf "$out/w"
cp "$product/ramdisk-recovery.img" "$out/ramdisk-recovery.img"
ls -l "$out"
