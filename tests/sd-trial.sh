#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Boot images for trying a build on the device with the system and the user
# data on the SD card, from slot B, leaving the internal storage's Android
# (slot A, userdata) as it is. Test only: the port installs into system_a
# and userdata; nothing here goes into its images.
#
#   tests/sd-trial.sh <output directory> [stock dtbo.img]
#
# Takes out/boot.img, out/init_boot.img and out/vendor_boot.img of ./build.sh
# and writes:
#   boot.img         the kernel, with systempart=/datapart= naming the SD
#                    card's GPT partitions ut_system and ut_data; booted from
#                    RAM (fastboot boot), so boot_b keeps what it holds
#   vendor_boot.img  the same ramdisks, DTB and bootconfig, with the port's
#                    systempart=/dev/mapper/system replaced by the same SD
#                    card systempart=/datapart=: stock leaves boot's command
#                    line empty, so the order LK joins the two in is not
#                    known, and the halium script takes the last one
#   init_boot.img    the Halium initrd plus two hooks, in an lz4 archive after
#                    the image's own (the kernel unpacks one after the other)
#   vbmeta.img       with the stock dtbo.img given: vbmeta_b with these
#                    images' descriptors and the stock dtbo's (dtbo_b stays
#                    stock: the UEFI that also boots from slot B checks the
#                    device tree against stock), as host/build-vbmeta.sh. The
#                    bootloader loads init_boot by vbmeta's size for it, and
#                    the one slot B has now may be smaller than these images.
#
# The hooks:
#   local-premount  stops the boot unless the last systempart= and datapart=
#                   on the command line, the ones the halium script takes,
#                   are the SD card's, so that it never falls back to the
#                   internal userdata or a slot's system; loads the first
#                   stage modules in the stock order, as the halium script
#                   does next, so the SD host is up; waits for ut_system and
#                   ut_data, and stops the boot when the card does not show
#   init-bottom     booted from slot B: the stock super has slot A's dynamic
#                   partitions only (and system_b), and Ubuntu's
#                   mount-android-partitions looks for /dev/mapper/<name>,
#                   then <name>_b. Maps slot A's vendor, odm and the dlkm
#                   partitions under their bare names, read-only.
#
# The card: GPT, ut_system holding out/rootfs.img (raw ext4) and ut_data an
# ext4 file system for the rest.
set -euo pipefail
here="$(cd -- "$(dirname -- "$0")/.." && pwd)"
out="$(realpath -m "${1:?output directory}")"
stock_dtbo="${2:-}"
tools="$here/workdir/downloads"
mkbootimg="$tools/android_system_tools_mkbootimg/mkbootimg.py"
unpack="$tools/android_system_tools_mkbootimg/unpack_bootimg.py"
avbtool="$tools/avb/avbtool"
. "$here/deviceinfo"

sys=/dev/disk/by-partlabel/ut_system
data=/dev/disk/by-partlabel/ut_data

for f in boot init_boot vendor_boot; do
    [ -f "$here/out/$f.img" ] || { echo "Run ./build.sh first: no out/$f.img" >&2; exit 1; }
done
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
mkdir -p "$out"

python3 "$unpack" --boot_img "$here/out/boot.img" --out "$work/boot" > /dev/null
python3 "$unpack" --boot_img "$here/out/init_boot.img" --out "$work/init_boot" > /dev/null
python3 "$unpack" --boot_img "$here/out/vendor_boot.img" --out "$work/vendor_boot" \
    --format mkbootimg --null > "$work/vendor_boot.args"

python3 "$mkbootimg" --kernel "$work/boot/kernel" --header_version 4 \
    --cmdline "systempart=$sys datapart=$data" \
    --os_version "$deviceinfo_bootimg_os_version" \
    --os_patch_level "$deviceinfo_bootimg_os_patch_level" -o "$out/boot.img"
"$avbtool" add_hash_footer --image "$out/boot.img" --partition_name boot \
    --partition_size "$deviceinfo_bootimg_partition_size"

hooks="$work/hooks"
mkdir -p "$hooks/scripts/local-premount" "$hooks/scripts/init-bottom"
cat > "$hooks/scripts/local-premount/t70-sd-trial" <<EOF
#!/bin/sh
# T70 SD card trial: the system and the user data on the SD card.
case "\$1" in prereqs) exit 0 ;; esac
. /scripts/functions
log() { echo "initrd: t70 sd trial: \$*" > /dev/kmsg; }
last() { tr ' ' '\n' < /proc/cmdline | sed -n "s|^\$1=||p" | tail -n 1; }
if [ "\$(last systempart)" != $sys ] || [ "\$(last datapart)" != $data ]; then
    log "systempart=\$(last systempart) datapart=\$(last datapart) are not the SD card's, stopping"
    panic "t70 sd trial: systempart/datapart not on the SD card"
fi
mkdir -p /lib/modules
ln -sf /lib/modules "/lib/modules/\$(uname -r)"
cat /lib/modules/modules.load | while read -r m _; do
    [ -z "\$m" ] || [ "\$m" = "#" ] || modprobe -a "\$m"
done
i=0
until [ -b $sys ] && [ -b $data ]; do
    i=\$((i + 1))
    if [ \$i -gt 60 ]; then
        log "no ut_system and ut_data after 30 s, stopping"
        panic "t70 sd trial: SD card partitions missing"
    fi
    udevadm settle -t 1 || true
    sleep 0.5
done
log "system \$(readlink -f $sys), data \$(readlink -f $data)"
EOF
cat > "$hooks/scripts/init-bottom/t70-sd-slot-b" <<'EOF'
#!/bin/sh
# T70 SD card trial from slot B: slot A's dynamic partitions under their bare
# names, read-only, for Ubuntu's mount-android-partitions.
case "$1" in prereqs) exit 0 ;; esac
suffix=$(grep -o 'androidboot\.slot_suffix = ".."' /proc/bootconfig 2>/dev/null | cut -d '"' -f2)
[ -n "$suffix" ] || suffix=$(grep -o 'androidboot\.slot_suffix=..' /proc/cmdline | tail -1 | cut -d = -f2)
[ "$suffix" = "_b" ] || exit 0
for p in vendor odm vendor_dlkm system_dlkm odm_dlkm; do
    [ -b "/dev/mapper/${p}_a" ] && [ ! -e "/dev/mapper/$p" ] || continue
    dmsetup table "${p}_a" | dmsetup create --readonly "$p" &&
        echo "initrd: t70 sd trial: /dev/mapper/$p is ${p}_a, read-only" > /dev/kmsg
done
dmsetup mknodes
EOF
chmod 755 "$hooks"/scripts/*/t70-*

# The initrd's ORDER files, with the hooks first.
zero="$work/initrd"
mkdir -p "$zero"
# Through a file: cpio stops at the first archive's trailer, and lz4 would
# then fail writing the archives after it (the ramdisk-overlay's) to a pipe.
lz4 -dc "$work/init_boot/ramdisk" > "$work/initrd.cpio"
(cd "$zero" && cpio -id --quiet scripts/local-premount/ORDER scripts/init-bottom/ORDER < "$work/initrd.cpio")
{ printf '/scripts/local-premount/t70-sd-trial "$@"\n[ -e /conf/param.conf ] && . /conf/param.conf\n'
  cat "$zero/scripts/local-premount/ORDER"; } > "$hooks/scripts/local-premount/ORDER"
{ printf '/scripts/init-bottom/t70-sd-slot-b "$@"\n[ -e /conf/param.conf ] && . /conf/param.conf\n'
  cat "$zero/scripts/init-bottom/ORDER"; } > "$hooks/scripts/init-bottom/ORDER"

# lz4 legacy like the image's ramdisk: the kernel takes data after one as
# another lz4 frame, so an archive in another form would end the unpacking.
(cd "$hooks" && find scripts | LC_ALL=C sort | cpio -o -H newc -R 0:0 --quiet | lz4 -l -c) > "$work/hooks.cpio.lz4"
cat "$work/init_boot/ramdisk" "$work/hooks.cpio.lz4" > "$work/ramdisk"
python3 "$mkbootimg" --ramdisk "$work/ramdisk" --header_version 4 -o "$out/init_boot.img"
"$avbtool" add_hash_footer --image "$out/init_boot.img" --partition_name init_boot \
    --partition_size "${deviceinfo_init_boot_partition_size:-8388608}"

# vendor_boot: the arguments unpack_bootimg gives back, with the command line
# changed.
mapfile -d '' args < "$work/vendor_boot.args"
for i in "${!args[@]}"; do
    if [ "${args[$i]}" = --vendor_cmdline ]; then
        cmdline="${args[$((i + 1))]}"
        case " $cmdline " in
            *" systempart=/dev/mapper/system "*) ;;
            *) echo "vendor_boot's command line has no systempart=/dev/mapper/system: $cmdline" >&2; exit 1 ;;
        esac
        cmdline=" $cmdline "
        cmdline="${cmdline/ systempart=\/dev\/mapper\/system / systempart=$sys datapart=$data }"
        cmdline="${cmdline# }"; args[$((i + 1))]="${cmdline% }"
    fi
done
python3 "$mkbootimg" "${args[@]}" --vendor_boot "$out/vendor_boot.img"
"$avbtool" add_hash_footer --image "$out/vendor_boot.img" --partition_name vendor_boot \
    --partition_size "$deviceinfo_vendor_boot_partition_size"
if [ -n "$stock_dtbo" ]; then
    openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:2048 -out "$work/key.pem" 2> /dev/null
    "$avbtool" extract_public_key --key "$work/key.pem" --output "$work/key.avbpubkey"
    cp "$stock_dtbo" "$work/dtbo.img"
    "$avbtool" add_hash_footer --image "$work/dtbo.img" --partition_name dtbo \
        --partition_size 8388608 --do_not_append_vbmeta_image --output_vbmeta_image "$work/dtbo.vbmeta"
    "$avbtool" make_vbmeta_image --output "$out/vbmeta.img" \
        --algorithm SHA256_RSA2048 --key "$work/key.pem" --rollback_index 0 \
        --chain_partition "boot:3:$work/key.avbpubkey" \
        --include_descriptors_from_image "$out/init_boot.img" \
        --include_descriptors_from_image "$out/vendor_boot.img" \
        --include_descriptors_from_image "$work/dtbo.vbmeta" --padding_size 4096
fi
(cd "$out" && sha256sum *.img)
