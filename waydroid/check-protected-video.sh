#!/bin/sh
# Run before and during playback of the same protected stream.
#   sudo sh check-protected-video.sh > protected-video.txt 2>&1
# Reads properties, service state, DRM counters and filtered logs. Leaves
# settings and mounts alone and does not capture video.
#
# Compare the active Widevine session (HW_SECURE_ALL), secure decoder and
# protected layer with the host display state. Maximum DRM capability alone
# does not establish a session's level. An increase in completed secure
# frames during playback is stronger evidence than a nonzero boot counter.

w() { timeout 15 waydroid shell -- "$@"; }

property() {
    key=$1
    shift
    value=$("$@" "$key" 2>/dev/null) || value=
    value=$(printf '%s' "$value" | tr -d '\r')
    printf '%s=%s\n' "$key" "${value:-unavailable}"
}

build_id() {
    # On ARM64 these are little-endian ELF notes with a GNU SHA-1 descriptor.
    note=$(od -An -v -tx1 "$1" 2>/dev/null) || return 1
    note=$(printf '%s' "$note" | tr -d '[:space:]')
    header=040000001400000003000000474e5500
    id=${note#"$header"}
    [ "$id" != "$note" ] && [ "${#id}" -eq 40 ] || return 1
    printf '%s\n' "$id"
}

display_module_build_ids() {
    for module in mediatek_drm_v1 mtk_disp_sec; do
        path=/sys/module/$module
        if [ ! -d "$path" ]; then
            printf '%s: no live module in sysfs\n' "$module"
            continue
        fi
        id=$(build_id "$path/notes/.note.gnu.build-id") || id=unavailable
        printf '%s: live build ID %s\n' "$module" "$id"
    done
}

drm_state() {
    readable=0
    for state in /sys/kernel/debug/dri/[0-9]*/state; do
        [ -r "$state" ] || continue
        readable=1
        awk '
            /^(plane|crtc)\[/ { object = $0 }
            /^[[:space:]]*(generic-kms=|secure-mode=|secure-imports:|secure-switches:|secure-frames:|secure-fb=|layer-secure=)/ {
                if (!found++) print FILENAME
                if (object != shown) { print object; shown = object }
                print
            }
            END { if (!found) print FILENAME ": no MediaTek secure counters" }
        ' "$state"
    done
    if [ "$readable" -eq 0 ]; then
        echo "DRM state unavailable (debugfs is inaccessible)"
    fi
}

echo "== 0. graphics mode and host display"
printf 'Host observation time: %s\n' "$(date -Is)"
printf 'Host boot ID: %s\n' "$(cat /proc/sys/kernel/random/boot_id 2>/dev/null || echo unavailable)"
mode=$(/usr/libexec/t70pro/gfx-mode 2>/dev/null)
printf 'Host graphics: %s\n' "${mode:-unknown}"
timeout 15 waydroid status 2>/dev/null | grep -E '^(Session|Container|Graphics):' ||
    echo "Waydroid status unavailable"
case "$mode" in
    hwc)
        if [ -e /var/lib/lomiri-system-compositor/hwc2-device-composition ]; then
            echo "HWC2 device composition switch: on"
        else
            echo "HWC2 device composition switch: off"
        fi
        ;;
    kms)
        display_module_build_ids
        if [ -r /run/t70pro/kms-planes.env ]; then
            grep -E '^(MIR_SERVER_PLATFORM_DISPLAY_LIBS|MIR_CLIENT_BUFFER_PASSTHROUGH|MIR_PROTECTED_BUFFER_CONVERTER)=' \
                /run/t70pro/kms-planes.env
        else
            echo "KMS plane environment unavailable (/run/t70pro/kms-planes.env)"
        fi
        if [ -x /usr/libexec/t70pro/kms-planes ]; then
            /usr/libexec/t70pro/kms-planes check && echo "Installed Mir atomic-KMS underlay: available"
            if /usr/libexec/t70pro/kms-planes blitter-ready; then
                echo "Protected blitter capability: available"
            else
                echo "Protected blitter capability: unavailable"
            fi
        else
            echo "Installed Mir atomic-KMS underlay: check unavailable"
        fi
        timeout 15 systemctl show --property=ActiveState --property=SubState --property=Result \
            t70pro-kms-planes.service 2>/dev/null || echo "KMS plane systemd unit state unavailable"
        property init.svc.securevideoblitd getprop
        grep -E '^(ged_ge|ged|panfrost) ' /proc/modules | cut -d ' ' -f 1
        ;;
esac
property init.svc.vendor.gralloc-v2 getprop
drm_state

echo "== 1. guest protected playback switches and graphics"
property ro.waydroid.protected_display_ready w getprop
property persist.waydroid.widevine_l1 w getprop
property persist.waydroid.protected_overlay w getprop
property ro.hardware.egl w getprop
property ro.hardware.gralloc w getprop

echo "== 2. DRM plugins and security level"
w dumpsys media.drm | grep -iE "plugin|securityLevel|security level|HW_SECURE|SW_SECURE|widevine|clearkey|open sessions|mSecurityLevel" | head -40
w dumpsys android.hardware.drm.IDrmFactory/widevine 2>/dev/null | grep -iE "level|version|plugin" | head -20

echo "== 3. codecs in use (secure decoder = secure-codec)"
w dumpsys media.resource_manager | grep -iE "secure|codec|type" | head -40
w dumpsys media.player | grep -iE "secure|c2\.|omx\.|decoder" | head -30

echo "== 4. layers: protected buffers and composition"
# GraphicBufferAllocator list: usage column; 0x4000 set = protected
w dumpsys SurfaceFlinger | grep -iE "GraphicBufferAllocator|usage|protected|secure" | head -60
w dumpsys SurfaceFlinger | grep -iE "Composition|DEVICE|CLIENT|SurfaceView|BLAST" | head -40

echo "== 5. Waydroid hwcomposer"
w logcat -d -b main -b system | grep -iE "hwcomposer|protected|wlegl|linux-dmabuf" | tail -40

echo "== 6. Lomiri and the system compositor"
compositor='Client buffer pass-through|passed-through|overlay planes|HWC2 device composition|acquire_imported_native_buffer|wp_viewport|atomic-kms|plane below|protected buffer|secure.video.blit'
journalctl -b --no-pager 2>/dev/null | grep -iE "$compositor" | tail -20
grep -rhiE "$compositor" /var/log/lightdm/ 2>/dev/null | tail -20
