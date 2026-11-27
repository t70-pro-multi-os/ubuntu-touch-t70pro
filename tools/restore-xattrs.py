#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Puts the extended attributes of the rootfs tarball back into the system
image's ext4 file system.

  tools/restore-xattrs.py <rootfs tarball> <rootfs.img>

The build tools unpack and repack the rootfs without --xattrs
(prepare-fake-ota.sh, system-image-from-ota.sh), so the file capabilities
the packages set (snap-confine, ping, gst-ptp-helper and others) are lost.
Ubuntu Touch's snap-confine-workaround puts snap-confine's back on a tmpfs
copy, which needs CONFIG_TMPFS_XATTR; the T70's GKI kernel has none, and
snapd failed to start. This writes every xattr the tarball records (pax
SCHILY.xattr.*) onto the same path in the image with debugfs, without
mounting it, and checks each one back.
"""
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

PREFIX = "SCHILY.xattr."


def main():
    tarball, image = sys.argv[1], sys.argv[2]
    entries = []
    with tarfile.open(tarball) as t:
        for m in t:
            for key, value in (m.pax_headers or {}).items():
                if key.startswith(PREFIX):
                    path = "/" + m.name.lstrip("./")
                    # pax values are str; tarfile decodes them as surrogateescape'd UTF-8
                    raw = value.encode("utf-8", "surrogateescape")
                    entries.append((path, key[len(PREFIX):], raw))
    if not entries:
        print("restore-xattrs: the tarball records no xattrs")
        return
    with tempfile.TemporaryDirectory() as work:
        commands = []
        for i, (path, name, raw) in enumerate(entries):
            value = Path(work) / f"v{i}"
            value.write_bytes(raw)
            commands.append(f'ea_set -f "{value}" "{path}" "{name}"')
        script = Path(work) / "commands"
        script.write_text("\n".join(commands) + "\n")
        result = subprocess.run(["debugfs", "-w", "-f", str(script), image],
                                capture_output=True, text=True)
        errors = [l for l in result.stderr.splitlines()
                  if l.strip() and not l.startswith("debugfs ")]
        if result.returncode or errors:
            sys.exit("restore-xattrs: debugfs failed:\n" + "\n".join(errors[:20]))
        # Read them back.
        missing = []
        for path, name, raw in entries:
            out = subprocess.run(["debugfs", "-R", f'ea_get -f /dev/stdout "{path}" "{name}"', image],
                                 capture_output=True)
            # debugfs keeps POSIX ACLs in ext4's own encoding and hands them
            # back converted: check those are there, the rest byte for byte.
            ok = bool(out.stdout) if name.startswith("system.posix_acl") else out.stdout == raw
            if not ok:
                missing.append(f"{path} {name}")
        if missing:
            sys.exit("restore-xattrs: not in the image after writing:\n" + "\n".join(missing[:20]))
    names = sorted({n for _, n, _ in entries})
    print(f"restore-xattrs: {len(entries)} xattrs on {len({p for p, _, _ in entries})} files ({', '.join(names)})")


if __name__ == "__main__":
    main()
