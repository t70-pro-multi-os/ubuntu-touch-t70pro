#!/bin/bash
set -e
C=~/.cache/t70pro/debs-chroot-ime
for m in proc dev dev/pts sys; do mountpoint -q "$C/$m" || sudo mount --bind "/$m" "$C/$m"; done
sudo rm -rf "$C/newmir"; sudo mkdir -p "$C/newmir"
for p in libmirserver67 libmirwayland6 libmircommon12 libmirplatform34 libmiral7 libmircore2t64; do
    sudo cp ~/ime-debs/${p}_*t70pro2*.deb "$C/newmir/"
done
sudo chroot "$C" sh -c "dpkg -i /newmir/*.deb >/dev/null 2>&1; rm -rf /newmir"
sudo cp ~/imetest/*.sh ~/imetest/*.py "$C/imetest/"
echo reinstalled
