#!/bin/bash
# Builds the bundle tests/gpu-probe.sh pushes to the tablet, in an Ubuntu
# 26.04 arm64 chroot (the archive the rootfs uses, so the binaries match the
# tablet's libraries). Use a private copy of the build-debs chroot: this
# installs the probes' build dependencies into it.
#
#   tests/gpu-probe/build.sh <chroot> <bundle dir> [t70pro-vulkan .deb]
#
# The bundle gets the two probes built from this directory, glxinfo and
# eglinfo (mesa-utils-bin) and vulkaninfo (vulkan-tools) taken out of the
# archive's packages without installing them, device.sh, and, with a .deb,
# that package's libvulkan_wrapper.so as a candidate ICD to compare with
# the installed one.
set -euo pipefail
[ $# -ge 2 ] || { sed -n '2,13p' "$0"; exit 1; }
chroot=$(realpath "$1") out=$(realpath -m "$2") deb=${3:+$(realpath "$3")}
here=$(cd "$(dirname "$0")" && pwd)
[ -x "$chroot/usr/bin/apt-get" ] || { echo "$chroot: not a chroot" >&2; exit 1; }

mounted=() work=
cleanup() {
    local m
    for m in "${mounted[@]}"; do sudo umount -l "$m" 2>/dev/null || true; done
    [ -z "$work" ] || sudo rm -rf "$work"
}
trap cleanup EXIT
for m in proc dev; do
    mountpoint -q "$chroot/$m" || { sudo mount --bind "/$m" "$chroot/$m"; mounted+=("$chroot/$m"); }
done
sudo cp /etc/resolv.conf "$chroot/etc/resolv.conf"
work=$(sudo mktemp -d "$chroot/tmp/gpu-probe.XXXXXX")
sudo chmod 755 "$work"
w=${work#"$chroot"}
sudo cp "$here/t70-vk-probe.c" "$here/t70-gtk-probe.c" "$work/"
in_chroot() { sudo chroot "$chroot" /usr/bin/env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin \
    HOME=/root LC_ALL=C.UTF-8 DEBIAN_FRONTEND=noninteractive "$@"; }
in_chroot apt-get install -y -q --no-install-recommends gcc libc6-dev pkgconf \
    libvulkan-dev libwayland-dev libxcb1-dev libgtk-4-dev libepoxy-dev > /dev/null
in_chroot sh -ec "cd $w
gcc -O2 -Wall -o t70-vk-probe t70-vk-probe.c -lvulkan -lwayland-client -lxcb
gcc -O2 -Wall -o t70-gtk-probe t70-gtk-probe.c \$(pkg-config --cflags --libs gtk4 epoxy)
apt-get download -q mesa-utils-bin vulkan-tools wayland-utils > /dev/null
for d in *.deb; do dpkg-deb -x \$d x; done"

rm -rf "$out"
mkdir -p "$out/bin"
cp "$work/t70-vk-probe" "$work/t70-gtk-probe" "$out/bin/"
# mesa-utils-bin names them <tool>.<multiarch>.
cp "$work/x/usr/bin/glxinfo.aarch64-linux-gnu" "$out/bin/glxinfo"
cp "$work/x/usr/bin/eglinfo.aarch64-linux-gnu" "$out/bin/eglinfo"
cp "$work/x/usr/bin/vulkaninfo" "$out/bin/"
cp "$work/x/usr/bin/es2gears_wayland.aarch64-linux-gnu" "$out/bin/es2gears_wayland"
cp "$work/x/usr/bin/vkcube" "$work/x/usr/bin/wayland-info" "$out/bin/"
cp "$here/device.sh" "$here/visible.sh" "$here/webgl.html" "$out/"
# CANDIDATE_MESA=<dir with libEGL_mesa.so.0 and libgallium-*.so>: a Mesa EGL
# build to try (the "Zink without a DRM render node" patch); stripped.
if [ -n "${CANDIDATE_MESA:-}" ]; then
    mkdir -p "$out/candidate-mesa"
    cp -L "$CANDIDATE_MESA"/libEGL_mesa.so.0 "$CANDIDATE_MESA"/libgallium-*.so "$out/candidate-mesa/"
    strip --strip-unneeded "$out"/candidate-mesa/*.so*
fi
if [ -n "$deb" ]; then
    mkdir -p "$out/candidate"
    dpkg-deb --fsys-tarfile "$deb" |
        tar -xO ./usr/lib/aarch64-linux-gnu/libvulkan_wrapper.so > "$out/candidate/libvulkan_wrapper.so"
    dpkg-deb -f "$deb" Version > "$out/candidate/version"
fi
du -sh "$out"
find "$out" -type f | sort
