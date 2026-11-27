#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
#
# out/vbmeta.img for the slot the boot images go to, after ./build.sh:
#   host/build-vbmeta.sh
#
# The T70's bootloader loads init_boot, vendor_boot and dtbo by the image
# sizes in vbmeta's hash descriptors, and boot by the descriptor of its
# chained footer. The stock vbmeta_a says 3096576 bytes for init_boot; the
# Halium initrd is 6 MB, so with it the bootloader would hand the kernel a
# cut-off ramdisk. This vbmeta has the descriptors of this build's images and
# chains boot at rollback location 3, as stock does, with verification flags
# 0 (the layout the SD card trial booted from slot B with).
#
# The T70 is unlocked (orange state): the bootloader goes on past a key it
# does not know, so the key only has to sign this image and is made for each
# run and thrown away.
set -euo pipefail
here="$(cd -- "$(dirname -- "$0")/.." && pwd)"
avbtool="$here/workdir/downloads/avb/avbtool"
out="$here/out"
dtbo_partition=8388608
for f in boot init_boot vendor_boot dtbo; do
    [ -f "$out/$f.img" ] || { echo "Run ./build.sh first: no out/$f.img" >&2; exit 1; }
done
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:2048 -out "$work/key.pem" 2> /dev/null
"$avbtool" extract_public_key --key "$work/key.pem" --output "$work/key.avbpubkey"
# dtbo.img has no footer of its own; take its descriptor from a copy.
cp "$out/dtbo.img" "$work/dtbo.img"
"$avbtool" add_hash_footer --image "$work/dtbo.img" --partition_name dtbo \
    --partition_size "$dtbo_partition" --do_not_append_vbmeta_image \
    --output_vbmeta_image "$work/dtbo.vbmeta"
"$avbtool" make_vbmeta_image --output "$out/vbmeta.img" \
    --algorithm SHA256_RSA2048 --key "$work/key.pem" --rollback_index 0 \
    --chain_partition "boot:3:$work/key.avbpubkey" \
    --include_descriptors_from_image "$out/init_boot.img" \
    --include_descriptors_from_image "$out/vendor_boot.img" \
    --include_descriptors_from_image "$work/dtbo.vbmeta" \
    --padding_size 4096
"$avbtool" info_image --image "$out/vbmeta.img" | grep -E 'Flags|Partition Name|Image Size'
