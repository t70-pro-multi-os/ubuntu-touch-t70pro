#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Offline test of overlay/system/usr/libexec/t70pro/tailscale-netfilter in a
# network namespace (needs root and iptables-legacy): a fake tailscale CLI
# under a /snap/ path stands in for the snap, the kernel is treated as
# having no nf_tables, as on the T70.
#   sudo tests/tailscale-netfilter-test.sh
set -eu
here=$(cd "$(dirname "$0")/.." && pwd)
tool=$here/overlay/system/usr/libexec/t70pro/tailscale-netfilter
ns=t70-tsnf-$$
work=$(mktemp -d)
fail=0
x() { ip netns exec "$ns" "$@"; }
ok() { echo "ok   $1"; }
bad() { echo "FAIL $1"; fail=1; }
cleanup() { ip netns del "$ns" 2>/dev/null || true; rm -rf "$work"; }
trap cleanup EXIT
command -v iptables-legacy >/dev/null || { echo "needs iptables-legacy"; exit 2; }

mkdir -p "$work/snap/bin"
cli=$work/snap/bin/tailscale
cat > "$cli" <<EOF
#!/bin/sh
# fake tailscale: debug prefs from $work/prefs.json; set records its arguments
case "\$1" in
  debug) cat "$work/prefs.json" ;;
  set) echo "\$*" >> "$work/set.log"; sed -i 's/"NetfilterMode": 2/"NetfilterMode": 0/' "$work/prefs.json" ;;
esac
EOF
chmod +x "$cli"
echo '{"NetfilterMode": 2, "NoSNAT": false, "NoStatefulFiltering": true, "AdvertiseRoutes": null}' > "$work/prefs.json"

ip netns add "$ns"
x ip link set lo up
x ip link add tailscale0 type dummy
x ip link set tailscale0 up
x ip addr add 100.64.0.5/32 dev tailscale0
x ip addr add fd7a:115c:a1e0::5/128 dev tailscale0 nodad
run() { x env T70_TAILSCALE_CLI="$cli" T70_NFTABLES=0 T70_IPTABLES=iptables-legacy T70_IP6TABLES=ip6tables-legacy python3 "$tool" --once; }

run > "$work/out1"
grep -q -- "--netfilter-mode=off" "$work/set.log" && ok "snap on a kernel without nf_tables: netfilter mode set to off" || bad "netfilter mode not set to off"
x iptables-legacy -S t70-ts-input | grep -q -- "-i tailscale0 -j ACCEPT" && ok "IPv4 input accepts tailscale0" || bad "IPv4 input rule"
x iptables-legacy -S t70-ts-input | grep -q -- "-s 100.64.0.5/32 -i lo -j ACCEPT" && ok "IPv4 input accepts own address on lo" || bad "IPv4 lo rule: $(x iptables-legacy -S t70-ts-input | tr '\n' ' ')"
x iptables-legacy -S INPUT | grep -q -- "-j t70-ts-input" && ok "INPUT jumps to t70-ts-input" || bad "INPUT jump"
x iptables-legacy -S t70-ts-forward | grep -q -- "-s 100.64.0.0/10 -o tailscale0 -j DROP" && ok "IPv4 forward drops CGNAT sources into tailscale0" || bad "CGNAT drop"
x iptables-legacy -S t70-ts-forward | grep -q -- "--set-xmark 0x40000/0xff0000" && ok "forward marks traffic from tailscale0" || bad "mark rule"
x iptables-legacy -t nat -S POSTROUTING | grep -q -- "-j t70-ts-postrouting" && ok "nat POSTROUTING jumps to t70-ts-postrouting" || bad "nat jump missing"
x iptables-legacy -t nat -S t70-ts-postrouting | grep -q MASQUERADE && bad "MASQUERADE without advertised routes" || ok "no MASQUERADE while nothing is advertised"
x ip6tables-legacy -S t70-ts-input | grep -q -- "-i tailscale0 -j ACCEPT" && ok "IPv6 input accepts tailscale0" || bad "IPv6 input rule"

before=$(x iptables-legacy-save | grep -v '^#' | sed 's/\[[0-9]*:[0-9]*\]//')
run > "$work/out2"
after=$(x iptables-legacy-save | grep -v '^#' | sed 's/\[[0-9]*:[0-9]*\]//')
[ "$before" = "$after" ] && [ ! -s "$work/out2" ] && ok "a second sync changes nothing" || bad "second sync changed rules or logged: $(cat "$work/out2")"

echo '{"NetfilterMode": 0, "NoSNAT": false, "NoStatefulFiltering": false, "AdvertiseRoutes": ["0.0.0.0/0", "::/0"]}' > "$work/prefs.json"
x sh -c 'echo 0 > /proc/sys/net/ipv4/ip_forward'
run > "$work/out3"
x iptables-legacy -t nat -S t70-ts-postrouting | grep -q -- "--mark 0x40000/0xff0000 -j MASQUERADE" && ok "exit node: IPv4 MASQUERADE of marked traffic" || bad "MASQUERADE missing"
x iptables-legacy -S t70-ts-forward | grep -q -- "ctstate RELATED,ESTABLISHED -j DROP" && ok "stateful filtering when it is on" || bad "stateful rule missing"
[ "$(x cat /proc/sys/net/ipv4/ip_forward)" = 1 ] && ok "exit node: IPv4 forwarding on" || bad "ip_forward still 0"
x ip6tables-legacy -t nat -S t70-ts-postrouting 2>/dev/null | grep -q MASQUERADE && ok "exit node: IPv6 MASQUERADE" || echo "note IPv6 NAT unavailable here: $(grep ip6tables "$work/out3" | head -1)"

echo '{"NetfilterMode": 0, "NoSNAT": true, "NoStatefulFiltering": true, "AdvertiseRoutes": ["192.168.50.0/24"]}' > "$work/prefs.json"
run > /dev/null
x iptables-legacy -t nat -S t70-ts-postrouting | grep -q MASQUERADE && bad "MASQUERADE despite --snat-subnet-routes=false" || ok "--snat-subnet-routes=false: no MASQUERADE"
exit $fail
