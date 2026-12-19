#!/bin/bash
# Test packages in the private chroot (after the builds): the Mir and qtmir
# under test from /ime-repo, fcitx5 with the t70pro-input defaults, clients.
set -euo pipefail
here=$(cd -- "$(dirname -- "$0")" && pwd)
. "$here/../../host/paths.sh"
C=$T70_UT_WORK/debs-chroot-ime
debs=${T70_IME_DEBS:-$T70_DEBS_OUT}
for m in proc dev dev/pts sys; do mountpoint -q "$C/$m" || sudo mount --bind "/$m" "$C/$m"; done
sudo rm -rf "$C/ime-repo"; sudo mkdir -p "$C/ime-repo"; sudo cp "$debs"/*.deb "$C/ime-repo/"
sudo chroot "$C" sh -ec 'cd /ime-repo && apt-ftparchive packages . > Packages && apt-ftparchive release -o APT::FTPArchive::Release::Origin=imetest . > Release'
sudo rm -rf "$C/imetest"; sudo cp -a "$here" "$C/imetest"
sudo chroot "$C" /usr/bin/env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin HOME=/root LC_ALL=C.UTF-8 DEBIAN_FRONTEND=noninteractive sh -ec '
apt-get update -q >/dev/null
apt-get install -y -q --no-install-recommends mir-demos mir-platform-graphics-virtual23 mir-platform-input-stub10 \
    t70pro-input fcitx5 fcitx5-hangul wtype python3-gi gir1.2-gtk-3.0 python3-pyqt5 qtwayland5 xwayland weston dbus \
    libgtk-3-bin >/dev/null
dpkg -l t70pro-input libmirserver67 fcitx5 fcitx5-hangul | tail -4
ls /etc/xdg/fcitx5 /usr/lib/systemd/user/t70pro-fcitx5.service
ls /usr/lib/aarch64-linux-gnu/weston/ 2>/dev/null | head; ls /usr/libexec/weston-keyboard /usr/lib/weston/weston-keyboard 2>/dev/null || true
miral-shell --help 2>&1 | grep -E "add-wayland-extensions|enable-x11|virtual-output|platform-input-lib|wayland-socket-name" | head
'
