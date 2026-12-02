#!/usr/bin/env bash
# Builds packages from work trees in a chroot of their own (a reflink copy
# of build-debs.sh's), the way build-debs.sh's build() does.
#   build-misc.sh <out dir> <package>...   packages: ais lss extras phone cellular
set -euo pipefail
chroot=$HOME/.cache/t70pro/debs-chroot-misc
out=$(realpath -m "$1"); shift
mkdir -p "$out"

in_chroot() { sudo chroot "$chroot" /usr/bin/env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin \
    HOME=/root LC_ALL=C.UTF-8 DEBIAN_FRONTEND=noninteractive \
    DEBEMAIL=build@localhost DEBFULLNAME="t70 build" "$@"; }

mounted=()
cleanup() { local m; for m in "${mounted[@]}"; do sudo umount -l "$m" 2>/dev/null || true; done; }
trap cleanup EXIT
for m in proc dev dev/pts sys; do
    mountpoint -q "$chroot/$m" || { sudo mount --bind "/$m" "$chroot/$m"; mounted=("$chroot/$m" "${mounted[@]}"); }
done
sudo cp /etc/resolv.conf "$chroot/etc/resolv.conf"
in_chroot apt-get update -q >/dev/null

work=$chroot/build
sudo rm -rf "$work"
sudo install -d -o "$(id -u)" -g "$(id -g)" "$work"

build() {
    local src="$1" options="${2:-}"
    in_chroot sh -ec "cd /build/$src
        mk-build-deps -i -r -t 'apt-get -y -q --no-install-recommends' debian/control
        DEB_BUILD_OPTIONS='$options' dpkg-buildpackage -b -uc -us -j\$(nproc)
        apt-get purge -y -q \$(dpkg-parsechangelog -S Source)-build-deps
        apt-get autoremove -y -q --purge"
}

copy_tree() { git -C "$1" archive --format=tar HEAD | tar -x -C "$2"; }
# The work tree as it is, uncommitted changes included.
copy_worktree() { mkdir -p "$2"; (cd "$1" && git ls-files -co --exclude-standard -z | xargs -0 tar -c) | tar -x -C "$2"; }

for p in "$@"; do
    case "$p" in
        ais)
            git clone -q https://github.com/AyatanaIndicators/ayatana-indicator-sound.git "$work/ais"
            git -C "$work/ais" checkout -q b4bf93ae9bed4d97c13426c10c5e0471260ff405
            copy_worktree "$HOME/src/ais-misc" "$work/ais-pkg"
            rm -rf "$work/ais/debian"
            cp -a "$work/ais-pkg/debian" "$work/ais/"
            (cd "$work/ais" && QUILT_PATCHES=debian/patches quilt push -a -q)
            build ais ;;
        lss) copy_worktree "$HOME/src/lss-misc" "$work/lss"; build lss nocheck ;;
        extras) copy_worktree "$HOME/src/extras-misc" "$work/extras"; build extras ;;
        phone) copy_worktree "$HOME/src/lssphone-misc" "$work/phone"; build phone nocheck ;;
        cellular) copy_worktree "$HOME/src/lsscell-misc" "$work/cellular"; build cellular nocheck ;;
        *) echo "unknown $p" >&2; exit 1 ;;
    esac
done
cp "$work"/*.deb "$out"/ 2>/dev/null || true
ls -la "$out"
