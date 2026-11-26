#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Turn on the Himax touch controller's stylus in the T70 board DTBO.

  t70-dtbo-stylus.py dtbo.img

The touch firmware supports a pen, but the stock overlay has no
"himax,stylus-func" in himax_ts@48, so hxchipset_i2c keeps it off and never
registers the himax-stylus input device. B 2026-11-25 kernel log:
  himax_parse_dt_ic_info, No definition: himax,stylus-func!
  himax_mcu_tp_info_check: STYLUS_FUNC, Set = 0 ; FW = 1
Stock Android has the same overlay, so its pen is off as well.

Edits the image in place: adds himax,stylus-func = <1> to the overlay's
himax_ts@48 node with fdtput and rewrites the Android DT table around the
larger blob. Bytes after the table (stock has 3790 of them) are kept.
"""
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

MAGIC = 0xD7B7AB1E
NODE = "himax_ts@48"
PROPERTY = "himax,stylus-func"


def node_path(blob):
    for fragment in subprocess.run(["fdtget", "-l", blob, "/"], capture_output=True, text=True,
                                   check=True).stdout.split():
        overlay = f"/{fragment}/__overlay__"
        listed = subprocess.run(["fdtget", "-l", blob, overlay], capture_output=True, text=True)
        if listed.returncode == 0 and NODE in listed.stdout.split():
            return f"{overlay}/{NODE}"
    raise SystemExit(f"{NODE} not found in the DTBO")


def main():
    image = Path(sys.argv[1])
    data = image.read_bytes()
    magic, total, header_size, entry_size, count, entries, page, version = struct.unpack_from(">8I", data)
    if magic != MAGIC or count != 1 or header_size != 32 or entry_size != 32 or entries != 32:
        raise SystemExit("Unexpected DTBO layout")
    size, offset, *rest = struct.unpack_from(">8I", data, entries)
    if offset != 64 or total != offset + size:
        raise SystemExit("Unexpected DTBO entry")
    with tempfile.TemporaryDirectory() as work:
        blob = Path(work) / "board.dtbo"
        blob.write_bytes(data[offset:offset + size])
        path = node_path(str(blob))
        current = subprocess.run(["fdtget", "-t", "i", str(blob), path, PROPERTY],
                                 capture_output=True, text=True)
        if current.returncode == 0 and current.stdout.strip() == "1":
            print(f"{PROPERTY} already 1 in {path}")
            return
        subprocess.run(["fdtput", "-t", "i", str(blob), path, PROPERTY, "1"], check=True)
        new = blob.read_bytes()
    tail = data[total:]
    header = struct.pack(">8I", MAGIC, offset + len(new), header_size, entry_size, count, entries,
                         page, version)
    entry = struct.pack(">8I", len(new), offset, *rest)
    image.write_bytes(header + entry + new + tail)
    print(f"{PROPERTY} = <1> in {path}; DTBO {len(data)} -> {offset + len(new) + len(tail)} bytes")


if __name__ == "__main__":
    main()
