# Ubuntu Touch for the Teclast T70 Pro

A Halium 16 GSI port of Ubuntu Touch (26.04-1.x) to the Teclast T70 Pro
(G3D1, MediaTek Helio G100 / MT6789, LTE), on the stock Android 16 V1.08
firmware. It follows the standard layout of
[halium-generic-adaptation-build-tools](https://gitlab.com/ubports/porting/community-ports/halium-generic-adaptation-build-tools)
ports, with the Volla Phone Quintus (volla-algiz, `halium-16.0`) as the
reference. The kernel, every kernel module (GKI and MediaTek vendor drivers)
and the device tree are built from source; Ubuntu Touch's rootfs and the
Halium GSI go into the logical `system` partition. The device's own stock
`vendor`, `odm` and firmware partitions stay as they are, and so do
`vendor_dlkm` and `system_dlkm`, whose modules the source-built ones replace
at run time.

## Contents

| Path | What |
|---|---|
| `deviceinfo` | Build and boot parameters for the build tools |
| `build.sh` | Entry point: second stage modules, MTP responder, build tools, boot images, device tarball |
| `host/build-kleaf.sh` | Kernel, modules and device tree with Kleaf, from the T70 Kleaf manifest |
| `host/build-debs.sh` | The T70's own Debian packages (repowerd, libhybris, hybris-vulkan, lomiri-telephony-service, pulseaudio-modules-droid, libertine) and the OpenStore click from source, as an apt repository for the rootfs |
| `host/private-sources.sh` | The sources that are in private repositories only (secure-video-blit, va-v4l2), their pinned commits, and the mirror on the build machine that the builds read them from |
| `host/` | Also: clang r536225 and Rust 1.82.0 for the kernel, the Halium GSI and recovery, the rootfs, the system image |
| `bootconfig` | Stock vendor_boot's bootconfig |
| `vendor-ramdisk-overlay/lib/modules/` | The stock first stage module lists, `modules.load` and `modules.load.recovery` |
| `modules/` | The stock second stage module lists of `system_dlkm` and `vendor_dlkm`, and what the Ubuntu side loads |
| `tools/dlkm-modules.py` | Lays out the second stage modules as on the stock partitions, in the Halium overlay store, and checks the module set against the kernel (dependencies, symbols, KMI list) |
| `overlay/system/` | Device files for the rootfs (Ubuntu side and `usr/share/halium-overlay` for the Android container) |
| `ramdisk-recovery-overlay/` | UBports recovery: T70 fstab (operating system partitions only) and USB setup |
| `waydroid/` | Waydroid system and vendor images for the Halium 16 host, from the Halium tree |
| `tests/qemu-recovery.sh` | The recovery flashing the system under QEMU |
| `tests/qemu-ged-ge.sh` | `ged_ge`, the kernel module behind Android's buffer allocator in the panfrost GPU mode, under QEMU: `/proc/ged` as MediaTek's user space uses it, and never loaded with `ged` |
| `tests/sd-trial.sh` | Boot images for trying a build from slot B with the system and data on the SD card |
| `tests/gpu-bench/` | Tests of the GPU benchmark kit (`t70pro-gpu-bench`): `run-tests.sh` runs it against fake roots of both graphics stacks with fake programs; `vm-check.sh` runs it against the real benchmark programs in the Lomiri VM |
| `tests/kms-planes-test.sh` | Graphics mode K's switch for client buffers on the display's planes (`t70pro-gpu-mode kms-planes`), offline in a user namespace: the Mir environment of Lomiri and the login screen in each graphics mode with the switch on and off, and the start and stop of the Android container's blitter service |
| `tests/switches/` | `t70pro-switches` on a fake root with stock values: `python3 -B -m unittest discover -s tests/switches -v` |

Nothing proprietary is kept here or used to build. The module lists are the
stock configuration as text; the modules themselves come from the Kleaf
build. The vendor's userspace (HALs, firmware) is used from the device's own
partitions at run time.

## Sources

- Kernel, modules and device tree: the
  [t70pro-kleaf-manifest](https://git.hanast.dev/lexia/t70pro-kleaf-manifest),
  which pins every project to a commit:
  - [t70pro-kernel](https://git.hanast.dev/lexia/t70pro-kernel), branch
    `android16-6.12-t70pro`: the stock GKI source (android16-6.12, 3c4da64)
    plus Ubuntu Touch's needs (SysV IPC, AppArmor, hci_vhci).
  - MediaTek's MT6789 kernel modules and device tree (`kernel_device_modules-6.12`,
    `vendor/mediatek/kernel_modules`) from the onn 11" Core GPL release, with
    the T70 Pro's board drivers, configuration and device tree (the Himax
    stylus included).
  - Kleaf (`kernel/build`) and MediaTek's Kleaf rules (`bazel_mgk_rules`),
    with arm64 host support, and the T70 build entry point (`t70`).

  `host/build-kleaf.sh` builds them with clang r536225 and Rust 1.82.0, the
  stock GKI's toolchain, built from source on arm64 hosts
  (`host/build-kernel-clang.sh`, `host/prepare-kernel-rust.sh`). One stock
  `vendor_dlkm` module has no source and is left out: `fpsgo.ko`
  (MediaTek's frame pacing), which the vendor's init loads by name and only
  logs its absence. `perf_common_v.ko`, of which MediaTek ships two objects
  only, is built from sources written from the stock module (same code).
- Build tools: [halium-generic-adaptation-build-tools](https://git.hanast.dev/lexia/halium-generic-adaptation-build-tools),
  branch `t70pro`. This is upstream `main` with the vendor module support of
  the `personal/notkit/build-kleaf-modules` branch, plus
  `deviceinfo_kernel_host_pahole`, `RUST_PATH` and
  `deviceinfo_kernel_prebuilt_dir` (a kernel built elsewhere, here with Kleaf).
- Boot ramdisk: Halium's initramfs-tools-halium (`dynparts`), as the build
  tools fetch it.
- Halium 16 GSI and recovery: `host/build-halium.sh` builds them in a Halium
  16 tree (github.com/Halium/android `halium-16.0`; on arm64 hosts with the
  LineagePorts host changes). The GSI is the generic `halium_arm64` plus
  secure-video-blit's blitter service (securevideoblitd, off until graphics
  mode K's kms-planes switch starts it), packed as UBports' CI packs it. The
  recovery is the UBports recovery from the `halium-16.0` port of
  halium_bootable_recovery, in place of the Halium 14 one the build tools
  download.
- Rootfs: `host/build-rootfs.sh` builds Ubuntu Touch 26.04-1.x with UBports'
  rootfs-builder-debos recipe, from a branch whose recipes also run without
  fakemachine.
- uMTP-Responder 1.6.8 for MTP, built from source by `build.sh`.
- The T70's packages, built by `host/build-debs.sh` in a clean Ubuntu 26.04
  chroot with the UBports 26.04-1.x repository, each from a pinned commit:
  - repowerd: [repowerd](https://github.com/t70-pro-multi-os/repowerd), branch `t70pro`,
    upstream with the binder booster driving the AIDL power HAL (the T70's
    `android.hardware.power.IPower`), which upstream's build never reaches
    without deviceinfo configuration.
  - libhybris: UBports' packaging at a commit with patch 0025 (the EGL ws
    display shared between surfaceless and default displays; without it
    QtWebEngine falls back to llvmpipe), which the 26.04-1.x archive does not
    ship.
  - hybris-vulkan: [hybris-vulkan](https://github.com/t70-pro-multi-os/hybris-vulkan),
    the Khronos Vulkan loader diverted in place of libvulkan1-hybris's and the
    Termux Vulkan wrapper ported to libhybris as an ICD for the stock Mali
    driver, so that X11 programs get Vulkan too.
  - mesa-vulkan-panvk-v9: [ubuntu-touch-apps](https://github.com/t70-pro-multi-os/ubuntu-touch-apps)
    `mesa-vulkan-panvk-v9/` (packaging only) over [mesa](https://github.com/t70-pro-multi-os/mesa)
    `panvk-v9`: PanVK, Mesa's Vulkan driver, with the Valhall v9 series for
    the Mali-G57 on panfrost, for graphics mode K. Its manifest is outside the
    loader's search path, so mode H never loads it; `PANVK_MESA_REV` builds
    another Mesa commit with the same packaging.
  - lomiri-telephony-service: [lomiri/lomiri-telephony-service](https://github.com/t70-pro-multi-os/lomiri/tree/t70pro/lomiri-telephony-service), branch `t70pro`,
    upstream with calls routed to the speaker when the sink has no earpiece
    port. Upstream skips such a sink; the MediaTek HAL then never opens the
    call path, VoLTE calls end after 10 s ("RTP timeout") and the HAL leaves
    every output stream suspended (no sound until PulseAudio restarts).
  - pulseaudio-modules-droid: [pulseaudio-modules-droid-packaging](https://github.com/t70-pro-multi-os/pulseaudio-modules-droid-packaging), branch `t70pro`,
    UBports' packaging with a patch for MediaTek's HAL: the HAL applies the
    gain of the Android volume index its AudioPolicyManager sends, which
    nothing sends here, so the loudness would not follow PulseAudio's volume;
    the patch holds it at the top index on each routing. In a call the HAL
    drops a voice volume set before the call path is routed; it is set again
    after.
  - Libertine: [libertine](https://github.com/t70-pro-multi-os/libertine), branch `t70pro`,
    upstream with chroot containers extracting the Ubuntu base tarball as
    before Python 3.14, whose default `data` filter refuses its absolute
    symlinks ("'etc/alternatives/awk' is a link to an absolute path"); built
    without upstream's tests, whose CLI test fails on 26.04 with or without
    the patch. Bind mounts work from System Settings and take SD cards and
    USB drives under `/run/media/<user>`, where udisks2 mounts them.
  - lxc-android-config: [lxc-android-config](https://github.com/t70-pro-multi-os/lxc-android-config), branch `t70pro`,
    upstream with the AppArmor cache wipe (`apparmor.service`'s
    ExecStartPre) returning success when the system is not system-image
    based. Upstream's returns 1, and images installed without system-image
    have a channel but no build number in `/etc/system-image`, so
    `apparmor.service` fails on every boot and no profile in
    `/etc/apparmor.d` is loaded (snapd and click load their own).
    Its `writable-paths` also syncs `/usr/share/polkit-1/actions`, where
    snapd adds the polkit actions of snaps.
  - ayatana-indicator-sound: [ayatana-indicators/ayatana-indicator-sound-packaging](https://github.com/t70-pro-multi-os/ayatana-indicators/tree/t70pro/ayatana-indicator-sound-packaging),
    branch `t70pro`: UBports' packaging with the choice of output (speaker,
    headset, Bluetooth) in the sound menu and 15 volume steps for the keys.
  - lomiri-keyboard: [lomiri/lomiri-keyboard](https://github.com/t70-pro-multi-os/lomiri/tree/t70pro/lomiri-keyboard),
    branch `t70pro`: Korean layouts with symbols on long press, a split
    layout whose halves sit beside the gap, a number row, cursor moves by
    sliding on the space bar, word deletion by sliding on backspace, and a
    toolbar (settings, paste, cursor pad, split, hide) in the suggestion
    strip; each a setting of its own.
  - lomiri-keyboard: [ubuntu-touch-korean/lomiri-keyboard-dict-ko](https://github.com/t70-pro-multi-os/ubuntu-touch-korean/tree/main/lomiri-keyboard-dict-ko),
    the Korean prediction database built from OpenSubtitles2018 at package
    build time (the corpus is downloaded, not kept in the repository).
  - lomiri-system-settings: [lomiri/lomiri-system-settings](https://github.com/t70-pro-multi-os/lomiri/tree/t70pro/lomiri-system-settings),
    branch `t70pro`, and [lomiri/lomiri-system-settings-extras](https://github.com/t70-pro-multi-os/lomiri/tree/t70pro/lomiri-system-settings-extras):
    the Settings app with the T70's pages and backends (app permissions,
    sound details, keyboard, battery and location options).
  - [ubuntu-touch-apps/lomiri-appimage](https://github.com/t70-pro-multi-os/ubuntu-touch-apps/tree/main/lomiri-appimage): AppImages in
    `~/Applications` and `~/Downloads` show in the app list, read without
    running them.
  - File Manager: [lomiri/lomiri-filemanager-app](https://github.com/t70-pro-multi-os/lomiri/tree/t70pro/lomiri-filemanager-app)
    at an upstream `main` commit that shows SD cards and USB drives under
    `/run/media/<user>`, as a click in the repository's `clicks/`.
  - Mir: Mir 2.28.0 with UBports' packaging,
    [mir/mir2-packaging](https://github.com/t70-pro-multi-os/mir/tree/t70pro/mir2-packaging),
    branch `t70pro`, plus a fix for Lomiri aborting while typing: Mir frees
    a deactivated input method context while maliit still uses it
    ("Implementation of resource ... of zwp_input_method_context_v1 is NULL").
  - maliit-framework: [maliit-framework-packaging](https://github.com/t70-pro-multi-os/maliit-framework-packaging),
    branch `t70pro`: maliit destroys an input method context after its
    deactivation, as the protocol says (it needs the Mir fix above).
  - lomiri-app-launch: [lomiri/lomiri-app-launch](https://github.com/t70-pro-multi-os/lomiri/tree/t70pro/lomiri-app-launch),
    branch `t70pro`: a process that moved out of its app's systemd unit but
    is still the unit's main process belongs to the app. Chromium and every
    Electron app move into a scope of their own, and without this Lomiri
    shows them as "Unknown App".
  - OpenStore: the [OpenStore app](https://gitlab.com/theopenstore/openstore-app)
    v4.2.0 as a click for ubuntu-touch-26.04-1.x, built as upstream's 26.04
    CI does (Qt 6) with `patches/openstore-app` (the Qt 6 snapd library,
    carried in the click), in the repository's `clicks/`, which the recipe
    installs in place of the OpenStore's download. The OpenStore serves only
    a 20.04 build, which bundles libsoup 2.4 and needs libxml2.so.2, gone in
    26.04.

  The rootfs recipe adds this repository above the UBports one
  (`local_apt_repo`) and takes it out of the image afterwards, pinning
  what it installed at those versions
  (`/etc/apt/preferences.d/image-builds.pref`, priority 2001, above the
  UBports repository's 2000). These packages change only with a new image:
  apt on a read-write root keeps them instead of taking the archives'
  builds, some of which sort higher (UBports' Mir 2 and qtmir, without the
  T70's patches).

## Building

To rebuild everything from nothing (a new build machine, every local copy
gone), see [RECOVERY.md](RECOVERY.md): the remotes, the order and the
toolchains.

On Ubuntu 26.04 arm64, with these packages:

```
sudo apt install bc bison build-essential clang cmake cpio curl fakeroot flex git \
    kmod libdw-dev libelf-dev libssl-dev llvm lz4 ninja-build pahole python3 \
    repo xz-utils android-sdk-libsparse-utils
```

```
host/build-kleaf.sh
./build.sh
```

Nothing a build fetches, prepares or makes goes into this checkout.
`host/paths.sh` names each place, and each follows its variable: build
environments under `~/work` (the Kleaf workspace `~/work/kleaf`, the rest in
`~/work/t70pro-ut`), outputs under `~/out` (this build's in
`~/out/t70pro-ut`), the build tools' checkout in
`~/src/halium-generic-adaptation-build-tools`.

`host/build-kleaf.sh` syncs the Kleaf workspace into `T70_KLEAF` (or the
directory given), prepares its arm64 host prebuilts and builds; the result
is the workspace's `out/mgk_64_k612/dist`, which `./build.sh` hands to the
build tools as the prebuilt kernel (`T70_KLEAF_DIST` names another one).
The first run builds clang r536225 from source (about an hour), since no
arm64 prebuilt of that revision exists; it is kept in
`~/work/t70pro-ut/toolchains`. The manifest has no x86_64 host prebuilts, so
the Kleaf build runs on arm64 hosts only.

`./build.sh` builds in `~/work/t70pro-ut/device`: a fresh copy of the
checkout's tracked files as the working tree has them (untracked files stay
out), with the generated overlay files and the build tools at the commit it
pins, and the build tools' downloads, which it keeps. The result is
`device_t70pro.tar.xz` in `T70_OUT` (or `./build.sh -o <directory>`), which
holds the rootfs overlay, the kernel modules, and `boot.img`,
`init_boot.img`, `vendor_boot.img` and `dtbo.img` under `partitions/`.

The whole system, from source:

```
host/build-kleaf.sh                                          # kernel, modules, device tree
host/build-halium.sh ~/work/halium-16 ~/out/t70pro-halium    # GSI and recovery
host/build-debs.sh ~/out/t70pro-debs                         # the T70's packages
host/build-rootfs.sh ~/out/t70pro-rootfs ~/out/t70pro-debs   # Ubuntu Touch rootfs
T70_RECOVERY_RAMDISK=~/out/t70pro-halium/ramdisk-recovery.img ./build.sh
host/build-system-image.sh ~/out/t70pro-rootfs/ubuntu-touch-android9plus-rootfs-arm64.tar.gz \
    ~/out/t70pro-halium/halium_halium_arm64.tar.xz
```

The rootfs recipe installs the pinned T70 GStreamer package with MediaTek
M21S support. Include the ARM64 `t70-mesa-integration4` package in the
indexed package repository to use its private Mesa runtime in K mode.

`system.img` (sparse) goes into the logical `system_a` partition; the
recovery's fastbootd resizes it within the free space of `super`.

Waydroid images for this Android 16 (Halium 16) host, from the same Halium
tree with Waydroid's lineage-23.2 manifests and patches
(`waydroid/patches` adds what the arm64 host's clang 22 and the Halium tree
need); `restore` puts the tree back for the Halium build:

```
waydroid/build-images.sh sync && waydroid/build-images.sh build
waydroid/build-images.sh restore
```

Waydroid itself is in the rootfs as UBports ships it (waydroid 1.6.3 with
UBports' patches, lxc, python3-gbinder, waydroid-sensors). Its patch 0008
reports this vendor (no `ro.vndk.version`, vendor SDK 36) as `HALIUM_16`,
which makes Waydroid take the host's HALs through the host binder and needs
binder devices of its own, `anbox-binder`, `anbox-hwbinder` and
`anbox-vndbinder`; the kernel configuration lists them
(`CONFIG_ANDROID_BINDER_DEVICES`, as UBports' GKI `halium.config` does).

The images reach the device as a Waydroid OTA channel, the way Waydroid
updates them (`waydroid upgrade`). Export the signed images and set
`T70_WAYDROID_PLATFORM_SIGNER_SHA256` as described in [Widevine release
signing](waydroid/WIDEVINE.md). Then write the channels and their zips:

```
waydroid/package-ota.sh ./signed-images https://<host>/<path> out/waydroid-ota
```

On the device, `sudo waydroid init -c https://<host>/<path>/system -v https://<host>/<path>/vendor`
takes them; the `channels.cfg` it prints, installed as
`/usr/share/waydroid-extra/channels.cfg`, makes those channels the default.

## Installing

Slot A of the internal storage; the firmware partitions, slot B and the
device's own data are never written.

The first install, from the bootloader's fastboot, also writes an empty
userdata and makes A the active slot:

```
host/flash-internal.sh --wipe-userdata          # the images in T70_OUT
```

A newer build over an installed one goes in as an update.zip from the
UBports recovery, with adb sideload:

```
host/build-update-zip.sh            # ~/out/t70pro-ut/t70pro-ut-update-<YYYYMMDD>.zip
adb reboot sideload                 # from the recovery
adb sideload ~/out/t70pro-ut/t70pro-ut-update-<YYYYMMDD>.zip
```

Start the recovery on slot A first (the boot menu's Recovery item, or
`sudo reboot recovery` on Ubuntu Touch). The UBports recovery has no Apply
update menu item; `adb reboot sideload` to its adbd (root on this userdebug
recovery; Advanced > Enable ADB if adb does not see it) restarts it in
sideload mode. The package's update-binary (`host/update-zip/update-binary`)
writes `boot_a`, `init_boot_a`, `vendor_boot_a`, `dtbo_a`, `vbmeta_a` and
the logical `system_a` (resized within `super` with the recovery's
`lpresize` when the size changes), the partitions
`host/flash-internal.sh --update` writes. It refuses a package naming any
other partition, checks each image's SHA-256 before it writes and reads every
partition back afterwards, and leaves the active slot, userdata and the AVB
rollback values alone. The recovery carries no OTA keys, so it reports that
the signature could not be verified and asks "Install anyway?": choose Yes,
then Reboot system now.

The T70's own packages (`host/build-debs.sh`) are updated only this way. The
image pins them at its versions (`/etc/apt/preferences.d/image-builds.pref`),
so `apt upgrade` on a read-write root leaves them alone. Deleting that file
and running `apt full-upgrade` replaces them with the UBports and Ubuntu
archives' builds, and Lomiri may then not start.

## Testing

`tests/qemu-recovery.sh` boots the boot images under QEMU in recovery mode
with a copy of the stock V1.08 `super` (simg2img of the firmware's
`super.img`), lets the recovery's fastbootd take `fastboot flash system_a
system.img` over TCP, and checks that every other logical partition
keeps its extents and contents and that `system_a` holds the system.

`t70pro-gpu-bench` measures the two graphics stacks like for like: the
same glmark2 and vkmark runs, with the same options, render target and CPU
and DRAM settings, under ARM's driver (mode H) and under panfrost and Mesa
(mode K), at the shipped clocks and with the GPU held at the same frequency.
Every step records its GPU clock, temperatures, the shell's and other
processes' load and the kernel log, and a result whose conditions were not
met is kept but set aside. A round is three boots of the tablet, as root:
`t70pro-gpu-bench run --new-round` in mode H, `t70pro-gpu-bench run` in mode
K, and `t70pro-gpu-bench run` in mode H again; `t70pro-gpu-bench compare`
then writes the report (`t70pro-gpu-bench --help` has the rest).
`sh tests/gpu-bench/run-tests.sh` tests the kit on any Linux machine.
`t70pro-switches` lists, on the tablet, the functions of the stock graphics
stack and of the board's drivers whose code is there and which a switch turns
on or off (Android properties, configuration files, environment variables,
device tree properties, module parameters, sysfs, procfs and debugfs files,
kernel command-line parameters, kernel options), with the live value and a
verdict: ON, OFF (with how to turn it on), ABSENT, UNREADABLE or UNKNOWN. The
table is `overlay/system/usr/share/t70pro/switches.json`. `t70pro-switches
--off` shows only what is off, `sudo t70pro-switches` also reads what needs
root, `--save` keeps the report in `/var/log/t70pro/`, and `--output FILE`
writes it to `FILE`. It only reads.

Bugs on the Android side (the HALs) show in neither the journal nor
`dmesg` after the fact: journald does not read the kernel log here and
Android's log is root only. `mkdir /userdata/t70-trace` (as root) turns on
`t70-trace.service` from the next boot, which writes each boot's kernel log
and Android's main, system and crash logs (not the radio log, which holds SIM
identities) there; removing the directory turns it off.

## How the device runs

- Boot images: `boot.img` holds the Kleaf `Image.lz4`, as stock does;
  `vendor_boot.img` the MT6789 DTB (in the DT table LK expects), stock's
  bootconfig and the first stage modules; `dtbo.img` is the board overlay.
- First stage: the Halium initrd loads the source-built first stage modules
  from `vendor_boot` in the stock order (`modules.load`,
  `modules.load.recovery` in recovery).
- Android side: `mount-android-partitions` mounts the stock logical
  partitions and the modem's NVRAM partitions from the stock fstab. Before
  the container starts, `mount-halium-overlay` binds the source-built
  `system_dlkm` and `vendor_dlkm` module directories from
  `/usr/share/halium-overlay` over the stock partitions' `lib/modules`
  (`/system_dlkm` and `/vendor_dlkm` link to their mounts under `/android`).
  They are laid out as on stock (flat, `modules.load` in the stock order,
  `modules.dep` with `/vendor_dlkm/lib/modules/...` paths), so the stock
  vendor init's `init.insmod.sh` loads them as it would the stock ones, and
  the connectivity rc files find their modules there. `ueventd` serves
  firmware from `/vendor/firmware`, as on stock Android.
- Ubuntu side: the rootfs's `/usr/lib/modules` holds the first stage and
  `system_dlkm` modules, not the other vendor ones, so udev does not load
  second stage drivers ahead of the vendor init. At boot lxc-android-config
  binds `/android/system/lib/modules` (the `system_dlkm` set) over
  `/lib/modules`, which hides that tree from modprobe: `hci_vhci`
  (bluebinder's `/dev/vhci`) is carried in the `system_dlkm` set
  (`modules/system_dlkm.modules`) and bluebinder's drop-in loads it from
  there.
- `etc/pulse/touch-stream-restore.table` holds stock Android's default
  volume steps (of 15) as the roles' starting volumes: media 8
  (`ro.config.media_vol_default`), ringer and alarm 11
  (`ro.config.system_vol_default`, `ro.config.alarm_vol_default`), calls 10
  (`ro.config.vc_call_vol_default`), written in PulseAudio's dB
  (60 log10(step / 15)), and the keyboard's feedback sounds
  (`feedbacksound`, which ubuntu-touch-session's table leaves at 0 dB) at the
  ringer's. With `mtk_gain_table=` in the deviceinfo
  `PulseaudioModulesDroid_ExtraCardArgs` (`etc/deviceinfo/devices/T70Pro.yaml`),
  pulseaudio-modules-droid (patch 3002) reads a role's volume as the
  position of Android's slider and plays it with the stock gain table
  (`PlaybackVolDigi`) for its stream type and output device, as stock
  Android's MediaTek audio policy does; `t70-feedback-volume` keeps the
  feedback sounds at the ringer volume, as Android's System stream.
- Ubuntu Touch owns audio (PulseAudio loads the vendor audio HAL) and the USB
  gadget (usb-moded). The matching Android 16 AIDL services stay disabled
  (`overlay/system/usr/share/halium-overlay/system/etc/init/init.disabled.rc`).
- `cgroups.json` in the Halium overlay marks Android's cgroup v1
  controllers optional, since Ubuntu runs the unified hierarchy only.
