#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Offline test of the host's device node permissions: the built image's own
# udev applies its rules, with this tree's 70-mtk-common.rules, to the nodes
# that Ubuntu's programs open as root without CAP_DAC_OVERRIDE (a strict
# snap's daemon such as Tailscale's, bluetoothd) and that Waydroid binds into
# Android, and the kernel is asked who may open them.
#   sudo tests/udev-host-nodes-test.sh <mounted root file system> [rules file]
#   e.g. sudo mount -o ro,loop,norecovery out/rootfs.img /mnt && \
#        sudo tests/udev-host-nodes-test.sh /mnt
# The rules file defaults to overlay/system/usr/lib/udev/rules.d/
# 70-mtk-common.rules; "-" tests the image as it is.
#
# Everything happens in a private mount namespace: /dev and /run of the image
# are fresh tmpfs, /sys is this machine's, read-only. Each node is made as
# devtmpfs makes it (root:root 0600), then `udevadm test --action=add` applies
# the rules: the "add" event is what the Android container's ueventd
# regenerates for every device at boot, and the only one for which
# 50-udev-default.rules and 70-mtk-common.rules set owners and modes. The
# open is tried on a plain file with the node's owner, group and mode, as a
# build machine in a container may refuse the device itself to everyone
# (device cgroup). Only devices this machine's kernel has are tested (tun,
# uhid, uinput, hidraw, hw_random); the rules text is checked for the rest.
set -eu
here=$(cd "$(dirname "$0")/.." && pwd)
root=${1:?usage: udev-host-nodes-test.sh <mounted root file system> [rules file|-]}
rules=${2:-$here/overlay/system/usr/lib/udev/rules.d/70-mtk-common.rules}
[ "$(id -u)" = 0 ] || { echo "needs root"; exit 2; }
[ -x "$root/usr/bin/udevadm" ] || { echo "$root: no usr/bin/udevadm"; exit 2; }
[ -x "$root/usr/bin/setpriv" ] || { echo "$root: no usr/bin/setpriv"; exit 2; }
if [ "${T70_UDEV_TEST_NS:-}" != 1 ]; then
    exec env T70_UDEV_TEST_NS=1 unshare -m -- "$0" "$root" "$rules"
fi

mount --make-rprivate /
mount -t tmpfs tmpfs "$root/run"
mount -t tmpfs tmpfs "$root/dev"
mount -t sysfs -o ro sysfs "$root/sys"
mount -t proc proc "$root/proc"
mknod -m 666 "$root/dev/null" c 1 3
[ "$rules" = - ] || mount --bind "$rules" "$root/usr/lib/udev/rules.d/70-mtk-common.rules"

fail=0
ok() { echo "ok   $1"; }
bad() { echo "FAIL $1"; fail=1; }

# may <rw|r> <uid> <gid> <supplementary groups>: whether that user, without
# CAP_DAC_OVERRIDE and CAP_DAC_READ_SEARCH, opens the probe file that way;
# run inside the image (the path to the mounted image may be closed to such a
# root). The probe is in a directory that is not sticky: in /run itself
# fs.protected_regular would refuse another owner's file.
probe=/run/probe.d/probe
mkdir -m 755 "$root/run/probe.d"
may() {
    how="exec 3<>$probe"
    [ "$1" = rw ] || how="exec 3<$probe"
    chroot "$root" /usr/bin/setpriv --reuid="$2" --regid="$3" --groups="$4" \
        --bounding-set=-dac_override,-dac_read_search --inh-caps=-all \
        /bin/sh -c "$how" 2> /dev/null
}

# check <sysfs device> <rw|r> <who>...: who is
#   root               uid 0, gid 0, no CAP_DAC_OVERRIDE
#   android-system     AID_SYSTEM 1000 (system_server, for a VPN app's tun)
#   android-bluetooth  AID_BLUETOOTH 1002 with AID_UHID 3011 (Android's
#                      Bluetooth stack in Waydroid)
check() {
    sys=$1 need=$2; shift 2
    if [ ! -e "/sys$sys/dev" ]; then
        echo "skip $sys: not on this machine"
        return
    fi
    name=$(sed -n 's/^DEVNAME=//p' "/sys$sys/uevent")
    node=$root/dev/$name
    mkdir -p "$(dirname "$node")"
    IFS=: read -r major minor < "/sys$sys/dev"
    mknod -m 600 "$node" c "$major" "$minor"
    chroot "$root" /usr/bin/udevadm test --action=add "$sys" > "$root/run/udev-test.log" 2>&1 || true
    state=$(stat -c '%u:%g %a' "$node")
    rm -f "$root$probe"
    : > "$root$probe"
    chown --reference="$node" "$root$probe"
    chmod --reference="$node" "$root$probe"
    for who in "$@"; do
        case "$who" in
        root) ids="0 0 0" ;;
        android-system) ids="1000 1000 1000" ;;
        android-bluetooth) ids="1002 1002 1002,3011" ;;
        esac
        # shellcheck disable=SC2086
        if may "$need" $ids; then
            ok "/dev/$name ($state): $who opens it ($need)"
        else
            bad "/dev/$name ($state): $who cannot open it ($need)"
        fi
    done
}

echo "rules: $rules"
# Tailscale's daemon (snap, AppArmor profile without dac_override), OpenVPN;
# Waydroid binds it as Android's /dev/tun for VPN apps.
check /devices/virtual/misc/tun rw root android-system
# bluetoothd (CapabilityBoundingSet=CAP_NET_ADMIN CAP_NET_BIND_SERVICE) makes
# the input device of a Bluetooth keyboard or mouse through it; Waydroid binds
# it for Android's Bluetooth stack.
check /devices/virtual/misc/uhid rw root android-bluetooth
# bluetoothd's AVRCP keys; Lomiri's input injection reaches it through
# plugdev and uaccess.
check /devices/virtual/misc/uinput rw root
check /devices/virtual/misc/hw_random r root
for h in /sys/class/hidraw/hidraw*; do
    [ -e "$h" ] || continue
    check "$(realpath "$h" | sed 's|^/sys||')" rw root
    break
done

# No rule here may give a node of Ubuntu's own to an Android user; not every
# test machine has these devices.
if [ "$rules" != - ]; then
    for kernel in tun ppp 'hidraw\*' hw_random; do
        if grep -q "KERNEL==\"$kernel\"" "$rules"; then
            bad "$(basename "$rules") has a rule for $kernel"
        else
            ok "$(basename "$rules") leaves $kernel to Ubuntu's rules"
        fi
    done
fi
exit $fail
