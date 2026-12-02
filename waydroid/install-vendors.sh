#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
#
# On the tablet, as root: Waydroid takes both vendor images from its channel
# (the local one, file:///home/phablet/waydroid-ota, after
# waydroid/push-ota.sh), whichever GPU driver this boot runs:
#   sudo sh install-vendors.sh
# - vendor.img: the host-graphics one (the vendor's GPU driver);
# - mesa/vendor.img: the Mesa one, which a boot with panfrost needs and which
#   "waydroid upgrade" alone fetches only on such a boot.
# The Waydroid session is stopped for it (Android apps close); nothing else
# is touched. Needs waydroid 1.6.3-0ubports1+t70pro21 or later.
set -eu
cfg=/var/lib/waydroid/waydroid.cfg
images=$(sed -n 's/^images_path *= *//p' "$cfg" | head -1)
: "${images:=/var/lib/waydroid/images}"
[ "$(id -u)" = 0 ] || { echo "as root: sudo sh $0" >&2; exit 1; }
waydroid status 2>/dev/null | grep -q '^Graphics:' || {
    echo "this waydroid does not know the graphics modes (needs +t70pro21)" >&2; exit 1; }

was=$(sed -n 's/^graphics *= *//p' "$cfg" | head -1)
set_graphics() {
    if [ -z "$1" ]; then
        sed -i '/^graphics *=/d' "$cfg"
    elif grep -q '^graphics *=' "$cfg"; then
        sed -i "s/^graphics *=.*/graphics = $1/" "$cfg"
    else
        sed -i "/^\[waydroid\]/a graphics = $1" "$cfg"
    fi
}
# Whatever happens, the mode goes back to what it was, and the configuration
# is the one of this boot's GPU driver again.
restore() {
    set_graphics "$was"
    waydroid upgrade -o > /dev/null 2>&1 || true
}
trap restore EXIT

echo "== before"
grep -E '^(system_datetime|vendor_datetime|vendor_mesa_datetime|graphics)' "$cfg" || true
ls -l "$images" "$images/mesa" 2>/dev/null || true

echo "== stopping the Waydroid session"
su phablet -c "XDG_RUNTIME_DIR=/run/user/32011 waydroid session stop" > /dev/null 2>&1 || true
systemctl stop waydroid-container 2>/dev/null || true

# With "mesa" asked for, the upgrade fetches the Mesa vendor image as well;
# the container is stopped, so nothing starts in that mode.
echo "== upgrading from the channel"
set_graphics mesa
waydroid upgrade
restore
trap - EXIT

echo "== after"
grep -E '^(system_datetime|vendor_datetime|vendor_mesa_datetime|graphics)' "$cfg" || true
ls -l "$images" "$images/mesa"
waydroid status
[ -s "$images/mesa/vendor.img" ] || { echo "no Mesa vendor image: is MAINLINE.json in the channel?" >&2; exit 1; }
echo "INSTALL-OK"
