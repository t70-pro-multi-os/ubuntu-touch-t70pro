#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
#
# The T70's own Debian packages, built from source in a clean Ubuntu 26.04
# chroot with the UBports 26.04-1.x repository (the archives the rootfs is
# made from), into a flat apt repository for host/build-rootfs.sh:
#   host/build-debs.sh <repository directory> [package...]
#
#   repowerd       lexia/t70pro-repowerd: upstream repowerd with the binder
#                  booster driving the AIDL power HAL (the T70's
#                  android.hardware.power.IPower), which upstream's build
#                  never reaches without deviceinfo configuration
#   libhybris      UBports' packaging at a commit with debian/patches/0025
#                  ("egl: share the loaded ws display for surfaceless and
#                  default displays"), on the upstream commit it packages;
#                  the 26.04-1.x archive still serves the 2026-10-13 build,
#                  with which QtWebEngine falls back to llvmpipe
#   t70pro-vulkan  lexia/t70pro-vulkan: the Khronos Vulkan loader and the
#                  Mali wrapper ICD, for X11 programs as well as Wayland ones
#
# Every source is pinned to a commit. The chroot (debootstrap, ports mirror)
# is kept under ~/.cache/t70pro and brought up to date on each run; build
# dependencies are installed with mk-build-deps and removed afterwards.
set -euo pipefail
here="$(cd -- "$(dirname -- "$0")/.." && pwd)"
repo="$(realpath -m "${1:?repository directory}")"; shift
packages=("$@")
[ ${#packages[@]} -gt 0 ] || packages=(repowerd libhybris t70pro-vulkan)

chroot="${T70_DEBS_CHROOT:-$HOME/.cache/t70pro/debs-chroot}"
mirror=http://ports.ubuntu.com/ubuntu-ports
suite=resolute
ubports_repo=http://repo.ubports.com/
ubports_archive=26.04-1.x

repowerd_url=https://git.hanast.dev/lexia/t70pro-repowerd.git
repowerd_rev=ba035bd933690417f4c4ad7bf0a96b47375ab69b
libhybris_packaging_url=https://gitlab.com/ubports/development/core/packaging/libhybris.git
libhybris_packaging_rev=5711099fb6141be9f791da200c2a484935e7d971
libhybris_url=https://github.com/libhybris/libhybris.git
libhybris_rev=7079712a42ea2754adf747e70c6cc75764c8596e
vulkan_url=https://git.hanast.dev/lexia/t70pro-vulkan.git
vulkan_rev=f3468f4b143cb89360ae120e4ef2ffaba7e5da23
# The builder cannot reach git.hanast.dev; T70_GIT_MIRROR=<dir> takes
# <dir>/<name>.git clones instead (the Gitea repositories, fetched elsewhere).
mirror_dir="${T70_GIT_MIRROR:-}"

in_chroot() { sudo chroot "$chroot" /usr/bin/env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin \
    HOME=/root LC_ALL=C.UTF-8 DEBIAN_FRONTEND=noninteractive \
    DEBEMAIL=build@localhost DEBFULLNAME="t70 build" "$@"; }

mounted=()
cleanup() {
    local m
    for m in "${mounted[@]}"; do sudo umount -l "$m" 2>/dev/null || true; done
}
trap cleanup EXIT

setup_chroot() {
    if [ ! -x "$chroot/usr/bin/apt-get" ]; then
        sudo debootstrap --variant=buildd --components=main,universe \
            "$suite" "$chroot" "$mirror"
    fi
    for m in proc dev dev/pts sys; do
        mountpoint -q "$chroot/$m" || { sudo mount --bind "/$m" "$chroot/$m"; mounted=("$chroot/$m" "${mounted[@]}"); }
    done
    sudo cp /etc/resolv.conf "$chroot/etc/resolv.conf"
    # The rootfs's archives: Ubuntu 26.04 and UBports 26.04-1.x, pinned as
    # rootfs-builder-debos pins it.
    sudo tee "$chroot/etc/apt/sources.list" > /dev/null <<EOF
deb $mirror $suite main universe
deb $mirror $suite-updates main universe
deb $mirror $suite-security main universe
deb $ubports_repo $ubports_archive main
EOF
    sudo tee "$chroot/etc/apt/preferences.d/ubports.pref" > /dev/null <<EOF
Package: *
Pin: release o=UBports,a=$ubports_archive
Pin-Priority: 2000
EOF
    [ -f "$chroot/etc/apt/trusted.gpg.d/ubports.gpg" ] ||
        curl -fsSL https://repo.ubports.com/keyring.gpg | sudo tee "$chroot/etc/apt/trusted.gpg.d/ubports.gpg" > /dev/null
    in_chroot apt-get update -q
    in_chroot apt-get dist-upgrade -y -q --allow-downgrades
    in_chroot apt-get install -y -q --no-install-recommends devscripts equivs git quilt ca-certificates
}

# fetch <name> <url> <rev> <dir>
fetch() {
    local name="$1" url="$2" rev="$3" dir="$4"
    [ -n "$mirror_dir" ] && [ -d "$mirror_dir/$name.git" ] && url="$mirror_dir/$name.git"
    rm -rf "$dir"
    git init -q "$dir"
    git -C "$dir" fetch -q --depth 1 "$url" "$rev"
    git -C "$dir" checkout -q FETCH_HEAD
}

# build <source tree in the chroot under /build>
build() {
    local src="$1"
    in_chroot sh -ec "cd /build/$src
        mk-build-deps -i -r -t 'apt-get -y -q --no-install-recommends' debian/control
        dpkg-buildpackage -b -uc -us -j\$(nproc)
        apt-get purge -y -q \$(dpkg-parsechangelog -S Source)-build-deps
        apt-get autoremove -y -q --purge"
}

setup_chroot
work="$chroot/build"
sudo rm -rf "$work"
sudo install -d -o "$(id -u)" -g "$(id -g)" "$work"

for p in "${packages[@]}"; do
    case "$p" in
        repowerd)
            fetch t70pro-repowerd "$repowerd_url" "$repowerd_rev" "$work/repowerd"
            build repowerd ;;
        libhybris)
            fetch libhybris "$libhybris_url" "$libhybris_rev" "$work/libhybris"
            fetch libhybris-packaging "$libhybris_packaging_url" "$libhybris_packaging_rev" "$work/libhybris-packaging"
            cp -a "$work/libhybris-packaging/debian" "$work/libhybris/"
            grep -q '^0025-egl-share-the-loaded-ws-display' "$work/libhybris/debian/patches/series"
            # A binary build does not unpack a source package: apply the
            # 3.0 (quilt) patches here.
            (cd "$work/libhybris" && QUILT_PATCHES=debian/patches quilt push -a -q)
            build libhybris ;;
        t70pro-vulkan)
            fetch t70pro-vulkan "$vulkan_url" "$vulkan_rev" "$work/t70pro-vulkan"
            # The loader, its headers and the wrapper's Mesa, pinned as submodules.
            git -C "$work/t70pro-vulkan" submodule update -q --init --depth 1
            build t70pro-vulkan ;;
        *) echo "unknown package $p" >&2; exit 1 ;;
    esac
done

mkdir -p "$repo"
cp "$work"/*.deb "$repo"/
# A flat repository that apt can pin by its Release file (o=t70pro).
(cd "$repo" && dpkg-scanpackages --multiversion . > Packages 2>/dev/null && gzip -9kf Packages &&
    { printf 'Origin: t70pro\nLabel: t70pro\nSuite: t70pro\nCodename: t70pro\nDate: %s\nSHA256:\n' \
          "$(LC_ALL=C date -u -R)"
      for f in Packages Packages.gz; do printf ' %s %s %s\n' "$(sha256sum "$f" | cut -d' ' -f1)" "$(stat -c %s "$f")" "$f"; done
    } > Release)
ls -l "$repo"
