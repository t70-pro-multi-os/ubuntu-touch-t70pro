#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
#
# The T70 boot images under QEMU: the UBports recovery's fastbootd flashing
# Ubuntu Touch into the logical system_a of the stock V1.08 super, the way
# the first install on the device goes (fastboot reboot fastboot; fastboot
# flash system_a ubuntu.img).
#
#   tests/qemu-recovery.sh prepare <work> <raw super>   Linux: python3, lz4, mke2fs
#   tests/qemu-recovery.sh run <work> <system image>    qemu-system-aarch64, fastboot
#   tests/qemu-recovery.sh check <work> <raw super>     Linux: lpdump, lpunpack, debugfs, sudo
#
# prepare takes the boot images of T70_OUT/device_t70pro.tar.xz and lays out
# what LK hands the kernel for a recovery boot: vendor_boot's ramdisk
# fragments (the first stage modules, then the recovery one, which LK
# adds only for recovery), init_boot's Halium initrd, and bootconfig without
# force_normal_boot. The disk is a GPT NVMe drive with a copy of the stock
# super (e.g. simg2img of the firmware's super.img), an empty ext4 userdata
# and metadata, and misc holding the bootloader message "fastboot reboot
# fastboot" leaves: boot-recovery with --fastboot.
#
# QEMU has no USB device controller, so fastbootd talks TCP, as on Android's
# virtual devices (fastbootd.protocol=tcp), over a QEMU USB network adapter.
# The recovery gets that from init.recovery.project.rc, which the T70's
# init.recovery.mt6789.rc imports and the image does not ship; it rides in
# a copy of the recovery ramdisk in an archive after the image's own. The
# image is otherwise unchanged. First stage modules for hardware QEMU lacks
# are kept out with module_blacklist, and androidboot.first_stage_console=2
# lets the recovery's first stage init go on past the modules that find no
# MediaTek hardware in QEMU (it otherwise reboots on the first one).
#
# QEMU has no display either, so recovery falls back to its stub UI, which
# (unlike the screen UI on the device) reboots after 120 s without a key
# press; run flashes right away, from an image on a local disk. fastbootd's
# port 5554 is forwarded from the same host port, or from T70_QEMU_PORT.
#
# check reads the super back: every logical partition but system_a keeps
# its extents and contents, and system_a holds the Ubuntu Touch rootfs with
# the Halium GSI and the T70 files.
set -euo pipefail

port="$(cd -- "$(dirname -- "$0")/.." && pwd)"
. "$port/host/paths.sh"
cmd="${1:?prepare, run or check}"
work="$(realpath -m "${2:?work directory}")"
mkbootimg_tools="$T70_DEVICE_WORK/workdir/downloads/android_system_tools_mkbootimg"
blacklist=scp,btif_drv,mtk_lpm_plat_v1_legacy,mtk_lpm_dbg_mt6789_legacy
fastboot_port=5554
host_port="${T70_QEMU_PORT:-$fastboot_port}"

prepare() {
    local super tar="$T70_OUT/device_t70pro.tar.xz" modules name first last
    super="$(realpath "$1")"
    rm -rf "$work"
    mkdir -p "$work/boot" "$work/x" "$work/hook/qemu"
    tar -xJf "$tar" -C "$work/x" --wildcards partitions/boot.img partitions/init_boot.img \
        partitions/vendor_boot.img 'system/usr/lib/modules/*/mii.ko' \
        'system/usr/lib/modules/*/usbnet.ko' 'system/usr/lib/modules/*/cdc_ether.ko'
    for name in boot init_boot vendor_boot; do
        python3 "$mkbootimg_tools/unpack_bootimg.py" --boot_img "$work/x/partitions/$name.img" \
            --out "$work/boot/$name" > /dev/null
    done
    for name in boot vendor_boot; do
        python3 "$mkbootimg_tools/unpack_bootimg.py" --boot_img "$work/x/partitions/$name.img" \
            --out "$work/boot/$name" --format=mkbootimg
        echo
    done | python3 -c '
import shlex, sys
args = shlex.split(sys.stdin.read())
print(" ".join(args[i + 1] for i, a in enumerate(args) if a in ("--cmdline", "--vendor_cmdline")))' \
        > "$work/cmdline"
    case "$(od -An -tx1 -N4 "$work/boot/boot/kernel" | tr -d ' ')" in
        04224d18|02214c18) lz4 -dc "$work/boot/boot/kernel" > "$work/Image" ;;
        1f8b*) gzip -dc "$work/boot/boot/kernel" > "$work/Image" ;;
        *) cp "$work/boot/boot/kernel" "$work/Image" ;;
    esac

    modules="$work/x/system/usr/lib/modules"
    find "$modules" -name '*.ko' -exec cp {} "$work/hook/qemu/" \;
    cat > "$work/hook/qemu/net.sh" <<'EOF'
#!/system/bin/sh
for m in mii usbnet cdc_ether; do insmod /qemu/$m.ko; done
for i in 1 2 3 4 5 6 7 8 9 10; do
    for n in /sys/class/net/*; do
        [ -e $n/device ] || continue
        n=${n##*/}
        if ifconfig $n 10.0.2.15 netmask 255.255.255.0 up; then
            echo "qemu-recovery: $n up" > /dev/kmsg
            exit 0
        fi
    done
    sleep 1
done
echo "qemu-recovery: no network interface" > /dev/kmsg
EOF
    cat > "$work/hook/init.recovery.project.rc" <<'EOF'
# tests/qemu-recovery.sh: fastbootd over TCP on QEMU's USB network adapter.
on init
    setprop fastbootd.protocol tcp

on boot
    exec -- /system/bin/sh /qemu/net.sh
EOF
    T70_QEMU_SUPER="$super" python3 - "$work" <<'PY'
import binascii, gzip, os, struct, subprocess, sys, uuid
from pathlib import Path
work = Path(sys.argv[1])

def members(data):
    """The newc members of one or more concatenated archives."""
    off = 0
    while True:
        off = data.find(b"070701", off)
        if off < 0 or off + 110 > len(data):
            return
        try:
            f = [int(data[off + 6 + 8 * i:off + 14 + 8 * i].decode("ascii"), 16) for i in range(13)]
        except ValueError:
            off += 1
            continue
        name = data[off + 110:off + 109 + f[11]].decode().removeprefix("./")
        start = (off + 110 + f[11] + 3) & ~3
        yield name, f[1], data[start:start + f[6]]
        off = (start + f[6] + 3) & ~3

def archive(entries):
    out = b""
    for ino, (name, mode, body) in enumerate(entries + [("TRAILER!!!", 0, b"")], 1):
        name_b = name.encode() + b"\0"
        out += b"070701" + b"".join(b"%08X" % v for v in
            (ino, mode, 0, 0, 1, 0, len(body), 0, 0, 0, 0, len(name_b), 0)) + name_b
        out += b"\0" * (-len(out) % 4) + body + b"\0" * (-len(body) % 4)
    return out

def unpack(raw):
    if raw[:4] in (b"\x04\x22\x4d\x18", b"\x02\x21\x4c\x18"):
        return subprocess.run(["lz4", "-dc"], input=raw, capture_output=True, check=True).stdout
    return gzip.decompress(raw) if raw[:2] == b"\x1f\x8b" else raw

# The recovery ramdisk with the test hook, after the image's archives.
fragments = sorted((work / "boot/vendor_boot").glob("vendor_ramdisk[0-9][0-9]"))
recovery = [body for fragment in fragments for name, mode, body in members(unpack(fragment.read_bytes()))
            if name == "ramdisk-recovery.img"]
if len(recovery) != 1:
    sys.exit("vendor_boot does not carry one ramdisk-recovery.img")
entries = [(n, m, b) for n, m, b in members(gzip.decompress(recovery[0])) if n != "TRAILER!!!"]
present = {n for n, m, b in entries}
hook = work / "hook"
for path in sorted(hook.rglob("*")):
    rel = str(path.relative_to(hook))
    if rel in present:
        sys.exit(f"the recovery already has {rel}")
    if path.is_dir():
        entries.append((rel, 0o40755, b""))
    else:
        entries.append((rel, 0o100755 if rel.endswith(".sh") else 0o100644, path.read_bytes()))
# lz4 legacy like the image's ramdisks: the kernel takes data after one as
# another lz4 frame, so an archive in another form would end the unpacking.
hook_archive = subprocess.run(["lz4", "-l", "-c"], check=True, capture_output=True,
    input=archive([("ramdisk-recovery.img", 0o100644, gzip.compress(archive(entries), 6))])).stdout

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
    'androidboot.first_stage_console = "2"',
]) + "\n"
initrd = b"".join(p.read_bytes() for p in fragments)
initrd += (work / "boot/init_boot/ramdisk").read_bytes() + hook_archive
(work / "initrd").write_bytes(initrd + bootconfig(config))

# GPT: super, userdata, metadata, misc.
MiB = 1 << 20
parts = [("super", os.path.getsize(os.environ["T70_QEMU_SUPER"])), ("userdata", 8 << 30),
         ("metadata", 32 * MiB), ("misc", 1 * MiB)]
layout, lba = [], 2048
for name, size in parts:
    sectors = (size + 511) // 512
    layout.append((name, lba, lba + sectors - 1))
    lba += (sectors + 2047) // 2048 * 2048
total = lba + 2048
linux = uuid.UUID("0fc63daf-8483-4772-8e79-3d69d8477de4").bytes_le
table = b"".join(linux + uuid.uuid4().bytes_le + struct.pack("<QQQ", a, b, 0) + n.encode("utf-16-le").ljust(72, b"\0")
                 for n, a, b in layout).ljust(128 * 128, b"\0")
disk_guid = uuid.uuid4().bytes_le
def header(current, backup, entries_lba):
    h = struct.pack("<8sIIIIQQQQ16sQIII", b"EFI PART", 0x10000, 92, 0, 0, current, backup, 34, total - 34,
                    disk_guid, entries_lba, 128, 128, binascii.crc32(table))
    return (h[:16] + struct.pack("<I", binascii.crc32(h)) + h[20:]).ljust(512, b"\0")
mbr = bytearray(512)
mbr[446:462] = struct.pack("<BBBBBBBBII", 0, 0, 2, 0, 0xee, 0xff, 0xff, 0xff, 1, min(total - 1, 0xffffffff))
mbr[510:512] = b"\x55\xaa"
disk = work / "disk.img"
with open(disk, "wb") as f:
    f.truncate(total * 512)
    f.write(mbr + header(1, total - 1, 2) + table)
    f.seek((total - 33) * 512)
    f.write(table + header(total - 1, 1, total - 33))
    # misc: the bootloader message of "fastboot reboot fastboot".
    f.seek(next(a for n, a, b in layout if n == "misc") * 512)
    f.write(b"boot-recovery".ljust(64, b"\0") + b"recovery\n--fastboot\n".ljust(768, b"\0"))
(work / "layout").write_text("".join(f"{n} {a} {b}\n" for n, a, b in layout))
PY
    while read -r name first last; do
        case "$name" in
            super) dd if="$super" of="$work/disk.img" bs=1M seek=$((first / 2048)) conv=notrunc,sparse status=none ;;
            userdata|metadata)
                mke2fs -q -t ext4 -F -E offset=$((first * 512)) "$work/disk.img" $(( (last - first + 1) / 2 ))k ;;
        esac
    done < "$work/layout"
    rm -rf "$work/x" "$work/hook"
    echo "prepared $work"
}

run() {
    local image accel log="$work/serial.log" qemu fb
    image="$(realpath "$1")"
    if [ "$(uname -s)" = Darwin ]; then accel="-accel hvf -cpu host"
    elif [ -w /dev/kvm ]; then accel="-accel kvm -cpu host"
    else accel="-accel tcg,thread=multi -cpu max"; fi
    # shellcheck disable=SC2086
    qemu-system-aarch64 -M virt,gic-version=3 $accel -m 4096 -smp 4 -nographic -no-reboot \
        -kernel "$work/Image" -initrd "$work/initrd" \
        -append "$(cat "$work/cmdline") console=ttyAMA0 earlycon=pl011,mmio32,0x09000000 bootconfig printk.devkmsg=on panic=5 module_blacklist=$blacklist" \
        -drive "if=none,format=raw,file=$work/disk.img,id=d0,cache=unsafe,file.locking=off" -device nvme,serial=t70qemu,drive=d0 \
        -device qemu-xhci,id=xhci -device usb-net,netdev=n0 \
        -netdev "user,id=n0,hostfwd=tcp:127.0.0.1:$host_port-:$fastboot_port" \
        < /dev/null > "$log" 2>&1 &
    qemu=$!
    trap "kill $qemu 2>/dev/null || true" EXIT
    fb=(fastboot -s "tcp:127.0.0.1:$host_port")
    for _ in $(seq 120); do
        kill -0 $qemu 2>/dev/null || { echo "FAIL: QEMU stopped"; tail -40 "$log"; exit 1; }
        ! grep -aq "Kernel panic" "$log" || { echo "FAIL: kernel panic"; grep -a -B5 -A20 "Kernel panic" "$log" | head -60; exit 1; }
        timeout 10 "${fb[@]}" getvar is-userspace 2>&1 | grep -q "is-userspace: yes" && break
        sleep 5
    done
    timeout 10 "${fb[@]}" getvar is-userspace 2>&1 | grep -q "is-userspace: yes" ||
        { echo "FAIL: no fastbootd"; tail -60 "$log"; exit 1; }
    for var in product current-slot super-partition-name is-logical:system_a partition-size:system_a \
               max-download-size; do
        timeout 20 "${fb[@]}" getvar "$var" 2>&1 | grep -v "^Finished" | tee -a "$work/fastboot.log"
    done
    "${fb[@]}" flash system_a "$image" 2>&1 | tee -a "$work/fastboot.log"
    timeout 20 "${fb[@]}" getvar partition-size:system_a 2>&1 | grep -v "^Finished" | tee -a "$work/fastboot.log"
    "${fb[@]}" reboot 2>&1 | tee -a "$work/fastboot.log" || true
    for _ in $(seq 30); do kill -0 $qemu 2>/dev/null || break; sleep 1; done
    grep -q "OKAY\|Finished" "$work/fastboot.log"
    echo "ran: serial log $log, fastboot log $work/fastboot.log"
}

check() {
    local super="$1" first loop lpdump lpunpack
    lpdump="$(command -v lpdump)" lpunpack="$(command -v lpunpack)"
    first=$(awk '$1 == "super" {print $2}' "$work/layout")
    loop=$(sudo losetup -r -f --show -o $((first * 512)) --sizelimit "$(stat -c %s "$super")" "$work/disk.img")
    trap "sudo losetup -d $loop" EXIT
    sudo "$lpdump" "$loop" > "$work/super-after.txt"
    "$lpdump" "$super" > "$work/super-before.txt"
    sudo python3 - "$super" "$loop" "$work" <<'PY'
import hashlib, re, sys
from pathlib import Path
before_img, after_img, work = sys.argv[1], sys.argv[2], Path(sys.argv[3])
def table(text):
    parts, name = {}, None
    for line in text.splitlines():
        m = re.match(r"\s*Name: (\S+)", line)
        if m:
            name = m.group(1)
            parts[name] = []
            continue
        m = re.match(r"\s*(\d+) \.\. (\d+) linear \S+ (\d+)", line)
        if m and name:
            first, last, physical = map(int, m.groups())
            parts[name].append((physical, last - first + 1))
    return parts
before = table((work / "super-before.txt").read_text())
after = table((work / "super-after.txt").read_text())
def digest(path, extents):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for physical, sectors in extents:
            f.seek(physical * 512)
            left = sectors * 512
            while left:
                chunk = f.read(min(left, 1 << 22))
                h.update(chunk)
                left -= len(chunk)
    return h.hexdigest()
bad = 0
for name, extents in sorted(before.items()):
    if name == "system_a":
        continue
    if after.get(name) != extents:
        print(f"FAIL: {name} moved or is gone"); bad += 1; continue
    if extents and digest(before_img, extents) != digest(after_img, extents):
        print(f"FAIL: {name} changed"); bad += 1; continue
    print(f"kept {name}: {sum(s for p, s in extents) * 512} bytes, same extents and contents")
size = sum(s for p, s in after.get("system_a", [])) * 512
print(f"system_a: {size} bytes (stock {sum(s for p, s in before['system_a']) * 512})")
sys.exit(1 if bad or not size else 0)
PY
    rm -rf "$work/unpacked"
    mkdir -p "$work/unpacked"
    sudo "$lpunpack" -p system_a "$loop" "$work/unpacked"
    local sys="$work/unpacked/system_a.img" path ok=1
    for path in /var/lib/lxc/android/android-rootfs.img /etc/deviceinfo/devices/T70Pro.yaml \
                /usr/share/halium-overlay/system/etc/prop.halium /usr/bin/umtprd /usr/bin/lomiri \
                /usr/share/halium-overlay/system/etc/init/init.disabled.rc \
                /usr/share/halium-overlay/system_dlkm/lib/modules/modules.load \
                /usr/share/halium-overlay/system_dlkm/lib/modules/rust_binder.ko \
                /usr/share/halium-overlay/vendor_dlkm/lib/modules/modules.load \
                /usr/share/halium-overlay/vendor_dlkm/lib/modules/modules.dep; do
        if sudo debugfs -R "stat $path" "$sys" 2>/dev/null | grep -q "Type: regular"; then
            echo "system_a has $path"
        else
            echo "FAIL: system_a lacks $path"; ok=0
        fi
    done
    sudo rm -rf "$work/unpacked"
    [ $ok = 1 ] && echo "T70_QEMU_RECOVERY ok"
}

case "$cmd" in
    prepare) prepare "${3:?raw super image}" ;;
    run) run "${3:?system image}" ;;
    check) check "${3:?raw super image}" ;;
    *) echo "unknown command $cmd" >&2; exit 2 ;;
esac
