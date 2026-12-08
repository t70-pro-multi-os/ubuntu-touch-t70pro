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
# 4. restores the previous switches and restarts the session.
# It also reads, for the panfrost configuration's design, what this round
# alone can show: the format the Codec2 decoder writes (its log in the
# host's Android) and the kernel's lines of the secure display path; and,
# in a second pass after everything about L1 itself is saved, what
# MediaTek's mapper says about the secure decoder's buffers
# (persist.waydroid.log_buffer_formats, the hwcomposer's "gralloc buffer"
# lines; needs the vendor image with the gralloc-dmabuf patch). The second
# pass restarts the Waydroid session and plays the title again: with
# TITLE_URL by itself, else start it once more when the log says so.
# The round collects diagnostics and temporarily changes playback switches.
set -u
title_url="${1:-}"
play_seconds="${PLAY_SECONDS:-120}"
toggle=/var/lib/lomiri-system-compositor/hwc2-device-composition
out="/home/phablet/l1-round-$(date +%Y%m%d-%H%M%S)"
log() { echo "== $(date +%T) $*"; }
w() { waydroid shell -- "$@" 2>&1; }
as_phablet() { su phablet -c "XDG_RUNTIME_DIR=/run/user/32011 $*"; }

# Waydroid's shell does not return the guest command's exit status.
guest_property() {
    guest_command=$1
    shift
    lxc-attach -P /var/lib/waydroid/lxc -n waydroid --clear-env -- "/system/bin/$guest_command" "$@"
}

capture_property() {
    # Keep any trailing newlines in the value until it has been validated.
    line_end='
.'
    previous=$(guest_property getprop "$1" && printf '.') || return 1
    case "$previous" in
        *"$line_end") previous=${previous%"$line_end"} ;;
        *) return 1 ;;
    esac
    case "$previous" in
        ''|0|1|n|y|no|yes|off|on|false|true)
            printf '%s' "$previous"
            ;;
        *)
            printf 'Unsupported value for %s\n' "$1" >&2
            return 1
            ;;
    esac
}

overlay_property=persist.waydroid.protected_overlay
widevine_property=persist.waydroid.widevine_l1
formats_property=persist.waydroid.log_buffer_formats
if ! ready=$(guest_property getprop ro.persistent_properties.ready) ||
    [ "$ready" != true ] ||
    ! saved_overlay=$(capture_property "$overlay_property") ||
    ! saved_widevine=$(capture_property "$widevine_property") ||
    ! saved_formats=$(capture_property "$formats_property"); then
    echo "Could not capture the current Waydroid playback settings" >&2
    exit 1
fi
if [ ! -f "$toggle" ] && { [ -e "$toggle" ] || [ -L "$toggle" ]; }; then
    echo "Unexpected overlay switch file type at $toggle" >&2
    exit 1
fi

mkdir -p "$out" || exit 1
exec > "$out/round.log" 2>&1
created_toggle=false
changed_overlay=false
changed_widevine=false
changed_formats=false

restore_property() {
    # Android treats an empty value like an unset property for boolean defaults.
    guest_property setprop "$1" "$2" && return 0
    log "could not restore $1"
    return 1
}

finish() {
    status=$?
    trap - EXIT
    trap '' HUP INT TERM
    failed=0
    log "restoring the previous playback settings"
    if "$created_toggle"; then
        rm -f "$toggle" || failed=1
    fi
    if "$changed_overlay"; then
        restore_property "$overlay_property" "$saved_overlay" || failed=1
    fi
    if "$changed_widevine"; then
        restore_property "$widevine_property" "$saved_widevine" || failed=1
    fi
    if "$changed_formats"; then
        restore_property "$formats_property" "$saved_formats" || failed=1
    fi
    if "$changed_overlay"; then
        as_phablet "waydroid session stop" >/dev/null 2>&1
        systemctl restart lightdm || failed=1
    fi
    chown -R phablet:phablet "$out"
    log "done; results in $out"
    [ "$status" -ne 0 ] || status=$failed
    exit "$status"
}
trap finish EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM

log "versions"
dpkg-query -W -f '${Package} ${Version}\n' \
    mir1-platform-graphics-android2-16 libmir1server1 'libmirserver*' 'mir-platform-graphics-wayland*' \
    'qtmir-*' libhybris libhybris-common1 waydroid 2>&1 > "$out/versions.txt"

log "switches on"
if [ ! -f "$toggle" ]; then
    mkdir -p "$(dirname "$toggle")" || exit 1
    (set -C; : > "$toggle") || exit 1
    created_toggle=true
fi
changed_overlay=true
guest_property setprop "$overlay_property" true || exit 1
changed_widevine=true
guest_property setprop "$widevine_property" true || exit 1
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
changed_formats=true
guest_property setprop "$formats_property" true || exit 1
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
