#!/bin/sh
# Read-only checks on the tablet: kernel options, session environment, input
# method, default apps, fonts, crash dumps, proxy. Run as phablet over adb
# shell; prints a report and changes nothing (snap run --shell only enters a
# snap's namespace, as opening the app does).
export XDG_RUNTIME_DIR=/run/user/$(id -u)
export DBUS_SESSION_BUS_ADDRESS=unix:path=$XDG_RUNTIME_DIR/bus
h() { echo; echo "== $*"; }

h build
uname -r; cat /proc/version | cut -c1-120
dpkg-query -W -f='${Package} ${Version}\n' lomiri lomiri-system-settings lomiri-keyboard libmirserver67 \
    lomiri-app-launch lomiri-url-dispatcher ubuntu-touch-korean lomiri-appimage systemd-coredump fonts-noto-cjk 2>/dev/null

h "kernel: ACLs on /dev (YubiKey access) and Waydroid binder devices"
zcat /proc/config.gz 2>/dev/null | grep -E "TMPFS_POSIX_ACL|ANDROID_BINDER_DEVICES" || echo "(no /proc/config.gz)"
for d in /dev/hidraw* /dev/snd/controlC0 /dev/dri/card0; do [ -e "$d" ] && { printf '%s: ' "$d"; getfacl -cp "$d" 2>/dev/null | grep "^user:" | tr '\n' ' '; echo; }; done
ls /dev/binderfs 2>/dev/null | tr '\n' ' '; echo

h "session environment"
systemctl --user show-environment 2>/dev/null | grep -E "^(XDG_CURRENT_DESKTOP|XMODIFIERS|GTK_IM_MODULE|QT_IM_MODULE|http_proxy|no_proxy|auto_proxy)="

h "Hangul input (fcitx5)"
systemctl --user is-active t70pro-fcitx5.service 2>&1
pgrep -a fcitx5 | head -2

h "default apps"
command -v xdg-open
XDG_CURRENT_DESKTOP=Lomiri xdg-mime query default x-scheme-handler/https 2>&1
gio mime x-scheme-handler/https 2>&1 | head -2
systemctl --user is-enabled lomiri-url-dispatcher-xdg-defaults.path 2>&1

h "fonts (host)"
for l in ko_KR.UTF-8 en_US.UTF-8; do
    printf '%s: ' $l
    for p in sans-serif serif monospace; do printf '%s / ' "$(LANG=$l fc-match -f '%{family[0]}' "$p:charset=ac00")"; done; echo
done

h "fonts inside snaps"
for s in $(snap list 2>/dev/null | awk 'NR>1 && $1 ~ /firefox|bitwarden|telegram/ {print $1}'); do
    printf '%s: ' "$s"
    snap run --shell "$s" -c 'ls /usr/share/fonts/truetype 2>/dev/null | tr "\n" " "; echo; fc-match -f "%{family[0]}\n" "sans-serif:lang=ko" 2>/dev/null || echo "(no fc-match in the snap)"' 2>&1 | head -3
done

h "crash dumps"
coredumpctl list --no-pager 2>&1 | tail -5

h "proxy service"
systemctl --user is-active t70pro-proxy.service lomiri-system-settings-extras-proxy.service 2>/dev/null
gsettings get org.gnome.system.proxy mode 2>&1

h "Lomiri: input method crash and home screen"
journalctl -b --no-pager 2>/dev/null | grep -cE "zwp_input_method_context_v1 is NULL"
gsettings get com.lomiri.Shell.HomeScreen enabled 2>&1

h "messaging app crashes this boot"
journalctl -b --no-pager 2>/dev/null | grep -E "lomiri-messaging-app.*status=11" | tail -3
