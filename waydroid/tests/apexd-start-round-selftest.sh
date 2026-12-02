#!/bin/bash
# Self-test of waydroid/apexd-start-round.sh away from the tablet: stand-ins
# for id, dmesg and waydroid in PATH, the tablet's home swapped for a scratch
# directory. Odd starts boot after 5 s; even starts end the way the failure
# does (apexd-bootstrap's EROFS line and the reboot reason in the kernel log,
# the session process gone). Expects: 4 starts, booted 2, died 2.
#   waydroid/tests/apexd-start-round-selftest.sh waydroid/apexd-start-round.sh
set -u
script=$(realpath "${1:?path to apexd-start-round.sh}")
T=$(mktemp -d)
trap 'kill $noise 2>/dev/null; pkill -f "tail -n [+]1 -F $T" 2>/dev/null; rm -rf "$T"' EXIT
mkdir -p "$T/bin" "$T/home" "$T/fake"
sed "s#/home/phablet#$T/home#g" "$script" > "$T/round.sh"
cat > "$T/bin/id" <<'EOF'
#!/bin/sh
case "${1:-}" in -un) echo phablet ;; -u) echo 32011 ;; *) /usr/bin/id "$@" ;; esac
EOF
cat > "$T/bin/dmesg" <<'EOF'
#!/bin/sh
exec tail -n +1 -F "$FAKE/kmsg" 2>/dev/null
EOF
cat > "$T/bin/waydroid" <<'EOF'
#!/bin/sh
case "$1 $2" in
"session stop")
    rm -f "$FAKE/running" "$FAKE/booted"
    exit 0 ;;
"session start")
    n=$(( $(cat "$FAKE/count" 2>/dev/null || echo 0) + 1 ))
    echo "$n" > "$FAKE/count"
    touch "$FAKE/running"
    echo "[    1.0] init: starting service 'apexd-bootstrap'... (start $n)" >> "$FAKE/kmsg"
    if [ $((n % 2)) = 0 ]; then
        sleep 2
        echo "[    3.0] apexd-bootstrap: Could not create loop device for /system/apex/com.android.runtime.apex: Failed to open /sys/block/loop49/queue/read_ahead_kb: Read-only file system" >> "$FAKE/kmsg"
        echo "[    3.1] init: Got shutdown_command 'reboot,bootloader,bootstrap-apexd-failed'" >> "$FAKE/kmsg"
        rm -f "$FAKE/running"
        exit 1
    fi
    ( sleep 5; [ -f "$FAKE/running" ] && touch "$FAKE/booted" ) &
    while [ -f "$FAKE/running" ]; do sleep 1; done
    exit 0 ;;
"prop get")
    [ -f "$FAKE/booted" ] && echo 1
    exit 0 ;;
esac
EOF
chmod +x "$T"/bin/*
export FAKE="$T/fake"
: > "$FAKE/kmsg"
( while :; do echo "[    0.0] [wlan] other kernel lines $(date +%s%N)" >> "$FAKE/kmsg"; sleep 0.2; done ) &
noise=$!
PATH="$T/bin:$PATH" ROUNDS=4 LOAD=1 sh "$T/round.sh"
rc=$?
d=$(ls -d "$T"/home/apexd-start-* | tail -1)
echo "--- exit $rc; files: $(ls "$d" | tr '\n' ' ')"
echo "--- kmsg.txt"
cat "$d/kmsg.txt"
left=$(pgrep -fc "sh -c while :; do :; done" || true)
echo "--- busy loops left: $left"
summary=$(grep -c "4 starts: booted 2, apexd-bootstrap gave up or the container died 2, not booted within 120 s 0" "$d/round.log")
[ "$summary" = 1 ] && [ "$rc" != 0 ] && [ "$left" = 0 ] && [ ! -e "$d/kmsg-raw.txt" ] &&
    [ "$(grep -c bootstrap-apexd-failed "$d/kmsg.txt")" = 2 ] && [ "$(grep -c '^---- start ' "$d/kmsg.txt")" = 4 ] &&
    echo "SELFTEST ok" || { echo "SELFTEST FAILED"; exit 1; }
