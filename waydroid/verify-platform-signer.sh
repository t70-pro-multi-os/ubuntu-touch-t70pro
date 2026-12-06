#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
set -euo pipefail
export LC_ALL=C

fail() {
    printf 'verify-platform-signer: %s\n' "$*" >&2
    exit 1
}

[[ $# == 2 ]] || fail 'usage: verify-platform-signer.sh SYSTEM_IMG EXPECTED_SHA256'
image=$1
expected=$(printf '%s' "$2" | tr 'A-F' 'a-f')
[[ $expected =~ ^[0-9a-f]{64}$ ]] || fail 'expected an approved platform certificate SHA-256'
[[ -s $image ]] || fail "system image is missing: $image"
apksigner=${APKSIGNER:-apksigner}
command -v "$apksigner" >/dev/null || fail 'Android SDK apksigner is required'
command -v dump.erofs >/dev/null || fail 'dump.erofs is required'

scratch=$(mktemp -d "${TMPDIR:-/tmp}/t70-platform-signer.XXXXXXXX")
trap 'rm -rf -- "$scratch"' EXIT
dump.erofs --cat --path=/system/framework/framework-res.apk "$image" > "$scratch/framework-res.apk"
"$apksigner" verify --min-sdk-version 36 --print-certs "$scratch/framework-res.apk" > "$scratch/signer.txt"
actual=$(awk '/^Signer #[0-9]+ certificate SHA-256 digest:/ {print tolower($NF)}' "$scratch/signer.txt")
[[ $actual =~ ^[0-9a-f]{64}$ ]] || fail 'expected exactly one verified APK signer'

# SHA-256 fingerprints of the public AOSP platform, testkey, media, shared
# and networkstack development certificates.
case "$actual" in
    c8a2e9bccf597c2fb6dc66bee293fc13f2fc47ec77bc6b2b0d52c11f51192ab8|\
    a40da80a59d170caa950cf15c18c454d47a39b26989d8b640ecd745ba71bf5dc|\
    465983f7791f2abeb43ea2cbdc7f21a8260b72bc08a55c839fc1a43bc741a81e|\
    28bbfe4a7b97e74681dc55c2fbb6ccb8d6c74963733f6af6ae74d8c3a6e879fd|\
    e1dbadce60dc080d15b58a014b0dcf9400e24de23fa00b287a5a982bfebda2ee)
        fail "framework-res.apk uses an AOSP development certificate ($actual)" ;;
esac
[[ $actual == "$expected" ]] || fail "platform certificate differs from the approved SHA-256 ($actual)"
printf 'Verified Waydroid framework-res.apk signer SHA-256 %s\n' "$actual"
