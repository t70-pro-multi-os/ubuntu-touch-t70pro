#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# Exercise the read-only collector using the AOSP service dump layout.
set -eu
trial=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)/mesa-trial-check.sh
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
export PATH="$work:$PATH" T70_TRIAL_CALLS="$work/calls"

cat > "$work/timeout" <<'EOF'
#!/bin/sh
[ "$1" = 15 ] || exit 2
shift
exec "$@"
EOF

cat > "$work/waydroid" <<'EOF'
#!/bin/sh
printf '%s\n' "$*" >> "$T70_TRIAL_CALLS"

case "$*" in
    status)
        case "$T70_TRIAL_CASE" in
            stopped) printf 'Session:\tSTOPPED\nContainer:\tSTOPPED\nGraphics:\tmesa\n'; exit ;;
            gbm) mode=mesa-gbm ;;
            host) mode=host ;;
            *) mode=mesa ;;
        esac
        printf 'Session:\tRUNNING\r\nContainer:\tRUNNING\r\nGraphics:\t%s\r\n' "$mode" ;;
    'shell -- dumpsys SurfaceFlinger')
        case "$T70_TRIAL_CASE" in
            denied) exit 1 ;;
            software) renderer='llvmpipe (LLVM 20.0.0)' ;;
            blob) renderer='Mali-G57 MC4' ;;
            *) renderer='Mali-G57 MC4 (Panfrost)' ;;
        esac
        printf '  GLES: Mesa, %s, OpenGL ES 3.1\n' "$renderer"
        printf '%s\n' 'private app marker' ;;
    'shell -- dumpsys media.resource_manager')
        printf '%s\n' 'ResourceManagerService: 0x5555' '  Processes:' '    Pid: 123' \
            '      Client:' '        Id: 888' '        Name: c2.mtk.avc.decoder' \
            '        Resources:'
        case "$T70_TRIAL_CASE" in
            ok) printf '%s\r\n' 'non-secure-codec/hw-video-codec:[]:1' ;;
            protected) printf '%s\n' 'secure-codec/hw-video-codec:[]:1' ;;
            zero) printf '%s\n' 'non-secure-codec/hw-video-codec:[]:0' ;;
        esac
        printf '%s\n' '      Client:' '        Id: 889' '        Name: c2.android.avc.decoder' \
            '        Resources:' 'non-secure-codec/sw-video-codec:[]:1'
        if [ "$T70_TRIAL_CASE" = mismatched ]; then
            printf '%s\n' '      Client:' '        Id: 890' '        Name: c2.other.avc.decoder' \
                '        Resources:' 'non-secure-codec/hw-video-codec:[]:1'
        fi
        printf '%s\n' '  Process Pid override:' '  Events logs (most recent at top):' \
            '    c2.mtk.vp9.decoder non-secure-codec/hw-video-codec:[]:1' ;;
    *) exit 2 ;;
esac
EOF
chmod +x "$work/timeout" "$work/waydroid"

run_case() {
    : > "$T70_TRIAL_CALLS"
    result=0
    T70_TRIAL_CASE=$1 sh "$trial" > "$work/out" 2>&1 || result=$?
    if [ "$result" -ne "$2" ]; then
        printf 'Trial %s returned %s, expected %s\n' "$1" "$result" "$2" >&2
        cat "$work/out" >&2
        exit 1
    fi
    [ "$(wc -l < "$T70_TRIAL_CALLS")" -eq "$3" ]
}

run_case ok 0 3
grep -Fqx '메사 GLES 렌더러 Mali-G57 MC4 (Panfrost)' "$work/out"
grep -Fqx '일반 영상용 하드웨어 디코더 c2.mtk.avc.decoder' "$work/out"
if grep -qE 'private app marker|0x5555|c2\.android|c2\.mtk\.vp9' "$work/out"; then
    exit 1
fi
for early in stopped gbm host; do
    run_case "$early" 1 1
done
for renderer in denied software blob; do
    run_case "$renderer" 1 2
done
for resources in protected zero mismatched historical; do
    run_case "$resources" 1 3
    grep -Fq '현재 할당된 MediaTek 일반 영상 디코더를 찾지 못했습니다.' "$work/out"
done
printf '%s\n' 'Mesa trial collector fixtures passed.'
