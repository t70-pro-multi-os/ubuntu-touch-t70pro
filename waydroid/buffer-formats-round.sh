#!/bin/sh
# What MediaTek's mapper says about Waydroid's buffers, read off the T70 as
# it normally runs (the vendor's GPU driver, android_wlegl), with the user's
# OK:
#   sudo systemd-run --unit=t70-buffer-formats --collect \
#       sh /home/phablet/buffer-formats-round.sh
# Results land in /home/phablet/buffer-formats-<time>/.
#
# It answers, before anything is tried with panfrost, what a dma-buf
# compositor and Mesa would get from this allocator: the DRM format and
# modifier of window buffers (AFBC or not), of the decoders' output
# (HAL_PIXEL_FORMAT_NV12_BLK: tiles, and whether the mapper says so), their
# planes, and the heap each comes from.
#
# Needs a vendor image with hardware-waydroid-hwcomposer-gralloc-dmabuf.patch
# (the hwcomposer logs each kind of buffer once when
# persist.waydroid.log_buffer_formats is set).
#
# 1. sets persist.waydroid.log_buffer_formats, restarts the Waydroid session;
# 2. opens Settings; with VIDEO=1 also plays 45 s of a YouTube video (some
#    tens of MB on whatever connection the tablet has; Android's media volume
#    is turned down to 1 first), for the decoder's buffers;
# 3. collects the hwcomposer's lines and the allocator's buffer list;
# 4. always clears the property again and restarts the session.
# Changes nothing else. No network without VIDEO=1.
set -u
video="${VIDEO:-0}"
out="/home/phablet/buffer-formats-$(date +%Y%m%d-%H%M%S)"
mkdir -p "$out"
exec > "$out/round.log" 2>&1
log() { echo "== $(date +%T) $*"; }
w() { timeout 30 waydroid shell -- "$@" 2>&1; }
as_phablet() { su phablet -c "XDG_RUNTIME_DIR=/run/user/32011 WAYLAND_DISPLAY=wayland-0 $*"; }
wait_boot() {
    for i in $(seq 1 50); do
        [ "$(w getprop sys.boot_completed | tr -d '\r')" = 1 ] && return 0
        sleep 3
    done
    return 1
}
restart_session() {
    as_phablet "waydroid session stop" > /dev/null 2>&1
    as_phablet "waydroid session start" > /dev/null 2>&1 &
    wait_boot
}
finish() {
    log "clearing persist.waydroid.log_buffer_formats, restarting the session"
    w setprop persist.waydroid.log_buffer_formats false
    restart_session
    chown -R phablet:phablet "$out"
    log "done; results in $out"
}
trap finish EXIT

log "host"
{
    ls -l /dev/mali0 /dev/dri/ 2>&1
    waydroid status 2>&1
    dpkg-query -W -f '${Package} ${Version}\n' waydroid 2>&1
} > "$out/host.txt" 2>&1

log "session up"
as_phablet "waydroid session start" > /dev/null 2>&1 &
wait_boot || { log "Android did not boot"; exit 1; }
w getprop ro.vendor.build.date.utc > "$out/vendor-build-date.txt"
w setprop persist.waydroid.log_buffer_formats true
log "restarting the session with the log on"
restart_session || { log "Android did not boot again"; exit 1; }

as_phablet "waydroid app launch com.android.settings" > /dev/null 2>&1
sleep 15
if [ "$video" = 1 ] && w pm path com.google.android.youtube | grep -q package:; then
    log "a video in YouTube for 45 s, media volume 1"
    w cmd media_session volume --stream 3 --set 1 > /dev/null
    w am start -a android.intent.action.VIEW -d "https://www.youtube.com/watch?v=aqz-KE-bpKQ" \
        com.google.android.youtube > /dev/null
    sleep 45
    w dumpsys media.resource_manager > "$out/resource-manager.txt"
fi
w logcat -d -b main -b system > "$out/logcat.txt"
grep -E "gralloc buffer " "$out/logcat.txt" > "$out/buffers.txt"
w dumpsys SurfaceFlinger > "$out/surfaceflinger.txt"
log "kinds of buffers logged: $(wc -l < "$out/buffers.txt")"
