#!/bin/bash
set -e
here=$(cd -- "$(dirname -- "$0")" && pwd)
. "$here/../../host/paths.sh"
C=$T70_UT_WORK/debs-chroot-ime
debs=${T70_IME_DEBS:-$T70_DEBS_OUT}
for m in proc dev dev/pts sys; do mountpoint -q "$C/$m" || sudo mount --bind "/$m" "$C/$m"; done
sudo rm -rf "$C/newmir"; sudo mkdir -p "$C/newmir"
for p in libmirserver67 libmirwayland6 libmircommon12 libmirplatform34 libmiral7 libmircore2t64; do
    sudo cp "$debs"/${p}_*t70pro2*.deb "$C/newmir/"
done
sudo chroot "$C" sh -c "dpkg -i /newmir/*.deb >/dev/null 2>&1; rm -rf /newmir"
sudo cp "$here"/*.sh "$here"/*.py "$C/imetest/"
echo reinstalled
