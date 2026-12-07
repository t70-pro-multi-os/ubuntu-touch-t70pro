#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# Run with sudo while an already running Waydroid app plays a local clear clip.
# Reads Waydroid and Android service state. Prints no raw dumps or application IDs.
set -u
export LC_ALL=C

fail() {
    printf '%s\n' "$1" >&2
    exit 1
}

[ "$#" -eq 0 ] || { printf '%s\n' "sudo sh $0" >&2; exit 2; }
status=$(timeout 15 waydroid status 2> /dev/null) ||
    fail "Waydroid 상태를 읽지 못했습니다."
status_field() {
    printf '%s\n' "$status" | awk -v field="$1:" '$1 == field { sub(/\r$/, "", $2); print $2 }'
}
[ "$(status_field Session)" = RUNNING ] && [ "$(status_field Container)" = RUNNING ] ||
    fail "실행 중인 Waydroid 세션과 컨테이너가 필요합니다."
[ "$(status_field Graphics)" = mesa ] ||
    fail "MediaTek 할당기와 코덱을 연결하는 메사 모드가 필요합니다."

sf=$(timeout 15 waydroid shell -- dumpsys SurfaceFlinger 2> /dev/null) ||
    fail "SurfaceFlinger 상태를 읽지 못했습니다. 관리자 권한으로 실행해 주세요."
renderer=$(printf '%s\n' "$sf" | awk -F ', *' '/^[[:space:]]*GLES:/ { print $2; exit }')
case "$(printf '%s' "$renderer" | tr '[:upper:]' '[:lower:]')" in
    *mali-g57*panfrost*|*panfrost*mali-g57*) ;;
    *) fail "SurfaceFlinger에서 Mali-G57 Panfrost 렌더러를 찾지 못했습니다." ;;
esac
printf '메사 GLES 렌더러 %s\n' "$renderer"

resources=$(timeout 15 waydroid shell -- dumpsys media.resource_manager 2> /dev/null) ||
    fail "Android 미디어 리소스 상태를 읽지 못했습니다."
# AOSP lists current clients under Processes and historical events separately.
# Match a decoder name and positive hardware resource in the same client.
decoders=$(printf '%s\n' "$resources" | awk '
    { sub(/\r$/, "") }
    /^[[:space:]]*Processes:[[:space:]]*$/ { in_processes = 1; next }
    /^[[:space:]]*(Process Pid override:|Events logs)/ { exit }
    !in_processes { next }
    $1 == "Pid:" || $1 == "Client:" { name = ""; resources = 0; next }
    $1 == "Name:" { name = $2; resources = 0; next }
    $1 == "Resources:" { resources = 1; next }
    resources && name ~ /^c2\.mtk\.[[:alnum:]_.-]+\.decoder$/ &&
        $1 ~ /^non-secure-codec\/hw-video-codec:\[[^]]*\]:[0-9]+$/ {
        count = $1
        sub(/^.*:/, "", count)
        if (count > 0 && !seen[name]++) print name
    }
')
[ -n "$decoders" ] ||
    fail "현재 할당된 MediaTek 일반 영상 디코더를 찾지 못했습니다."
printf '%s\n' "$decoders" | while IFS= read -r codec; do
    printf '일반 영상용 하드웨어 디코더 %s\n' "$codec"
done
printf '%s\n' '영상이 화면에 계속 표시되는지는 패널에서 확인해 주세요.'
