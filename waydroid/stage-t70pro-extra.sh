#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Put Waydroid's T70 files into the device overlay (build.sh runs this):
#   waydroid/stage-t70pro-extra.sh <overlay system directory>
# They come from T70_WAYDROID_EXTRA (default ~/out/waydroid-t70pro-extra) and
# go to usr/share/waydroid-extra/t70pro:
#   hwcomposer.waydroid.so  the T70 hwcomposer; waydroid-packaging 0032 binds it
#                           over the image's, 0034 reads its protected
#                           display marker
#   mesa/vendor.img         the Mesa vendor image paired with the Waydroid
#                           system image; waydroid-packaging 0033 mounts it, and
#                           its ro.vendor.build.date.utc is that patch's
#                           T70_MESA_VENDOR_DATETIME
# Both are Waydroid build outputs, kept out of git and pinned by
# waydroid/t70pro-extra.sha256. Without them Waydroid mounts the older Mesa
# vendor image in /var/lib/waydroid/images/mesa, and Android's surfaceflinger
# aborts at start.
set -eu
here=$(cd -- "$(dirname -- "$0")" && pwd)
dest=${1:?overlay system directory}
src=${T70_WAYDROID_EXTRA:-$HOME/out/waydroid-t70pro-extra}
if ! (cd "$src" 2>/dev/null && sha256sum --quiet --strict -c "$here/t70pro-extra.sha256"); then
    echo "$src: Waydroid's T70 files are missing or not the pinned ones" \
        "(waydroid/t70pro-extra.sha256); see RECOVERY.md" >&2
    exit 1
fi
while read -r _ path; do
    install -D -m 0644 "$src/$path" "$dest/usr/share/waydroid-extra/t70pro/$path"
done < "$here/t70pro-extra.sha256"
