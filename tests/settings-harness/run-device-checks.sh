#!/bin/sh
# Run on the Mac with the tablet on adb. Read-only checks, nothing installed:
# pushes the page harness (devharness.tar.gz, about 1 MB) and the sound
# check script to /tmp on the tablet, runs the offscreen page checks against
# the real backends and the sound check, then removes them.
#   sh run-device-checks.sh > device-checks.log
set -eu
here=$(cd "$(dirname "$0")" && pwd)
adb push "$here/devharness.tar.gz" /tmp/devharness.tar.gz >/dev/null
adb push "$here/t70-sound-check.sh" /tmp/t70-sound-check.sh >/dev/null
adb shell 'set -e
cd /tmp && rm -rf t70-harness-misc && tar -xzf devharness.tar.gz
export XDG_RUNTIME_DIR=/run/user/$(id -u) DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/$(id -u)/bus
export PULSE_SERVER=unix:/run/user/$(id -u)/pulse/native
sh t70-harness-misc/run-all.sh /tmp/t70-harness-misc /tmp/t70-harness-misc/private:/usr/lib/aarch64-linux-gnu/lomiri-system-settings/private /tmp/t70-harness-misc/qml-plugins
echo "=== sound check"
sh /tmp/t70-sound-check.sh
echo "=== journald kernel log (shipped setting)"
cat /etc/systemd/journald.conf.d/*.conf 2>/dev/null | grep -v "^#"
journalctl -k -b --no-pager -q 2>/dev/null | wc -l | sed "s/^/kernel lines in this boot: /"
rm -rf /tmp/t70-harness-misc /tmp/devharness.tar.gz /tmp/t70-sound-check.sh'
