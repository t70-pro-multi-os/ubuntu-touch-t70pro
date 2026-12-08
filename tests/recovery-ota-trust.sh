#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Run the production recovery-fragment assembly independently of the kernel build.
set -euo pipefail
here="$(cd -- "$(dirname -- "$0")/.." && pwd)"
adapter="$(realpath "${1:?adaptation-tools checkout}")"
ramdisk="$(realpath "${2:?gzip recovery ramdisk}")"
certificate="$(realpath "${3:?public PEM certificate}")"
pin="${4:?certificate DER SHA-256}"
work="$(mktemp -d)"
trap 'rm -rf -- "$work"' EXIT

mkdir "$work/adapter" "$work/trust input"
git -C "$adapter" archive HEAD | tar -xf - -C "$work/adapter"
git -C "$work/adapter" apply "$here/patches/adaptation-tools/0001-install-recovery-ota-trust.patch"
bash -n "$work/adapter/make-bootimage.sh"

trust="$work/trust input/otacerts.zip"
tool="$here/tools/make-recovery-ota-trust.py"
python3 -I "$tool" "$certificate" "$pin" "$trust"
wrong_pin=$(printf '0%.0s' {1..64})
if python3 -I "$tool" "$certificate" "$wrong_pin" "$work/unpinned.zip"; then
    echo "An unpinned recovery certificate was accepted" >&2
    exit 1
fi
cat "$certificate" "$certificate" > "$work/multiple.pem"
if python3 -I "$tool" "$work/multiple.pem" "$pin" "$work/multiple.zip"; then
    echo "A multi-certificate PEM was accepted" >&2
    exit 1
fi
test ! -e "$work/unpinned.zip"
test ! -e "$work/multiple.zip"

awk '
    $0 == "if [ -e \"$RECOVERY_RAMDISK\" ]; then" { assembly = 1 }
    $0 == "if [ \"$deviceinfo_ramdisk_compression\" != \"gzip\" ]; then" { exit }
    assembly
' "$work/adapter/make-bootimage.sh" > "$work/recovery-section.sh"
test -s "$work/recovery-section.sh"

assemble() (
    set +u
    HERE="$here"
    source "$HERE/deviceinfo"
    # The fixture assembles the fragment without regenerating UI or build labels.
    deviceinfo_unified_recovery_ui_density=mdpi
    deviceinfo_use_unified_recovery=false
    deviceinfo_recovery_ramdisk_compression=gzip
    REC_COMPRESSION_CMD='gzip -9'
    COMPRESSION_CMD='lz4 -l -9'
    TMPDOWN="$1"
    mkdir -p "$TMPDOWN"
    RECOVERY_RAMDISK="$ramdisk"
    export T70_RECOVERY_OTA_TRUST_ZIP="$2"
    source "$work/recovery-section.sh"
)

unpack_trust_store() {
    lz4 -dc "$1/ramdisk-recovery.img-merged-fragment" |
        cpio --extract --quiet --to-stdout ./ramdisk-recovery.img ramdisk-recovery.img |
        gzip -dc |
        cpio --extract --quiet --to-stdout \
            ./system/etc/security/otacerts.zip system/etc/security/otacerts.zip
}

assemble "$work/downloads" "$trust"
unpack_trust_store "$work/downloads" > "$work/installed.zip"
cmp "$trust" "$work/installed.zip"
python3 -I - "$work/installed.zip" "$pin" <<'PY'
from hashlib import sha256
import ssl
import sys
from zipfile import ZipFile

with ZipFile(sys.argv[1]) as archive:
    assert archive.namelist() == ["releasekey.x509.pem"]
    der = ssl.PEM_cert_to_DER_cert(archive.read("releasekey.x509.pem").decode("ascii"))
    assert sha256(der).hexdigest() == sys.argv[2].lower()
PY
assemble "$work/downloads" ""
unpack_trust_store "$work/downloads" > "$work/default-trust.zip"
test ! -s "$work/default-trust.zip"
echo "Default recovery and pinned one-certificate OTA fragment passed"
