#!/bin/bash
# The right Alt toggle followed by keys: what the grab sends to fcitx5 and
# what fcitx5 forwards and commits.
set -u
T=/imetest
export XDG_RUNTIME_DIR=/tmp/xdg-altr
rm -rf "$XDG_RUNTIME_DIR" /root/.config/fcitx5; mkdir -p "$XDG_RUNTIME_DIR"; chmod 700 "$XDG_RUNTIME_DIR"
export LANG=C.UTF-8 LC_ALL=C.UTF-8
log=$T/altr; rm -rf "$log"; mkdir -p "$log"
pids=()
trap 'for p in "${pids[@]}"; do kill $p 2>/dev/null; done' EXIT
miral-shell --platform-display-libs mir:virtual --platform-rendering-libs mir:egl-generic --virtual-output 1280x800 \
    --platform-input-lib mir:stub-input --add-wayland-extensions all > "$log/mir.log" 2>&1 &
pids+=($!)
for i in $(seq 50); do [ -S "$XDG_RUNTIME_DIR/wayland-0" ] && break; sleep 0.2; done
export WAYLAND_DISPLAY=wayland-0
WAYLAND_DEBUG=1 fcitx5 > "$log/fcitx5.log" 2>&1 &
pids+=($!); sleep 3
GDK_BACKEND=wayland python3 $T/gtk_entry.py $T/altr.out > "$log/gtk.log" 2>&1 &
pids+=($!); sleep 2
$T/vkinject {ALTR} "dk"; sleep 0.5
echo "result: '$(cat $T/altr.out)'"
grep -E "keyboard_grab_v2#[0-9]+\.(key|modifiers)|virtual_keyboard_v1#[0-9]+\.(key|modifiers)|input_method_v2#[0-9]+\.(commit|set_preedit|commit_string)" "$log/fcitx5.log" | sed -E 's/^\[ *([0-9.]+)\] \{Default Queue\} */\1 /' | tail -30
