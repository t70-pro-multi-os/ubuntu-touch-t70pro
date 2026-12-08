#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
set -euo pipefail

capture_netflix_levels() {
    set -euo pipefail
    guest() {
        timeout 15 lxc-attach -P /var/lib/waydroid/lxc -n waydroid -- "$@"
    }
    guest_clock() {
        guest /system/bin/date '+%s.%3N %Y-%m-%d %H:%M:%S.%3N %z' | tr -d '\r'
    }

    if [[ $(timeout 5 lxc-info -P /var/lib/waydroid/lxc -n waydroid -sH) != RUNNING ]]; then
        printf '%s\n' '태블릿에서 Waydroid를 먼저 열어 주세요.' >&2
        return 1
    fi
    local filter=$1 user_id package_line uid start end since property value
    user_id=$(guest /system/bin/am get-current-user | tr -d '\r')
    [[ $user_id =~ ^[0-9]+$ ]] || return 1
    package_line=$(guest /system/bin/cmd package list packages -U --user "$user_id" com.netflix.mediaclient | tr -d '\r')
    if [[ ! $package_line =~ ^package:com\.netflix\.mediaclient[[:space:]]uid:([1-9][0-9]{0,9})$ ]]; then
        printf '%s\n' '현재 Waydroid 사용자에서 Netflix UID를 확인하지 못했습니다.' >&2
        return 1
    fi
    uid=${BASH_REMATCH[1]}

    for property in ro.build.tags ro.waydroid.protected_display_ready \
        persist.waydroid.widevine_l1 persist.waydroid.protected_overlay; do
        value=$(guest /system/bin/getprop "$property" | tr -d '\r')
        printf '%s=%s\n' "$property" "${value:-<unset>}"
    done
    guest /system/bin/sha256sum /system/lib64/libmediadrm.so | tr -d '\r'

    printf '%s\n' 'Netflix 앱을 새로 열기 전에 여기서 Enter를 누르세요.'
    read -r -t 90 || return 1
    start=$(guest_clock)
    printf '%s\n' 'Netflix를 열어 재생을 시작하세요. 재생 결과가 나온 뒤 여기서 Enter를 누르세요.'
    read -r -t 90 || return 1
    end=$(guest_clock)
    [[ $start =~ ^[0-9]{10}\.[0-9]{3}[[:space:]] ]] || return 1
    since=${start%%.*}
    {
        guest /system/bin/cmd package list packages -U --user "$user_id" --uid "$uid" || exit 1
        guest /system/bin/dumpsys media.metrics --prefix mediadrm. --since "$since" || exit 1
    } | python3 -c "$(printf %s "$filter" | base64 -d)" "$start" "$end"
}

if [[ ${BASH_SOURCE[0]} == "$0" ]]; then
    here=$(cd -- "$(dirname -- "$0")" && pwd -P)
    filter=$(base64 < "$here/filter-netflix-drm.py" | tr -d '\r\n')
    if [[ $# -eq 1 && $1 == --local ]]; then
        if [[ $(id -u) != 0 ]]; then
            printf '%s\n' '태블릿에서 sudo로 실행해 주세요.' >&2
            exit 2
        fi
        capture_netflix_levels "$filter"
        exit
    fi
    if [[ $# -ne 2 ]]; then
        printf '%s\n' '사용법: capture-netflix-widevine.sh --local | --ssh HOST | --usb ADB_SERIAL' >&2
        exit 2
    fi

    payload=$({
        declare -f capture_netflix_levels
        printf '\ncapture_netflix_levels %s\n' "$filter"
    } | base64 | tr -d '\r\n')
    command="sudo bash -c \"\$(printf %s '$payload' | base64 -d)\""
    if [[ $1 == --usb && $2 =~ ^[A-Za-z0-9._:-]+$ ]]; then
        product=$(adb -s "$2" shell getprop ro.product.device | tr -d '\r' | tr '[:upper:]' '[:lower:]')
        if [[ $product != t70pro ]]; then
            printf '%s\n' '지정한 ADB 장치는 T70 Pro가 아닙니다.' >&2
            exit 2
        fi
        exec adb -s "$2" shell -tt "$command"
    elif [[ $1 == --ssh && $2 =~ ^[A-Za-z0-9][A-Za-z0-9._:%-]*$ ]]; then
        exec ssh -t -o ConnectTimeout=8 -o StrictHostKeyChecking=yes "phablet@$2" "$command"
    fi
    printf '%s\n' '지원하는 연결 방식과 대상 주소를 입력해 주세요.' >&2
    exit 2
fi
