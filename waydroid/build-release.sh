#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Waydroid images and their OTA channel in one go:
#   waydroid/build-release.sh [--development] [--gapps] [--graphics host|mesa|both] [--vendor-only] <images dir> <channel out dir> <base URL>
#     --development    build and package for testing without an approved signer
#     --gapps          Google apps (T70_WAYDROID_GAPPS=1, channel type GAPPS)
#     --graphics       which vendor images to build (T70_WAYDROID_GRAPHICS,
#                      waydroid/build-images.sh): host (default) system.img
#                      and vendor.img; mesa only vendor-mesa.img, added to
#                      the system.img and vendor.img already in <images dir>;
#                      both all three
#     --vendor-only    leave system.img as it is (T70_WAYDROID_VENDOR_ONLY=1):
#                      the one already in <images dir> stays
#     <images dir>     where system.img and vendor.img are copied
#     <channel out dir> the OTA channel waydroid/package-ota.sh writes
#     <base URL>       where that dir will be served from: an https URL, or
#                      file:///home/phablet/waydroid-ota for a copy on the
#                      tablet (waydroid init -f -c <base>/system -v <base>/vendor
#                      [-s GAPPS])
# Steps: waydroid/build-images.sh sync, build, then restore (always, so the
# Halium tree is back for host/build-halium.sh), the copy and the channel.
# Ends with "WAYDROID-END ok" or "WAYDROID-END failed: <step>".
set -uo pipefail
here="$(cd "$(dirname "$0")/.." && pwd)"
type=VANILLA
graphics=host
development=
while :; do
    case "${1:-}" in
        --development) development=$1; shift ;;
        --gapps) export T70_WAYDROID_GAPPS=1; type=GAPPS; shift ;;
        --graphics) graphics="${2:?host, mesa or both}"; shift 2 ;;
        --vendor-only) export T70_WAYDROID_VENDOR_ONLY=1; shift ;;
        *) break ;;
    esac
done
case "$graphics" in host|mesa|both) ;; *) echo "--graphics: host, mesa or both" >&2; exit 1 ;; esac
export T70_WAYDROID_GRAPHICS=$graphics
images="$(realpath -m "${1:?images dir}")"
channel="$(realpath -m "${2:?channel out dir}")"
base="${3:?base URL}"
signer=${T70_WAYDROID_PLATFORM_SIGNER_SHA256:-}
if [[ -z $development && -z $signer ]]; then
    echo 'WAYDROID-END failed: release OTA requires T70_WAYDROID_PLATFORM_SIGNER_SHA256. Use --development for a test image.' >&2
    exit 1
fi
if [[ -z $development ]]; then
    export T70_WAYDROID_BUILD_VARIANT=${T70_WAYDROID_BUILD_VARIANT:-user}
    if [[ $T70_WAYDROID_BUILD_VARIANT != user ]]; then
        echo 'WAYDROID-END failed: release OTA requires the Android user build variant.' >&2
        exit 1
    fi
fi
tree="${T70_HALIUM_TREE:-$HOME/halium-16}"
product=waydroid_arm64_only
cd "$here"
tree=$(realpath -- "$tree") || exit 1
export T70_HALIUM_TREE=$tree
out_dir=${OUT_DIR:-${OUT_DIR_COMMON_BASE:+$OUT_DIR_COMMON_BASE/${tree##*/}}}
export OUT_DIR=${out_dir:-out}
step() { echo "== $* $(date)"; df -h / | tail -1; }
result=ok
step "port $(git log --oneline -1), $type"
if ! waydroid/build-images.sh sync; then
    result="failed: sync"
elif ! waydroid/build-images.sh build; then
    result="failed: build"
else
    o=$(cd -- "$tree" && realpath -m -- "$OUT_DIR/target/product/$product")
    # The images this run built go next to the ones <images dir> keeps from
    # an earlier run (system.img with --vendor-only or --graphics mesa,
    # vendor.img with --graphics mesa, vendor-mesa.img with --graphics host).
    built=
    [ "$graphics" = mesa ] || built="vendor.img"
    [ "$graphics" = mesa ] || [ "${T70_WAYDROID_VENDOR_ONLY:-0}" = 1 ] || built="system.img $built"
    [ "$graphics" = host ] || built="$built vendor-mesa.img"
    system=$images/system.img
    if [[ $graphics != mesa && ${T70_WAYDROID_VENDOR_ONLY:-0} != 1 ]]; then
        system=$o/system.img
    fi
    if [[ -n $signer ]] && ! waydroid/verify-platform-signer.sh "$system" "$signer"; then
        result="failed: platform signer"
    else
        mkdir -p "$images"
        for f in $built; do
            if [ ! -s "$o/$f" ]; then
                result="failed: no $f"
                break
            elif ! cp "$o/$f" "$images/"; then
                result="failed: copy $f"
                break
            fi
        done
        for f in system.img vendor.img; do
            [ -s "$images/$f" ] || result="failed: no $f in $images"
        done
    fi
    [ "$result" != ok ] || sha256sum "$images"/*.img
fi
step restore
waydroid/build-images.sh restore || { [ "$result" = ok ] && result="failed: restore"; }
if [ "$result" = ok ]; then
    step "channel ($type)"
    if T70_WAYDROID_SYSTEM_TYPE=$type waydroid/package-ota.sh ${development:+"$development"} "$images" "$base" "$channel"; then
        find "$channel" -type f -exec ls -la {} \;
    else
        result="failed: channel"
    fi
fi
echo "WAYDROID-END $result"
[ "$result" = ok ]
