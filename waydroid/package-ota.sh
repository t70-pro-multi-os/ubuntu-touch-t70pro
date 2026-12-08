#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Waydroid OTA channels from the images waydroid/build-images.sh builds:
#   waydroid/package-ota.sh [--development] <images dir> <base URL> [out dir]
# <images dir> holds system.img and at least one of vendor.img or vendor-mesa.img.
# T70_WAYDROID_GRAPHICS=mesa packages only the Mesa vendor from a shared directory.
# <base URL> is where the out dir will
# be served from.
# The out dir (default out/waydroid-ota) then holds the two channels in the
# layout Waydroid's initializer requests (tools/actions/initializer.py):
#   system/lineage/waydroid_arm64/VANILLA.json (or GAPPS.json with
#     T70_WAYDROID_SYSTEM_TYPE=GAPPS)
#   vendor/waydroid_arm64/HALIUM_16.json   vendor.img: the host's EGL, gralloc and HALs
#   vendor/waydroid_arm64/MAINLINE.json    vendor-mesa.img: Mesa
# ("arm64", not "arm64_only": Waydroid picks arm64_only only when the CPU
# cannot run AArch32, and the T70's can; the images are still the 64-bit-only
# product, since the stock vendor's GLES driver is 64-bit only)
# and the zips they point at (each with the image at its root; "id" is the
# zip's SHA-256, which tools/helpers/images.py checks). A zip is named after
# its own image's build day and holds the image with the image file's time,
# so an image that did not change gives the same zip, name and SHA-256, and a
# device that has it is not sent it again. A device then takes
# them with
#   sudo waydroid init -c <base URL>/system -v <base URL>/vendor
# or by default through /usr/share/waydroid-extra/channels.cfg, which this
# prints. Nothing is uploaded.
# Release channels require T70_WAYDROID_PLATFORM_SIGNER_SHA256. Use
# --development to package an image for testing without an approved signer.
# For a paired release, use the images and SHA256SUMS from the signed exporter.
#
# HALIUM_16 is what UBports' Waydroid reports for the T70's vendor (no
# ro.vndk.version; ro.vendor.build.version.sdk 36, patch 0008). MAINLINE is
# the vendor type of hosts without Android's vendor, and what Waydroid asks
# for on a host with it whose GPU runs a mainline driver (waydroid-packaging
# 0027: both vendor images stay installed, the start takes the one that fits
# the kernel's GPU driver). Without vendor-mesa.img that file points at the
# host-graphics image, as before.
set -euo pipefail
export LC_ALL=C
development=0
if [[ ${1:-} == --development ]]; then
    development=1
    shift
fi
signer=${T70_WAYDROID_PLATFORM_SIGNER_SHA256:-}
if [[ $development == 0 && -z $signer ]]; then
    echo 'Release OTA requires T70_WAYDROID_PLATFORM_SIGNER_SHA256. Use --development for a test image.' >&2
    exit 1
fi
images=$(realpath "${1:?images directory}")
base=${2:?base URL the out dir is served from}
base=${base%/}
out=$(realpath -m "${3:-out/waydroid-ota}")
arch=arm64
rom=lineage
# VANILLA, or GAPPS for images built with T70_WAYDROID_GAPPS=1
# (waydroid init -s GAPPS asks for that channel file).
system_type=${T70_WAYDROID_SYSTEM_TYPE:-VANILLA}
case "$system_type" in VANILLA|GAPPS) ;; *) echo "system type: VANILLA or GAPPS" >&2; exit 1 ;; esac
[ -f "$images/system.img" ] || { echo "no $images/system.img" >&2; exit 1; }
host=
mesa=
vendor_types=MAINLINE
if [[ ${T70_WAYDROID_GRAPHICS:-} != mesa && -f $images/vendor.img ]]; then
    host=$images/vendor.img
    vendor_types="HALIUM_16 MAINLINE"
fi
[ ! -f "$images/vendor-mesa.img" ] || mesa=$images/vendor-mesa.img
if [[ -z $host && -z $mesa ]]; then
    echo "no selected vendor image in $images" >&2
    exit 1
fi
if [[ -n $signer ]]; then
    here=$(cd -- "$(dirname -- "$0")" && pwd -P)
    "$here/verify-platform-signer.sh" "$images/system.img" "$signer"
fi
command -v dump.erofs > /dev/null || { echo "dump.erofs (erofs-utils) is needed" >&2; exit 1; }
command -v debugfs > /dev/null || { echo "debugfs (e2fsprogs) is needed" >&2; exit 1; }

# Build times and versions from the images' own build.prop.
prop() { sed -n "s/^$1=//p" | head -1; }
system_prop=$(dump.erofs --cat --path=/system/build.prop "$images/system.img")
product_prop=$(dump.erofs --cat --path=/system/product/etc/build.prop "$images/system.img" 2>/dev/null || true)
system_time=$(prop ro.system.build.date.utc <<< "$system_prop")
if [ -n "$host" ]; then
    vendor_prop=$(debugfs -R "cat /build.prop" "$host" 2>/dev/null)
    vendor_time=$(prop ro.vendor.build.date.utc <<< "$vendor_prop")
    [ -n "$vendor_time" ] || { echo "could not read the build date of $host" >&2; exit 1; }
fi
mesa_time=
if [ -n "$mesa" ]; then
    mesa_prop=$(debugfs -R "cat /build.prop" "$mesa" 2>/dev/null)
    mesa_time=$(prop ro.vendor.build.date.utc <<< "$mesa_prop")
    [ -n "$mesa_time" ] || { echo "could not read the build date of $mesa" >&2; exit 1; }
fi
if [[ $development == 0 ]]; then
    source "$here/release-build-props.sh"
    require_release_build() {
        if ! verify_waydroid_release_build "$2" "$3"; then
            printf 'Expected an Android user release-keys build in %s\n' "$1" >&2
            exit 1
        fi
    }
    require_release_build system.img system "$system_prop"
    [[ -z $host ]] || require_release_build vendor.img vendor "$vendor_prop"
    if [[ -n $mesa ]]; then
        require_release_build vendor-mesa.img vendor "$mesa_prop"
    fi
    if [[ -n $mesa || -e $images/SHA256SUMS || -L $images/SHA256SUMS ]]; then
        image_names=(./system.img)
        [[ -z $mesa ]] || image_names+=(./vendor-mesa.img)
        [[ -z $host ]] || image_names+=(./vendor.img)
        if [[ ! -r $images/SHA256SUMS ]] ||
            ! (cd "$images" && sha256sum "${image_names[@]}") | \
                cmp -s - "$images/SHA256SUMS"; then
            echo 'Release images must match SHA256SUMS from export-signed-images.sh.' >&2
            exit 1
        fi
    fi
fi
version=$(prop ro.lineage.build.version <<< "$product_prop")
[ -n "$version" ] || version=$(prop ro.system.build.version.release <<< "$system_prop")
for v in system_time version; do
    [ -n "${!v}" ] || { echo "could not read $v from the images" >&2; exit 1; }
done
day() { date -u -d "@$1" +%Y%m%d; }

rm -rf "$out"
mkdir -p "$out/files" "$out/system/$rom/waydroid_$arch" "$out/vendor/waydroid_$arch"

# zip <zip> <image dir> <image name>: the image alone, at the zip's root.
make_zip() {
    (cd "$2" && zip -q -X -1 "$1" "$3")
}
# entry <json> <zip> <datetime> <romtype>
entry() {
    python3 - "$1" "$2" "$3" "$4" "$version" "$base/files/$(basename "$2")" <<'EOF'
import hashlib, json, os, sys
out, path, when, romtype, version, url = sys.argv[1:]
h = hashlib.sha256()
with open(path, "rb") as f:
    for block in iter(lambda: f.read(1 << 20), b""):
        h.update(block)
response = {"response": [{
    "datetime": int(when),
    "filename": os.path.basename(path),
    "id": h.hexdigest(),
    "romtype": romtype,
    "size": os.path.getsize(path),
    "url": url,
    "version": version,
}]}
with open(out, "w") as f:
    json.dump(response, f, indent=2)
    f.write("\n")
EOF
}

system_zip="$out/files/$rom-$version-$(day "$system_time")-$system_type-waydroid_$arch-system.zip"
make_zip "$system_zip" "$images" system.img
entry "$out/system/$rom/waydroid_$arch/$system_type.json" "$system_zip" "$system_time" "$system_type"
for t in $vendor_types; do
    if [ "$t" = MAINLINE ] && [ -n "$mesa" ]; then
        vendor_zip="$out/files/$rom-$version-$(day "$mesa_time")-$t-waydroid_$arch-vendor.zip"
        # The zip holds it as vendor.img, the name Waydroid mounts.
        tmp=$(mktemp -d)
        ln "$mesa" "$tmp/vendor.img" 2>/dev/null || cp -p "$mesa" "$tmp/vendor.img"
        make_zip "$vendor_zip" "$tmp" vendor.img
        rm -rf "$tmp"
        entry "$out/vendor/waydroid_$arch/$t.json" "$vendor_zip" "$mesa_time" "$t"
        continue
    fi
    vendor_zip="$out/files/$rom-$version-$(day "$vendor_time")-$t-waydroid_$arch-vendor.zip"
    [ -f "$vendor_zip" ] || make_zip "$vendor_zip" "$images" vendor.img
    entry "$out/vendor/waydroid_$arch/$t.json" "$vendor_zip" "$vendor_time" "$t"
done

cat > "$out/channels.cfg" <<EOF
[channels]
system_channel = $base/system
vendor_channel = $base/vendor
rom_type = $rom
system_type = $system_type
EOF
echo "OTA channels in $out:"
(cd "$out" && find . -type f -exec stat -c '%10s %n' {} + | sort -k2)
echo "channels.cfg for /usr/share/waydroid-extra/channels.cfg:"
cat "$out/channels.cfg"
