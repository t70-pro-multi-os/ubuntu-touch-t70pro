#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
#
# The first normal boot of an internal install under QEMU, after
# tests/qemu-recovery.sh has flashed the system into system_a of the disk:
#
#   tests/qemu-boot.sh prepare <work>     Linux: python3, simg2img
#   tests/qemu-boot.sh run <work>         qemu-system-aarch64
#   tests/qemu-boot.sh check <work>       Linux: dumpe2fs, sudo
#
# <work> is tests/qemu-recovery.sh's work directory after its run. prepare
# puts out/userdata.img (host/build-userdata.sh) into the disk's userdata
# partition, which is larger than the image as on the device, clears misc
# and lays out what LK hands the kernel for a normal boot: vendor_boot's
# first stage module fragment without the recovery one, init_boot's Halium
# initrd and bootconfig with force_normal_boot. run boots it and checks the
# serial log: the initrd mounts the Ubuntu Touch rootfs from system_a, grows
# userdata to the partition, keeps its encrypt feature and switches to
# systemd. Hardware services after that fail in QEMU and are not checked.
# check reads userdata back: grown to the partition, encrypt feature kept.
set -euo pipefail
port="$(cd -- "$(dirname -- "$0")/.." && pwd)"
cmd="${1:?prepare or run}"
work="$(realpath "${2:?work directory of tests/qemu-recovery.sh}")"
# As tests/qemu-recovery.sh, and rpmb_mtk: QEMU's disk is NVMe, and the
# Android container's TEE daemon (teed) faults the driver with no UFS behind it.
blacklist=scp,btif_drv,mtk_lpm_plat_v1_legacy,mtk_lpm_dbg_mt6789_legacy,rpmb_mtk

prepare() {
    [ -f "$work/disk.img" ] && [ -f "$work/layout" ] && [ -d "$work/boot" ] ||
        { echo "$work: not a tests/qemu-recovery.sh work directory" >&2; exit 1; }
    [ -f "$port/out/userdata.img" ] || { echo "Run host/build-userdata.sh first" >&2; exit 1; }
    local name first last raw="$work/userdata.raw"
    simg2img "$port/out/userdata.img" "$raw"
    while read -r name first last; do
        case "$name" in
            userdata)
                [ $(( (last - first + 1) * 512 )) -gt "$(stat -c %s "$raw")" ]
                dd if="$raw" of="$work/disk.img" bs=1M seek=$((first / 2048)) conv=notrunc,sparse status=none ;;
            misc) dd if=/dev/zero of="$work/disk.img" bs=512 seek="$first" count=$((last - first + 1)) conv=notrunc status=none ;;
        esac
    done < "$work/layout"
    rm -f "$raw"
    python3 - "$work" <<'PY'
import struct, sys
from pathlib import Path
work = Path(sys.argv[1])
def bootconfig(text):
    data = text.encode() + b"\0"
    data += b"\0" * (-len(data) % 4)
    return data + struct.pack("<II", len(data), sum(data) & 0xffffffff) + b"#BOOTCONFIG\n"
vendor_config = work / "boot/vendor_boot/bootconfig"
config = (vendor_config.read_text().rstrip("\n") + "\n" if vendor_config.exists() else "") + "\n".join([
    'androidboot.hardware = "mt6789"',
    'androidboot.boot_devices = "4010000000.pcie"',
    'androidboot.slot_suffix = "_a"',
    'androidboot.serialno = "t70qemu"',
    'androidboot.force_normal_boot = "1"',
]) + "\n"
# The platform fragment only: LK adds the recovery one for recovery boots.
initrd = (work / "boot/vendor_boot/vendor_ramdisk00").read_bytes()
initrd += (work / "boot/init_boot/ramdisk").read_bytes()
(work / "initrd-normal").write_bytes(initrd + bootconfig(config))
PY
    echo "prepared the normal boot in $work"
}

run() {
    local accel log="$work/serial-boot.log" qemu ok=1 marker
    if [ "$(uname -s)" = Darwin ]; then accel="-accel hvf -cpu host"
    elif [ -w /dev/kvm ]; then accel="-accel kvm -cpu host"
    else accel="-accel tcg,thread=multi -cpu max"; fi
    # shellcheck disable=SC2086
    qemu-system-aarch64 -M virt,gic-version=3 $accel -m 4096 -smp 4 -nographic -no-reboot \
        -kernel "$work/Image" -initrd "$work/initrd-normal" \
        -append "$(cat "$work/cmdline") console=ttyAMA0 earlycon=pl011,mmio32,0x09000000 bootconfig printk.devkmsg=on panic=5 module_blacklist=$blacklist" \
        -drive "if=none,format=raw,file=$work/disk.img,id=d0,cache=unsafe,file.locking=off" -device nvme,serial=t70qemu,drive=d0 \
        < /dev/null > "$log" 2>&1 &
    qemu=$!
    trap "kill $qemu 2>/dev/null || true" EXIT
    for _ in $(seq 60); do
        kill -0 $qemu 2>/dev/null || break
        grep -aq "Reached target.*Multi-User\|Reached target.*Graphical\|PANIC for reason\|Kernel panic" "$log" && break
        sleep 5
    done
    sleep 10
    kill $qemu 2>/dev/null || true
    for marker in "initrd: Halium rootfs is  /dev/mapper/system_a" \
                  "initrd: resized userdata filesystem" \
                  "initrd: Normal boot" \
                  "systemd\[1\]"; do
        if grep -aq "$marker" "$log"; then echo "ok: $marker"; else echo "FAIL: $marker"; ok=0; fi
    done
    if grep -aq "PANIC for reason\|Kernel panic" "$log"; then
        echo "FAIL: panic"; grep -a -m3 "PANIC for reason\|Kernel panic" "$log"; ok=0
    fi
    grep -a "initrd:" "$log" | tail -25
    [ $ok = 1 ] && echo "T70_QEMU_BOOT ok"
}

check() {
    local name first last loop blocks features
    while read -r name first last; do
        [ "$name" = userdata ] || continue
        loop=$(sudo losetup -r -f --show -o $((first * 512)) --sizelimit $(( (last - first + 1) * 512 )) "$work/disk.img")
        blocks=$(sudo dumpe2fs -h "$loop" 2> /dev/null | sed -n 's/^Block count: *//p')
        features=$(sudo dumpe2fs -h "$loop" 2> /dev/null | sed -n 's/^Filesystem features: *//p')
        sudo losetup -d "$loop"
        echo "userdata: $blocks blocks of 4096 in a $(( (last - first + 1) / 8 ))-block partition; $features"
        [ $(( (last - first + 1) / 8 - blocks )) -lt 2560 ] || { echo "FAIL: userdata not grown"; exit 1; }
        case " $features " in *" encrypt "*) ;; *) echo "FAIL: no encrypt feature"; exit 1 ;; esac
        echo "T70_QEMU_BOOT_USERDATA ok"
    done < "$work/layout"
}

case "$cmd" in
    prepare) prepare ;;
    run) run ;;
    check) check ;;
    *) echo "unknown command $cmd" >&2; exit 2 ;;
esac
