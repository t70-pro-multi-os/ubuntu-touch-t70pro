#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Waydroid images and their OTA channel in one go:
#   waydroid/build-release.sh [--gapps] <images dir> <channel out dir> <base URL>
#     --gapps          Google apps (T70_WAYDROID_GAPPS=1, channel type GAPPS)
#     <images dir>     where system.img and vendor.img are copied
#     <channel out dir> the OTA channel waydroid/package-ota.sh writes
#     <base URL>       where that dir will be served from: an https URL, or
#                      file:///home/phablet/waydroid-ota for a copy on the
#                      tablet (waydroid init -f -c <base>/system -v <base>/vendor
#                      [-s GAPPS])
# Steps: waydroid/build-images.sh sync, build, then restore (always, so the
# Halium tree is back for host/build-halium.sh), the copy and the channel.
# Ends with "WAYDROID-END ok" or "WAYDROID-END failed: <step>".
# Replaces the ad-hoc wd64-build.sh / wd-gapps-build*.sh scripts.
set -uo pipefail
here="$(cd "$(dirname "$0")/.." && pwd)"
type=VANILLA
if [ "${1:-}" = --gapps ]; then export T70_WAYDROID_GAPPS=1; type=GAPPS; shift; fi
images="$(realpath -m "${1:?images dir}")"
channel="$(realpath -m "${2:?channel out dir}")"
base="${3:?base URL}"
tree="${T70_HALIUM_TREE:-$HOME/halium-16}"
product=waydroid_arm64_only
cd "$here"
step() { echo "== $* $(date)"; df -h / | tail -1; }
result=ok
step "port $(git log --oneline -1), $type"
if ! waydroid/build-images.sh sync; then
    result="failed: sync"
elif ! waydroid/build-images.sh build; then
    result="failed: build"
else
    o="$tree/out/target/product/$product"
    if [ -s "$o/system.img" ] && [ -s "$o/vendor.img" ]; then
        rm -rf "$images"; mkdir -p "$images"
        cp "$o/system.img" "$o/vendor.img" "$images/"
        sha256sum "$images"/*.img
    else
        result="failed: no images"
    fi
fi
step restore
waydroid/build-images.sh restore || { [ "$result" = ok ] && result="failed: restore"; }
if [ "$result" = ok ]; then
    step "channel ($type)"
    T70_WAYDROID_SYSTEM_TYPE=$type waydroid/package-ota.sh "$images" "$base" "$channel" || result="failed: channel"
    find "$channel" -type f -exec ls -la {} \;
fi
echo "WAYDROID-END $result"
[ "$result" = ok ]
