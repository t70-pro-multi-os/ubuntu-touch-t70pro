#!/bin/bash
# Step by step: keys without an IME, then fcitx5 with WAYLAND_DEBUG.
set -u
T=/imetest
export XDG_RUNTIME_DIR=/tmp/xdg-dbg
rm -rf "$XDG_RUNTIME_DIR" /root/.config/fcitx5; mkdir -p "$XDG_RUNTIME_DIR"; chmod 700 "$XDG_RUNTIME_DIR"
export LANG=C.UTF-8 LC_ALL=C.UTF-8
log=$T/dbg; rm -rf "$log"; mkdir -p "$log"
pids=()
trap 'for p in "${pids[@]}"; do kill $p 2>/dev/null; done' EXIT
miral-shell --platform-display-libs mir:virtual --platform-rendering-libs mir:egl-generic --virtual-output 1280x800 \
    --platform-input-lib mir:stub-input --add-wayland-extensions all > "$log/mir.log" 2>&1 &
pids+=($!)
for i in $(seq 50); do [ -S "$XDG_RUNTIME_DIR/wayland-0" ] && break; sleep 0.2; done
export WAYLAND_DISPLAY=wayland-0
GDK_BACKEND=wayland python3 $T/gtk_entry.py $T/dbg.out > "$log/gtk.log" 2>&1 &
pids+=($!); sleep 2
$T/vkinject abc 2>&1 | head -3; sleep 0.5
echo "no IME: '$(cat $T/dbg.out)'"
WAYLAND_DEBUG=1 fcitx5 --verbose='*=4' > "$log/fcitx5.log" 2>&1 &
pids+=($!); sleep 3
# Focus again: a new text field activation for the input method.
GDK_BACKEND=wayland python3 $T/gtk_entry.py $T/dbg2.out > "$log/gtk2.log" 2>&1 &
pids+=($!); sleep 2
$T/vkinject xyz 2>&1 | head -3; sleep 0.5
echo "with fcitx5, english: '$(cat $T/dbg2.out)'"
$T/vkinject {ALTR} "dkssud " 2>&1 | head -3; sleep 0.5
echo "with fcitx5, after right alt: '$(cat $T/dbg2.out)'"
echo "--- fcitx5 wayland: globals bound / input method events"
grep -oE "wl_registry@[0-9]+\.global\([0-9]+, \"(zwp_input_method_manager_v2|zwp_virtual_keyboard_manager_v1|zwp_input_method_v1)\"" "$log/fcitx5.log" | sort -u
grep -oE "(zwp_input_method_v2|zwp_input_method_keyboard_grab_v2|zwp_virtual_keyboard_v1)#[0-9]+\.[a-z_]+" "$log/fcitx5.log" | sort | uniq -c | head -20
grep -iE "error|protocol" "$log/fcitx5.log" | head -5
echo "--- mir"
grep -iE "error|exception" "$log/mir.log" | grep -v "EGL_WL_bind\|Dynamic exception\|applications" | head
