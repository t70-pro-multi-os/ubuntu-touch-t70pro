#!/usr/bin/env bash
# Packs the page runners with the pages and QML modules of the built packages
# (not installed: unpacked into a folder the runners' import path names
# first), for the offscreen checks on the tablet.
#   mk-device-harness.sh  ->  ~/tmp-misc/devharness.tar.gz
set -euo pipefail
d=$(mktemp -d)
trap 'rm -rf "$d"' EXIT
x=$d/x
mkdir -p "$x"
for deb in ~/tmp-misc/debs/lomiri-system-settings_*t70pro*.deb ~/tmp-misc/debs/lomiri-system-settings-extras_*.deb \
           ~/tmp-misc/debs/lomiri-system-settings-phone_*.deb ~/tmp-misc/debs/lomiri-system-settings-cellular_*.deb; do
    dpkg-deb -x "$deb" "$x"
done
h=$d/t70-harness-misc
mkdir -p "$h/private"
cp ~/tmp-misc/harness/runner_*.qml ~/tmp-misc/harness/run-all.sh "$h/"
priv=$x/usr/lib/aarch64-linux-gnu/lomiri-system-settings/private
cp -a "$priv/Lomiri" "$priv/T70" "$h/private/"
cp -a "$x/usr/share/lomiri-system-settings/qml-plugins" "$h/qml-plugins"
tar -C "$d" -czf ~/tmp-misc/devharness.tar.gz t70-harness-misc
ls -la ~/tmp-misc/devharness.tar.gz
