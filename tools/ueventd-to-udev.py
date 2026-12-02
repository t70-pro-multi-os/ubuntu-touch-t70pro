#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""The host's udev rules for the device nodes Android's ueventd.rc files
list, with Android's owner, group and mode in names and numbers that exist
on Ubuntu Touch.

  tools/ueventd-to-udev.py <system ueventd.rc> <vendor ueventd.rc>... \\
      > overlay/system/usr/lib/udev/rules.d/70-mtk-common.rules

The inputs are Halium 16's /system/etc/ueventd.rc (system/core/rootdir in
the Halium tree) and the stock /vendor/etc/ueventd.rc, in that order: as in
ueventd, a later line for the same node wins, and so does a later udev rule.

This replaces the UBports porting guide's one-liner (grep ^/dev | awk), which
copies Android's names as they are. Ubuntu Touch has users only for root,
system and radio, and groups only for the AIDs the rootfs builder creates
(rootfs-builder-debos hooks 00b-uid-gid-fix.chroot_early and
02-add_user_to_groups.chroot, which add phablet to them), some renamed
android_*. udev resolves names when it loads the rules and drops an
assignment it cannot resolve ("Unknown user 'gps', ignoring." at every
start), so the node kept root:root. Here a name that exists on the host with
Android's number stays, a renamed one is mapped, and any other is written as
Android's number, which udev takes without a lookup.

Only /dev lines are converted (udev does not set sysfs attribute owners).
udev's KERNEL matches the kernel name (event3, pcmC0D0p), never a path with
a directory (input/event3), so such lines were dead rules: dma_heap/<name>
becomes a SUBSYSTEM=="dma_heap" match, the others are left out and listed in
the output's header (Ubuntu Touch's own rules set those nodes:
50-udev-default, 65-android, 70-uaccess). HOST_POLICY keeps Ubuntu Touch's
owner for the nodes the session user needs.

The Halium container does not use these nodes: its /dev is a tmpfs of its
own (lxc-android-config var/lib/lxc/android/config) that its ueventd fills
from the same files with the numeric AIDs. Waydroid chmods the host nodes it
binds. These rules are for host processes: the vendor HALs PulseAudio and the
EGL clients load through libhybris, and the host daemons.
"""
import sys
import textwrap

# Android 16 AIDs (system/core/libcutils/include/private/
# android_filesystem_config.h) of the names the T70's ueventd files use.
AID = {
    "root": 0,
    "system": 1000,
    "radio": 1001,
    "bluetooth": 1002,
    "graphics": 1003,
    "input": 1004,
    "audio": 1005,
    "camera": 1006,
    "log": 1007,
    "wifi": 1010,
    "media": 1013,
    "sdcard_rw": 1015,
    "vpn": 1016,
    "usb": 1018,
    "gps": 1021,
    "mtp": 1024,
    "nfc": 1027,
    "secure_element": 1068,
    "prng_seeder": 1092,
    "cache": 2001,
    "net_bt": 3002,
    "inet": 3003,
    "net_raw": 3004,
    "uhid": 3011,
}

# Ubuntu Touch's users and groups with Android's numbers (the rootfs
# builder's hooks): the host name for each AID that has one.
HOST_USER = {0: "root", 1000: "system", 1001: "radio"}
HOST_GROUP = {
    0: "root",
    1000: "system",
    1001: "radio",
    1002: "bluetooth",
    1003: "android_graphics",
    1004: "android_input",
    1005: "audio",
    1013: "android_media",
    1015: "sdcard_rw",
    1021: "gps",
    2001: "android_cache",
    3002: "android_net3",
    3003: "android_net",
    3004: "android_net2",
}

# Nodes whose host owner is Ubuntu Touch's, not Android's: the session user
# (phablet, in plugdev) uses them. uinput: Lomiri's input injection (also
# TAG uaccess, 60-lomiri-common.rules); mtp_usb: umtprd (as 85-android.rules).
HOST_POLICY = {
    "uinput": ("root", "plugdev", "0660"),
    "mtp_usb": ("root", "plugdev", "0660"),
    # BlueZ makes the input device of a Bluetooth keyboard or mouse through
    # uhid, and bluetooth.service bounds its capabilities to CAP_NET_ADMIN and
    # CAP_NET_BIND_SERVICE: as root without CAP_DAC_OVERRIDE it opens the node
    # only as its owner. Written out, not left to the defaults, because
    # lxc-android-config's 65-android.rules gives the node to system:system.
    "uhid": ("root", "root", "0660"),
}

# Nodes that only Ubuntu's own programs open on the host: no rule is written,
# so Ubuntu's rules and defaults stand (tun 0666 from 50-udev-default, hidraw*
# root:root 0600 with 70-uaccess for the session user's devices). Android's
# owners lock out host daemons that run as root without CAP_DAC_OVERRIDE: with
# tun as system:vpn 0660 the Tailscale snap's daemon (its AppArmor profile has
# no dac_override) could not open /dev/net/tun.
HOST_OWNED = ("tun", "hidraw*")


def host_name(name, table):
    if name not in AID:
        sys.exit(f"ueventd-to-udev: no AID for '{name}', add it to AID")
    number = AID[name]
    return table.get(number, str(number))


def main(paths):
    entries = []  # (match, owner, group, mode, source)
    skipped = []
    owned = []
    for path in paths:
        with open(path, encoding="utf-8") as f:
            for line in f:
                fields = line.split("#", 1)[0].split()
                if not fields or not fields[0].startswith("/dev/"):
                    continue
                if len(fields) != 4:
                    sys.exit(f"ueventd-to-udev: {path}: unexpected line: {line.strip()}")
                node, mode, user, group = fields
                node = node[len("/dev/"):]
                if node.startswith("dma_heap/") and "/" not in node[len("dma_heap/"):]:
                    match = f'SUBSYSTEM=="dma_heap", KERNEL=="{node[len("dma_heap/"):]}"'
                elif "/" in node:
                    if node not in skipped:
                        skipped.append(node)
                    continue
                elif node in HOST_OWNED:
                    if node not in owned:
                        owned.append(node)
                    continue
                else:
                    match = f'KERNEL=="{node}"'
                if node in HOST_POLICY:
                    owner, grp, mode = HOST_POLICY[node]
                else:
                    owner = host_name(user, HOST_USER)
                    grp = host_name(group, HOST_GROUP)
                entries.append((match, owner, grp, mode))

    out = sys.stdout
    out.write(
        "# Generated by tools/ueventd-to-udev.py from Halium 16's\n"
        "# /system/etc/ueventd.rc and the stock V1.08 /vendor/etc/ueventd.rc: Android's\n"
        "# owner, group and mode for the host's device nodes, in Ubuntu Touch's names\n"
        "# where it has them (android_graphics, android_input, android_media, audio,\n"
        "# gps, ...) and Android's AID numbers where it has none (camera 1006, log 1007,\n"
        "# wifi 1010, vpn 1016, usb 1018, nfc 1027, secure_element 1068, uhid 3011).\n"
        "# uinput and mtp_usb keep Ubuntu Touch's root:plugdev.\n"
    )
    if owned:
        out.write("# uhid is root's (BlueZ). No rule for " + ", ".join(owned) + ": Ubuntu's own rules and\n"
                  "# defaults stand, for host daemons without CAP_DAC_OVERRIDE (Tailscale).\n")
    out.write("#\n")
    # Block devices (by-name links among them) collapse into one entry.
    blocks = [n for n in skipped if n.startswith("block/")]
    shown = [n for n in skipped if not n.startswith("block/")]
    if blocks:
        shown.append(f"block/... ({len(blocks)} lines)")
    out.write(textwrap.fill(
        "Left out, as udev's KERNEL never matches a path with a directory "
        "(Ubuntu Touch's own rules set these): " + ", ".join(shown) + ".",
        width=79, initial_indent="# ", subsequent_indent="# ") + "\n")
    seen = set()
    for match, owner, grp, mode in entries:
        rule = f'ACTION=="add", {match}, OWNER="{owner}", GROUP="{grp}", MODE="{mode}"'
        # Identical repeats (bus/usb/* is in both files) add nothing.
        if rule in seen:
            continue
        seen.add(rule)
        out.write(rule + "\n")


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__.split("\n\n")[1])
    main(sys.argv[1:])
