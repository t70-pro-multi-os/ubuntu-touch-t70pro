#!/bin/sh
# Does Waydroid's Android still die three seconds after its start? Starts the
# session several times on the T70 and says, for each start, whether Android
# finished booting or apexd-bootstrap gave up (with the user's OK: it stops
# the running Waydroid session and whatever Android app is open):
#   sh /home/phablet/apexd-start-round.sh            as phablet, no sudo
#   ROUNDS=10 LOAD=1 sh /home/phablet/apexd-start-round.sh
# Results land in /home/phablet/apexd-start-<time>/ (round.log, kmsg.txt).
#
# Why: an apexd that hands its sysfs mount to the APEX activation threads
# before it has switched the sysfs superblock to read-write (an image without
# system-apex-waydroid-sysfs-mount-once.patch) lets a thread get EROFS for a
# loop device's read_ahead_kb; apexd-bootstrap then ends and the container
# reboots, the more often the busier the device is.
#
# ROUNDS (default 6) starts. LOAD=1 keeps every CPU busy during each start
# (the failure needed the first thread to be slow). The kernel log's apexd
# and init lines are kept for each start; nothing is installed or changed,
# and the session is left running at the end as a normal start leaves it.
set -u
rounds="${ROUNDS:-6}"
load="${LOAD:-0}"
out="/home/phablet/apexd-start-$(date +%Y%m%d-%H%M%S)"
mkdir -p "$out"
export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
export WAYLAND_DISPLAY="${WAYLAND_DISPLAY:-wayland-0}"
log() { echo "== $(date +%T) $*" | tee -a "$out/round.log"; }

if [ "$(id -un)" != phablet ]; then
    echo "run this as phablet (it starts the user's Waydroid session)" >&2
    exit 1
fi

{
    echo "image:"
    grep -E '^(system_datetime|vendor_datetime|vendor_mesa_datetime|graphics)' /var/lib/waydroid/waydroid.cfg 2>&1
    dpkg-query -W -f '${Package} ${Version}\n' waydroid 2>&1
    uptime
} > "$out/host.txt" 2>&1

# The kernel log as it comes (dmesg's buffer is overwritten within minutes on
# this tablet); the container's init and apexd lines are kept at the end.
keep='apexd|bootstrap-apexd-failed|Could not create loop device|Read-only file system|reboot_on_failure|^---- start '
# Appending, line by line: the start marks below are appended to the same file.
sb=
command -v stdbuf > /dev/null 2>&1 && sb="stdbuf -oL"
: > "$out/kmsg-raw.txt"
$sb dmesg -w >> "$out/kmsg-raw.txt" 2>/dev/null &
kmsg=$!

busy=
start_load() {
    [ "$load" = 1 ] || return 0
    n=$(( $(nproc) * 2 ))
    i=0
    while [ "$i" -lt "$n" ]; do
        sh -c 'while :; do :; done' &
        busy="$busy $!"
        i=$((i + 1))
    done
}
stop_load() {
    [ -n "$busy" ] && kill $busy 2>/dev/null
    busy=
}
finish() {
    stop_load
    kill "$kmsg" 2>/dev/null
    grep -E "$keep" "$out/kmsg-raw.txt" > "$out/kmsg.txt" 2>/dev/null
    rm -f "$out/kmsg-raw.txt"
    log "results in $out"
}
trap finish EXIT
trap 'exit 1' INT TERM

booted() { [ "$(timeout 10 waydroid prop get sys.boot_completed 2>/dev/null | tr -d '\r')" = 1 ]; }

ok=0
died=0
slow=0
r=1
while [ "$r" -le "$rounds" ]; do
    timeout 60 waydroid session stop > /dev/null 2>&1
    sleep 3
    echo "---- start $r $(date +%T)" >> "$out/kmsg-raw.txt"
    start_load
    t0=$(date +%s)
    waydroid session start > "$out/session-$r.log" 2>&1 &
    session=$!
    result=slow
    while [ $(( $(date +%s) - t0 )) -lt 120 ]; do
        if booted; then
            result=ok
            break
        fi
        # The container gone again after it was started: the session's
        # process ends, or apexd-bootstrap's reboot is in the kernel log.
        if [ "$(sed -n "/^---- start $r /,\$p" "$out/kmsg-raw.txt" | grep -c bootstrap-apexd-failed)" -gt 0 ]; then
            result=died
            break
        fi
        if ! kill -0 "$session" 2>/dev/null && [ $(( $(date +%s) - t0 )) -gt 8 ]; then
            result=died
            break
        fi
        sleep 2
    done
    stop_load
    took=$(( $(date +%s) - t0 ))
    case "$result" in
        ok) ok=$((ok + 1)) ;;
        died) died=$((died + 1)) ;;
        *) slow=$((slow + 1)) ;;
    esac
    log "start $r: $result after ${took}s"
    if [ "$result" != ok ]; then
        sed -n "/^---- start $r /,\$p" "$out/kmsg-raw.txt" | grep -E "$keep" | tail -12 >> "$out/round.log"
        tail -3 "$out/session-$r.log" >> "$out/round.log" 2>/dev/null
    fi
    r=$((r + 1))
done

log "$rounds starts: booted $ok, apexd-bootstrap gave up or the container died $died, not booted within 120 s $slow"
if ! booted; then
    # Leave a session running, as the user had it.
    timeout 60 waydroid session stop > /dev/null 2>&1
    sleep 3
    waydroid session start > "$out/session-last.log" 2>&1 &
    log "the last start did not boot: started the session once more"
fi
[ "$died" = 0 ] && [ "$slow" = 0 ]
