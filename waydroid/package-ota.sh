#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Waydroid OTA channels from the images waydroid/build-images.sh builds:
#   waydroid/package-ota.sh <images dir> <base URL> [out dir]
# <images dir> holds system.img and vendor.img (out/target/product/waydroid_arm64_only,
# or a copy of them); <base URL> is where the out dir will be served from.
# The out dir (default out/waydroid-ota) then holds the two channels in the
# layout Waydroid's initializer requests (tools/actions/initializer.py):
#   system/lineage/waydroid_arm64/VANILLA.json (or GAPPS.json with
#     T70_WAYDROID_SYSTEM_TYPE=GAPPS)
#   vendor/waydroid_arm64/HALIUM_16.json
# ("arm64", not "arm64_only": Waydroid picks arm64_only only when the CPU
# cannot run AArch32, and the T70's can; the images are still the 64-bit-only
# product, since the stock vendor's GLES driver is 64-bit only)
# and the zips they point at (each with the image at its root; "id" is the
# zip's SHA-256, which tools/helpers/images.py checks). A device then takes
# them with
#   sudo waydroid init -c <base URL>/system -v <base URL>/vendor
# or by default through /usr/share/waydroid-extra/channels.cfg, which this
# prints. Nothing is uploaded.
#
# HALIUM_16 is what UBports' Waydroid reports for the T70's vendor (no
# ro.vndk.version; ro.vendor.build.version.sdk 36, patch 0008). The vendor
# image is the same for MAINLINE hosts, so that file is written as well.
set -euo pipefail
images=$(realpath "${1:?images dir with system.img and vendor.img}")
base=${2:?base URL the out dir is served from}
base=${base%/}
out=$(realpath -m "${3:-out/waydroid-ota}")
arch=arm64
rom=lineage
# VANILLA, or GAPPS for images built with T70_WAYDROID_GAPPS=1
# (waydroid init -s GAPPS asks for that channel file).
system_type=${T70_WAYDROID_SYSTEM_TYPE:-VANILLA}
case "$system_type" in VANILLA|GAPPS) ;; *) echo "system type: VANILLA or GAPPS" >&2; exit 1 ;; esac
vendor_types="HALIUM_16 MAINLINE"

for f in system.img vendor.img; do
    [ -f "$images/$f" ] || { echo "no $images/$f" >&2; exit 1; }
done
command -v dump.erofs > /dev/null || { echo "dump.erofs (erofs-utils) is needed" >&2; exit 1; }
command -v debugfs > /dev/null || { echo "debugfs (e2fsprogs) is needed" >&2; exit 1; }

# Build times and versions from the images' own build.prop.
prop() { sed -n "s/^$1=//p" | head -1; }
system_prop=$(dump.erofs --cat --path=/system/build.prop "$images/system.img")
product_prop=$(dump.erofs --cat --path=/system/product/etc/build.prop "$images/system.img" 2>/dev/null || true)
vendor_prop=$(debugfs -R "cat /build.prop" "$images/vendor.img" 2>/dev/null)
system_time=$(prop ro.system.build.date.utc <<< "$system_prop")
vendor_time=$(prop ro.vendor.build.date.utc <<< "$vendor_prop")
version=$(prop ro.lineage.build.version <<< "$product_prop")
[ -n "$version" ] || version=$(prop ro.system.build.version.release <<< "$system_prop")
for v in system_time vendor_time version; do
    [ -n "${!v}" ] || { echo "could not read $v from the images" >&2; exit 1; }
done
day=$(date -u -d "@$system_time" +%Y%m%d)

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

system_zip="$out/files/$rom-$version-$day-$system_type-waydroid_$arch-system.zip"
make_zip "$system_zip" "$images" system.img
entry "$out/system/$rom/waydroid_$arch/$system_type.json" "$system_zip" "$system_time" "$system_type"
for t in $vendor_types; do
    vendor_zip="$out/files/$rom-$version-$day-$t-waydroid_$arch-vendor.zip"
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
(cd "$out" && find . -type f -printf '%10s %p\n' | sort -k2)
echo "channels.cfg for /usr/share/waydroid-extra/channels.cfg:"
cat "$out/channels.cfg"
