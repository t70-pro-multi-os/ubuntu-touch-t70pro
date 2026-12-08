#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
set -euo pipefail
export LC_ALL=C

fail() {
    printf 'export-signed-images: %s\n' "$*" >&2
    exit 1
}

vendor_name=vendor.img
if [[ ${1:-} == --mesa-only ]]; then
    vendor_name=vendor-mesa.img
    shift
fi
[[ $# -eq 3 || ( $# -eq 4 && $vendor_name == vendor.img ) ]] || \
    fail 'usage: export-signed-images.sh [--mesa-only] TARGET_FILES PLATFORM_SHA256 NEW_IMAGES_DIR [MESA_TARGET_FILES]'
archive=$(realpath -- "$1")
expected=$2
output=$(realpath -m -- "$3")
mesa_archive=${4:-}
here=$(cd -- "$(dirname -- "$0")" && pwd -P)
source "$here/release-build-props.sh"
[[ ! -e $output && ! -L $output && -d $(dirname -- "$output") ]] || fail 'the output directory must be new, with an existing parent'

scratch=$(mktemp -d "$(dirname -- "$output")/.t70-signed-images.XXXXXXXX")
trap 'rm -rf -- "$scratch"' EXIT
mkdir "$scratch/images"

extract_image() {
    local archive=$1 member=$2 destination=$3
    local raw=$scratch/target.img
    python3 - "$archive" "IMAGES/$member" "$raw" <<'PY'
from pathlib import Path
from shutil import copyfileobj
from sys import argv
from zipfile import ZipFile

archive, image, output = argv[1:]
with ZipFile(archive) as target_files:
    for expected in ('META/apkcerts.txt', 'META/apexkeys.txt', image):
        entries = [entry for entry in target_files.infolist() if entry.filename == expected]
        if len(entries) != 1 or (expected == image and not entries[0].file_size):
            raise SystemExit(f'Expected one {expected} in {archive}')
    with target_files.open(image) as source, Path(output).open('xb') as destination:
        copyfileobj(source, destination, 4 * 1024 * 1024)
PY
    if [[ $(od -An -tx1 -N4 "$raw" | tr -d ' \n') == 3aff26ed ]]; then
        command -v simg2img >/dev/null || fail 'simg2img is needed to unpack the Android sparse image'
        simg2img "$raw" "$destination"
        rm -- "$raw"
    else
        mv -- "$raw" "$destination"
    fi
}

verify_vendor() {
    local properties
    properties=$(debugfs -R 'cat /build.prop' "$1" 2>/dev/null) \
        || fail "could not read vendor /build.prop: $1"
    grep -Eq '^ro.vendor.build.date.utc=[0-9]+$' <<< "$properties" \
        || fail "expected a Waydroid ext4 vendor image with build metadata: $1"
    verify_waydroid_release_build vendor "$properties" \
        || fail "expected an Android user release-keys build in ${1##*/}"
}

extract_image "$archive" system.img "$scratch/images/system.img"
"$here/verify-platform-signer.sh" "$scratch/images/system.img" "$expected"
system_prop=$(dump.erofs --cat --path=/system/build.prop "$scratch/images/system.img") \
    || fail 'could not read system /system/build.prop'
verify_waydroid_release_build system "$system_prop" \
    || fail 'expected an Android user release-keys build in system.img'
extract_image "$archive" vendor.img "$scratch/images/$vendor_name"
verify_vendor "$scratch/images/$vendor_name"
if [[ -n $mesa_archive ]]; then
    extract_image "$mesa_archive" system.img "$scratch/mesa-system.img"
    cmp -s "$scratch/images/system.img" "$scratch/mesa-system.img" \
        || fail 'host and Mesa vendor archives must contain the same signed system image'
    rm -- "$scratch/mesa-system.img"
    extract_image "$mesa_archive" vendor.img "$scratch/images/vendor-mesa.img"
    verify_vendor "$scratch/images/vendor-mesa.img"
fi

(cd "$scratch/images" && sha256sum ./*.img > SHA256SUMS)
mv -nT -- "$scratch/images" "$output"
[[ ! -d $scratch/images ]] || fail "output already exists: $output"
printf 'Verified signed Waydroid images in %s\n' "$output"
