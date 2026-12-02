#!/bin/bash
# Self-test of waydroid/push-ota.sh without a tablet: adb is a stand-in that
# keeps the tablet's /home/phablet in a scratch directory. A channel with
# small stand-in zips; the tablet starts with the vendor zips of an earlier
# day and their channel files.
#   waydroid/tests/push-ota-selftest.sh waydroid/push-ota.sh
set -u
script=$(realpath "${1:?path to push-ota.sh}")
T=$(mktemp -d)
trap 'rm -rf "$T"' EXIT
mkdir -p "$T/bin" "$T/tablet/home/phablet" "$T/channel/files" \
    "$T/channel/system/lineage/waydroid_arm64" "$T/channel/vendor/waydroid_arm64"
cat > "$T/bin/adb" <<'EOF'
#!/bin/bash
# devices | shell <command> | push <from> <to>, with /home/phablet under $FAKE_TABLET
case "$1" in
devices) printf 'List of devices attached\nFAKE0001\tdevice\n' ;;
shell) shift; sh -c "$(printf '%s' "$*" | sed "s#/home/phablet#$FAKE_TABLET/home/phablet#g")" ;;
push) cp "$2" "$FAKE_TABLET$3"; echo "$2: 1 file pushed" ;;
*) echo "adb stand-in: $*" >&2; exit 1 ;;
esac
EOF
chmod +x "$T/bin/adb"
export FAKE_TABLET="$T/tablet"
c="$T/channel"
echo system-new > "$c/files/x-20261202-GAPPS-waydroid_arm64-system.zip"
echo vendor-host > "$c/files/x-20261201-HALIUM_16-waydroid_arm64-vendor.zip"
echo vendor-mesa-repacked > "$c/files/x-20261201-MAINLINE-waydroid_arm64-vendor.zip"
echo '{"datetime": 3}' > "$c/system/lineage/waydroid_arm64/GAPPS.json"
echo '{"datetime": 2}' > "$c/vendor/waydroid_arm64/HALIUM_16.json"
echo '{"datetime": 2, "new": true}' > "$c/vendor/waydroid_arm64/MAINLINE.json"
d="$T/tablet/home/phablet/waydroid-ota"
mkdir -p "$d/files" "$d/vendor/waydroid_arm64" "$d/system/lineage/waydroid_arm64"
echo vendor-host > "$d/files/x-20261201-HALIUM_16-waydroid_arm64-vendor.zip"
echo vendor-mesa > "$d/files/x-20261201-MAINLINE-waydroid_arm64-vendor.zip"
echo '{"datetime": 2}' > "$d/vendor/waydroid_arm64/HALIUM_16.json"
echo '{"datetime": 2}' > "$d/vendor/waydroid_arm64/MAINLINE.json"
echo '{"datetime": 1}' > "$d/system/lineage/waydroid_arm64/GAPPS.json"
fail=0
check() { if [ "$2" = "$3" ]; then :; else echo "FAIL $1: '$2', not '$3'"; fail=1; fi; }

out=$(PATH="$T/bin:$PATH" bash "$script" "$c" system 2>&1) || { echo "$out"; echo "FAIL: system mode ended with an error"; fail=1; }
check "system: the system zip is there" "$(cat "$d/files/x-20261202-GAPPS-waydroid_arm64-system.zip" 2>/dev/null)" "system-new"
check "system: its channel file is the new one" "$(cat "$d/system/lineage/waydroid_arm64/GAPPS.json")" '{"datetime": 3}'
check "system: the Mesa vendor zip on the tablet is left alone" "$(cat "$d/files/x-20261201-MAINLINE-waydroid_arm64-vendor.zip")" "vendor-mesa"
check "system: the vendor channel files are left alone" "$(cat "$d/vendor/waydroid_arm64/MAINLINE.json")" '{"datetime": 2}'
check "system: ends with PUSH-OK" "$(tail -1 <<<"$out")" "PUSH-OK"

out=$(PATH="$T/bin:$PATH" bash "$script" "$c" system 2>&1)
check "system again: nothing is sent twice" "$(grep -c 'already there' <<<"$out")" "1"

out=$(PATH="$T/bin:$PATH" bash "$script" "$c" vendor 2>&1)
check "vendor: the host vendor zip was already there" "$(grep -c 'already there: x-20261201-HALIUM_16' <<<"$out")" "1"
check "vendor: the changed Mesa zip goes over" "$(cat "$d/files/x-20261201-MAINLINE-waydroid_arm64-vendor.zip")" "vendor-mesa-repacked"
check "vendor: its channel file too" "$(cat "$d/vendor/waydroid_arm64/MAINLINE.json")" '{"datetime": 2, "new": true}'

if PATH="$T/bin:$PATH" bash "$script" "$c" both > /dev/null 2>&1; then echo "FAIL: an unknown second argument was taken"; fail=1; fi
[ "$fail" = 0 ] && echo "SELFTEST ok" || { echo "SELFTEST FAILED"; exit 1; }
