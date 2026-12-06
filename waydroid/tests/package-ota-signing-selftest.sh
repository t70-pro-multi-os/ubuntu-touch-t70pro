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

# The mocks represent image extraction and a successful APK signature check.
# Packaging, ZIP contents, channel hashes and release policy are real.
cat > "$bin/dump.erofs" <<'SH'
#!/bin/sh
case "$2" in
    --path=/system/framework/framework-res.apk) cat "$3" ;;
    --path=/system/build.prop)
        printf 'ro.system.build.date.utc=1700000000\nro.system.build.version.release=16\n' ;;
    *) exit 1 ;;
esac
SH
cat > "$bin/debugfs" <<'SH'
#!/bin/sh
printf 'ro.vendor.build.date.utc=1700000000\n'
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

printf '%s\n' "$aosp" > "$images/system.img"
"$waydroid/package-ota.sh" --development "$images" file:///local-test "$work/development" > "$work/log"
test -s "$work/development/system/lineage/waydroid_arm64/VANILLA.json"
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
