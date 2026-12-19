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
# The package repository is not in the finished image. The recipe pins what
# it installed at those versions there (/etc/apt/preferences.d/image-builds.pref,
# at the repository's priority 2001: above the UBports repository's 2000,
# below ubports-qa's 3001), so apt on a read-write root does not replace them
# with the archives' builds; they change only with a new image. The recipe
# makes that list from the installed packages (scripts/remove-local-repo.sh)
# and stops when apt would still change one of them. The same list for a
# finished rootfs, from the recipe checkout ($work below):
#   tar -xzOf <rootfs tarball> ./var/lib/dpkg/status > status
#   scripts/local-repo-pins.sh <package repository> 2001 status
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
#   t70-mesa-integration4           prefer the private Mesa integration build
#                                    in the package repository when supplied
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
#                                    the pinned gstreamer1.0-plugins-good
#                                    built by host/build-debs.sh.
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
here="$(cd -- "$(dirname -- "$0")/.." && pwd)"
. "$here/host/paths.sh"
repo="${T70_ROOTFS_REPO:-https://git.hanast.dev/lexia/rootfs-builder-debos.git}"
rev=655ab94ca0ad7bd4ab24e764d524d5c9859a35ba
out="$(realpath -m "${1:?output directory}")"
debs="$(realpath "${2:?package repository (host/build-debs.sh)}")"; shift 2
[ -f "$debs/Release" ] || { echo "$debs: no Release file; run host/build-debs.sh" >&2; exit 1; }
gst_good_version=1.28.2-2ubuntu0.6+t70pro2
secure_video_blit_version=0.1.0+t70pro6
gst_good_deb="$debs/gstreamer1.0-plugins-good_${gst_good_version}_arm64.deb"
if [ ! -f "$gst_good_deb" ] ||
    [ "$(dpkg-deb --show --showformat='${Package} ${Version} ${Architecture}' "$gst_good_deb")" != "gstreamer1.0-plugins-good $gst_good_version arm64" ]; then
    printf 'Required package missing or mismatched: %s. Run host/build-debs.sh %s gst-plugins-good1.0\n' "$gst_good_deb" "$debs" >&2
    exit 1
fi
mesa_package=mesa-vulkan-panvk-v9
mesa_version=27.0.0~git20261206.e420a318195-1~ubuntu26.04+t70.1
mesa_deb="$debs/t70-mesa-integration4_${mesa_version}_arm64.deb"
if [ -e "$mesa_deb" ]; then
    if [ "$(dpkg-deb --show --showformat='${Package} ${Version} ${Architecture}' "$mesa_deb")" != "t70-mesa-integration4 $mesa_version arm64" ]; then
        printf 'Private Mesa package metadata does not match %s\n' "$mesa_deb" >&2
        exit 1
    fi
    mesa_package="t70-mesa-integration4=$mesa_version"
fi
plymouth_packages=(plymouth-label)
plymouth_version=24.004.60+git20250831.4a3c171d-0ubuntu8+t70pro1
if [ -e "$debs/plymouth_${plymouth_version}_arm64.deb" ] ||
   [ -e "$debs/libplymouth5_${plymouth_version}_arm64.deb" ] ||
   [ -e "$debs/plymouth-label_${plymouth_version}_arm64.deb" ]; then
    plymouth_packages=()
    for package in libplymouth5 plymouth plymouth-label; do
        deb="$debs/${package}_${plymouth_version}_arm64.deb"
        if [ ! -f "$deb" ] ||
           [ "$(dpkg-deb --show --showformat='${Package} ${Version} ${Architecture}' "$deb")" != "$package $plymouth_version arm64" ]; then
            printf 'Plymouth package missing or mismatched: %s. Run host/build-debs.sh %s plymouth\n' "$deb" "$debs" >&2
            exit 1
        fi
        plymouth_packages+=("$package=$plymouth_version")
    done
fi
work="$T70_ROOTFS_WORK"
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
    systemd-coredump systemd-resolved deviceinfo-tools widevine-arm64 "${plymouth_packages[@]}"
    swapspace
    kmscube glmark2-es2-drm glmark2-es2-wayland mesa-utils-bin vulkan-tools vkmark
    libdrm-tests drm-info
    libgles1 "$mesa_package"
    strace wayland-utils
    gstreamer1.0-tools v4l-utils gstreamer1.0-gl "gstreamer1.0-plugins-good=$gst_good_version"
    "libsecure-video-blit0=$secure_video_blit_version"
    "secure-video-blit-mir=$secure_video_blit_version"
    "secure-video-blit-tools=$secure_video_blit_version"
    mir-platform-graphics-gbm-kms mir-platform-graphics-atomic-kms)
args=(--artifactdir "$out" -t architecture:arm64 -t "extra_locales:${T70_EXTRA_LOCALES-ko_KR}"
    -t "local_apt_repo:$debs" -t "extra_packages:${extra_packages[*]}" "$@"
    ubuntu-touch/ubuntu-touch-android9plus-rootfs.yaml)
if [ -e /dev/kvm ]; then
    exec debos "${args[@]}"
fi
exec sudo debos --disable-fakemachine "${args[@]}"
