#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
set -euo pipefail

waydroid=$(cd -- "$(dirname -- "$0")/.." && pwd -P)
work=$(mktemp -d "${TMPDIR:-/tmp}/t70-ota-signing.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
bin=$work/bin
images=$work/images
channel=$work/channel
mkdir "$bin" "$images" "$channel"
printf 'old release\n' > "$channel/sentinel"
printf 'fixture\n' > "$images/vendor.img"
approved=0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef
aosp=c8a2e9bccf597c2fb6dc66bee293fc13f2fc47ec77bc6b2b0d52c11f51192ab8

# The mocks represent image property extraction, sparse image expansion and
# a successful APK signature check. Packaging and release policy are real.
cat > "$bin/dump.erofs" <<'SH'
#!/bin/sh
[ "$1" = --cat ] && [ "$#" = 3 ] || exit 1
case "$2" in
    --path=/system/framework/framework-res.apk) cat "$3" ;;
    --path=/system/build.prop)
        printf 'ro.system.build.date.utc=1700000000\nro.system.build.version.release=16\n'
        printf 'ro.system.build.type=%s\nro.system.build.tags=%s\n%s\n' \
            "${T70_FIXTURE_SYSTEM_VARIANT:-user}" "${T70_FIXTURE_SYSTEM_TAGS:-release-keys}" \
            "${T70_FIXTURE_SYSTEM_EXTRA_PROP:-}" ;;
    *) exit 1 ;;
esac
SH
cat > "$bin/debugfs" <<'SH'
#!/bin/sh
[ "$1 $2" = '-R cat /build.prop' ] && [ "$#" = 3 ] || exit 1
printf 'ro.vendor.build.date.utc=1700000000\n'
if [ "${3##*/}" = vendor-mesa.img ]; then
    printf 'ro.vendor.build.type=%s\nro.vendor.build.tags=%s\n' \
        "${T70_FIXTURE_MESA_VARIANT:-user}" "${T70_FIXTURE_MESA_TAGS:-release-keys}"
else
    printf 'ro.vendor.build.type=%s\nro.vendor.build.tags=%s\n' \
        "${T70_FIXTURE_VENDOR_VARIANT:-user}" "${T70_FIXTURE_VENDOR_TAGS:-release-keys}"
fi
SH
cat > "$bin/simg2img" <<'SH'
#!/bin/sh
[ "$(od -An -tx1 -N4 "$1" | tr -d ' \n')" = 3aff26ed ] || exit 1
dd if="$1" of="$2" bs=4 skip=1 2> /dev/null
SH
cat > "$bin/apksigner" <<'SH'
#!/bin/sh
[ "$1 $2 $3 $4" = 'verify --min-sdk-version 36 --print-certs' ] || exit 1
printf 'Signer #1 certificate SHA-256 digest: %s\n' "$(cat "$5")"
SH
chmod +x "$bin/"*
export PATH="$bin:$PATH" APKSIGNER="$bin/apksigner"
unset T70_WAYDROID_SYSTEM_TYPE T70_WAYDROID_PLATFORM_SIGNER_SHA256

fail_package() {
    local message=$1
    shift
    if "$waydroid/package-ota.sh" "$@" "$images" https://example.invalid "$channel" > "$work/log" 2>&1; then
        echo "Unexpected OTA success: $message" >&2
        exit 1
    fi
    grep -F "$message" "$work/log"
    grep -Fxq 'old release' "$channel/sentinel"
}

printf '%s\n' "$aosp" > "$images/system.img"
fail_package 'Release OTA requires T70_WAYDROID_PLATFORM_SIGNER_SHA256'
T70_WAYDROID_PLATFORM_SIGNER_SHA256=$aosp fail_package 'uses an AOSP development certificate'
T70_WAYDROID_PLATFORM_SIGNER_SHA256=$aosp fail_package 'uses an AOSP development certificate' --development
printf '%s\n' "$approved" > "$images/system.img"
T70_WAYDROID_PLATFORM_SIGNER_SHA256=${approved%?}0 fail_package 'differs from the approved SHA-256'
T70_WAYDROID_PLATFORM_SIGNER_SHA256=$approved T70_FIXTURE_SYSTEM_VARIANT=userdebug \
    fail_package 'Expected an Android user release-keys build in system.img'
T70_WAYDROID_PLATFORM_SIGNER_SHA256=$approved T70_FIXTURE_SYSTEM_TAGS=release-keys,test-keys \
    fail_package 'Expected an Android user release-keys build in system.img'
T70_WAYDROID_PLATFORM_SIGNER_SHA256=$approved T70_FIXTURE_SYSTEM_EXTRA_PROP='ro.build.tags=test-keys' \
    fail_package 'Expected an Android user release-keys build in system.img'
T70_WAYDROID_PLATFORM_SIGNER_SHA256=$approved T70_FIXTURE_SYSTEM_EXTRA_PROP='ro.system.build.type = userdebug' \
    fail_package 'Expected an Android user release-keys build in system.img'
T70_WAYDROID_PLATFORM_SIGNER_SHA256=$approved T70_FIXTURE_VENDOR_TAGS=dev-keys \
    fail_package 'Expected an Android user release-keys build in vendor.img'
printf 'unpaired vendor\n' > "$images/vendor-mesa.img"
T70_WAYDROID_PLATFORM_SIGNER_SHA256=$approved T70_FIXTURE_MESA_VARIANT=userdebug \
    fail_package 'Expected an Android user release-keys build in vendor-mesa.img'
T70_WAYDROID_PLATFORM_SIGNER_SHA256=$approved \
    fail_package 'Release images must match SHA256SUMS from export-signed-images.sh.'
rm -- "$images/vendor-mesa.img"

T70_WAYDROID_PLATFORM_SIGNER_SHA256=$(printf '%s' "$approved" | tr 'a-f' 'A-F') \
    "$waydroid/package-ota.sh" "$images" https://example.invalid "$channel" > "$work/log"
grep -F "Verified Waydroid framework-res.apk signer SHA-256 $approved" "$work/log"
test ! -e "$channel/sentinel"
python3 - "$channel" "$images/system.img" <<'PY'
import hashlib
import json
import sys
from pathlib import Path
from zipfile import ZipFile

channel, source = map(Path, sys.argv[1:])
entries = json.loads((channel / 'system/lineage/waydroid_arm64/VANILLA.json').read_text())
entry, = entries['response']
archive = channel / 'files' / entry['filename']
assert hashlib.sha256(archive.read_bytes()).hexdigest() == entry['id']
with ZipFile(archive) as package:
    assert package.read('system.img') == source.read_bytes()
PY

# A signed host and Mesa target-files pair can mix sparse and raw images.
# After expansion the system must be identical, and the resulting manifest
# must guard the two vendors through channel packaging.
python3 - "$work" "$approved" <<'PY'
import sys
from pathlib import Path
from zipfile import ZipFile

work, approved = Path(sys.argv[1]), sys.argv[2].encode() + b"\n"
sparse_magic = bytes.fromhex("3aff26ed")
images = [
    ("host", sparse_magic + approved, sparse_magic + b"host vendor\n"),
    ("mesa", approved, sparse_magic + b"mesa vendor\n"),
    ("unpaired", approved + b"later build\n", b"other vendor\n"),
]
for label, system, vendor in images:
    with ZipFile(work / (label + ".zip"), "w") as target_files:
        target_files.writestr("META/apkcerts.txt", "fixture")
        target_files.writestr("META/apexkeys.txt", "fixture")
        target_files.writestr("IMAGES/system.img", system)
        target_files.writestr("IMAGES/vendor.img", vendor)
PY

fail_export() {
    local message=$1
    shift
    if "$waydroid/export-signed-images.sh" "$work/host.zip" "$approved" "$work/signed" "$@" > "$work/log" 2>&1; then
        echo "Unexpected signed export success: $message" >&2
        exit 1
    fi
    grep -F "$message" "$work/log"
    test ! -e "$work/signed"
}

T70_FIXTURE_SYSTEM_VARIANT=userdebug \
    fail_export 'expected an Android user release-keys build in system.img'
T70_FIXTURE_VENDOR_TAGS=test-keys \
    fail_export 'expected an Android user release-keys build in vendor.img'
T70_FIXTURE_MESA_TAGS=dev-keys \
    fail_export 'expected an Android user release-keys build in vendor-mesa.img' "$work/mesa.zip"
fail_export 'must contain the same signed system image' "$work/unpaired.zip"
"$waydroid/export-signed-images.sh" "$work/host.zip" "$approved" "$work/signed" "$work/mesa.zip" > "$work/log"
grep -Fxq "$approved" "$work/signed/system.img"
grep -Fxq 'host vendor' "$work/signed/vendor.img"
grep -Fxq 'mesa vendor' "$work/signed/vendor-mesa.img"
T70_WAYDROID_PLATFORM_SIGNER_SHA256=$approved \
    "$waydroid/package-ota.sh" "$work/signed" https://example.invalid "$work/paired-channel" > "$work/log"
test -s "$work/paired-channel/vendor/waydroid_arm64/MAINLINE.json"
printf 'previous paired release\n' > "$work/paired-channel/sentinel"
fail_paired_package() {
    if T70_WAYDROID_PLATFORM_SIGNER_SHA256=$approved \
        "$waydroid/package-ota.sh" "$work/signed" https://example.invalid "$work/paired-channel" > "$work/log" 2>&1; then
        echo "Paired release accepted a $1 Mesa vendor image" >&2
        exit 1
    fi
    grep -F 'Release images must match SHA256SUMS from export-signed-images.sh.' "$work/log"
    grep -Fxq 'previous paired release' "$work/paired-channel/sentinel"
}
mv -- "$work/signed/vendor-mesa.img" "$work/saved-vendor-mesa.img"
fail_paired_package missing
mv -- "$work/saved-vendor-mesa.img" "$work/signed/vendor-mesa.img"
printf 'different Mesa vendor\n' >> "$work/signed/vendor-mesa.img"
fail_paired_package substituted

"$waydroid/export-signed-images.sh" --mesa-only "$work/mesa.zip" "$approved" "$work/mesa-only" > "$work/log"
test ! -e "$work/mesa-only/vendor.img"
grep -Fxq 'mesa vendor' "$work/mesa-only/vendor-mesa.img"
T70_WAYDROID_PLATFORM_SIGNER_SHA256=$approved \
    "$waydroid/package-ota.sh" "$work/mesa-only" https://example.invalid "$work/mesa-channel" > "$work/log"
test ! -e "$work/mesa-channel/vendor/waydroid_arm64/HALIUM_16.json"
test -s "$work/mesa-channel/vendor/waydroid_arm64/MAINLINE.json"

printf '%s\n' "$aosp" > "$images/system.img"
printf 'unpaired vendor\n' > "$images/vendor-mesa.img"
T70_FIXTURE_SYSTEM_VARIANT=userdebug T70_FIXTURE_VENDOR_TAGS=test-keys \
    "$waydroid/package-ota.sh" --development "$images" file:///local-test "$work/development" > "$work/log"
test -s "$work/development/system/lineage/waydroid_arm64/VANILLA.json"
rm -- "$images/vendor-mesa.img"
if "$waydroid/build-release.sh" "$images" "$channel" https://example.invalid > "$work/log" 2>&1; then
    echo 'Release build accepted a missing platform fingerprint' >&2
    exit 1
fi
grep -F 'release OTA requires T70_WAYDROID_PLATFORM_SIGNER_SHA256' "$work/log"

# A build producing a test-signed system must leave a prior release intact.
mkdir -p "$work/port/waydroid" "$work/tree/out/target/product/waydroid_arm64_only"
cp "$waydroid/build-release.sh" "$waydroid/verify-platform-signer.sh" "$work/port/waydroid/"
cat > "$work/port/waydroid/build-images.sh" <<'SH'
#!/bin/sh
printf '%s\n' "$1" >> "$T70_FIXTURE_BUILD_LOG"
SH
chmod +x "$work/port/waydroid/build-images.sh"
export T70_HALIUM_TREE=$work/tree T70_FIXTURE_BUILD_LOG=$work/build-log
product=$T70_HALIUM_TREE/out/target/product/waydroid_arm64_only
printf '%s\n' "$aosp" > "$product/system.img"
printf 'candidate vendor\n' > "$product/vendor.img"
printf '%s\n' "$approved" > "$images/system.img"
if T70_WAYDROID_PLATFORM_SIGNER_SHA256=$approved \
    "$work/port/waydroid/build-release.sh" "$images" "$channel" https://example.invalid > "$work/log" 2>&1; then
    echo 'Release build accepted a development-signed candidate' >&2
    exit 1
fi
grep -Fx 'WAYDROID-END failed: platform signer' "$work/log"
grep -Fxq "$approved" "$images/system.img"
grep -Fxq 'fixture' "$images/vendor.img"
printf 'sync\nbuild\nrestore\n' | cmp - "$T70_FIXTURE_BUILD_LOG"
echo 'OTA release signing policy passed'
