#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Build the Ubuntu Touch 26.04-1.x rootfs with UBports' rootfs-builder-debos
# recipe ubuntu-touch/ubuntu-touch-android9plus-rootfs.yaml, as its CI does:
#   host/build-rootfs.sh <output directory> <package repository> [debos options...]
# Writes ubuntu-touch-android9plus-rootfs-arm64.tar.gz there. The package
# repository is host/build-debs.sh's: the T70's repowerd, libhybris and
# hybris-vulkan, which the recipe pins above the UBports repository
# (local_apt_repo) and installs (extra_packages for hybris-vulkan, which no
# Ubuntu Touch package pulls in). Extra apt repositories go in as debos
# -t additional_apt_repos:...
#
# Packages nothing in Ubuntu Touch pulls in (extra_packages, installed
# with --no-install-recommends):
#   hybris-vulkan                    the Vulkan loader and Mali wrapper ICD
#   lomiri-keyboard-dict-ko          Korean word prediction
#   lomiri-system-settings-extras    System Settings pages (Keyboard, ...)
#   flatpak, xdg-desktop-portal, xdg-desktop-portal-gtk
#                                    Flatpak programs, with Flathub added by
#                                    the device overlay (etc/flatpak/remotes.d)
#                                    and the GTK portals for Lomiri
#                                    (etc/xdg-desktop-portal)
#   gnome-software, gnome-software-plugin-flatpak, gnome-software-plugin-snap
#                                    one store for Flathub and the Snap Store.
#                                    Not its deb plugin (the system image is
#                                    read-only; apt cannot install there) nor
#                                    fwupd (no firmware updates from the OS)
#   libfuse2t64                      the FUSE 2 library AppImages mount with
#   lomiri-appimage                  AppImages in the app list
#   xdg-utils                        xdg-open and xdg-mime for desktop programs
#   ubuntu-touch-korean              the CJK, Nanum and colour emoji fontconfig rules,
#                                    and fcitx5 Hangul for hardware keyboards
#   wl-clipboard, xclip              the clipboard from the command line
#   systemd-coredump                 crash dumps (coredumpctl)
#   deviceinfo-tools                 device-info, which the Waydroid session reads
#                                    WaydroidNativeRotation with
#   widevine-arm64                   Widevine for Firefox (fetched from Google
#                                    when the user runs widevine-arm64 install)
#   systemd-resolved                 per-link and split DNS: NetworkManager
#                                    hands DNS to it (overlay
#                                    etc/NetworkManager/conf.d/90-t70pro-dns-resolved.conf),
#                                    so Tailscale and VPN DNS work on the
#                                    read-only root
#   kmscube, glmark2-es2-drm, mesa-utils-bin (eglinfo), vulkan-tools
#   (vulkaninfo, vkcube), vkmark, libdrm-tests (modetest), drm-info
#                                    the panfrost GPU mode's tests
#                                    (/usr/libexec/t70pro/gpu-panfrost-test)
#   glmark2-es2-wayland              the same GLES benchmark under Lomiri in
#                                    both GPU modes (--off-screen), to compare
#                                    the two drivers
#   libgles1                         libglvnd OpenGL ES 1.1 dispatch library
#                                    for mesa-gl-v9
#   mesa-vulkan-panvk-v9             PanVK, Vulkan on the Mali-G57 in graphics
#                                    mode K (host/build-debs.sh); its manifest is
#                                    outside the loader's search path and only
#                                    mode K names it
#                                    (usr/share/t70pro/gfx-mode-kms-vulkan.env)
#   strace, wayland-utils            the measurement and diagnosis tools:
#                                    system calls and their time (strace)
#                                    and what the compositor offers its
#                                    clients (wayland-info), in either mode
#   gstreamer1.0-tools, v4l-utils, gstreamer1.0-gl
#                                    graphics mode K's video: gst-launch-1.0
#                                    and gst-inspect-1.0, v4l2-ctl (the
#                                    decoder's formats and controls) and
#                                    glimagesink, for
#                                    /usr/libexec/t70pro/kms-video-check. The
#                                    V4L2 decoder elements themselves are in
#                                    gstreamer1.0-plugins-good, which the image
#                                    has
#   secure-video-blit-mir, secure-video-blit-tools
#                                    protected video in graphics mode K
#                                    (host/build-debs.sh): the converter
#                                    module Mir's atomic-kms display loads
#                                    when client buffers go to the display's
#                                    planes (t70pro-gpu-mode kms-planes on,
#                                    usr/share/t70pro/gfx-mode-kms-planes.env),
#                                    with libsecure-video-blit0, and svb-tool,
#                                    which calls the Android container's
#                                    blitter service from a shell
#   mir-platform-graphics-gbm-kms, mir-platform-graphics-atomic-kms
#                                    Mir 2's KMS display platforms
#                                    (-gbm-kms23, -atomic-kms23) with its
#                                    evdev input platform (-input-evdev10),
#                                    for graphics mode K, where Lomiri drives
#                                    the display itself (overlay
#                                    usr/libexec/t70pro/gfx-mode); mode H
#                                    names its platforms so Mir does not
#                                    probe these (usr/share/t70pro/gfx-mode-hwc.env)
#
# The recipe adds the locales whose Lomiri translation is at least 70% done;
# T70_EXTRA_LOCALES (comma separated, default ko_KR) adds more whatever
# their coverage (Korean is below the threshold).
#
# The recipes come from a branch that also runs without fakemachine: with no
# /dev/kvm (e.g. in a VM) debos needs --disable-fakemachine and root.
set -euo pipefail
repo="${T70_ROOTFS_REPO:-https://git.hanast.dev/lexia/rootfs-builder-debos.git}"
rev=358e6fc8e12e786be421cdf33b6978508b0a3b16
out="$(realpath -m "${1:?output directory}")"
debs="$(realpath "${2:?package repository (host/build-debs.sh)}")"; shift 2
[ -f "$debs/Release" ] || { echo "$debs: no Release file; run host/build-debs.sh" >&2; exit 1; }
work="${T70_ROOTFS_WORK:-$HOME/.cache/t70pro/rootfs-builder-debos}"
[ -d "$work/.git" ] || git clone -q -b t70pro "$repo" "$work"
git -C "$work" cat-file -e "$rev^{commit}" 2>/dev/null || git -C "$work" fetch -q "$repo" t70pro
git -C "$work" checkout -q --detach "$rev"
mkdir -p "$out"
cd "$work"
extra_packages=(hybris-vulkan lomiri-keyboard-dict-ko lomiri-system-settings-extras
    flatpak xdg-desktop-portal xdg-desktop-portal-gtk
    gnome-software gnome-software-plugin-flatpak gnome-software-plugin-snap
    libfuse2t64 lomiri-appimage xdg-utils
    ubuntu-touch-korean wl-clipboard xclip
    systemd-coredump systemd-resolved deviceinfo-tools widevine-arm64
    swapspace
    kmscube glmark2-es2-drm glmark2-es2-wayland mesa-utils-bin vulkan-tools vkmark
    libdrm-tests drm-info
    libgles1 mesa-vulkan-panvk-v9
    strace wayland-utils
    gstreamer1.0-tools v4l-utils gstreamer1.0-gl
    secure-video-blit-mir secure-video-blit-tools
    mir-platform-graphics-gbm-kms mir-platform-graphics-atomic-kms)
args=(--artifactdir "$out" -t architecture:arm64 -t "extra_locales:${T70_EXTRA_LOCALES-ko_KR}"
    -t "local_apt_repo:$debs" -t "extra_packages:${extra_packages[*]}" "$@"
    ubuntu-touch/ubuntu-touch-android9plus-rootfs.yaml)
if [ -e /dev/kvm ]; then
    exec debos "${args[@]}"
fi
exec sudo debos --disable-fakemachine "${args[@]}"
