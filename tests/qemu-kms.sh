#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Graphics mode K (Lomiri's own Mir server on KMS) under QEMU: the image's
# kernel, initrd and root file system boot with a KMS display, evdev input
# and a network, so the session side of mode K can be run and looked at
# without the tablet.
#
#   tests/qemu-kms.sh modules <work>            Linux: the Kleaf kernel tree, its clang
#   tests/qemu-kms.sh prepare <work> [<tree>]   Linux: python3, lz4, simg2img, rsync, sudo
#   tests/qemu-kms.sh start <work> <state>      qemu-system-aarch64, qemu-img, ssh
#   tests/qemu-kms.sh provision <state>         the first-run wizard and tutorial are done
#   tests/qemu-kms.sh encrypt <state> <secret>  the home encrypted, as System Settings does it
#   tests/qemu-kms.sh login <state> <secret>    the greeter's prompt, by touch on the on-screen keyboard
#   tests/qemu-kms.sh ssh <state> [command]     a root shell in the guest
#   tests/qemu-kms.sh put <state> <file> <guest path>
#   tests/qemu-kms.sh shot <state> <file.png>   the display as the guest drew it
#   tests/qemu-kms.sh tap <state> <x> <y>       one finger, in display pixels
#   tests/qemu-kms.sh swipe <state> <x1> <y1> <x2> <y2> [ms]
#   tests/qemu-kms.sh key <state> <qcode>...    keys pressed together (QEMU names: ret, ctrl, a ...)
#   tests/qemu-kms.sh type <state> <text>       both on a keyboard: "plug" one first
#   tests/qemu-kms.sh power <state>             the power key, pressed short
#   tests/qemu-kms.sh plug <state> keyboard|mouse    a USB one, as a keyboard cover
#   tests/qemu-kms.sh unplug <state> keyboard|mouse
#   tests/qemu-kms.sh mouse <state> <dx> <dy>   the plugged mouse moves (its own counts)
#   tests/qemu-kms.sh click <state>             its left button
#   tests/qemu-kms.sh check <state>             what a mode K boot must show
#   tests/qemu-kms.sh stop <state>
#   tests/qemu-kms.sh reset <state>             forget the disk's changes (first boot again)
#
# <work> is made on the builder (modules, prepare) and read where QEMU runs;
# <state> is a local directory there for the disk's changes and the logs
# (the guest's sshd and QMP are on 127.0.0.1, T70_QEMU_PORT and the next).
# T70_IMAGES (default: this tree) is the port tree with out/ and workdir/,
# for a worktree that has neither.
#
# Two rounds, as the tablet can be set up either way:
#   start, provision, check                    lightdm logs phablet in
#   encrypt abc123, stop, start, login abc123, check   the greeter, PAM and
#                                              pam_fscrypt unlock the home
# and from there the session is driven like the tablet's: tap, swipe, shot,
# plug with key, type, mouse and click, and put for a file such as an
# AppImage in /home/phablet/Applications.
#
# The defaults are the tablet's conditions: the panel's mode (2240x1400),
# the output scale that comes from its deviceinfo (grid unit 14: 1.75, a
# 1280x800 scene; "check" fails with another), a touch screen and no
# keyboard or pointer device, and for the second round a passphrase of
# letters and digits typed on the on-screen keyboard. A test at scale 1 with
# a keyboard attached passed while the tablet's login screen could not be
# used: Mir placed touches without the scale (nothing below or right of
# 1280x800 could be touched, so no key of the on-screen keyboard), and
# plugging in the keyboard cover took the focus from the password prompt
# (the usage mode changes with the first pointer device). Both show only
# under these conditions.
#
# What the test changes, and where. The image's files are used as they are,
# except for a copy of rootfs.img in <work>/disk.img:
# - <tree>, if given, is a port tree whose overlay/system is newer than the
#   image: the files it changed, added or removed since the image's build
#   (out/device_t70pro.tar.build) are changed, added or removed in the copy.
#   The image's commit is taken to be <tree>'s newest one before that build;
#   T70_QEMU_IMAGE_COMMIT names it when <tree> has older commits the image
#   was not built from.
# - T70_QEMU_FILES, if set, is a directory laid over the copy's root: files
#   of packages newer than the image's (a rebuilt library, for a fix that is
#   not in an image yet).
# - /etc/writable/t70pro/gpu "panfrost" and gpu-session "lomiri": what
#   "t70pro-gpu-mode panfrost" and "t70pro-gpu-mode session lomiri" write on
#   the tablet. The image's own generator and services then make the boot a
#   mode K one (/run/t70pro/gfx-mode "kms").
# - /usr/lib/t70pro-vmtest and three units named t70pro-vmtest*, the test's
#   own files. No device image has them:
#   * t70pro-gpu-panfrost.service.d/90-vmtest.conf runs "display" in place
#     of /usr/libexec/t70pro/gpu-panfrost, which needs the Mali GPU: it
#     loads virtio-gpu (the DRM card with a connector and a render node,
#     where the tablet has mediatek-drm and panfrost) and virtio_input, the
#     modules "modules" builds for the image's kernel, which has neither.
#     It also makes fscrypt's directories on userdata, which
#     mount-android-partitions.service does on the tablet; only the
#     container pulls that unit in.
#   * t70pro-vmtest-net.service: an address on QEMU's USB network adapter
#     and an sshd for root on port 2222 with the test's key (no PAM, so no
#     logind session).
#   * 00-t70pro-vmtest.rules: NetworkManager leaves that adapter alone.
#   * 61-t70pro-vmtest-touch.rules: see "Input devices" below.
# - Two lines more in /usr/share/t70pro/gfx-mode-kms.env:
#   MIR_SERVER_PLATFORM_RENDERING_LIBS=mir:gbm-kms. Mir's gbm-kms platform
#   renders with the GPU of the display card and steps back when that is
#   llvmpipe, and Mir then picks mir:egl-generic, which cannot draw to a KMS
#   output (a black screen, "Failed to make EGL context current"). On the
#   tablet the renderer is panfrost and Mir picks mir:gbm-kms by itself.
#   And DEVICEINFO_DEVICE_NAME=T70Pro for the greeter: lightdm gives it an
#   environment of its own, without what the kernel command line sets (see
#   below), and its wrapper asks device-info for the grid unit.
# - Kernel command line: systempart= names the copy's partition (the test
#   disk has no super; tests/qemu-recovery.sh and qemu-boot.sh cover that
#   path), systemd.mask= keeps out the Android container (no vendor hardware
#   in QEMU), systemd.wants= starts udev's own coldplug, which Ubuntu Touch
#   leaves to the container's ueventd (systemd-udev-trigger.service),
#   systemd.setenv=DEVICEINFO_DEVICE_NAME=T70Pro gives every service and
#   the user's session the tablet's deviceinfo file (libdeviceinfo finds it
#   by an Android property of the vendor image; without it repowerd, Lomiri
#   and the rest take the defaults of a desktop: another grid unit, no
#   screen off on the power key), and module_blacklist is as in
#   tests/qemu-boot.sh.
#
# Input devices: a virtio touch screen and nothing else, as the tablet
# without its keyboard cover (the on-screen keyboard comes up only then).
# QEMU's touch screen also has mouse buttons, for which udev calls it a
# mouse and Lomiri counts a pointer device and starts in the windowed mode;
# 61-t70pro-vmtest-touch.rules, one of the test's files, takes that away, so
# the shell starts staged as on the tablet. "plug" adds a USB keyboard or
# mouse while the guest runs, as the cover does (the usage mode changes
# then); T70_QEMU_KEYBOARD=virtio has a keyboard there from the start.
# "power" is the machine's power button, a gpio-keys KEY_POWER in the guest.
#
# With the Android container: T70_QEMU_SUPER=<raw stock super> at prepare
# (simg2img of the firmware's super.img, as for tests/qemu-recovery.sh) puts
# the stock super on the disk too. The initrd maps its logical partitions as
# on the tablet, the container gets the stock /vendor, and start does not
# mask lxc-android-config. androidboot.hardware is then mt8781, the tablet's
# ro.hardware, so that the vendor's init.insmod.sh finds its
# init.insmod.mt8781.cfg and loads the second stage module lists (in mode K
# the panfrost ones of gpu-panfrost-android). The vendor's hardware is not
# there, but what needs none runs: the buffer allocator and the mapper
# (vendor.gralloc-v2 on ged_ge's /proc/ged and the dma-buf heaps), so
#   tests/qemu-kms.sh ssh <state> /usr/libexec/t70pro/gralloc-check
# allocates through the stock allocator; protected buffers need the tablet's
# secure heap. The session checks above were made without the container.
#
# QEMU's virtio-gpu has no GL here (no virglrenderer in QEMU on macOS), so
# Mesa falls back from the card's driver to llvmpipe on dumb buffers. Mir's
# gbm-kms platform, its page flips, logind's device handover, lightdm's
# seat and VT, and evdev input are the tablet's code paths; the GPU driver
# (panfrost through kmsro), the mediatek DRM planes and the touch driver are
# not. The kernel is the image's, so seat0 has VTs as on the tablet.
set -euo pipefail
port="$(cd -- "$(dirname -- "$0")/.." && pwd)"
cmd="${1:?modules, prepare, start, provision, encrypt, login, ssh, put, shot, tap, swipe, key, type, power, plug, unplug, mouse, click, check, stop or reset}"
images="${T70_IMAGES:-$port}"
# As tests/qemu-boot.sh.
blacklist=scp,btif_drv,mtk_lpm_plat_v1_legacy,mtk_lpm_dbg_mt6789_legacy,rpmb_mtk
# The Android container, and udev's coldplug in place of its ueventd's.
masked="lxc-android-config.service waydroid-container.service"
wanted="systemd-udev-trigger-real.service"
# The panel's mode (deviceinfo: 2240x1400, landscape), and the output scale
# that qtmir derives from the deviceinfo's grid unit (14 / 8).
res="${T70_QEMU_RES:-2240x1400}"
scale="${T70_QEMU_SCALE:-1.75}"
guest_ssh=2222

modules() {
    local work="$1" kleaf="${T70_KLEAF:-$images/kleaf}" clang="${T70_CLANG:-$HOME/.cache/t70pro/clang-r536225/bin}"
    local bin prepared symvers src="$kleaf/kernel-6.12" build="$work/modules-build"
    bin="$(find "$kleaf/out/bazel" -type d -path '*/bin/kernel_device_modules-6.12' -not -path '*/sandbox/*' | head -n 1)"
    prepared="$bin/mgk_64_k612.user_modules_prepare/modules_prepare_outdir.tar.gz"
    symvers="$bin/mgk_64_k612.user/Module.symvers"
    [ -f "$prepared" ] && [ -f "$symvers" ] || { echo "no built Kleaf tree in $kleaf" >&2; exit 1; }
    rm -rf "$build" "$work/modules"
    mkdir -p "$build/out" "$build/src" "$work/modules"
    tar -xzf "$prepared" -C "$build/out"
    cp "$symvers" "$build/out/Module.symvers"
    cp "$src"/drivers/gpu/drm/virtio/*.[ch] "$src/drivers/virtio/virtio_dma_buf.c" \
        "$src/drivers/virtio/virtio_input.c" "$build/src/"
    # drivers/gpu/drm/virtio/Makefile's objects, CONFIG_DRM_VIRTIO_GPU=m and
    # CONFIG_DRM_VIRTIO_GPU_KMS=y, with what they select.
    cat > "$build/src/Kbuild" <<'EOF'
obj-m := virtio_dma_buf.o virtio_input.o virtio-gpu.o
virtio-gpu-y := virtgpu_drv.o virtgpu_kms.o virtgpu_gem.o virtgpu_vram.o \
	virtgpu_display.o virtgpu_vq.o virtgpu_fence.o virtgpu_object.o \
	virtgpu_debugfs.o virtgpu_plane.o virtgpu_ioctl.o virtgpu_prime.o \
	virtgpu_trace_points.o virtgpu_submit.o
ccflags-y += -DCONFIG_DRM_VIRTIO_GPU_KMS=1 -I$(src)
EOF
    PATH="$clang:$PATH" nice -n 15 make -C "$src" O="$build/out" ARCH=arm64 LLVM=1 LLVM_IAS=1 \
        M="$build/src" modules -j4 > "$build/make.log" 2>&1 || { tail -n 30 "$build/make.log" >&2; exit 1; }
    cp "$build/src/virtio_dma_buf.ko" "$build/src/virtio-gpu.ko" "$build/src/virtio_input.ko" "$work/modules/"
    rm -rf "$build"
    ls -l "$work/modules"
}

# The files of port tree $1 that differ from the image's overlay, in the
# root file system mounted at $2.
lay_tree() {
    local tree="$1" root="$2" stamp base status path
    stamp="$(cat "$images/out/device_t70pro.tar.build")"
    stamp="${stamp:0:4}-${stamp:4:2}-${stamp:6:2}T${stamp:9:2}:${stamp:11:2}:${stamp:13:2}Z"
    base="${T70_QEMU_IMAGE_COMMIT:-$(git -C "$tree" rev-list -1 --before="$stamp" HEAD)}"
    echo "overlay of $tree ($(git -C "$tree" rev-parse --short HEAD)) over the image's ($(git -C "$tree" rev-parse --short "$base"), built $stamp):"
    git -C "$tree" diff --no-renames --name-status "$base" HEAD -- overlay/system |
        while read -r status path; do
            echo "  $status ${path#overlay/system}"
            if [ "$status" = D ]; then
                sudo rm -f "$root/${path#overlay/system/}"
            else
                sudo mkdir -p "$(dirname "$root/${path#overlay/system/}")"
                sudo cp -dP --no-preserve=ownership "$tree/$path" "$root/${path#overlay/system/}"
                sudo chmod go-w "$root/${path#overlay/system/}" 2> /dev/null || true
            fi
        done
}

prepare() {
    local work="$1" tree="${2:-}" tar="$images/out/device_t70pro.tar.xz" name first last loop root
    local mkbootimg_tools="$images/workdir/downloads/android_system_tools_mkbootimg"
    [ -d "$work/modules" ] || { echo "Run tests/qemu-kms.sh modules $work first" >&2; exit 1; }
    [ -f "$images/out/rootfs.img" ] && [ -f "$images/out/userdata.img" ] && [ -f "$tar" ] ||
        { echo "$images/out has no image (build.sh, host/build-userdata.sh)" >&2; exit 1; }
    rm -rf "$work/boot" "$work/x" "$work/disk.img" "$work/root" "$work/android"
    [ -z "${T70_QEMU_SUPER:-}" ] || { [ -f "$T70_QEMU_SUPER" ] && : > "$work/android"; } ||
        { echo "T70_QEMU_SUPER: no $T70_QEMU_SUPER" >&2; exit 1; }
    mkdir -p "$work/boot" "$work/x" "$work/root"
    tar -xJf "$tar" -C "$work/x" partitions/boot.img partitions/init_boot.img partitions/vendor_boot.img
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
    T70_QEMU_SUPER="${T70_QEMU_SUPER:-}" T70_ROOTFS_SIZE="$(stat -c %s "$images/out/rootfs.img")" python3 - "$work" <<'PY'
import binascii, os, struct, sys, uuid
from pathlib import Path
work = Path(sys.argv[1])

# What LK hands the kernel for a normal boot, as tests/qemu-boot.sh.
def bootconfig(text):
    data = text.encode() + b"\0"
    data += b"\0" * (-len(data) % 4)
    return data + struct.pack("<II", len(data), sum(data) & 0xffffffff) + b"#BOOTCONFIG\n"
vendor_config = work / "boot/vendor_boot/bootconfig"
config = (vendor_config.read_text().rstrip("\n") + "\n" if vendor_config.exists() else "") + "\n".join([
    # With the container (T70_QEMU_SUPER): the tablet's ro.hardware.
    'androidboot.hardware = "%s"' % ("mt8781" if os.environ["T70_QEMU_SUPER"] else "mt6789"),
    'androidboot.boot_devices = "4010000000.pcie"',
    'androidboot.slot_suffix = "_a"',
    'androidboot.serialno = "t70qemu"',
    'androidboot.force_normal_boot = "1"',
]) + "\n"
initrd = (work / "boot/vendor_boot/vendor_ramdisk00").read_bytes()
initrd += (work / "boot/init_boot/ramdisk").read_bytes()
(work / "initrd").write_bytes(initrd + bootconfig(config))

# GPT: the root file system where the tablet has the logical system_a,
# userdata, metadata, misc.
MiB = 1 << 20
parts = [("system_a", int(os.environ["T70_ROOTFS_SIZE"])), ("userdata", 12 << 30),
         ("metadata", 32 * MiB), ("misc", 1 * MiB)]
if os.environ["T70_QEMU_SUPER"]:
    # The stock super, for the Android container's partitions.
    parts.append(("super", os.path.getsize(os.environ["T70_QEMU_SUPER"])))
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
with open(work / "disk.img", "wb") as f:
    f.truncate(total * 512)
    f.write(mbr + header(1, total - 1, 2) + table)
    f.seek((total - 33) * 512)
    f.write(table + header(total - 1, 1, total - 33))
(work / "layout").write_text("".join(f"{n} {a} {b}\n" for n, a, b in layout))
PY
    simg2img "$images/out/userdata.img" "$work/x/userdata.raw"
    while read -r name first last; do
        case "$name" in
            system_a) dd if="$images/out/rootfs.img" of="$work/disk.img" bs=1M seek=$((first / 2048)) conv=notrunc,sparse status=none ;;
            userdata) dd if="$work/x/userdata.raw" of="$work/disk.img" bs=1M seek=$((first / 2048)) conv=notrunc,sparse status=none ;;
            metadata) mke2fs -q -t ext4 -F -E offset=$((first * 512)) "$work/disk.img" $(( (last - first + 1) / 2 ))k ;;
            super) dd if="$T70_QEMU_SUPER" of="$work/disk.img" bs=1M seek=$((first / 2048)) conv=notrunc,sparse status=none ;;
        esac
    done < "$work/layout"
    rm -rf "$work/x"

    # The test's key pair: the guest's sshd takes the public one.
    rm -f "$work/ssh_key" "$work/ssh_key.pub" "$work/ssh_host_key" "$work/ssh_host_key.pub"
    ssh-keygen -q -t ed25519 -N "" -C t70pro-vmtest -f "$work/ssh_key"
    ssh-keygen -q -t ed25519 -N "" -C t70pro-vmtest-host -f "$work/ssh_host_key"

    root="$work/root"
    read -r name first last < <(grep '^system_a ' "$work/layout")
    loop="$(sudo losetup -f --show -o $((first * 512)) --sizelimit $(( (last - first + 1) * 512 )) "$work/disk.img")"
    # shellcheck disable=SC2064
    trap "sudo umount '$root' 2> /dev/null; sudo losetup -d $loop 2> /dev/null; rmdir '$root' 2> /dev/null" EXIT
    sudo mount "$loop" "$root"
    [ -z "$tree" ] || lay_tree "$(realpath "$tree")" "$root"
    if [ -n "${T70_QEMU_FILES:-}" ]; then
        echo "files of $T70_QEMU_FILES:"
        (cd "$T70_QEMU_FILES" && find . -type f -o -type l) | sed 's/^\.//' | sort | sed 's/^/  /'
        sudo cp -a --no-preserve=ownership "$T70_QEMU_FILES/." "$root/"
    fi
    [ -f "$root/usr/share/t70pro/gfx-mode-kms.env" ] && sudo tee -a "$root/usr/share/t70pro/gfx-mode-kms.env" > /dev/null <<'EOF'
# tests/qemu-kms.sh: llvmpipe stands in for the GPU; Mir's gbm-kms rendering
# platform does not offer itself for it.
MIR_SERVER_PLATFORM_RENDERING_LIBS=mir:gbm-kms
# tests/qemu-kms.sh: the tablet's deviceinfo file for the greeter, which
# lightdm starts with an environment of its own (kms-greeter exports this
# file there). The rest has it from the kernel command line.
DEVICEINFO_DEVICE_NAME=T70Pro
EOF

    sudo mkdir -p "$root/etc/writable/t70pro" "$root/usr/lib/t70pro-vmtest" \
        "$root/usr/lib/systemd/system/t70pro-gpu-panfrost.service.d"
    echo panfrost | sudo tee "$root/etc/writable/t70pro/gpu" > /dev/null
    echo lomiri | sudo tee "$root/etc/writable/t70pro/gpu-session" > /dev/null
    sudo cp "$work"/modules/*.ko "$root/usr/lib/t70pro-vmtest/"
    sudo install -m 600 "$work/ssh_host_key" "$root/usr/lib/t70pro-vmtest/ssh_host_key"
    sudo install -m 644 "$work/ssh_key.pub" "$root/usr/lib/t70pro-vmtest/authorized_keys"
    sudo tee "$root/usr/lib/t70pro-vmtest/display" > /dev/null <<'EOF'
#!/bin/sh
# tests/qemu-kms.sh: in place of /usr/libexec/t70pro/gpu-panfrost in QEMU.
# QEMU's virtio-gpu is the DRM card with a connector and a render node, its
# virtio keyboard and touch screen the input devices.
dir=/usr/lib/t70pro-vmtest
modprobe -a virtio_pci 2> /dev/null
for m in virtio_dma_buf virtio-gpu virtio_input; do
    grep -q "^$(echo "$m" | tr - _) " /proc/modules && continue
    insmod "$dir/$m.ko" || { echo "t70pro-vmtest: insmod $m failed" > /dev/kmsg; exit 1; }
done
echo "t70pro-vmtest: display and input modules loaded" > /dev/kmsg
# As mount-android-partitions, which the masked container would have pulled
# in: userdata readable for the fscrypt metadata, and fscrypt's directories.
chmod 755 /userdata
install -m 755 -d /userdata/.fscrypt
install -m 1777 -d /userdata/.fscrypt/policies /userdata/.fscrypt/protectors
EOF
    sudo tee "$root/usr/lib/t70pro-vmtest/net" > /dev/null <<'EOF'
#!/bin/sh
# tests/qemu-kms.sh: QEMU's user network on its USB adapter (10.0.2.0/24).
modprobe -a mii usbnet cdc_ether 2> /dev/null
i=0
while [ "$i" -lt 100 ]; do
    for n in /sys/class/net/*; do
        [ -e "$n/device/driver" ] || continue
        [ "$(basename "$(readlink "$n/device/driver")")" = cdc_ether ] || continue
        n=${n##*/}
        ip link set "$n" up && ip addr replace 10.0.2.15/24 dev "$n" &&
            { echo "t70pro-vmtest: $n up" > /dev/kmsg; exit 0; }
    done
    sleep 0.2
    i=$((i + 1))
done
echo "t70pro-vmtest: no network interface" > /dev/kmsg
exit 1
EOF
    sudo chmod 755 "$root/usr/lib/t70pro-vmtest/display" "$root/usr/lib/t70pro-vmtest/net"
    sudo tee "$root/usr/lib/systemd/system/t70pro-gpu-panfrost.service.d/90-vmtest.conf" > /dev/null <<'EOF'
# tests/qemu-kms.sh: QEMU has no Mali GPU; its virtio display instead.
[Service]
ExecStart=
ExecStart=/usr/lib/t70pro-vmtest/display
EOF
    sudo tee "$root/usr/lib/systemd/system/t70pro-vmtest-net.service" > /dev/null <<EOF
# tests/qemu-kms.sh: the test's way into the guest.
[Unit]
Description=tests/qemu-kms.sh: network and a root shell
DefaultDependencies=no
After=local-fs.target systemd-udev-trigger.service
Conflicts=shutdown.target
Before=shutdown.target

[Service]
ExecStartPre=/usr/lib/t70pro-vmtest/net
ExecStart=/usr/sbin/sshd -D -e -f /dev/null -p $guest_ssh -h /usr/lib/t70pro-vmtest/ssh_host_key \\
    -o AuthorizedKeysFile=/usr/lib/t70pro-vmtest/authorized_keys -o PermitRootLogin=yes \\
    -o StrictModes=no -o UsePAM=no -o PidFile=none -o "Subsystem=sftp internal-sftp"
RuntimeDirectory=sshd
RuntimeDirectoryPreserve=yes
Restart=on-failure
RestartSec=1
EOF
    sudo mkdir -p "$root/usr/lib/systemd/system/sysinit.target.wants"
    sudo ln -sf ../t70pro-vmtest-net.service "$root/usr/lib/systemd/system/sysinit.target.wants/t70pro-vmtest-net.service"
    sudo tee "$root/usr/lib/udev/rules.d/00-t70pro-vmtest.rules" > /dev/null <<'EOF'
# tests/qemu-kms.sh: the test's network adapter is not NetworkManager's.
SUBSYSTEM=="net", DRIVERS=="cdc_ether", ENV{NM_UNMANAGED}="1"
EOF
    sudo tee "$root/usr/lib/udev/rules.d/61-t70pro-vmtest-touch.rules" > /dev/null <<'EOF'
# tests/qemu-kms.sh: QEMU's touch screen is a touch screen only, as the
# tablet's. Its mouse buttons make it a mouse too (60-input-id.rules), and
# Lomiri then counts a pointer device and starts in the windowed mode.
SUBSYSTEM=="input", ATTRS{name}=="QEMU Virtio MultiTouch", ENV{ID_INPUT_MOUSE}=""
EOF
    sudo umount "$root"
    sudo losetup -d "$loop"
    rmdir "$root"
    trap - EXIT
    echo "prepared $work"
}

# A QMP command and its answer: qmp <state> <json>...
qmp() {
    local state="$1"
    shift
    python3 - "$(cat "$state/qmp_port")" "$@" <<'PY'
import json, socket, sys
s = socket.create_connection(("127.0.0.1", int(sys.argv[1])))
f = s.makefile("rw")
json.loads(f.readline())
def run(command):
    f.write(json.dumps(command) + "\n")
    f.flush()
    while True:
        answer = json.loads(f.readline())
        if "return" in answer or "error" in answer:
            return answer
run({"execute": "qmp_capabilities"})
for text in sys.argv[2:]:
    answer = run(json.loads(text))
    if "error" in answer:
        sys.exit(f"QMP: {answer['error']}")
    if answer["return"] not in ({}, None):
        print(json.dumps(answer["return"]))
PY
}

guest() {
    local state="$1"
    shift
    # The test's key only: an agent that holds other keys (it keeps each
    # run's key where AddKeysToAgent is on) would offer those first, and sshd
    # ends the connection after six.
    ssh -q -i "$state/ssh_key" -p "$(cat "$state/ssh_port")" -o StrictHostKeyChecking=no \
        -o IdentitiesOnly=yes -o IdentityAgent=none -o AddKeysToAgent=no \
        -o UserKnownHostsFile=/dev/null -o ConnectTimeout=5 -o LogLevel=ERROR root@127.0.0.1 "$@"
}

start() {
    local work="$1" state="$2" accel port_number log keyboard=""
    [ "${T70_QEMU_KEYBOARD:-none}" != virtio ] || keyboard="-device virtio-keyboard-pci"
    [ -f "$work/disk.img" ] && [ -f "$work/initrd" ] || { echo "$work: not prepared" >&2; exit 1; }
    mkdir -p "$state"
    # Prepared with the stock super: the Android container runs.
    [ ! -f "$work/android" ] || masked="waydroid-container.service"
    [ ! -f "$state/pid" ] || ! kill -0 "$(cat "$state/pid")" 2> /dev/null ||
        { echo "QEMU of $state is running (stop it first)" >&2; exit 1; }
    if [ "$(uname -s)" = Darwin ]; then accel="-accel hvf -cpu host"
    elif [ -w /dev/kvm ]; then accel="-accel kvm -cpu host"
    else accel="-accel tcg,thread=multi -cpu max"; fi
    # The prepared disk stays as it is: a local copy without its holes, and
    # this state's changes on top of it.
    if [ ! -f "$state/base.qcow2" ] || [ "$work/disk.img" -nt "$state/base.qcow2" ]; then
        rm -f "$state/disk.qcow2"
        qemu-img convert -O qcow2 --image-opts \
            "driver=raw,file.driver=file,file.locking=off,file.filename=$work/disk.img" "$state/base.qcow2"
    fi
    [ -f "$state/disk.qcow2" ] || qemu-img create -q -f qcow2 -b base.qcow2 -F qcow2 "$state/disk.qcow2"
    install -m 600 "$work/ssh_key" "$state/ssh_key"
    port_number="${T70_QEMU_PORT:-2270}"
    echo "$port_number" > "$state/ssh_port"
    # QMP on the next port (a socket's path in <state> can be too long).
    echo $((port_number + 1)) > "$state/qmp_port"
    log="$state/serial.log"
    [ ! -f "$log" ] || mv -f "$log" "$log.previous"
    # shellcheck disable=SC2086
    qemu-system-aarch64 -M virt,gic-version=3 $accel -m "${T70_QEMU_MEMORY:-8192}" -smp "${T70_QEMU_CPUS:-8}" \
        -display none -vga none -daemonize -pidfile "$state/pid" \
        -kernel "$work/Image" -initrd "$work/initrd" \
        -append "$(cat "$work/cmdline") console=ttyAMA0 earlycon=pl011,mmio32,0x09000000 bootconfig printk.devkmsg=on panic=5 module_blacklist=$blacklist systempart=/dev/disk/by-partlabel/system_a $(printf 'systemd.mask=%s ' $masked)$(printf 'systemd.wants=%s ' $wanted)systemd.setenv=DEVICEINFO_DEVICE_NAME=T70Pro ${T70_QEMU_APPEND:-}" \
        -drive "if=none,format=qcow2,file=$state/disk.qcow2,id=d0,cache=unsafe" -device nvme,serial=t70qemu,drive=d0 \
        -device "virtio-gpu-pci,xres=${res%x*},yres=${res#*x}" \
        $keyboard -device virtio-multitouch-pci \
        -device qemu-xhci,id=xhci -device usb-net,netdev=n0 \
        -netdev "user,id=n0,restrict=on,hostfwd=tcp:127.0.0.1:$port_number-:$guest_ssh" \
        -qmp "tcp:127.0.0.1:$((port_number + 1)),server=on,wait=off" -serial "file:$log"
    for _ in $(seq 90); do
        kill -0 "$(cat "$state/pid")" 2> /dev/null || { echo "FAIL: QEMU stopped"; tail -n 40 "$log"; exit 1; }
        ! grep -aq "PANIC for reason\|Kernel panic" "$log" ||
            { echo "FAIL: panic"; grep -a -B5 -A20 "PANIC for reason\|Kernel panic" "$log" | head -n 60; exit 1; }
        guest "$state" true 2> /dev/null && { echo "started: QEMU $(cat "$state/pid"), serial log $log"; return 0; }
        sleep 2
    done
    echo "FAIL: no shell in the guest after 180 s"
    grep -a "initrd:\|t70pro-vmtest" "$log" | tail -n 30
    exit 1
}

# What a tablet in use has behind it: the first-run wizard and the edge
# tutorial, which would otherwise cover the shell. Restarts the session.
provision() {
    local state="$1"
    guest "$state" sh -s <<'EOF'
uid=$(id -u phablet)
# The wizard has run for this image when the marker is the current click
# framework's file (lomiri plugins/Wizard/System.cpp).
runuser -u phablet -- sh -c 'mkdir -p ~/.config/lomiri ~/Applications &&
    cp "$(readlink -f /usr/share/click/frameworks/current)" ~/.config/lomiri/wizard-has-run'
for key in demo-edges DemoEdges2; do
    gdbus call --system --dest org.freedesktop.Accounts --object-path /org/freedesktop/Accounts/User$uid \
        --method org.freedesktop.DBus.Properties.Set com.lomiri.shell.AccountsService $key '<false>' > /dev/null
done
sync
systemctl restart lightdm.service
EOF
}

# The home encrypted the way System Settings does it (lomiri-system-settings
# plugins/security-privacy/securityprivacy.cpp): the PIN as the login
# password, an fscrypt login protector on /userdata, the home copied into the
# encrypted directory, autologin off (90-phablet.conf.off, so lightdm shows
# the greeter from the next start). The session is stopped for it.
encrypt() {
    local state="$1" pin="$2" hint=1
    # Digits are a PIN (the greeter's PIN pad), anything else a passphrase
    # (its text field and the on-screen keyboard).
    case "$pin" in "") echo "encrypt: a PIN or a passphrase" >&2; exit 2 ;; *[!0-9]*) hint=0 ;; esac
    case "$pin" in *[!A-Za-z0-9]*) echo "encrypt: letters and digits only" >&2; exit 2 ;; esac
    guest "$state" "systemctl stop lightdm.service; T70_PIN=$pin T70_HINT=$hint python3 -" <<'PY'
import os, pty, re, select, subprocess, sys

password = os.environ["T70_PIN"]

def run(*cmd):
    print("+", " ".join(cmd), flush=True)
    subprocess.run(cmd, check=True)

def questionnaire(cmd, env):
    pid, fd = pty.fork()
    if pid == 0:
        os.execvpe(cmd[0], cmd, env)
    buf, state = "", {}
    answered = set()
    def answer(text, shown=None):
        print("\n>>> %s" % (shown or text), flush=True)
        os.write(fd, (text + "\n").encode())
    while True:
        r, _, _ = select.select([fd], [], [], 120)
        if not r:
            print("\nTIMEOUT waiting for fscrypt", flush=True)
            break
        try:
            data = os.read(fd, 4096)
        except OSError:
            break
        if not data:
            break
        text = data.decode(errors="replace")
        sys.stdout.write(text); sys.stdout.flush()
        buf += text
        for line in buf.splitlines():
            m = re.match(r"\s*(\d+)\s*-\s*.*Your login passphrase", line)
            if m: state["source"] = m.group(1)
            m = re.match(r"\s*(\d+)\s*-\s*.*login protector", line)
            if m: state["protector"] = m.group(1)
        tail = buf[-400:]
        def ask(key, pattern, reply, shown=None):
            if key not in answered and re.search(pattern, tail):
                answered.add(key); answer(reply() if callable(reply) else reply, shown); return True
            return False
        if ask("new", r"Should we create a new protector\?.*$", "n"): buf = ""; continue
        if ask("source", r"Enter the source number for the new protector.*$", lambda: state.get("source", "1")): buf = ""; continue
        if ask("protector", r"Enter the number of protector to use.*$", lambda: state.get("protector", "1")): buf = ""; continue
        if ask("pass", r"Enter login passphrase for.*$", password, "<passphrase>"): buf = ""; continue
        if re.search(r"\[[yY]/[nN]\]\s*$", tail) and "Should we create a new protector" not in tail:
            answer("y"); buf = ""; continue
    _, status = os.waitpid(pid, 0)
    return os.waitstatus_to_exitcode(status)

subprocess.run("echo 'phablet:%s' | chpasswd" % password, shell=True, check=True)
if os.path.isdir("/home/phablet-new"):
    run("rm", "-rf", "/home/phablet-new")
run("mkdir", "-p", "/home/phablet-new")
run("chown", "phablet:phablet", "/home/phablet-new")
run("chmod", "700", "/home/phablet-new")
env = dict(os.environ, FSCRYPT_ROOT_MNT="/userdata")
code = questionnaire(["/usr/bin/fscrypt", "encrypt", "/home/phablet-new", "--user=phablet"], env)
print("\nfscrypt encrypt: exit", code, flush=True)
if code != 0:
    sys.exit(code)
if os.path.exists("/etc/lightdm/lightdm.conf.d/90-phablet.conf"):
    run("mv", "/etc/lightdm/lightdm.conf.d/90-phablet.conf", "/etc/lightdm/lightdm.conf.d/90-phablet.conf.off")
run("cp", "-a", "-T", "/home/phablet", "/home/phablet-new")
run("mv", "/home/phablet", "/home/phablet.bak")
run("mv", "/home/phablet-new", "/home/phablet")
run("rm", "-rf", "/home/phablet.bak")
run("sync")
run("fscrypt", "status", "/home/phablet")
uid = subprocess.run(["id", "-u", "phablet"], capture_output=True, text=True, check=True).stdout.strip()
# What the greeter asks for: a PIN (hint 1) or a passphrase (0).
subprocess.run(["gdbus", "call", "--system", "--dest", "org.freedesktop.Accounts", "--object-path",
                "/org/freedesktop/Accounts/User" + uid, "--method", "org.freedesktop.DBus.Properties.Set",
                "com.lomiri.AccountsService.SecurityPrivacy", "PasswordDisplayHint",
                "<int32 %s>" % os.environ["T70_HINT"]], check=True)
run("sync")
PY
}

# Where a key of the on-screen keyboard is, in display pixels: lomiri-keyboard's
# English layout (the port's, with the row of Esc to arrows above the digits)
# on the tablet's panel in landscape at its scale, in 1/10000 of the width
# and height. The first page only: lower case letters, digits, Enter.
osk_key() {
    local c="$1" w="${res%x*}" h="${res#*x}" row y i xs
    case "$c" in
        enter) echo "$((w * 9411 / 10000)) $((h * 7621 / 10000))"; return ;;
        [0-9]) row=1234567890 y=5843 xs=(1027 1906 2790 3674 4554 5442 6321 7205 8085 8969) ;;
        [qwertyuiop]) row=qwertyuiop y=6743 xs=(513 1402 2281 3165 4049 4929 5817 6696 7580 8460) ;;
        [asdfghjkl]) row=asdfghjkl y=7621 xs=(513 1402 2281 3165 4049 4929 5817 6696 7580) ;;
        [zxcvbnm]) row=zxcvbnm y=8507 xs=(1460 2344 3232 4112 4991 5875 6759) ;;
        *) echo "no on-screen key for '$c'" >&2; return 2 ;;
    esac
    i="${row%%"$c"*}"
    echo "$((w * xs[${#i}] / 10000)) $((h * y / 10000))"
}

# The greeter, or the session's lock screen: its cover page swiped away, then
# the passphrase by touch alone, as on the tablet without its keyboard cover.
# The prompt has the focus after the swipe and the on-screen keyboard comes
# up; each character is a tap on its key, and so is Enter. (A PIN has another
# prompt, with a pad of its own, which this does not drive.)
login() {
    local state="$1" secret="$2" w="${res%x*}" h="${res#*x}" i position
    case "$secret" in
        ""|*[!a-z0-9]*) echo "login: a passphrase of lower case letters and digits" >&2; exit 2 ;;
        *[a-z]*) ;;
        *) echo "login: only digits are a PIN, whose prompt this does not drive" >&2; exit 2 ;;
    esac
    touch_events "$state" swipe $((w * 22 / 100)) $((h / 2)) $((w * 85 / 100)) $((h / 2)) 350
    sleep 4
    for (( i = 0; i < ${#secret}; i++ )); do
        position="$(osk_key "${secret:i:1}")"
        # shellcheck disable=SC2086
        touch_events "$state" tap $position
        sleep 0.7
    done
    position="$(osk_key enter)"
    # shellcheck disable=SC2086
    touch_events "$state" tap $position
}

stop() {
    local state="$1" pid
    [ -f "$state/pid" ] || return 0
    pid="$(cat "$state/pid")"
    guest "$state" "sync; systemctl poweroff" 2> /dev/null || true
    for _ in $(seq 30); do kill -0 "$pid" 2> /dev/null || break; sleep 1; done
    kill "$pid" 2> /dev/null || true
    rm -f "$state/pid"
}

shot() {
    local state="$1" file
    file="$(cd "$(dirname "$2")" && pwd)/$(basename "$2")"
    qmp "$state" "{\"execute\": \"screendump\", \"arguments\": {\"filename\": \"$file\", \"format\": \"png\"}}"
    echo "$file"
}

# Touches on the virtio touch screen, whose axes run 0..32767 over the display.
touch_events() {
    local state="$1"
    shift
    python3 - "$(cat "$state/qmp_port")" "${res%x*}" "${res#*x}" "$@" <<'PY'
import json, socket, sys, time
port, width, height, kind = int(sys.argv[1]), int(sys.argv[2]), int(sys.argv[3]), sys.argv[4]
numbers = [int(v) for v in sys.argv[5:]]
s = socket.create_connection(("127.0.0.1", port))
f = s.makefile("rw")
json.loads(f.readline())
def run(command):
    f.write(json.dumps(command) + "\n")
    f.flush()
    while True:
        answer = json.loads(f.readline())
        if "error" in answer:
            sys.exit(f"QMP: {answer['error']}")
        if "return" in answer:
            return
run({"execute": "qmp_capabilities"})
# One contact in slot 0, as QEMU's own displays send it: begin and end set
# the slot's tracking id (-1 ends the contact; QMP wants an axis there too),
# data events carry the position.
def mtt(kind, tracking, axis="x", value=0):
    return {"type": "mtt", "data": {"type": kind, "slot": 0, "tracking-id": tracking, "axis": axis, "value": value}}
def send(kind, x=None, y=None):
    events = []
    if kind == "begin":
        events += [mtt("begin", 1), {"type": "btn", "data": {"button": "touch", "down": True}}]
    if x is not None:
        events += [mtt("data", 1, "x", min(32767, x * 32768 // width)),
                   mtt("data", 1, "y", min(32767, y * 32768 // height))]
    if kind == "end":
        events += [mtt("end", -1), {"type": "btn", "data": {"button": "touch", "down": False}}]
    run({"execute": "input-send-event", "arguments": {"events": events}})
if kind == "tap":
    x, y = numbers
    send("begin", x, y)
    time.sleep(0.08)
    send("end")
else:
    x1, y1, x2, y2 = numbers[:4]
    duration = (numbers[4] if len(numbers) > 4 else 300) / 1000
    steps = max(8, int(duration / 0.016))
    send("begin", x1, y1)
    for i in range(1, steps + 1):
        time.sleep(duration / steps)
        send("data", x1 + (x2 - x1) * i // steps, y1 + (y2 - y1) * i // steps)
    time.sleep(0.03)
    send("end")
PY
}

key() {
    local state="$1" keys="" k
    shift
    for k in "$@"; do keys="$keys${keys:+, }{\"type\": \"qcode\", \"data\": \"$k\"}"; done
    qmp "$state" "{\"execute\": \"send-key\", \"arguments\": {\"keys\": [$keys], \"hold-time\": 60}}"
    sleep 0.15
}

type_text() {
    local state="$1" text="$2" i c
    for (( i = 0; i < ${#text}; i++ )); do
        c="${text:i:1}"
        case "$c" in
            [a-z0-9]) key "$state" "$c" ;;
            [A-Z]) key "$state" shift "$(printf '%s' "$c" | tr 'A-Z' 'a-z')" ;;
            " ") key "$state" spc ;;
            "-") key "$state" minus ;;
            ".") key "$state" dot ;;
            "/") key "$state" slash ;;
            "_") key "$state" shift minus ;;
            *) echo "type: no key for '$c'" >&2; exit 2 ;;
        esac
    done
}

# What a mode K boot must show, from the guest's own state, at the greeter
# or in the session: the mode, the display card, lightdm on its local seat,
# an active seat0 Wayland session on a VT, no session logind refused, an
# encrypted home unlocked by the login, Mir on gbm-kms and evdev-input.
# "FAIL" lines are the result; the rest is for reading.
check() {
    local state="$1" report="$1/check.txt" ok=1 line
    guest "$state" sh -s > "$report" 2>&1 <<'EOF'
echo "gfx-mode: $(cat /run/t70pro/gfx-mode 2>&1)"
echo "tty0: $(cat /sys/class/tty/tty0/active 2>&1)"
echo "drm: $(ls /sys/class/drm | tr '\n' ' ')"
echo "card driver: $(basename "$(readlink /sys/class/drm/card0/device/driver)")"
echo "lightdm: $(systemctl is-active lightdm.service) restarts $(systemctl show lightdm.service -p NRestarts --value)"
echo "lightdm drop-ins: $(systemctl show lightdm.service -p DropInPaths --value)"
echo "kms session unit: $(systemctl show t70-kms-session.service -p LoadState --value)"
for s in $(loginctl list-sessions --no-legend | awk '{print $1}'); do
    echo "session: $(loginctl show-session "$s" -p Name -p Seat -p VTNr -p Type -p Class -p State -p Service | sort | tr '\n' ' ')"
done
echo "refused sessions: $(journalctl -b --no-pager | grep -cE 'VT number out of range|Seat has no VTs but VT number not 0')"
# systemd breaks an ordering cycle by dropping a start job of its choice.
# This only sees the cycles of this boot: the Android container's unit is
# masked here, and what is ordered against it is checked on the image by
# tests/image-units-check.sh.
echo "ordering cycles: $(journalctl -b --no-pager | grep -cE 'Found ordering cycle|ordering cycle')"
journalctl -b --no-pager | grep -E 'Found ordering cycle|Found dependency on|deleted to break ordering cycle' | head -n 12 | sed 's/^/cycle: /'
# For reading only: a PAM session opened for phablet without a password
# (machinectl, systemctl -M phablet@) logs the same lines as a failed login.
echo "pam_fscrypt errors: $(journalctl -b --no-pager | grep -cE 'pam_fscrypt.*(AUTHTOK data missing|Required key not available)')"
uid=$(id -u phablet)
user() { runuser -u phablet -- env XDG_RUNTIME_DIR=/run/user/$uid DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/$uid/bus "$@"; }
echo "home: $(fscrypt status /home/phablet 2>&1 | head -n 1)"
echo "home unlocked: $(fscrypt status /home/phablet 2> /dev/null | sed -n 's/^Unlocked: *//p')"
echo "session target: $(user systemctl --user list-units --state=active --no-legend 'ubuntu-touch-session-*.target' 2>&1 | awk '{print $1}' | tr '\n' ' ')"
echo "lomiri: $(user systemctl --user is-active lomiri-full-greeter.service 2>&1) restarts $(user systemctl --user show lomiri-full-greeter.service -p NRestarts --value 2>&1)"
journalctl -b --no-pager _UID=$uid 2> /dev/null | grep -E "Selected (display|input|rendering) driver|Using (hardware|software)|GL renderer|System compositor services on the bus" | sed 's/^/log: /' | sort -u | head -n 12
# The greeter's Lomiri is not a user unit, and lightdm keeps its output, in
# which Mir does not name the drivers it selected (warnings and errors only).
# What it has open tells: the DRM card for gbm-kms, event devices for evdev.
greeter=$(pgrep -u lightdm -x lomiri | head -n 1)
[ -z "$greeter" ] || echo "greeter devices: $(ls -l "/proc/$greeter/fd" 2> /dev/null | grep -oE '/dev/(dri/card[0-9]+|input/event[0-9]+)' | sort -u | tr '\n' ' ')"
# The newest of the session's Lomiri and the greeter's says which scale and
# which devices the screen on the seat has now.
session_log=$(journalctl -b --no-pager _UID=$uid 2> /dev/null)
if loginctl list-sessions --no-legend | grep -q " phablet  *seat0 "; then shell_log=$session_log; else shell_log=$(tail -n 4000 /var/log/lightdm/seat0-greeter.log 2> /dev/null); fi
echo "output scale: $(echo "$shell_log" | grep -oE 'type: "[^"]*" scale: [0-9.]+' | tail -n 1)"
echo "pointer devices: $(echo "$shell_log" | sed -n 's/.*Calculating new usage mode. Pointer devices: \([0-9]*\).*/\1/p' | tail -n 1)"
echo "failed mode sets: $(echo "$shell_log" | grep -c 'Failed to set CRTC')"
echo "refused bus messages to the compositor's names: $(journalctl -b --no-pager -t dbus-daemon 2> /dev/null | grep -c 'Rejected send message.*com.lomiri.SystemCompositor')"
echo "compositor names: $(busctl --system list --no-legend 2> /dev/null | awk '/SystemCompositor/{print $1 "=" $3}' | tr '\n' ' ')"
echo "wayland sockets: $(ls /run/user/$uid/ 2> /dev/null | grep -E '^wayland-[0-9]+$' | tr '\n' ' ')"
EOF
    cat "$report"
    expect() { grep -Eq "$1" "$report" || { echo "FAIL: $2"; ok=0; }; }
    expect '^gfx-mode: kms$' "the boot is not a mode K one"
    expect '^card driver: virtio' "no virtio display card"
    expect '^lightdm: active' "lightdm is not running"
    expect '^session: Class=(user|greeter) .*Seat=seat0 .*State=active Type=wayland VTNr=[1-9]' "no active seat0 Wayland session on a VT"
    expect '^refused sessions: 0$' "logind refused a session"
    expect '^ordering cycles: 0$' "systemd found an ordering cycle between units (cycle: lines)"
    # An encrypted home is open once its user is logged in.
    if grep -q '^home: .* is encrypted' "$report" && grep -q '^session: Class=user ' "$report"; then
        expect '^home unlocked: Yes' "the login did not unlock the encrypted home"
    fi
    # The session's Lomiri, or the greeter's while nobody is logged in.
    if grep -q '^session: Class=user ' "$report"; then
        expect "^log: .*Selected display driver: mir:gbm-kms" "Mir did not select gbm-kms"
        expect "^log: .*Selected input driver: mir:evdev-input" "Mir did not select evdev-input"
    else
        expect "^greeter devices: .*/dev/dri/card" "the greeter's Mir does not have the DRM card (gbm-kms)"
        expect "^greeter devices: .*/dev/input/event" "the greeter's Mir has no event device (evdev-input)"
    fi
    # The tablet's conditions (see the top): its scale. The pointer devices
    # are a note: none, unless one was plugged in.
    expect "^output scale: .* scale: ${scale//./\\.}\$" "the output scale is not $scale: not the tablet's deviceinfo, and touch positions are not tested"
    while read -r line; do echo "note: $line"; done < <(grep -E "^(lomiri|session target|compositor names|home|pam_fscrypt errors|pointer devices|failed mode sets|refused bus messages[^:]*):" "$report")
    [ $ok = 1 ] && echo "T70_QEMU_KMS ok"
}

case "$cmd" in
    modules) modules "$(realpath -m "${2:?work directory}")" ;;
    prepare) prepare "$(realpath -m "${2:?work directory}")" "${3:-}" ;;
    start) start "$(cd "${2:?work directory}" && pwd)" "${3:?state directory}" ;;
    ssh) state="${2:?state directory}"; shift 2; guest "$state" "$@" ;;
    put) scp -q -i "${2:?state directory}/ssh_key" -P "$(cat "$2/ssh_port")" -o StrictHostKeyChecking=no \
            -o IdentitiesOnly=yes -o IdentityAgent=none -o AddKeysToAgent=no \
            -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR "${3:?file}" "root@127.0.0.1:${4:?guest path}" ;;
    shot) shot "${2:?state directory}" "${3:?PNG file}" ;;
    tap) touch_events "${2:?state directory}" tap "${3:?x}" "${4:?y}" ;;
    swipe) state="${2:?state directory}"; shift 2; touch_events "$state" swipe "$@" ;;
    key) state="${2:?state directory}"; shift 2; key "$state" "$@" ;;
    type) type_text "${2:?state directory}" "${3:?text}" ;;
    check) check "${2:?state directory}" ;;
    stop) stop "${2:?state directory}" ;;
    power) qmp "${2:?state directory}" '{"execute": "system_powerdown"}' ;;
    plug) case "${3:?keyboard or mouse}" in
            keyboard) qmp "$2" '{"execute": "device_add", "arguments": {"driver": "usb-kbd", "id": "plug-keyboard", "bus": "xhci.0"}}' ;;
            mouse) qmp "$2" '{"execute": "device_add", "arguments": {"driver": "usb-mouse", "id": "plug-mouse", "bus": "xhci.0"}}' ;;
            *) echo "plug: keyboard or mouse" >&2; exit 2 ;;
        esac ;;
    unplug) qmp "${2:?state directory}" "{\"execute\": \"device_del\", \"arguments\": {\"id\": \"plug-${3:?keyboard or mouse}\"}}" ;;
    mouse) qmp "${2:?state directory}" "{\"execute\": \"input-send-event\", \"arguments\": {\"events\": [{\"type\": \"rel\", \"data\": {\"axis\": \"x\", \"value\": ${3:?dx}}}, {\"type\": \"rel\", \"data\": {\"axis\": \"y\", \"value\": ${4:?dy}}}]}}" ;;
    click) qmp "${2:?state directory}" \
        '{"execute": "input-send-event", "arguments": {"events": [{"type": "btn", "data": {"button": "left", "down": true}}]}}' \
        '{"execute": "input-send-event", "arguments": {"events": [{"type": "btn", "data": {"button": "left", "down": false}}]}}' ;;
    provision) provision "${2:?state directory}" ;;
    encrypt) encrypt "${2:?state directory}" "${3:?PIN}" ;;
    login) login "${2:?state directory}" "${3:?PIN}" ;;
    reset) stop "${2:?state directory}"; rm -f "$2/disk.qcow2" ;;
    *) echo "unknown command $cmd" >&2; exit 2 ;;
esac
