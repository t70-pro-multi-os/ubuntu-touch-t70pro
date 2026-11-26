#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Take the proprietary pieces the boot images need from Teclast's stock
# V1.08 firmware archive; nothing proprietary is kept in this repository:
#   ./extract-files.sh "T70Pro(G3D1)_Android 16_V1.08_20260803_ROW_SZ.rar"
# (or set T70_STOCK_FIRMWARE). Needs unrar, lz4, cpio, python3.
#
# Writes (all ignored by git):
#   stock/dtb, stock/bootconfig     vendor_boot's DTB and bootconfig
#   stock/dtbo.img                  the board DTBO with the stylus turned on
#   vendor-ramdisk-overlay/lib/modules/
#                                   vendor_boot's first stage modules and
#                                   lists, loaded by the Halium initrd as
#                                   stock first stage init loads them
# The second stage modules and the firmware are read on the device from its
# own stock vendor, vendor_dlkm and system_dlkm partitions.
set -euo pipefail

firmware="${1:-${T70_STOCK_FIRMWARE:-}}"
[[ -f "$firmware" ]] || { echo "Usage: $0 <stock V1.08 firmware .rar>" >&2; exit 2; }
here="$(cd -- "$(dirname -- "$0")" && pwd)"
declare -A sha=(
    [vendor_boot.img]=0b644b43cf0157a284d1611a4a4cc1249e92db179a23b98268eb5eeabe3dfe4b
    [dtbo.img]=a405eef045a2c4c7c7e07316daf57c6f8ebf7807f3e4c5418b131ac72b9f018b
)
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
for image in "${!sha[@]}"; do
    unrar p -inul "$firmware" "Firmware/$image" > "$work/$image"
    echo "${sha[$image]}  $work/$image" | sha256sum --check --quiet
done

python3 -I - "$work/vendor_boot.img" "$work" <<'PY'
import struct, sys
from pathlib import Path
image = Path(sys.argv[1]).read_bytes()
out = Path(sys.argv[2])
assert image[:8] == b"VNDRBOOT"
version, page = struct.unpack_from("<2I", image, 8)
vendor_size = struct.unpack_from("<I", image, 24)[0]
header_size, dtb_size, _, table_size, count, entry_size, bootconfig_size = struct.unpack_from("<IIQIIII", image, 2096)
assert version == 4 and table_size == count * entry_size
align = lambda n: (n + page - 1) // page * page
ramdisks = align(header_size)
dtb = ramdisks + align(vendor_size)
table = dtb + align(dtb_size)
bootconfig = table + align(table_size)
(out / "dtb").write_bytes(image[dtb:dtb + dtb_size])
(out / "bootconfig").write_bytes(image[bootconfig:bootconfig + bootconfig_size])
for index in range(count):
    entry = table + index * entry_size
    size, offset, kind = struct.unpack_from("<3I", image, entry)
    if kind == 1:  # platform: the first stage modules
        (out / "platform.lz4").write_bytes(image[ramdisks + offset:ramdisks + offset + size])
PY

mkdir -p "$here/stock" "$work/platform"
cp -- "$work/dtb" "$work/bootconfig" "$here/stock/"
(cd "$work/platform" && lz4 -dc ../platform.lz4 | cpio --quiet -id 'lib/modules/*')
modules="$here/vendor-ramdisk-overlay/lib/modules"
rm -rf -- "$modules"
mkdir -p "$modules"
cp -- "$work/platform/lib/modules/"* "$modules/"
cp -- "$work/dtbo.img" "$here/stock/dtbo.img"
python3 -I "$here/tools/dtbo-stylus.py" "$here/stock/dtbo.img"
printf 'T70_EXTRACTED %s modules, dtb, bootconfig, dtbo\n' "$(ls "$modules"/*.ko | wc -l)"
