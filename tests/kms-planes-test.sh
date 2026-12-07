#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Offline test of graphics mode K's switch for client buffers on the display's
# planes (overlay/system/usr/libexec/t70pro/kms-planes, t70pro-gpu-mode
# kms-planes on|off): which environment Lomiri's Mir server gets in each
# graphics mode with the switch on and off, and when the Android container's
# blitter service is started and stopped.
#   tests/kms-planes-test.sh [package repository]
#
# It runs the overlay's own scripts in a user and mount namespace (no root):
# the overlay's /usr/libexec/t70pro and /usr/share/t70pro laid over this
# machine's, an empty /run and /etc/writable/t70pro, and stand-ins for id,
# setprop and systemctl that write down their arguments and for getprop,
# which answers for the container's init. The test redirects the Mir module
# directory, property socket and blitter probe, and shortens the waits. Lomiri's
# environment in the session is put together the way systemd does it: the user manager's (65-t70-gfx-mode) first, then the
# unit's EnvironmentFile (lomiri-full-greeter.service.d/90-t70-kms-planes.conf).
#
# With a package repository (host/build-debs.sh), also: the converter module
# that the environment names is a file of the secure-video-blit-mir package
# there.
set -u
here=$(cd "$(dirname "$0")/.." && pwd)
if [ "${T70_KMS_PLANES_TEST_NS:-}" != 1 ]; then
    T70_KMS_PLANES_TEST_NS=1 exec unshare -rm "$0" "$@"
fi
debs=${1:-}
sys=$here/overlay/system
t=$(mktemp -d)
fail=0
ok() { echo "ok   $1"; }
bad() { echo "FAIL $1"; fail=1; }
# expect <description> <expected> <actual>
expect() { if [ "$2" = "$3" ]; then ok "$1"; else bad "$1: expected '$2', got '$3'"; fi; }

mount -t tmpfs none "$t" || exit 1
mount -t tmpfs none /run || exit 1
for d in etc usr/share usr/libexec usr/sbin; do
    n=$(echo "$d" | tr / -)
    mkdir -p "$t/$n-up" "$t/$n-work"
    mount -t overlay overlay -o "lowerdir=/$d,upperdir=$t/$n-up,workdir=$t/$n-work" "/$d" ||
        { echo "kms-planes-test: no overlay mount on /$d in this namespace" >&2; exit 2; }
done
mkdir -p /usr/libexec/t70pro /usr/share/t70pro /etc/writable/t70pro "$t/mir" "$t/socket"
cp -a "$sys/usr/libexec/t70pro/." /usr/libexec/t70pro/
cp -a "$sys/usr/share/t70pro/." /usr/share/t70pro/
cp -a "$sys/usr/bin/t70pro-gpu-mode" /usr/sbin/t70pro-gpu-mode
sed -i -e "s|^mir_platforms=.*|mir_platforms=$t/mir|" \
    -e "s|^properties=.*|properties=$t/socket/property_service|" \
    -e "s|^blitter_probe=.*|blitter_probe=$t/svb-tool|" \
    -e "s|^service_wait=.*|service_wait=2|" \
    -e "s|^service_settle=.*|service_settle=1|" \
    -e "s|^probe_timeout=.*|probe_timeout=1|" /usr/libexec/t70pro/kms-planes
generator=$sys/usr/lib/systemd/user-environment-generators/65-t70-gfx-mode
dropin=$sys/usr/lib/systemd/user/lomiri-full-greeter.service.d/90-t70-kms-planes.conf
unit=$sys/usr/lib/systemd/system/t70pro-kms-planes.service
export PATH=/usr/sbin:/usr/bin:/sbin:/bin

cat > /usr/sbin/id <<'EOF'
#!/bin/sh
[ "${1:-}" = -u ] || exec /usr/bin/id "$@"
case "${2:-}" in phablet) echo 32011 ;; lightdm) echo 108 ;; "") echo 0 ;; *) exit 1 ;; esac
EOF
for tool in setprop systemctl; do
    printf '#!/bin/sh\necho "%s $*" >> /run/calls\n' "$tool" > "/usr/sbin/$tool"
done
# The container's init: /run/blitter-states has a line "<state> <pid>" for
# each time init.svc.securevideoblitd is read, the last line for every later
# read; init.svc_debug_pid.securevideoblitd is the pid of the line last read,
# or with "#" there, the number of reads so far (another process each time).
# Both are unset without that file.
cat > /usr/sbin/getprop <<'EOF'
#!/bin/sh
[ -e /run/blitter-states ] || exit 0
reads=$(cat /run/blitter-reads 2> /dev/null || echo 0)
case "${1:-}" in
init.svc.securevideoblitd)
    reads=$((reads + 1))
    echo "$reads" > /run/blitter-reads ;;
init.svc_debug_pid.securevideoblitd) ;;
*) exit 0 ;;
esac
lines=$(wc -l < /run/blitter-states)
[ "$reads" -le "$lines" ] || reads=$lines
[ "$reads" -ge 1 ] || reads=1
set -- "$1" $(sed -n "${reads}p" /run/blitter-states)
case "$1" in
init.svc.securevideoblitd) echo "${2:-}" ;;
*) if [ "${3:-}" = "#" ]; then cat /run/blitter-reads; else echo "${3:-}"; fi ;;
esac
EOF
chmod +x /usr/sbin/id /usr/sbin/setprop /usr/sbin/systemctl /usr/sbin/getprop

# Mir's atomic-kms platform module with and without the sink for the plane
# below (kms-planes check looks for the sink's log line in the module).
mir() {
    rm -f "$t/mir/"*
    case "$1" in
    sink) echo "client buffers can be shown on plane" > "$t/mir/graphics-atomic-kms.so.23" ;;
    plain) echo "no such line" > "$t/mir/graphics-atomic-kms.so.23" ;;
    esac
}
container() { if [ "$1" = up ]; then : > "$t/socket/property_service"; else rm -f "$t/socket/property_service"; fi; }
# blitter absent | "<state> [pid]"...: what the container's init reports for
# the blitter service once it is asked to start it, read after read.
blitter() {
    rm -f /run/blitter-states /run/blitter-reads
    [ "$1" = absent ] || printf '%s\n' "$@" > /run/blitter-states
}

# boot <kbase|panfrost|panfrost-once> <lomiri|headless> <on|off|unset>: what
# t70pro-gpu-mode.service does at boot.
boot() {
    rm -rf /run/t70pro /run/calls
    if [ "$3" = unset ]; then rm -f /etc/writable/t70pro/kms-planes
    else echo "$3" > /etc/writable/t70pro/kms-planes; fi
    T70PRO_GPU_MODE=$1 T70PRO_GPU_SESSION=$2 T70PRO_GPU_TEST=off \
        /usr/libexec/t70pro/gpu-mode > /dev/null 2>&1
}
# The value of variable $1 in Lomiri's environment in the session; "-" unset.
session() {
    file=/run/t70pro/kms-planes.env
    grep -q '^EnvironmentFile=-/run/t70pro/kms-planes.env$' "$dropin" || file=/nonexistent
    { "$generator"; [ -r "$file" ] && cat "$file"; } |
        awk -F= -v name="$1" '$1 == name { v = substr($0, length(name) + 2); seen = 1 }
            END { print seen ? v : "-" }'
}
# The same in the login screen's environment (kms-greeter).
greeter() {
    /usr/libexec/t70pro/kms-greeter sh -c "printenv $1 || echo -"
}
calls() { [ ! -e /run/calls ] || tr '\n' ';' < /run/calls; }
module=/usr/lib/aarch64-linux-gnu/secure-video-blit/secure-video-blit-mir.so

mir sink
container up

for setting in on off unset; do
    boot kbase lomiri "$setting"
    [ ! -e /run/t70pro/kms-planes.env ]; expect "mode H, switch $setting: nothing published" 0 $?
    expect "mode H, switch $setting: display platform" mir:wayland "$(session MIR_SERVER_PLATFORM_DISPLAY_LIBS)"
    expect "mode H, switch $setting: rendering platform" mir:egl-generic "$(session MIR_SERVER_PLATFORM_RENDERING_LIBS)"
    expect "mode H, switch $setting: no pass-through variable" - "$(session MIR_CLIENT_BUFFER_PASSTHROUGH)"
    expect "mode H, switch $setting: no converter variable" - "$(session MIR_PROTECTED_BUFFER_CONVERTER)"
    expect "mode H, switch $setting: kms-planes env prints nothing" "" "$(/usr/libexec/t70pro/kms-planes env)"
done

for setting in off unset; do
    for mode in panfrost panfrost-once; do
        boot "$mode" lomiri "$setting"
        [ ! -e /run/t70pro/kms-planes.env ]; expect "mode K ($mode), switch $setting: nothing published" 0 $?
        expect "mode K ($mode), switch $setting: display platform" mir:gbm-kms "$(session MIR_SERVER_PLATFORM_DISPLAY_LIBS)"
        expect "mode K ($mode), switch $setting: pass-through" 0 "$(session MIR_CLIENT_BUFFER_PASSTHROUGH)"
        expect "mode K ($mode), switch $setting: no converter variable" - "$(session MIR_PROTECTED_BUFFER_CONVERTER)"
        expect "mode K ($mode), switch $setting: login screen display platform" mir:gbm-kms "$(greeter MIR_SERVER_PLATFORM_DISPLAY_LIBS)"
        expect "mode K ($mode), switch $setting: login screen pass-through" 0 "$(greeter MIR_CLIENT_BUFFER_PASSTHROUGH)"
        expect "mode K ($mode), switch $setting: login screen has no converter variable" - "$(greeter MIR_PROTECTED_BUFFER_CONVERTER)"
    done
done

for mode in panfrost panfrost-once; do
    boot "$mode" lomiri on
    [ -e /run/t70pro/kms-planes.env ]; expect "mode K ($mode), switch on: published" 0 $?
    for reader in session greeter; do
        expect "mode K ($mode), switch on: $reader display platform" mir:atomic-kms "$($reader MIR_SERVER_PLATFORM_DISPLAY_LIBS)"
        expect "mode K ($mode), switch on: $reader rendering platform" mir:gbm-kms "$($reader MIR_SERVER_PLATFORM_RENDERING_LIBS)"
        expect "mode K ($mode), switch on: $reader pass-through" 1 "$($reader MIR_CLIENT_BUFFER_PASSTHROUGH)"
        expect "mode K ($mode), switch on: $reader converter" "$module" "$($reader MIR_PROTECTED_BUFFER_CONVERTER)"
        expect "mode K ($mode), switch on: $reader input platform" mir:evdev-input "$($reader MIR_SERVER_PLATFORM_INPUT_LIB)"
    done
done

boot panfrost headless on
[ ! -e /run/t70pro/kms-planes.env ]; expect "mode K without Lomiri, switch on: nothing published" 0 $?
mir plain
boot panfrost lomiri on
[ ! -e /run/t70pro/kms-planes.env ]; expect "mode K, switch on, Mir without the sink: nothing published" 0 $?
expect "mode K, switch on, Mir without the sink: display platform" mir:gbm-kms "$(session MIR_SERVER_PLATFORM_DISPLAY_LIBS)"
/usr/sbin/t70pro-gpu-mode kms-planes on > /dev/null 2>&1
expect "tool, Mir without the sink: on is refused" 1 $?
mir sink

# The blitter service: t70pro-kms-planes.service runs "start" when the file
# is published, and "stop" when it is stopped.
grep -q '^ConditionPathExists=/run/t70pro/kms-planes.env$' "$unit"
expect "unit: only with the published file" 0 $?
grep -q '^ExecStart=/usr/libexec/t70pro/kms-planes start$' "$unit" &&
    grep -q '^ExecStop=/usr/libexec/t70pro/kms-planes stop$' "$unit"
expect "unit: runs start and stop" 0 $?
grep -q '^PartOf=lxc-android-config.service$' "$unit"
expect "unit: stops and starts again with the container" 0 $?
asked="setprop sys.securevideoblit.allow_uids 32011,108;setprop sys.securevideoblit.enable 1;"
back="${asked}setprop sys.securevideoblit.enable 0;"
# start_case <description> <exit status> <message> <calls> <states>...
start_case() {
    what=$1 status=$2 message=$3 written=$4
    shift 4
    blitter "$@"
    rm -f /run/calls
    said=$(/usr/libexec/t70pro/kms-planes start 1 2>&1)
    expect "start, $what: exit status" "$status" $?
    expect "start, $what: says" "$message" "$said"
    expect "start, $what: properties" "$written" "$(calls)"
}
boot panfrost lomiri on
start_case "running without the capability probe installed" 1 \
    "kms-planes: missing executable $t/svb-tool for protected capabilities" "" "running 4000"

cat > /usr/sbin/runuser <<'EOF'
#!/bin/sh
[ "$1" = -u ] && [ "$3" = -- ] || exit 1
case "$2" in phablet|lightdm) ;; *) exit 1 ;; esac
export MOCK_SVB_USER="$2"
shift 3
exec "$@"
EOF
cat > "$t/svb-tool" <<'EOF'
#!/bin/sh
[ "$1" = caps ] || exit 1
case "$(cat "/run/blitter-caps-$MOCK_SVB_USER")" in
denied) printf '%s\n' 'protocol 2, flags 0x0 ()' ;;
clear-only) printf '%s\n' 'protocol 2, flags 0x2 (scaling )' ;;
protected) printf '%s\n' 'protocol 2, flags 0x3 (protected scaling )' ;;
*)
    printf '%s\n' 'protocol 2, flags 0x3 (protected scaling )'
    exit 1 ;;
esac
EOF
chmod +x /usr/sbin/runuser "$t/svb-tool"
echo protected > /run/blitter-caps-phablet
echo protected > /run/blitter-caps-lightdm

start_case "service running" 0 "" "$asked" "running 4000"
start_case "service running after a moment" 0 "" "$asked" "stopped" "stopped" "running 4000"
start_case "container image without the service" 1 \
    "kms-planes: the container has no securevideoblitd; protected video stays black" "$back" absent
start_case "service never running" 1 \
    "kms-planes: the container's securevideoblitd is restarting" "$back" "restarting 4000"
gone="kms-planes: the container's securevideoblitd does not stay up (the container's log has its reason); protected video stays black"
start_case "service running, then restarting" 1 "$gone" "$back" "running 4000" "restarting 4000"
start_case "service running as another process each time" 1 "$gone" "$back" "running #"
start_case "service exits once, then stays" 0 "" "$asked" "running 4000" "restarting 4000" "running 4001"
start_case "PID changes during the capability probes" 1 "$gone" "$back" \
    "running 4000" "running 4000" "running 4001"
for user in phablet lightdm; do
    no_protected="kms-planes: securevideoblitd did not offer protected buffers to $user"
    for caps in denied clear-only transport-error; do
        echo "$caps" > "/run/blitter-caps-$user"
        start_case "running, $user gets $caps" 1 "$no_protected" "$back" "running 4000"
    done
    echo protected > "/run/blitter-caps-$user"
done
start_case "running with protected Binder capability" 0 "" "$asked" "running 4000"
start_case "running with protected Binder capability and no debug PID" 0 "" "$asked" "running"

blitter "running 4000"
rm -f /run/calls
/usr/libexec/t70pro/kms-planes blitter-ready
expect "readiness query: both compositor users have protected capabilities" 0 $?
echo denied > /run/blitter-caps-lightdm
/usr/libexec/t70pro/kms-planes blitter-ready 2> /dev/null
expect "readiness query: one compositor user is denied" 1 $?
echo protected > /run/blitter-caps-lightdm
expect "readiness query: no property written" "" "$(calls)"
expect "a protected service failure leaves the Mesa renderer selected" mir:gbm-kms \
    "$(session MIR_SERVER_PLATFORM_RENDERING_LIBS)"

blitter "running 4000"
rm -f /run/calls
/usr/libexec/t70pro/kms-planes stop
expect "stop: the service off" "setprop sys.securevideoblit.enable 0;" "$(calls)"
container down
rm -f /run/calls
/usr/libexec/t70pro/kms-planes start 1 2> /dev/null
expect "start without the container: fails" 1 $?
/usr/libexec/t70pro/kms-planes stop
expect "stop without the container: exit status" 0 $?
expect "without the container: no property written" "" "$(calls)"
container up

# The tool, in a running system.
boot panfrost lomiri off
blitter "running 4000"
/usr/libexec/t70pro/kms-planes blitter-ready 2> /dev/null
expect "readiness query: disabled setting overrules a running blitter" 1 $?
/usr/sbin/t70pro-gpu-mode kms-planes on > /dev/null
expect "tool on, mode K: exit status" 0 $?
expect "tool on, mode K: setting" on "$(cat /etc/writable/t70pro/kms-planes)"
[ -e /run/t70pro/kms-planes.env ]; expect "tool on, mode K: published" 0 $?
expect "tool on, mode K: the unit restarts" "systemctl restart --no-block t70pro-kms-planes.service;" "$(calls)"
rm -f /run/calls
/usr/sbin/t70pro-gpu-mode kms-planes off > /dev/null
expect "tool off, mode K: setting" off "$(cat /etc/writable/t70pro/kms-planes)"
[ ! -e /run/t70pro/kms-planes.env ]; expect "tool off, mode K: nothing published" 0 $?
expect "tool off, mode K: the unit stops" "systemctl stop --no-block t70pro-kms-planes.service;" "$(calls)"
expect "tool off, mode K: session display platform" mir:gbm-kms "$(session MIR_SERVER_PLATFORM_DISPLAY_LIBS)"
boot kbase lomiri off
/usr/sbin/t70pro-gpu-mode kms-planes on > /dev/null
expect "tool on, mode H: setting kept for a mode K boot" on "$(cat /etc/writable/t70pro/kms-planes)"
[ ! -e /run/t70pro/kms-planes.env ]; expect "tool on, mode H: nothing published" 0 $?
expect "tool on, mode H: the unit is not started" "systemctl stop --no-block t70pro-kms-planes.service;" "$(calls)"
expect "tool on, mode H: no converter variable" - "$(session MIR_PROTECTED_BUFFER_CONVERTER)"

if [ -n "$debs" ]; then
    deb=$(ls "$debs"/secure-video-blit-mir_*.deb 2> /dev/null | tail -n 1)
    if [ -n "$deb" ]; then
        files=$(dpkg-deb -c "$deb")
        grep -qF ".$module" <<< "$files"
        expect "package: $(basename "$deb") has $module" 0 $?
    else
        bad "package: no secure-video-blit-mir in $debs"
    fi
fi

umount -l "$t" 2> /dev/null
rmdir "$t" 2> /dev/null
[ "$fail" = 0 ] && echo "kms-planes-test: passed" || echo "kms-planes-test: FAILED"
exit "$fail"
