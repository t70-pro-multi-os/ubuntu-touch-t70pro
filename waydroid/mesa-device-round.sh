#!/bin/sh
# One Waydroid round on the T70 started with panfrost (Mesa, KMS), everything
# in one go, with the user's OK:
#   sudo systemd-run --unit=t70-waydroid-mesa-round --collect \
#       sh /home/phablet/mesa-device-round.sh
# (systemd-run: the round stops the Waydroid session, and must outlive the
# shell it was started from.) Results land in /home/phablet/mesa-round-<time>/,
# one directory per graphics mode tried.
#
# Needs waydroid 1.6.3-0ubports1+t70pro21 or later (graphics modes) and both
# vendor images installed before (sudo waydroid upgrade, with the two images
# of waydroid/build-images.sh in the channel: /var/lib/waydroid/images/mesa
# then holds the Mesa one). The round itself installs nothing and uses no
# network, unless VIDEO=1 is set: then it also plays 45 s of a YouTube video
# (some tens of MB, on whatever connection the tablet has), with Android's
# media volume turned down to 1 first.
#
# 1. The mode "auto" takes on this boot: "mesa" when the host's MediaTek
#    allocator runs (Mesa draws, buffers from that allocator, the host's HALs
#    kept), else "mesa-gbm" (minigbm, no host HALs). Starts the session,
#    waits up to BOOT_SECONDS (default 150) for Android to finish booting,
#    opens Settings (and the video with VIDEO=1), and collects logs.
# 2. Only if that was "mesa" and Android did not boot, or a kind of buffer
#    did not reach Lomiri: "mesa-gbm", the same steps. That tells a broken
#    host allocator, or a broken import of its buffers, from a broken Mesa.
# 3. Always puts [waydroid] graphics back to what it was and stops the
#    session.
# Changes nothing else: waydroid.cfg's graphics key and the session only. No
# flashing, no partitions, no settings; with kbase loaded it refuses to run.
set -u
boot_seconds="${BOOT_SECONDS:-150}"
video="${VIDEO:-0}"
cfg=/var/lib/waydroid/waydroid.cfg
top="/home/phablet/mesa-round-$(date +%Y%m%d-%H%M%S)"
mkdir -p "$top"
exec > "$top/round.log" 2>&1
log() { echo "== $(date +%T) $*"; }
w() { timeout 30 waydroid shell -- "$@" 2>&1; }
as_phablet() { su phablet -c "XDG_RUNTIME_DIR=/run/user/32011 WAYLAND_DISPLAY=wayland-0 $*"; }

graphics_was=$(sed -n 's/^graphics *= *//p' "$cfg" | head -1)
set_graphics() {
    if grep -q '^graphics *=' "$cfg"; then
        sed -i "s/^graphics *=.*/graphics = $1/" "$cfg"
    else
        sed -i "/^\[waydroid\]/a graphics = $1" "$cfg"
    fi
}
stop_session() {
    as_phablet "waydroid session stop" > /dev/null 2>&1
    systemctl stop waydroid-container > /dev/null 2>&1
}
finish() {
    log "putting graphics back to '${graphics_was:-auto}' and stopping the session"
    stop_session
    set_graphics "${graphics_was:-auto}"
    chown -R phablet:phablet "$top"
    log "done; results in $top"
}
trap finish EXIT

log "host"
{
    uname -r
    cat /run/t70pro/gfx-mode /etc/writable/t70pro/gpu 2>&1
    ls -l /dev/mali0 /dev/dri/ 2>&1
    for n in /sys/class/drm/renderD*/device/uevent; do echo "$n: $(grep DRIVER "$n")"; done
    dpkg-query -W -f '${Package} ${Version}\n' waydroid 'libmirserver*' 'qtmir-*' libgl1-mesa-dri 2>&1
    grep -E "^(vendor_type|graphics|images_path|system_datetime|vendor_datetime|vendor_mesa_datetime)" "$cfg"
    ls -l /var/lib/waydroid/images /var/lib/waydroid/images/mesa 2>&1
    # What auto goes by between mesa and mesa-gbm: whether the host Android's
    # MediaTek allocator runs, which without kbase needs ged_ge for /proc/ged.
    echo "-- GPU modules and /proc/ged"
    lsmod | grep -E '^(ged|ged_ge|panfrost|mali_kbase) '
    ls -ld /proc/ged 2>&1
    echo "-- the host Android's allocator"
    lxc-attach -n android -- /system/bin/getprop 2>&1 | grep -iE 'init\.svc\.[^]]*(allocator|gralloc|ged)'
    lxc-attach -n android -- /system/bin/ps -A 2>&1 | grep -iE 'allocator|gralloc|gpud|ged'
} > "$top/host.txt" 2>&1
if [ -e /dev/mali0 ]; then
    log "kbase is loaded (/dev/mali0): this round is for a start with panfrost; nothing done"
    exit 1
fi

# round <mode>: 0 when Android booted and every kind of buffer went to Lomiri
round() {
    mode=$1
    out="$top/$mode"
    mkdir -p "$out"
    log "$mode: starting"
    stop_session
    set_graphics "$mode"
    # offline: only the LXC configuration and the properties for this mode
    waydroid upgrade -o > "$out/upgrade.txt" 2>&1
    waydroid status > "$out/status-before.txt" 2>&1
    as_phablet "waydroid session start" > "$out/session.txt" 2>&1 &
    booted=no
    for i in $(seq 1 $((boot_seconds / 3))); do
        [ "$(w getprop sys.boot_completed | tr -d '\r')" = 1 ] && { booted=yes; break; }
        sleep 3
    done
    log "$mode: boot completed: $booted"
    waydroid status > "$out/status.txt" 2>&1
    if [ "$booted" = yes ]; then
        as_phablet "waydroid app launch com.android.settings" > /dev/null 2>&1
        sleep 15
        w dumpsys SurfaceFlinger > "$out/surfaceflinger-settings.txt"
        if [ "$video" = 1 ] && w pm path com.google.android.youtube | grep -q package:; then
            log "$mode: a video in YouTube for 45 s, media volume 1"
            w cmd media_session volume --stream 3 --set 1 > /dev/null
            w am start -a android.intent.action.VIEW -d "https://www.youtube.com/watch?v=aqz-KE-bpKQ" \
                com.google.android.youtube > /dev/null
            sleep 45
            w dumpsys SurfaceFlinger > "$out/surfaceflinger-video.txt"
            w dumpsys media.resource_manager > "$out/resource-manager.txt"
            w dumpsys media.player > "$out/media-player.txt"
        fi
    fi
    w getprop > "$out/getprop.txt"
    w logcat -d -b all > "$out/logcat.txt"
    # what each part said: Mesa's gralloc import, the allocator, the composer
    grep -iE "gralloc buffer|hwcomposer|MESA|mesa|EGL|panfrost|panvk|IMapper|u_gralloc|allocator|vulkan|waydroid-init|FATAL|tombstone" \
        "$out/logcat.txt" | tail -400 > "$out/summary-android.txt"
    w dumpsys SurfaceFlinger --latency > "$out/latency.txt" 2>&1
    w ls -l /data/tombstones > "$out/tombstones.txt" 2>&1
    cp /var/lib/waydroid/waydroid.log "$out/" 2>/dev/null
    cp /var/lib/waydroid/waydroid_base.prop /var/lib/waydroid/lxc/waydroid/config_nodes "$out/" 2>/dev/null
    lxc-attach -n android -- /system/bin/logcat -d -b all > "$out/host-android-logcat.txt" 2>&1
    grep -iE "allocator|gralloc|ged|mali|c2|codec" "$out/host-android-logcat.txt" | tail -300 > "$out/summary-host-android.txt"
    journalctl -b --no-pager -t lomiri > "$out/journal-lomiri.txt" 2>&1
    dmesg | tail -300 > "$out/dmesg.txt"
    # Ended connections: the hwcomposer logs why (a protocol error and its
    # object, or the socket's error); Lomiri logs the client it dropped and
    # the buffers it skipped because an import found no memory.
    grep -E "connection ended" "$out/logcat.txt" > "$out/summary-connection-ends.txt"
    log "$mode: composer connections ended: $(wc -l < "$out/summary-connection-ends.txt"), clients Lomiri dropped: $(grep -c 'error in client communication' "$out/journal-lomiri.txt"), imports Lomiri skipped: $(grep -c 'a buffer did not import' "$out/journal-lomiri.txt")"
    # Booted, and no buffer the hwcomposer could not hand to Lomiri (a
    # modifier Lomiri's Mesa does not take leaves the windows empty)
    refused=$(grep -cE "gralloc buffer (is not a format the compositor takes|has no dma-buf description)" "$out/logcat.txt")
    log "$mode: kinds of buffers refused: $refused"
    grep -E "gralloc buffer " "$out/logcat.txt" > "$out/summary-buffers.txt"
    [ "$booted" = yes ] && [ "$refused" = 0 ]
}

set_graphics auto
first=$(waydroid status 2>/dev/null | sed -n 's/^Graphics:[[:space:]]*//p' | head -1)
log "auto takes: ${first:-nothing (waydroid status has no Graphics line: an older waydroid?)}"
case "$first" in
    mesa|mesa-gbm) ;;
    *) log "not a Mesa mode: nothing done"; exit 1 ;;
esac
if round "$first"; then
    log "$first: Android booted and its buffers went to Lomiri"
elif [ "$first" = mesa ]; then
    log "mesa did not come up: trying mesa-gbm"
    if round mesa-gbm; then
        log "mesa-gbm: Android booted (the host allocator, or the import of its buffers, is what failed with mesa)"
    else
        log "mesa-gbm did not come up either"
    fi
else
    log "mesa-gbm did not come up"
fi
