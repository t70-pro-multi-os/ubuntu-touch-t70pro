#!/bin/bash
# Extra checks: a text-input-v1 client (weston-editor, Chromium's default
# protocol) and the system keys left out of the grab.
set -u
T=/imetest
export XDG_RUNTIME_DIR=/tmp/xdg-extra
rm -rf "$XDG_RUNTIME_DIR" /root/.config/fcitx5; mkdir -p "$XDG_RUNTIME_DIR"; chmod 700 "$XDG_RUNTIME_DIR"
export LANG=C.UTF-8 LC_ALL=C.UTF-8
log=$T/extra; rm -rf "$log"; mkdir -p "$log"
pids=()
trap 'for p in "${pids[@]}"; do kill $p 2>/dev/null; done' EXIT
miral-shell --platform-display-libs mir:virtual --platform-rendering-libs mir:egl-generic --virtual-output 1280x800 \
    --platform-input-lib mir:stub-input --add-wayland-extensions all > "$log/mir.log" 2>&1 &
pids+=($!)
for i in $(seq 50); do [ -S "$XDG_RUNTIME_DIR/wayland-0" ] && break; sleep 0.2; done
export WAYLAND_DISPLAY=wayland-0
WAYLAND_DEBUG=1 fcitx5 > "$log/fcitx5.log" 2>&1 &
pids+=($!); sleep 3
# System keys with a text field focused: the grab must not take them.
GDK_BACKEND=wayland python3 $T/gtk_entry.py $T/extra.out > "$log/gtk.log" 2>&1 &
p=$!; pids+=($p); sleep 2
$T/vkinject {POWER} {VOLUP} a; sleep 0.5
grabbed=$(grep -cE "keyboard_grab_v2#[0-9]+\.key\([0-9]+, [0-9]+, (116|115), " "$log/fcitx5.log")
grabbed_a=$(grep -cE "keyboard_grab_v2#[0-9]+\.key\([0-9]+, [0-9]+, 30, " "$log/fcitx5.log")
[ "$grabbed" = 0 ] && [ "$grabbed_a" -gt 0 ] && echo "PASS system keys not grabbed (power, volume: $grabbed events; 'a': $grabbed_a)" || echo "FAIL system keys: $grabbed grabbed power/volume events, 'a': $grabbed_a"
kill $p; sleep 1
# text-input-v1 client.
WAYLAND_DEBUG=1 weston-editor > "$log/editor.log" 2>&1 &
p=$!; pids+=($p); sleep 3
$T/vpclick 640 400 1280 800; sleep 1
grep -qE "zwp_text_input_v1#[0-9]+\.activate|zwp_text_input_v1@[0-9]+\.activate|activate\(wl_seat" "$log/editor.log" && echo "editor activated text-input-v1" || echo "editor did not activate text-input-v1 (needs a click)"
$T/vkinject {ALTR} "dkssud "; sleep 0.8
grep -oE "zwp_text_input_v1#[0-9]+\.commit_string\([0-9]+, \"[^\"]*\"\)" "$log/editor.log" | tail -3
grep -oE "zwp_text_input_v1#[0-9]+\.preedit_string\([0-9]+, \"[^\"]*\"" "$log/editor.log" | tail -2
