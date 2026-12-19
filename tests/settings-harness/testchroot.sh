#!/usr/bin/env bash
# A throwaway chroot with the built packages installed, to load the pages
# offscreen without the tablet (no PulseAudio, ofono or snapd there).
#   testchroot.sh setup      copy the build chroot, install the debs
#   testchroot.sh run <cmd>  run a command in it (bind mounts while it runs)
set -euo pipefail
. "$(dirname -- "$0")/../../host/paths.sh"
base=$T70_DEBS_CHROOT
t=$T70_UT_WORK/debs-chroot-misc-test
# The built packages: host/build-debs.sh's repository.
debs=${T70_MISC_DEBS:-$T70_DEBS_OUT}

in_t() { sudo chroot "$t" /usr/bin/env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin \
    HOME=/root LC_ALL=C.UTF-8 DEBIAN_FRONTEND=noninteractive "$@"; }
mounted=()
cleanup() { local m; for m in "${mounted[@]}"; do sudo umount -l "$m" 2>/dev/null || true; done; }
trap cleanup EXIT
mount_all() {
    for m in proc dev dev/pts sys; do
        mountpoint -q "$t/$m" || { sudo mount --bind "/$m" "$t/$m"; mounted=("$t/$m" "${mounted[@]}"); }
    done
}

case "$1" in
    setup)
        [ -d "$t" ] || sudo cp -a --reflink=always "$base" "$t"
        mount_all
        sudo rm -rf "$t/debs"; sudo mkdir -p "$t/debs"
        sudo cp "$debs"/*.deb "$t/debs/"
        in_t apt-get update -q >/dev/null
        in_t sh -c 'apt-get install -y -q --no-install-recommends /debs/lomiri-system-settings_*.deb /debs/liblomirisystemsettings*0.0_*.deb /debs/liblomirisystemsettings1_*.deb /debs/lomiri-system-settings-extras_*.deb /debs/lomiri-system-settings-phone_*.deb /debs/lomiri-system-settings-cellular_*.deb /debs/lomiri-keyboard-data_*.deb qmlscene qml-module-qttest xvfb >/tmp/apt.log 2>&1 || { tail -30 /tmp/apt.log; exit 1; }'
        echo setup-ok ;;
    run)
        shift
        mount_all
        in_t "$@" ;;
esac
