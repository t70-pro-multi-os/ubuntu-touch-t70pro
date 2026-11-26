# Ubuntu Touch for the Teclast T70 Pro

A Halium 16 GSI port of Ubuntu Touch (26.04-1.x) to the Teclast T70 Pro
(G3D1, MediaTek Helio G100 / MT6789, LTE), on the stock Android 16 V1.08
firmware. It follows the standard layout of
[halium-generic-adaptation-build-tools](https://gitlab.com/ubports/porting/community-ports/halium-generic-adaptation-build-tools)
ports, with the Volla Phone Quintus (volla-algiz, `halium-16.0`) as the
reference: the kernel and boot images come from source, Ubuntu Touch's
rootfs and the Halium GSI go into the logical `system` partition, and the
device's own stock `vendor`, `vendor_dlkm`, `odm`, `system_dlkm` and
firmware partitions stay as they are.

## Contents

| Path | What |
|---|---|
| `deviceinfo` | Build and boot parameters for the build tools |
| `build.sh` | Entry point: toolchain, build tools, kernel, boot images, device tarball |
| `extract-files.sh` | Takes the stock DTB, DTBO, bootconfig and first stage modules from the stock firmware archive |
| `host/` | Kernel toolchain: clang r536225 from source on arm64 hosts, Rust 1.82.0 and bindgen |
| `overlay/system/` | Device files for the rootfs (Ubuntu side and `usr/share/halium-overlay` for the Android container) |
| `ramdisk-recovery-overlay/` | UBports recovery: T70 fstab (operating system partitions only) and USB setup |
| `tools/dtbo-stylus.py` | Turns on the stylus in the stock DTBO |

Nothing proprietary is kept here. `extract-files.sh` reads the stock
pieces the boot images need from Teclast's firmware archive; everything
else the vendor ships is used from the device's own partitions at run time.

## Sources

- Kernel: [t70pro-kernel](https://git.hanast.dev/lexia/t70pro-kernel), branch
  `android16-6.12-t70pro`. This is the stock GKI source (android16-6.12,
  3c4da64) plus Ubuntu Touch's needs (SysV IPC, AppArmor, hci_vhci). It is
  built with the stock GKI's clang r536225, so its symbol CRCs match the
  stock vendor modules. The C symbols are identical to the stock set;
  Rust modules (rust_binder) come from this build.
- Build tools: [halium-generic-adaptation-build-tools](https://git.hanast.dev/lexia/halium-generic-adaptation-build-tools),
  branch `t70pro`. This is upstream `main` with the vendor module support of
  the `personal/notkit/build-kleaf-modules` branch, plus
  `deviceinfo_kernel_host_pahole` and `RUST_PATH`.
- Boot ramdisk: Halium's initramfs-tools-halium (`dynparts`), as the build
  tools fetch it.
- Halium 16 GSI and recovery: `host/build-halium.sh` builds them in a Halium
  16 tree (github.com/Halium/android `halium-16.0`; on arm64 hosts with the
  LineagePorts host changes). The GSI is the generic `halium_arm64`, packed
  as UBports' CI packs it. The recovery is the UBports recovery from the
  `halium-16.0` port of halium_bootable_recovery, in place of the Halium 14
  one the build tools download.
- Rootfs: `host/build-rootfs.sh` builds Ubuntu Touch 26.04-1.x with UBports'
  rootfs-builder-debos recipe, from a branch whose recipes also run without
  fakemachine.
- uMTP-Responder 1.6.8 for MTP, built from source by `build.sh`.

## Building

On Ubuntu 26.04 (arm64 or x86_64), with these packages:

```
sudo apt install bc bison build-essential clang cmake cpio curl fakeroot flex git \
    kmod libdw-dev libelf-dev libssl-dev lz4 ninja-build pahole python3 unrar \
    xz-utils android-sdk-libsparse-utils
```

```
./extract-files.sh "T70Pro(G3D1)_Android 16_V1.08_20260803_ROW_SZ.rar"
./build.sh -b workdir -o out
```

On arm64 hosts the first run builds clang r536225 from source (about an
hour), since no arm64 prebuilt of that revision exists. x86_64 hosts use
AOSP's prebuilt from `llvm-r536225-release`. Both are cached under
`~/.cache/t70pro`.

The result is `out/device_t70pro.tar.xz`, which holds the rootfs overlay,
the kernel modules, and `boot.img`, `init_boot.img`, `vendor_boot.img` and
`dtbo.img` under `partitions/`.

The whole system, from source:

```
host/build-halium.sh ~/halium-16 ~/halium-out        # GSI and recovery
host/build-rootfs.sh ~/rootfs-out                    # Ubuntu Touch rootfs
T70_RECOVERY_RAMDISK=~/halium-out/ramdisk-recovery.img ./build.sh -b workdir -o out
host/build-system-image.sh ~/rootfs-out/ubuntu-touch-android9plus-rootfs-arm64.tar.gz \
    ~/halium-out/halium_halium_arm64.tar.xz
```

`out/system.img` (sparse) goes into the logical `system_a` partition; the
recovery's fastbootd resizes it within the free space of `super`.

## Testing

`tests/qemu-recovery.sh` boots the boot images under QEMU in recovery mode
with a copy of the stock V1.08 `super` (simg2img of the firmware's
`super.img`), lets the recovery's fastbootd take `fastboot flash system_a
out/system.img` over TCP, and checks that every other logical partition
keeps its extents and contents and that `system_a` holds the system.

## How the device runs

- First stage: the Halium initrd loads the stock first stage modules from
  `vendor_boot` in the stock order (`modules.load`, `modules.load.recovery`
  in recovery).
- Android side: `mount-android-partitions` mounts the stock logical
  partitions and the modem's NVRAM partitions from the stock fstab. Inside
  the container, the stock vendor init loads the second stage modules from
  `system_dlkm` and `vendor_dlkm`, and `ueventd` serves firmware from
  `/vendor/firmware`, as on stock Android.
- Ubuntu Touch owns audio (PulseAudio loads the vendor audio HAL) and the USB
  gadget (usb-moded). The matching Android 16 AIDL services stay disabled
  (`overlay/system/usr/share/halium-overlay/system/etc/init/init.disabled.rc`).
- `cgroups.json` in the Halium overlay marks Android's cgroup v1
  controllers optional, since Ubuntu runs the unified hierarchy only.

## Status

Everything builds from source on an arm64 host. Under QEMU the recovery
starts from the stock `super` layout, enters fastbootd and writes the
system into `system_a`, leaving the stock partitions untouched. The device
itself has not booted this build yet.
