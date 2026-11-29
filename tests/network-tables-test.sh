#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Offline test of overlay/system/usr/libexec/t70pro/network-tables in a
# network namespace (needs root): Wi-Fi and a MediaTek data interface set up
# the way NetworkManager and the RIL leave them on the tablet, including the
# RIL's classful 10.x/8 address.
#   sudo tests/network-tables-test.sh
set -eu
here=$(cd "$(dirname "$0")/.." && pwd)
tool=$here/overlay/system/usr/libexec/t70pro/network-tables
ns=t70-nettables-$$
fail=0
x() { ip netns exec "$ns" "$@"; }
check() { # description, command..., expected substring
    d=$1; shift; want=$(eval echo \${$#}); out=$(x "$@" 2>&1 | head -3 | tr '\n' ' ')
    case "$out" in *"$want"*) echo "ok   $d";; *) echo "FAIL $d: got: $out"; fail=1;; esac
}
cleanup() { ip netns del "$ns" 2>/dev/null || true; }
trap cleanup EXIT
ip netns add "$ns"
x ip link set lo up
for dev in wlan0 ccmni1; do x ip link add "$dev" type dummy; x ip link set "$dev" up; done
# NetworkManager: Wi-Fi 192.168.10.5/24 (metric 600), mobile data /24 noprefixroute (metric 700)
x ip addr add 192.168.10.5/24 dev wlan0 noprefixroute
x ip route add 192.168.10.0/24 dev wlan0 proto kernel scope link src 192.168.10.5 metric 600
x ip route add default via 192.168.10.1 dev wlan0 proto dhcp src 192.168.10.5 metric 600
x ip addr add 10.192.180.19/24 dev ccmni1 noprefixroute
x ip route add 10.192.180.19 dev ccmni1 proto static scope link metric 700
x ip route add default via 10.192.180.19 dev ccmni1 proto static metric 700
# The RIL: SIOCSIFADDR without a netmask -> 10.192.180.19/8 and 10.0.0.0/8 in main
x ip addr add 10.192.180.19/8 dev ccmni1
check "before: 10.x goes to the data interface (the bug)" ip -4 route get 10.0.0.1 "dev ccmni1"

x python3 "$tool" --once
t=$((1000 + $(x cat /sys/class/net/ccmni1/ifindex)))
w=$((1000 + $(x cat /sys/class/net/wlan0/ifindex)))
check "10.x LAN goes through Wi-Fi" ip -4 route get 10.0.0.1 "dev wlan0"
check "internet goes through Wi-Fi" ip -4 route get 1.1.1.1 "dev wlan0"
check "from the data address: data interface" ip -4 route get 1.1.1.1 from 10.192.180.19 "dev ccmni1"
check "bound to the data interface: data interface" ip -4 route get 10.0.0.1 oif ccmni1 "dev ccmni1"
check "main has no 10.0.0.0/8" sh -c "ip -4 route show table main | grep -c '^10.0.0.0/8' || true" "0"
check "data table has the classful subnet" ip -4 route show table $t "10.0.0.0/8 dev ccmni1"
check "data table has its default route" ip -4 route show table $t "default via 10.192.180.19 dev ccmni1"
check "Wi-Fi table has its default route" ip -4 route show table $w "default via 192.168.10.1 dev wlan0"
check "from-rule for the data address" ip -4 rule show pref 15000 "from 10.192.180.19 lookup $t"
check "oif rule for the data interface" ip -4 rule show pref 17000 "oif ccmni1 lookup $t"

# Tailscale's rules: its own packets (fwmark 0x80000) look up main and need
# the default route there; its tailnet routes are in table 52.
x ip rule add pref 5210 fwmark 0x80000/0xff0000 lookup main
x ip rule add pref 5250 fwmark 0x80000/0xff0000 unreachable
x ip rule add pref 5270 lookup 52
x ip route add 10.0.200.0/24 dev wlan0 table 52
check "Tailscale's own packets still leave through main" ip -4 route get 1.1.1.1 mark 0x80000 "dev wlan0"
check "an accepted Tailscale subnet wins over everything" ip -4 route get 10.0.200.1 "10.0.200.1 dev wlan0 table 52"

# Order VPN, Wi-Fi, mobile data (90-t70pro-network-priority.conf metrics).
x ip link add tun0 type dummy; x ip link set tun0 up
x ip addr add 10.8.0.2/24 dev tun0 noprefixroute
x ip route add default dev tun0 proto static metric 50
x python3 "$tool" --once
check "VPN up: traffic goes through the VPN" ip -4 route get 1.1.1.1 "dev tun0"
check "VPN up: the 10.x LAN too, not the data interface" ip -4 route get 10.0.0.1 "dev tun0"
check "VPN up: a socket bound to the Wi-Fi address still uses Wi-Fi" ip -4 route get 1.1.1.1 from 192.168.10.5 "dev wlan0"
x ip route del default dev tun0 metric 50
x ip link del tun0
check "VPN down: Wi-Fi" ip -4 route get 1.1.1.1 "dev wlan0"
x ip route del default via 192.168.10.1 dev wlan0 metric 600
check "no Wi-Fi default route: mobile data" ip -4 route get 1.1.1.1 "dev ccmni1"
x ip route add default via 192.168.10.1 dev wlan0 proto dhcp src 192.168.10.5 metric 600
x python3 "$tool" --once

before=$(x sh -c 'ip route show table all; ip rule show; ip -6 rule show')
x python3 "$tool" --once
after=$(x sh -c 'ip route show table all; ip rule show; ip -6 rule show')
[ "$before" = "$after" ] && echo "ok   a second sync changes nothing" || { echo "FAIL a second sync changed:"; diff <(echo "$before") <(echo "$after") || true; fail=1; }

# The service mode settles: run it, change something, count route events.
x python3 "$tool" > /dev/null 2>&1 &
svc=$!
sleep 1
x ip monitor route > "/tmp/$ns.mon" 2>&1 &
mon=$!
x ip route add 192.168.77.0/24 dev wlan0 proto static metric 600
sleep 3
kill $mon $svc 2>/dev/null || true
n=$(wc -l < "/tmp/$ns.mon"); rm -f "/tmp/$ns.mon"
[ "$n" -lt 20 ] && echo "ok   service settles after a change ($n route events)" || { echo "FAIL service keeps changing routes ($n events in 3 s)"; fail=1; }
check "new Wi-Fi route copied into the Wi-Fi table" ip -4 route show table $w "192.168.77.0/24 dev wlan0"

# The data connection goes away: its rules go too.
x ip addr flush dev ccmni1
x python3 "$tool" --once
check "no from-rule once the data address is gone" sh -c "ip -4 rule show pref 15000 | grep -c 10.192.180.19 || true" "0"
check "no oif rule once the data interface has no address" sh -c "ip -4 rule show pref 17000 | grep -c ccmni1 || true" "0"
exit $fail
