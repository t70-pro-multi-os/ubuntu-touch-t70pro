#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
#
# The update.zip that installs a build over an installed one from the
# UBports recovery with adb sideload, in place of host/flash-internal.sh
# --update's fastboot writes:
#   host/build-update-zip.sh [out directory]
#
# It writes <out>/t70pro-ut-update-<YYYYMMDD>.zip from the out directory's
# boot.img, init_boot.img, vendor_boot.img, dtbo.img, vbmeta.img and
# rootfs.img (the raw system image host/build-system-image.sh makes
# system.img from). The package's update-binary (host/update-zip/update-binary)
# writes them to boot_a, init_boot_a, vendor_boot_a, dtbo_a, vbmeta_a and the
# logical system_a in super, the partitions flash-internal.sh --update
# writes, and checks each against the package's manifest (size and SHA-256)
# before it writes and after. Only those partitions get into the package,
# and the update-binary refuses any other: the firmware partitions, slot B
# and userdata are never written, and the active slot, GPT and AVB rollback
# values stay as they are.
#
# Installing:
#   1. Start the recovery on slot A: the boot menu's Recovery item, or
#      sudo reboot recovery on Ubuntu Touch.
#   2. adb reboot sideload: the recovery's adbd (root on this userdebug
#      recovery; Advanced > Enable ADB if adb does not see it) has init
#      write --sideload to misc and restart the recovery in sideload mode.
#      The UBports recovery has no Apply update menu item.
#   3. adb sideload <out directory>/t70pro-ut-update-<YYYYMMDD>.zip
#   4. The recovery carries no OTA keys (its ramdisk has no otacerts.zip), so
#      it reports "Signature verification failed" and asks "Install anyway?":
#      choose Yes. When it has finished, Reboot system now.
# The first install, which also writes userdata and makes A the active slot,
# stays host/flash-internal.sh --wipe-userdata.
set -euo pipefail
here="$(cd -- "$(dirname -- "$0")/.." && pwd)"
. "$here/host/paths.sh"
out="${1:-$T70_OUT}"
[ -d "$out" ] || { echo "no directory $out" >&2; exit 1; }
zip="$out/t70pro-ut-update-$(date +%Y%m%d).zip"
describe="$(git -C "$here" describe --always --dirty 2>/dev/null || echo unknown)"

python3 -I - "$out" "$zip" "$here/host/update-zip/update-binary" "$describe" <<'PY'
import datetime
import hashlib
import os
import struct
import sys
import zipfile

out, zip_path, binary, describe = sys.argv[1:5]
MiB = 1 << 20
# Partition, image in the out directory, stock partition size (the V1.08
# scatter file; system_a lives in the 10 GiB super), and the image's magic.
IMAGES = [
    ("boot_a", "boot.img", 64 * MiB, 0, b"ANDROID!"),
    ("init_boot_a", "init_boot.img", 8 * MiB, 0, b"ANDROID!"),
    ("vendor_boot_a", "vendor_boot.img", 64 * MiB, 0, b"VNDRBOOT"),
    ("dtbo_a", "dtbo.img", 8 * MiB, 0, struct.pack(">I", 0xD7B7AB1E)),
    ("vbmeta_a", "vbmeta.img", 8 * MiB, 0, b"AVB0"),
    ("system_a", "rootfs.img", 10 << 30, 1080, struct.pack("<H", 0xEF53)),
]
# What flash-internal.sh --update writes, and what the update-binary accepts.
OS_PARTITIONS = {"boot_a", "init_boot_a", "vendor_boot_a", "dtbo_a", "vbmeta_a", "system_a"}


def die(message):
    sys.exit("build-update-zip: " + message)


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(4 * MiB):
            h.update(chunk)
    return h.hexdigest()


lines = []
for part, name, limit, offset, magic in IMAGES:
    if part not in OS_PARTITIONS:
        die(f"{part} is not one of slot A's operating system partitions; refusing")
    path = os.path.join(out, name)
    if not os.path.isfile(path):
        die(f"no {path}")
    size = os.path.getsize(path)
    if not 0 < size <= limit:
        die(f"{name} is {size} bytes; {part} holds {limit}")
    with open(path, "rb") as f:
        f.seek(offset)
        if f.read(len(magic)) != magic:
            die(f"{name} is not the image {part} takes")
    lines.append((part, name, size, path))

# out/system.img is the sparse form of rootfs.img; both come from one
# host/build-system-image.sh run.
rootfs = os.path.join(out, "rootfs.img")
sparse = os.path.join(out, "system.img")
if os.path.exists(sparse):
    with open(sparse, "rb") as f:
        magic, _, _, _, _, block, blocks = struct.unpack("<IHHHHII", f.read(20))
    if magic != 0xED26FF3A or block * blocks != os.path.getsize(rootfs):
        die("system.img and rootfs.img are not the same image; run host/build-system-image.sh again")
if os.path.getsize(rootfs) % 4096:
    die("rootfs.img is not a whole number of 4096 byte blocks")

manifest = [
    "# Ubuntu Touch for the Teclast T70 Pro, slot A update: host/build-update-zip.sh,",
    f"# port {describe}, {datetime.date.today().isoformat()}.",
    "# partition image bytes sha256",
]
for part, name, size, path in lines:
    print(f"{part}: {name}, {size} bytes", flush=True)
    manifest.append(f"{part} {name} {size} {sha256(path)}")

tmp = zip_path + ".tmp"
with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as z:
    info = zipfile.ZipInfo("META-INF/com/google/android/update-binary",
                           datetime.datetime.now().timetuple()[:6])
    info.external_attr = 0o100755 << 16
    info.compress_type = zipfile.ZIP_DEFLATED
    with open(binary, "rb") as f:
        z.writestr(info, f.read())
    z.writestr("t70pro/manifest", "\n".join(manifest) + "\n")
    for part, name, size, path in lines:
        z.write(path, name)
os.replace(tmp, zip_path)
PY

ls -l "$zip"
sha256sum "$zip"
