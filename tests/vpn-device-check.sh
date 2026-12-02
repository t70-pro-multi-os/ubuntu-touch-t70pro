#!/bin/sh
# Read-only check of lomiri-system-settings' VPN pages and helpers on the
# tablet, run as phablet over adb shell: `adb push vpn-device-check.sh /tmp/
# && adb shell sh /tmp/vpn-device-check.sh; adb shell rm
# /tmp/vpn-device-check.sh`. It changes nothing: no tailscale set, no service
# started, no notification.
export XDG_RUNTIME_DIR=/run/user/$(id -u)
export DBUS_SESSION_BUS_ADDRESS=unix:path=$XDG_RUNTIME_DIR/bus
h() { echo; echo "== $*"; }

h packages
dpkg-query -W -f='${Package} ${Version}\n' lomiri-system-settings wireguard-tools libzbar0t64 2>&1
command -v wg

h "installed helpers, polkit and user units"
for f in /usr/libexec/lomiri-system-settings/tailscale-set-operator \
         /usr/libexec/lomiri-system-settings/wireguard-peer-status \
         /usr/libexec/lomiri-system-settings/tailscale-taildrop-receive \
         /usr/libexec/lomiri-system-settings/tailscale-key-expiry \
         /usr/share/polkit-1/actions/com.lomiri.system-settings.wireguard.policy \
         /usr/share/polkit-1/rules.d/com.lomiri.system-settings.wireguard.rules \
         /usr/lib/systemd/user/lomiri-system-settings-taildrop.service \
         /usr/lib/systemd/user/lomiri-system-settings-tailscale-key-expiry.timer \
         /usr/lib/systemd/user/timers.target.wants/lomiri-system-settings-tailscale-key-expiry.timer; do
    [ -e "$f" ] && echo "ok   $f" || echo "MISS $f"
done
grep -o 'exec.path">[^<]*' /usr/share/polkit-1/actions/com.lomiri.system-settings.wireguard.policy
python3 -c "import ast,sys; ast.parse(open(sys.argv[1]).read())" /usr/libexec/lomiri-system-settings/tailscale-key-expiry && echo "key expiry script parses"
sh -n /usr/libexec/lomiri-system-settings/tailscale-taildrop-receive && echo "taildrop receiver parses"

h "user units"
systemctl --user is-enabled lomiri-system-settings-tailscale-key-expiry.timer lomiri-system-settings-taildrop.service 2>&1
systemctl --user list-timers --no-pager 2>/dev/null | grep -i tailscale

h "QML module"
M=/usr/lib/aarch64-linux-gnu/lomiri-system-settings/private/Lomiri/SystemSettings/Network
ls "$M" 2>/dev/null | tr '\n' ' '; echo
grep -c . "$M/qmldir" 2>/dev/null
ls /usr/share/locale/ko/LC_MESSAGES/lomiri-system-settings.mo >/dev/null && \
    python3 -c "
import gettext; t = gettext.translation('lomiri-system-settings', languages=['ko'])
for s in ['Exit node', 'Use Tailscale subnets', 'Exclude private IPs', 'File received with Taildrop']:
    print(s, '=>', t.gettext(s))"

h "tailscale CLI as the page reads it"
T=$(command -v tailscale || echo /snap/bin/tailscale)
$T version 2>&1 | head -1
$T status --json 2>/dev/null | python3 -c "
import json, sys
d = json.load(sys.stdin)
peers = list((d.get('Peer') or {}).values())
print('state', d.get('BackendState'), 'peers', len(peers),
      'exit options', sum(1 for p in peers if p.get('ExitNodeOption')),
      'offering subnets', sum(1 for p in peers if [r for r in p.get('PrimaryRoutes') or [] if r not in ('0.0.0.0/0', '::/0')]),
      'health warnings', len(d.get('Health') or []))"
$T debug prefs 2>/dev/null | python3 -c "
import json, sys
p = json.load(sys.stdin)
print('accept-routes', p.get('RouteAll'), 'accept-dns', p.get('CorpDNS'), 'exit node set', bool(p.get('ExitNodeID') or p.get('AutoExitNode')),
      'operator', p.get('OperatorUser'))"
$T switch --list --json 2>/dev/null | python3 -c "import json,sys; print('profiles', len(json.load(sys.stdin)))"
$T exit-node suggest 2>&1 | head -1 | sed 's/: .*/: (name)/'

h "WireGuard profiles"
nmcli -t -f NAME,TYPE,AUTOCONNECT connection show 2>/dev/null | awk -F: '$2 == "wireguard" { print "wireguard profile, autoconnect " $3 }'
for i in /sys/class/net/*; do grep -qx DEVTYPE=wireguard "$i/uevent" 2>/dev/null && echo "up: $(basename "$i") rx $(cat "$i/statistics/rx_bytes") tx $(cat "$i/statistics/tx_bytes")"; done

h "VPN preferences"
cat ~/.config/lomiri-system-settings/vpn.conf 2>/dev/null || echo "(none yet)"
