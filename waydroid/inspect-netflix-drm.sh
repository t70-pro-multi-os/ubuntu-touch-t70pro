#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
set -euo pipefail

APP=com.netflix.mediaclient

guest() {
    timeout 15 lxc-attach -P /var/lib/waydroid/lxc -n waydroid --clear-env -- "$@" | tr -d '\r'
}

summarize_logs() {
    local source=$1 start=$2 end=$3
    awk -v source="$source" -v start="$start" -v end="$end" '
        $1 ~ /^[0-9]+\.[0-9]+$/ && $1 >= start && $1 < end {
            rows++
            line = tolower($0)
            if (line ~ /notprovisionedexception|drm_not_provisioned|needs? provisioning|not provisioned/)
                evidence["provisioning_required"]++
            if (line ~ /provisioning (request )?(failed|rejected|denied)|drm_provisioning_(request_rejected|certificate|config)/)
                evidence["provisioning_failed"]++
            if (line ~ /drm_license_(policy|request_rejected)|deniedbyserverexception|licen[cs]e (request )?(rejected|denied)/)
                evidence["license_rejected"]++
            if (line ~ /drm_insufficient_output_protection|insufficient output protection|hdcp (failure|failed|insufficient)/)
                evidence["output_protection_error"]++
            if (line ~ /drm_insufficient_security|insufficient security/)
                evidence["insufficient_security"]++
            if (line ~ /drm_device_revoked|device (has been )?revoked/)
                evidence["device_revoked"]++
            if (line ~ /drm_resource_busy|resourcebusyexception/)
                evidence["drm_resources_busy"]++
            if (line ~ /oemcrypto/ && line ~ /init(ializ[a-z]*)? (failed|failure)|error initializing/)
                evidence["oemcrypto_initialization_failed"]++
            if (line ~ /no supported hal instance found|failed to make drm plugin/)
                evidence["drm_factory_error"]++
            if (line ~ /avc: *denied/ && line ~ /drm|oemcrypto|tee|secure/)
                evidence["drm_permission_denied"]++
        }
        END {
            printf "%s log_rows=%d\n", source, rows
            for (label in evidence)
                printf "%s %s events=%d\n", source, label, evidence[label]
        }
    '
}

inspect() {
    local recorded start end start_clock end_clock log_start guest_user identity uid installer version
    recorded=$(journalctl -b -t t70-netflix-widevine-summary -n 1 -o short-unix --no-pager \
        --grep='^session_opened requested=[1-6] opened=[0-5] events=[0-9]+$')
    if [[ ! $recorded =~ ^([0-9]{10})\.[0-9]+[[:space:]] ]]; then
        printf '%s\n' '이 부팅에서 앞서 기록한 Netflix 세션을 찾지 못했습니다.' >&2
        return 1
    fi
    end=$((${BASH_REMATCH[1]} + 1))
    start=$((end - 180))
    start_clock=$(guest /system/bin/date -d "@$start" '+%s.%3N %Y-%m-%d %H:%M:%S.%3N %z')
    end_clock=$(guest /system/bin/date -d "@$end" '+%s.%3N %Y-%m-%d %H:%M:%S.%3N %z')
    # Epoch input gives logcat the same instant regardless of the guest timezone.
    log_start="$start.000"
    guest_user=$(guest /system/bin/am get-current-user)
    [[ $guest_user =~ ^[0-9]+$ ]] || return 1
    identity=$(guest /system/bin/cmd package list packages -U --user "$guest_user" "$APP")
    if [[ ! $identity =~ ^package:com\.netflix\.mediaclient[[:space:]]uid:([1-9][0-9]{0,9})$ ]]; then
        printf '%s\n' '설치된 Netflix 앱의 UID를 확인하지 못했습니다.' >&2
        return 1
    fi
    uid=${BASH_REMATCH[1]}
    identity=$(guest /system/bin/cmd package list packages -U --user "$guest_user" --uid "$uid")
    if [[ $identity != "package:$APP uid:$uid" ]]; then
        printf '%s\n' 'Netflix 앱 전용 UID의 소유자를 확인하지 못했습니다.' >&2
        return 1
    fi

    installer=$(guest /system/bin/cmd package list packages -i --user "$guest_user" "$APP")
    if [[ $installer =~ ^package:com\.netflix\.mediaclient[[:space:]]+installer=com\.android\.vending$ ]]; then
        printf '%s\n' 'netflix_installer=play_store'
    else
        printf '%s\n' 'netflix_installer=other_or_unknown'
    fi
    version=$(guest /system/bin/dumpsys package "$APP" | awk '
        $1 ~ /^versionName=[A-Za-z0-9_.+-]+$/ && !seen++ {sub(/^versionName=/, "", $1); print $1}
    ')
    printf 'netflix_version=%s\n' "${version:-unknown}"
    for property in ro.build.type ro.build.tags ro.waydroid.protected_display_ready \
        persist.waydroid.widevine_l1 persist.waydroid.protected_overlay; do
        printf '%s=%s\n' "$property" "$(guest /system/bin/getprop "$property")"
    done
    guest /system/bin/sha256sum /system/lib64/libmediadrm.so
    local service=android.hardware.drm.IDrmFactory/widevine
    if [[ $(guest /system/bin/service check "$service") == "Service $service: found" ]]; then
        printf '%s\n' 'widevine_aidl_factory=registered'
    else
        printf '%s\n' 'widevine_aidl_factory=unconfirmed'
    fi

    printf 'observation_start=%s\nobservation_end=%s\n' "$start_clock" "$end_clock"
    if ! {
        printf '%s\n' "$identity"
        guest /system/bin/dumpsys media.metrics --prefix mediadrm. --since "$start"
    } | python3 "$1/filter-netflix-drm.py" "$start_clock" "$end_clock"; then
        printf '%s\n' 'netflix_drm_metrics=unavailable'
    fi
    if ! guest /system/bin/logcat --uid="$uid" -d -b main -b system -b crash \
        -v epoch -T "$log_start" | summarize_logs netflix_uid "$start" "$end"; then
        printf '%s\n' 'netflix_uid log_status=unavailable'
    fi
    if ! guest /system/bin/logcat -d -b main -b system -v epoch -T "$log_start" \
        DrmHalAidl:V DrmHalHidl:V DrmUtils:V MediaDrm-JNI:V CryptoHalAidl:V WVCdm:V WVDrmPlugin:V OEMCrypto:V '*:S' \
        | summarize_logs shared_drm "$start" "$end"; then
        printf '%s\n' 'shared_drm log_status=unavailable'
    fi
}

if [[ ${BASH_SOURCE[0]} == "$0" ]]; then
    if [[ $EUID != 0 ]]; then
        printf '%s\n' '태블릿 터미널에서 sudo로 실행해 주세요.' >&2
        exit 2
    fi
    here=$(cd -- "$(dirname -- "$0")" && pwd -P)
    inspect "$here" | tee >(logger -t t70-netflix-app-diagnostics)
fi
