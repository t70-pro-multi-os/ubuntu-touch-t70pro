#!/bin/sh
# One Widevine L1 device round, everything in one go, with the user's OK:
#   sudo systemd-run --unit=t70-l1-round --collect \
#       sh /home/phablet/l1-device-round.sh [TITLE_URL]
# (systemd-run: the script restarts the session, which would kill a shell
# started from it.) Results land in /home/phablet/l1-round-<time>/.
#
# 1. turns the overlay path on: the system compositor's switch file (LSC
#    HWC2 overlays, Lomiri's client buffer pass-through, Mir 1 viewporter
#    and subsurface stacking) and persist.waydroid.protected_overlay; and
#    Widevine's own level: persist.waydroid.widevine_l1, without which the
#    image's libmediadrm selects L3 for every plugin and nothing protected
#    is ever decoded (the round would then test L3);
# 2. restarts the session so that each part reads its switch, opens
#    Netflix (TITLE_URL: a watch link to play, else the app's home for the
#    user to start the test title) and waits PLAY_SECONDS (default 120);
# 3. collects, about 60 s into playback: versions, switches, LSC/Lomiri
#    logs, the vendor composer's layers (DEVICE or CLIENT), Waydroid's DRM
#    level, secure codec and the video layer's gralloc usage, Waydroid's
#    hwcomposer log, and a frame from mirscreencast (protected video shows
#    black there by design: it is composed by the display, not by GL);
# 4. always turns the switches off again and restarts the session.
# It also reads, for the panfrost configuration's design, what this round
# alone can show: the format the Codec2 decoder writes (its log in the
# host's Android) and the kernel's lines of the secure display path; and,
# in a second pass after everything about L1 itself is saved, what
# MediaTek's mapper says about the secure decoder's buffers
# (persist.waydroid.log_buffer_formats, the hwcomposer's "gralloc buffer"
# lines; needs the vendor image with the gralloc-dmabuf patch). The second
# pass restarts the Waydroid session and plays the title again: with
# TITLE_URL by itself, else start it once more when the log says so.
# Reads and switch files only: no flashing, no partitions, no settings.
set -u
title_url="${1:-}"
play_seconds="${PLAY_SECONDS:-120}"
toggle=/var/lib/lomiri-system-compositor/hwc2-device-composition
out="/home/phablet/l1-round-$(date +%Y%m%d-%H%M%S)"
mkdir -p "$out"
exec > "$out/round.log" 2>&1
log() { echo "== $(date +%T) $*"; }
w() { waydroid shell -- "$@" 2>&1; }
as_phablet() { su phablet -c "XDG_RUNTIME_DIR=/run/user/32011 $*"; }

finish() {
    log "switching the overlay path off again"
    rm -f "$toggle"
    w setprop persist.waydroid.protected_overlay false
    w setprop persist.waydroid.widevine_l1 false
    w setprop persist.waydroid.log_buffer_formats false
    as_phablet "waydroid session stop" >/dev/null 2>&1
    systemctl restart lightdm
    chown -R phablet:phablet "$out"
    log "done; results in $out"
}
trap finish EXIT

log "versions"
dpkg-query -W -f '${Package} ${Version}\n' \
    mir1-platform-graphics-android2-16 libmir1server1 'libmirserver*' 'mir-platform-graphics-wayland*' \
    'qtmir-*' libhybris libhybris-common1 waydroid 2>&1 > "$out/versions.txt"

log "switches on"
mkdir -p "$(dirname "$toggle")"
touch "$toggle"
w setprop persist.waydroid.protected_overlay true
w setprop persist.waydroid.widevine_l1 true
w getprop persist.waydroid.protected_overlay
w getprop persist.waydroid.widevine_l1
as_phablet "waydroid session stop" >/dev/null 2>&1

log "restarting the session"
systemctl restart lightdm
# the user unlocks if the lock screen comes up
for i in $(seq 1 90); do pgrep -x lomiri > /dev/null && break; sleep 2; done
sleep 20
log "lomiri: $(pgrep -x lomiri || echo not running)"

log "opening Netflix"
if [ -n "$title_url" ]; then
    as_phablet "waydroid app intent android.intent.action.VIEW '$title_url'" ||
        w am start -a android.intent.action.VIEW -d "$title_url" com.netflix.mediaclient
else
    as_phablet "waydroid app launch com.netflix.mediaclient"
fi
log "waiting 60 s for playback (start the test title now if it did not start)"
sleep 60

log "collecting during playback"
GLIBC_TUNABLES=glibc.rtld.optional_static_tls=16384 \
    timeout 20 mirscreencast -m /run/mir_socket -n 1 -f "$out/frame.rgba" > "$out/mirscreencast.txt" 2>&1
# the vendor composer: which layers are DEVICE (overlay planes) and which CLIENT
lxc-attach -n android -- /system/bin/dumpsys -l 2>/dev/null | grep -i composer > "$out/composer-services.txt"
for s in $(cat "$out/composer-services.txt"); do
    lxc-attach -n android -- /system/bin/dumpsys "$s" > "$out/composer-$(echo "$s" | tr '/' '_').txt" 2>&1
done
w dumpsys SurfaceFlinger > "$out/waydroid-surfaceflinger.txt"
w dumpsys media.resource_manager > "$out/waydroid-resource-manager.txt"
w dumpsys media.drm > "$out/waydroid-media-drm.txt"
w logcat -d > "$out/waydroid-logcat.txt"
# The host's Android: the Codec2 decoder's output format and colour
# conversion, the composer's handling of the secure layer
lxc-attach -n android -- /system/bin/logcat -d -b main -b system > "$out/host-android-logcat.txt" 2>&1
grep -iE "secureMode|useFmt|outAfbc|CC output|colorConvertPixelFormat|#SVP|AsyncBliter|secure" \
    "$out/host-android-logcat.txt" | tail -300 > "$out/summary-host-codec.txt"
# The kernel's secure display path
dmesg | grep -iE "svp|sec_on|sec_hnd|mtee|disp_sec|iommu_sec" | tail -200 > "$out/dmesg-secure.txt"
ls -l /dev/dma_heap/ > "$out/dma-heaps.txt" 2>&1
sh "$(dirname "$0")/check-protected-video.sh" > "$out/check-protected-video.txt" 2>&1
journalctl -b --no-pager -t lomiri -t lomiri-system-compositor > "$out/journal-lomiri.txt" 2>&1
cp /var/log/lightdm/*.log "$out/" 2>/dev/null
grep -rhiE "HWC2 device composition|HWC2 compat layer|overlay planes|pass-through|passed-through|wp_viewport|failed" \
    "$out"/*.log "$out/journal-lomiri.txt" > "$out/summary-compositor.txt" 2>/dev/null

log "letting it play to $play_seconds s"
sleep $((play_seconds > 80 ? play_seconds - 80 : 0))
w logcat -d > "$out/waydroid-logcat-end.txt"

# Second pass, with L1's own results saved above: the hwcomposer asks the
# mapper about each kind of buffer (format, modifier, planes, exporting
# heap). It runs last: a fault in that path must not cost L1's own results.
log "second pass: buffer formats (persist.waydroid.log_buffer_formats)"
w setprop persist.waydroid.log_buffer_formats true
as_phablet "waydroid session stop" >/dev/null 2>&1
sleep 3
as_phablet "waydroid session start" >/dev/null 2>&1 &
for i in $(seq 1 50); do
    [ "$(w getprop sys.boot_completed | tr -d '\r')" = 1 ] && break
    sleep 3
done
if [ -n "$title_url" ]; then
    as_phablet "waydroid app intent android.intent.action.VIEW '$title_url'" ||
        w am start -a android.intent.action.VIEW -d "$title_url" com.netflix.mediaclient
else
    as_phablet "waydroid app launch com.netflix.mediaclient"
fi
log "waiting 60 s for playback (start the test title once more if it did not start)"
sleep 60
w logcat -d > "$out/waydroid-logcat-buffers.txt"
grep -E "gralloc buffer " "$out/waydroid-logcat-buffers.txt" > "$out/buffers.txt"
w ls -l /data/tombstones > "$out/tombstones.txt" 2>&1
log "kinds of buffers logged: $(wc -l < "$out/buffers.txt")"
