#!/usr/bin/env bash
# Packs the page runners with the pages and QML modules of the built packages
# (not installed: unpacked into a folder the runners' import path names
# first), for the offscreen checks on the tablet.
#   mk-device-harness.sh  ->  ~/out/t70pro-settings-harness/devharness.tar.gz
set -euo pipefail
here=$(cd -- "$(dirname -- "$0")" && pwd)
. "$here/../../host/paths.sh"
# The built packages: host/build-debs.sh's repository.
debs=${T70_MISC_DEBS:-$T70_DEBS_OUT}
d=$(mktemp -d)
trap 'rm -rf "$d"' EXIT
x=$d/x
mkdir -p "$x"
for deb in "$debs"/lomiri-system-settings_*t70pro*.deb "$debs"/lomiri-system-settings-extras_*.deb \
           "$debs"/lomiri-system-settings-phone_*.deb "$debs"/lomiri-system-settings-cellular_*.deb; do
    dpkg-deb -x "$deb" "$x"
done
h=$d/t70-harness-misc
mkdir -p "$h/private"
cp "$here"/runner_*.qml "$here"/run-all.sh "$h/"
priv=$x/usr/lib/aarch64-linux-gnu/lomiri-system-settings/private
cp -a "$priv/Lomiri" "$priv/T70" "$h/private/"
cp -a "$x/usr/share/lomiri-system-settings/qml-plugins" "$h/qml-plugins"
out=${T70_HARNESS_OUT:-$HOME/out/t70pro-settings-harness}
mkdir -p "$out"
tar -C "$d" -czf "$out/devharness.tar.gz" t70-harness-misc
ls -la "$out/devharness.tar.gz"
