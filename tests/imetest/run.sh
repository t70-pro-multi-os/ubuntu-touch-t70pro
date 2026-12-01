#!/bin/bash
# Runs inside the chroot as root: a headless Mir (miral-shell, virtual
# display, stub input), fcitx5 with the t70pro-input defaults, test clients,
# keys typed through a virtual keyboard (wtype). Prints PASS/FAIL lines.
set -u
T=/imetest
export XDG_RUNTIME_DIR=/tmp/xdg-ime
rm -rf "$XDG_RUNTIME_DIR" /root/.config/fcitx5; mkdir -p "$XDG_RUNTIME_DIR"; chmod 700 "$XDG_RUNTIME_DIR"
export LANG=C.UTF-8 LC_ALL=C.UTF-8
log=$T/logs; rm -rf "$log"; mkdir -p "$log"
mode=${1:-all}

pids=()
cleanup() { for p in "${pids[@]}"; do kill "$p" 2>/dev/null; done; sleep 1; for p in "${pids[@]}"; do kill -9 "$p" 2>/dev/null; done; }
trap cleanup EXIT

miral-shell --platform-display-libs mir:virtual --platform-rendering-libs mir:egl-generic --virtual-output 1280x800 \
    --platform-input-lib mir:stub-input --add-wayland-extensions all \
    --enable-x11 1 --x11-displayfd 3 > "$log/mir.log" 2>&1 3>"$log/x11display" &
pids+=($!)
for i in $(seq 50); do [ -S "$XDG_RUNTIME_DIR/wayland-0" ] && break; sleep 0.2; done
[ -S "$XDG_RUNTIME_DIR/wayland-0" ] || { echo "FAIL mir did not start"; cat "$log/mir.log" | tail -20; exit 1; }
export WAYLAND_DISPLAY=wayland-0
# Mir writes the X11 display number it serves to --x11-displayfd.
for i in $(seq 25); do [ -s "$log/x11display" ] && break; sleep 0.2; done
x11=$(head -1 "$log/x11display" 2>/dev/null | tr -d '[:space:]'); [ -n "$x11" ] && x11=":${x11#:}"
echo "mir up; X11 display: ${x11:-none}"

DISPLAY=${x11:-} XMODIFIERS=@im=fcitx fcitx5 --verbose='*=4' > "$log/fcitx5.log" 2>&1 &
pids+=($!)
sleep 3

if [ -n "${WESTON_KEYBOARD:-}" ]; then
    # A second input method, on input-method-v1 (the on-screen keyboard's path).
    WAYLAND_DEBUG=1 "$WESTON_KEYBOARD" > "$log/weston-keyboard.log" 2>&1 &
    pids+=($!)
    sleep 1
fi

check() {  # check <name> <file> <expected>
    local got; got=$(cat "$2" 2>/dev/null)
    if [ "$got" = "$3" ]; then echo "PASS $1: '$got'"; else echo "FAIL $1: got '$got', expected '$3'"; fi
}

type_test() {  # type_test <name> <outfile>
    local name=$1 out=$2
    $T/vkinject {ALTR} "dkssud "; sleep 0.5
    check "$name hangul (right alt)" "$out" "안녕 "
    $T/vkinject {ALTR} "abc"; sleep 0.5
    check "$name english after toggle" "$out" "안녕 abc"
    $T/vkinject {SHIFTSPACE} "rkskek "; sleep 0.5
    check "$name hangul via shift+space" "$out" "안녕 abc가나다 "
    # Back to English; a key fcitx5 does not handle there (BackSpace) reaches the app.
    $T/vkinject {SHIFTSPACE} {BS}; sleep 0.5
    check "$name forwarded backspace" "$out" "안녕 abc가나다"
    $T/vkinject {HANGUL} "gks "; sleep 0.5
    check "$name hangul key" "$out" "안녕 abc가나다한 "
    $T/vkinject {HANGUL}; sleep 0.3
}

if [ "$mode" = all ] || [ "$mode" = gtk ]; then
    GDK_BACKEND=wayland python3 $T/gtk_entry.py $T/gtk.out > "$log/gtk.log" 2>&1 &
    p=$!; pids+=($p); sleep 2
    type_test "gtk3-wayland(text-input-v3)" $T/gtk.out
    kill $p; sleep 1
fi
if [ "$mode" = all ] || [ "$mode" = qt ]; then
    QT_QPA_PLATFORM=wayland python3 $T/qt_entry.py $T/qt.out > "$log/qt.log" 2>&1 &
    p=$!; pids+=($p); sleep 2
    type_test "qt5-wayland(text-input-v2)" $T/qt.out
    kill $p; sleep 1
fi
if { [ "$mode" = all ] || [ "$mode" = x11 ]; } && [ -n "${x11:-}" ]; then
    DISPLAY=$x11 GDK_BACKEND=x11 GTK_IM_MODULE=xim XMODIFIERS=@im=fcitx python3 $T/gtk_entry.py $T/x11.out > "$log/x11.log" 2>&1 &
    p=$!; pids+=($p); sleep 3
    type_test "gtk3-x11(xim)" $T/x11.out
    kill $p; sleep 1
fi
echo "--- mir log errors"; grep -iE "error|exception|abort" "$log/mir.log" | head -10
echo "--- fcitx5 log (wayland, grab, errors)"; grep -iE "wayland|grab|virtual|error|xim" "$log/fcitx5.log" | head -20
