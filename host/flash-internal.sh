#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Installs a build into the T70 Pro's internal storage, slot A:
#   host/flash-internal.sh [out directory] --wipe-userdata
#   host/flash-internal.sh [out directory] --system-only
#   host/flash-internal.sh [out directory] --update
#
# Start with the tablet in the bootloader's fastboot (adb reboot bootloader,
# or the LK menu's Fastboot item). The script
#   1. checks that it talks to an unlocked T70 Pro in the bootloader,
#   2. writes boot_a, init_boot_a, vendor_boot_a, dtbo_a and vbmeta_a
#      (host/build-vbmeta.sh: the stock vbmeta_a would cut the Halium
#      initrd to its 3 MB init_boot), the empty userdata (host/build-userdata.sh:
#      ext4 with the encrypt feature, grown to the partition on first boot)
#      and makes A the active slot,
#   3. reboots into the UBports recovery's fastbootd (fastboot reboot
#      fastboot; the LK menu's fastbootd item does the same), which writes
#      the system into the logical system_a, resizing it within super,
#   4. reboots.
# --update installs a newer build over an installed one: steps 1 to 4
# without the userdata image, so the user's data stays.
# --system-only does step 3 alone, from the recovery's fastbootd: to finish
# an install whose system write broke off (the recovery restarting, a cable).
# --wipe-userdata is required: the Android data on userdata is lost. Slot B,
# the other logical partitions and the firmware partitions (preloader, lk,
# tee, modem, nvram and the rest) are not touched.
#
# The out directory (default T70_OUT, host/paths.sh; on the Mac that hosts
# the build machine, name the machine's, e.g.
# /Users/<you>/OrbStack/builder/home/builder/out/t70pro-ut) needs boot.img,
# init_boot.img, vendor_boot.img, dtbo.img (./build.sh, from
# device_t70pro.tar.xz), vbmeta.img, userdata.img and system.img
# (host/build-system-image.sh).
set -euo pipefail
here="$(cd -- "$(dirname -- "$0")/.." && pwd)"
. "$here/host/paths.sh"
out="$T70_OUT"
wipe=
system_only=
update=
for a in "$@"; do
    case "$a" in
        --update) update=1 ;;
        --wipe-userdata) wipe=1 ;;
        --system-only) system_only=1 ;;
        -*) echo "unknown option $a" >&2; exit 2 ;;
        *) out="$a" ;;
    esac
done
[ -n "$wipe" ] && [ -n "$update" ] && { echo "--wipe-userdata and --update exclude each other" >&2; exit 2; }
[ -n "$wipe$system_only$update" ] || { echo "This erases the Android data on userdata; run with --wipe-userdata." >&2; exit 2; }
for f in boot init_boot vendor_boot dtbo vbmeta system; do
    [ -f "$out/$f.img" ] || { echo "no $out/$f.img" >&2; exit 1; }
done
[ -n "$update$system_only" ] || [ -f "$out/userdata.img" ] || { echo "no $out/userdata.img" >&2; exit 1; }

# The T70's bootloader answers product as tb8781p1_64_td89, the recovery's
# fastbootd as t70pro; both may end the value with a space.
var() { fastboot getvar "$1" 2>&1 | tr -d '\r' | sed -n "s/^$1: *//p" | head -1 | sed 's/ *$//'; }
wait_fastboot() {
    local want="$1" i
    for i in $(seq 150); do
        if fastboot devices 2>/dev/null | grep -q .; then
            [ "$(var is-userspace)" = "$want" ] && return 0
        fi
        sleep 2
    done
    echo "no fastboot device (is-userspace: $want) after 5 minutes" >&2
    exit 1
}

flash_system() {
    if ! fastboot flash system_a "$out/system.img"; then
        echo "The system write broke off. Open fastbootd again (the boot menu's fastbootd" >&2
        echo "item) and run: host/flash-internal.sh $out --system-only" >&2
        exit 1
    fi
    fastboot reboot || true
    if [ -n "$update" ]; then echo "Updated; userdata was left as it was."
    else echo "Installed. The first boot grows userdata and starts Ubuntu Touch."; fi
}

if [ -n "$system_only" ]; then
    echo "waiting for the recovery's fastbootd..."
    wait_fastboot yes
    flash_system
    exit 0
fi

wait_fastboot no
[ "$(fastboot devices | wc -l | tr -d ' ')" = 1 ] || { echo "more than one fastboot device" >&2; exit 1; }
product="$(var product)"
case "$product" in
    tb8781p1_64*|*T70*|*t70*|mt6789|MT6789) ;;
    *) echo "unexpected product '$product'; not a T70 Pro?" >&2; exit 1 ;;
esac
[ "$(var unlocked)" = yes ] || { echo "the bootloader is not unlocked" >&2; exit 1; }
echo "T70 Pro ($product), unlocked, current slot $(var current-slot)"

for p in boot init_boot vendor_boot dtbo vbmeta; do
    fastboot flash "${p}_a" "$out/$p.img"
done
[ -n "$update" ] || fastboot flash userdata "$out/userdata.img"
fastboot set_active a

fastboot reboot fastboot ||
    echo "The bootloader did not reboot into fastbootd; choose fastbootd in the boot menu." >&2
echo "waiting for the recovery's fastbootd..."
wait_fastboot yes
flash_system
