#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
#
# The OTA channel waydroid/package-ota.sh wrote, to the tablet's local channel
# over adb, verified there:
#   waydroid/push-ota.sh <channel dir> [vendor|system]
# <channel dir> is package-ota.sh's out dir, made for the base URL
# file:///home/phablet/waydroid-ota: the system zip (1.3 GB) and the vendor
# zips (the host-graphics one and, if it was built, the Mesa one; about
# 45 and 55 MB). With "vendor" only the vendor zips and their channel files
# go over, for a tablet that already has this system zip; with "system" only
# the system zip and its channel file, for one that has these vendor images.
#
# Run it with the owner's OK for the transfer. It installs nothing: on the
# tablet "sudo waydroid upgrade" then takes what is newer than the installed
# images (and the Mesa vendor image once the tablet runs panfrost, or with
# [waydroid] graphics = mesa in waydroid.cfg). Zips already on the tablet
# with the same SHA-256 are not sent again; older ones are left alone.
set -euo pipefail
channel=$(cd "${1:?channel dir, the out dir of package-ota.sh}" && pwd)
what=${2:-all}
case "$what" in all|vendor|system) ;; *) echo "second argument: vendor, system, or nothing" >&2; exit 1 ;; esac
dest=/home/phablet/waydroid-ota
sha() { if command -v sha256sum > /dev/null; then sha256sum "$1"; else shasum -a 256 "$1"; fi | cut -d' ' -f1; }

[ "$(adb devices | grep -c 'device$')" = 1 ] || { echo "exactly one adb device is needed" >&2; exit 1; }
adb shell "mkdir -p $dest/files $dest/system $dest/vendor"
for zip in "$channel"/files/*.zip; do
    name=$(basename "$zip")
    case "$what:$name" in vendor:*-system.zip|system:*-vendor.zip) continue ;; esac
    want=$(sha "$zip")
    # (a zip that is not there yet is no error: pipefail would end the run)
    have=$(adb shell "sha256sum $dest/files/$name 2>/dev/null || true" | cut -d' ' -f1)
    if [ "$want" = "$have" ]; then echo "already there: $name"; continue; fi
    adb push "$zip" "$dest/files/$name"
    have=$(adb shell "sha256sum $dest/files/$name" | cut -d' ' -f1)
    [ "$want" = "$have" ] || { echo "SHA-256 differs on the tablet: $name" >&2; exit 1; }
    echo "copied and verified: $name"
done
# The channel files go last: the channel never points at a zip that is not
# there yet.
for json in $(cd "$channel" && find system vendor -name '*.json' | sort); do
    case "$what:$json" in vendor:system/*|system:vendor/*) continue ;; esac
    adb shell "mkdir -p $dest/$(dirname "$json")"
    adb push "$channel/$json" "$dest/$json"
done
adb shell "grep -H datetime \$(find $dest/system $dest/vendor -name '*.json')"
echo "PUSH-OK"
