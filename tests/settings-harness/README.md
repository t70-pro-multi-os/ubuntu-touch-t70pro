# System Settings page harness and device checks

`gen.py` and `runner*.qml` load single System Settings pages (About, app
list, app permissions) outside the shell; `run-all.sh` runs them,
`testchroot.sh` and `mk-device-harness.sh` prepare a chroot or a bundle for
the tablet. `run-device-checks.sh` and `t70-sound-check.sh` are read-only
checks on the tablet (the sound check masks Bluetooth addresses).
