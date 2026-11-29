#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
#
# A whole release from source, in the order the pieces depend on each other:
#   host/build-release.sh [-k] [-p "package ..."] <package repo dir> <halium tarball>
#     -k             build the kernel first (host/build-kleaf.sh -n: the Kleaf
#                    workspace as it is; sync it with host/build-kleaf.sh -s
#                    before when the manifest moved) and check its configuration
#     -p "a b"       rebuild only these packages into the repository (default:
#                    every package host/build-debs.sh knows; "" for none)
#     <package repo dir>  the apt repository host/build-debs.sh fills
#                    (e.g. ~/t70-debs); this indexes it for the rootfs
#     <halium tarball>    halium_halium_arm64.tar.xz from host/build-halium.sh
# Then: the rootfs (host/build-rootfs.sh into ~/rootfs-out or T70_ROOTFS_OUT),
# ./build.sh (kernel, boot images, overlay; out/), the system image, vbmeta
# and the update.zip. It prints the SHA-256 of what goes on the device and
# ends with "RELEASE-END ok" or "RELEASE-END failed: <step>".
#
# This replaces the ad-hoc rcN-build.sh scripts the RC builds were made with.
# Checks use here-strings and grep on files: "cmd | grep -q" fails under
# pipefail when grep stops reading early.
set -uo pipefail
here="$(cd "$(dirname "$0")/.." && pwd)"
kernel=0
packages=all
while getopts kp: o; do
    case "$o" in
    k) kernel=1 ;;
    p) packages="$OPTARG" ;;
    *) echo "usage: $0 [-k] [-p \"package ...\"] <package repo dir> <halium tarball>" >&2; exit 2 ;;
    esac
done
shift $((OPTIND - 1))
repo="$(realpath -m "${1:?package repository dir}")"
halium="$(realpath "${2:?halium_halium_arm64.tar.xz}")"
rootfs_out="${T70_ROOTFS_OUT:-$HOME/rootfs-out}"
cd "$here"
step() { echo "== $* $(date)"; df -h / | tail -1; }
fail() { echo "RELEASE-END failed: $*"; exit 1; }

step "port $(git log --oneline -1)"
git status --short

if [ "$kernel" = 1 ]; then
    step kernel
    host/build-kleaf.sh -n || fail kernel
    t=$(mktemp -d)
    lz4 -dc kleaf/out/mgk_64_k612/dist/Image.lz4 > "$t/Image"
    cfg=$(sh kleaf/kernel-6.12/scripts/extract-ikconfig "$t/Image")
    rm -rf "$t"
    # The Image options Ubuntu Touch needs (t70pro-halium.config); a module
    # fragment cannot set them.
    for want in CONFIG_TMPFS_POSIX_ACL=y CONFIG_IP6_NF_NAT=m CONFIG_SECURITY_APPARMOR=y; do
        grep -qx "$want" <<< "$cfg" || fail "kernel Image config lacks $want"
    done
    grep -q 'anbox-binder' <<< "$cfg" || fail "kernel Image config lacks the anbox binder devices"
fi

if [ "$packages" != "" ]; then
    step "packages: $packages"
    mkdir -p "$repo"
    if [ "$packages" = all ]; then
        host/build-debs.sh "$repo" || fail packages
    else
        # shellcheck disable=SC2086
        host/build-debs.sh "$repo" $packages || fail packages
    fi
fi

step "repository index"
(cd "$repo" && dpkg-scanpackages --multiversion . > Packages 2>/dev/null && gzip -9kf Packages &&
    { printf 'Origin: t70pro\nLabel: t70pro\nSuite: t70pro\nCodename: t70pro\nDate: %s\nSHA256:\n' "$(LC_ALL=C date -u -R)"
      for f in Packages Packages.gz; do printf ' %s %s %s\n' "$(sha256sum "$f" | cut -d' ' -f1)" "$(stat -c %s "$f")" "$f"; done
    } > Release) || fail "repository index"
echo "repository: $(grep -c '^Package:' "$repo/Packages") packages"

step rootfs
host/build-rootfs.sh "$rootfs_out" "$repo" || fail rootfs
step build.sh
./build.sh -b workdir -o out || fail build.sh
step "system image"
host/build-system-image.sh "$rootfs_out/ubuntu-touch-android9plus-rootfs-arm64.tar.gz" "$halium" || fail "system image"
step vbmeta
host/build-vbmeta.sh || fail vbmeta
step update.zip
host/build-update-zip.sh out || fail update.zip
sha256sum out/rootfs.img out/system.img out/boot.img out/init_boot.img out/vendor_boot.img \
    out/dtbo.img out/vbmeta.img out/t70pro-ut-update-*.zip
ls -la out/t70pro-ut-update-*.zip
echo "RELEASE-END ok"
