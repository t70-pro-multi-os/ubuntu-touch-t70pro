# Rebuilding from nothing

What it takes to rebuild the T70 Pro's Ubuntu Touch (kernel, Halium, rootfs,
system image, update.zip) and its Waydroid images when the build machine and
every local copy are gone. Everything needed is in remote repositories; this
file says which, and in what order. The details of each step are in
[README.md](README.md) ("Building", "Installing") and in the scripts'
headers.

## 1. The build machine

An arm64 Linux host, for example an [OrbStack](https://orbstack.dev) machine
on an Apple Silicon Mac:

```
orb create -a arm64 ubuntu:26.04 builder      # Ubuntu 26.04 "resolute", arm64
orb -m builder -u builder                     # a user named builder, sudo without password
```

The Kleaf and Android builds run natively on arm64 (no Rosetta, no x86
emulation). Checkouts go in `~/src`, build environments in `~/work`, outputs
in `~/out` (host/paths.sh has each place and the variable that moves it);
a checkout holds source only. Give the machine at least 400 GB of disk: the
Halium 16 tree and its out/ take about 240 GB, the Kleaf workspace and
caches about 40 GB. On
OrbStack the machine's disk lives in the Mac's free space: keep 50 GB or more
free on the Mac (Time Machine local snapshots hold what the machine deleted;
`tmutil deletelocalsnapshots <date>` frees it, and `sudo fstrim /` inside the
machine returns freed blocks to the Mac).

Packages (README.md lists the kernel's; these add the rest the scripts call):

```
sudo apt install bc bison build-essential clang cmake cpio curl fakeroot flex git \
    git-lfs kmod libdw-dev libelf-dev libssl-dev llvm lz4 ninja-build pahole python3 \
    repo xz-utils android-sdk-libsparse-utils debos debootstrap quilt dpkg-dev \
    erofs-utils e2fsprogs zip unzip openssl iptables iproute2
```

Git identity is passed per command (`git -c user.name=... -c user.email=...`
or GIT_AUTHOR_* variables), not set globally: a changed ~/.gitconfig breaks
repo inside the Android build sandbox (run `repo manifest -o /dev/null -r`
once outside the build if that happens).

## 2. Remotes

| What | Where |
|---|---|
| This repository (port: overlay, scripts, deviceinfo, tests) | Gitea `lexia/ubuntu-touch-t70pro`, branch `halium-16.0` |
| Build tools (halium-generic-adaptation-build-tools with the T70's changes) | Gitea `lexia/halium-generic-adaptation-build-tools`, branch `t70pro`, the commit pinned in build.sh |
| Kernel workspace manifest | Gitea `lexia/t70pro-kleaf-manifest` (`main`), projects `lexia/t70pro-kernel`, `t70pro-kernel_device_modules-6.12`, `t70pro-mediatek_kernel_modules`, `t70pro-kleaf`, `t70pro-kleaf-build`, `t70pro-bazel_mgk_rules`, the rest AOSP |
| Halium 16 tree manifest | Gitea `LineagePorts/android`, branch `halium-16.0`, file `t70pro.xml` (every project pinned; the arm64 host port is in the forks `LineagePorts/android_build`, `android_build_soong`, `android_bionic`, `android_system_sepolicy`, `android_external_flatbuffers`, `android_vendor_lineage`) |
| Device tree of the Halium tree (arm64 host prebuilts script, host patches) | Gitea `LineagePorts/android_device_teclast_t70pro`, `halium-16.0` |
| Rootfs recipe (debos) | Gitea `lexia/rootfs-builder-debos`, branch `t70pro` (host/build-rootfs.sh clones it) |
| Package sources | GitHub `t70-pro-multi-os/*` (public), pinned in host/build-debs.sh; a few private ones on Gitea `lexia/t70pro-*` |
| Private sources of the builds | Gitea `lexia/secure-video-blit` (protected video in graphics mode K: the package and the Android container's service) and `lexia/va-v4l2` (the V4L2 VA-API driver, branch t70pro), pinned in host/private-sources.sh |
| Waydroid build | Waydroid's own manifests, pinned in waydroid/build-images.sh |

Gitea is `git.hanast.dev` (ssh port 32222). From the OrbStack machine its ssh
may fail: push from the Mac through the machine's files
(`/Users/<you>/OrbStack/builder/home/builder/...`), or in the machine use
`GIT_SSH_COMMAND="ssh -F /dev/null -i ~/.ssh/id_ed25519"`. Gitea does not
create repositories on push; create them in its web UI or with
`tea repo create --private`.

Never commit to any of them: signing keys, tokens, prebuilt toolchains or
images (the scripts fetch those from their origins and check their hashes),
device identifiers, VPN or Tailscale details.

## 3. Sources and toolchains

```
git clone -b halium-16.0 ssh://git@git.hanast.dev:32222/lexia/ubuntu-touch-t70pro.git ~/src/ubuntu-touch-t70pro
git clone -b t70pro ssh://git@git.hanast.dev:32222/lexia/halium-generic-adaptation-build-tools.git \
    ~/src/halium-generic-adaptation-build-tools
cd ~/src/ubuntu-touch-t70pro
host/build-kleaf.sh -s            # repo init + sync of the Kleaf workspace into ~/work/kleaf
```

./build.sh takes the build tools (halium-generic-adaptation-build-tools,
Gitea `lexia/halium-generic-adaptation-build-tools`, branch `t70pro`) at the
commit it pins, from that checkout; it clones the checkout itself when there
is none.

The kernel toolchains are made on first use and kept in ~/work/t70pro-ut/toolchains:
host/build-kernel-clang.sh builds clang r536225 from source (about an hour;
no arm64 prebuilt of that revision exists), host/prepare-kernel-rust.sh gets
Rust 1.82.0; host/build-kleaf.sh calls both.

The private sources (host/private-sources.sh lists them with their commits)
are read from a mirror on the build machine,
`~/work/t70pro-ut/private-sources/<name>.git`, which a build script uses in
place of a URL (`host/private-sources.sh path <name>`, with
`host/private-sources.sh rev <name>` for the commit; host/build-debs.sh and
host/build-halium.sh do so). Fill it where Gitea answers. On the Mac, from
this repository in the machine's files:

```
cd /Users/<you>/OrbStack/builder/home/builder/src/ubuntu-touch-t70pro
host/private-sources.sh fetch /Users/<you>/OrbStack/builder/home/builder/work/t70pro-ut/private-sources
```

The fetch names the directory it fills on its first line, and wants the
directory named as long as the machine it runs on has no mirror of its own:
the Mac's home is not the build machine's. In the machine,
`host/private-sources.sh check` names each source, its pinned commit and its
mirror. A build machine that reaches Gitea itself runs
`host/private-sources.sh fetch ~/work/t70pro-ut/private-sources` there. Run
the fetch again when a pin in host/private-sources.sh changes; a build whose
pinned commit is not in the mirror stops and says so, and when git on the
build machine refuses the mirror (its files belong to another user), the
build stops with git's message.

The Halium 16 tree (about 100 GB of sources):

```
mkdir -p ~/work/halium-16 && cd ~/work/halium-16
repo init -u ssh://git@git.hanast.dev:32222/LineagePorts/android.git -b halium-16.0 -m t70pro.xml \
    --depth=1 --repo-rev=v2.68.1
repo sync -c -j8 --no-tags --no-clone-bundle
hybris-patches/apply-patches.sh --mb                 # Halium's patches, as commits
device/teclast/t70pro/host/prepare-arm64-host.sh     # arm64 host clang 22, Go, Rust, JDK, bison/flex/m4
```

prepare-arm64-host.sh downloads each prebuilt from its origin, checks its
hash and applies the host patches under device/teclast/t70pro/host/patches;
the arm64 builds then need
`LLVM_PREBUILTS_VERSION=clang-r584948b LLVM_RELEASE_VERSION=22 SKIP_ABI_CHECKS=true THINLTO_USE_MLGO=false`,
which host/build-halium.sh and waydroid/build-images.sh set.

## 4. Building

```
cd ~/src/ubuntu-touch-t70pro
host/build-halium.sh ~/work/halium-16 ~/out/t70pro-halium     # GSI tarball and recovery ramdisk
host/build-release.sh -k ~/out/t70pro-debs ~/out/t70pro-halium/halium_halium_arm64.tar.xz
```

host/build-release.sh builds the kernel (-k), every package
(host/build-debs.sh, in a debootstrap chroot it makes under
~/work/t70pro-ut/debs-chroot), indexes the package repository, then the rootfs,
`./build.sh`, the system image, vbmeta and the update.zip
(`~/out/t70pro-ut/t70pro-ut-update-<date>.zip`). `-p "pkg ..."` rebuilds only some
packages into an existing repository. Set
`T70_RECOVERY_RAMDISK=~/out/t70pro-halium/ramdisk-recovery.img` for build.sh to put the
UBports recovery in.

Waydroid development build (Android 16 for the container, 64-bit only,
`--gapps` for the Google apps build):

```
waydroid/build-release.sh --development --gapps ~/out/waydroid16-images-gapps ~/out/waydroid-ota-gapps file:///home/phablet/waydroid-ota
```

It syncs Waydroid's projects into the Halium tree, builds, and restores the
tree for the Halium build afterwards. For release channels, see the
[Waydroid signing and export steps](waydroid/WIDEVINE.md).

The device tarball carries two Waydroid build outputs, and `./build.sh`
stops unless `~/out/waydroid-t70pro-extra` (or `T70_WAYDROID_EXTRA`) holds
the ones `waydroid/t70pro-extra.sha256` pins:

- `hwcomposer.waydroid.so`: the T70 hwcomposer, hardware/waydroid's with the
  hwcomposer patches waydroid/build-images.sh applies. It carries the
  `ro.waydroid.protected_display_ready` marker waydroid-packaging 0034 reads.
- `mesa/vendor.img`: the `vendor-mesa.img` from waydroid/build-images.sh for
  the Waydroid system image on the tablet. Its `ro.vendor.build.date.utc`
  must equal `T70_MESA_VENDOR_DATETIME` in waydroid-packaging 0033.

When you rebuild them, change the checksums and that constant in the same
commit. Without the two files, Waydroid mounts the older Mesa vendor image in
/var/lib/waydroid/images/mesa and Android's surfaceflinger aborts at start.

### Keys

The T70 build has no long-lived keys to keep: host/build-vbmeta.sh makes a new
AVB key for each build (the bootloader is unlocked, orange state), and Kleaf
signs the modules it builds with a key made for that build. The stock vendor
modules' signer certificates the kernel trusts are public and committed
(kernel-6.12 certs/t70pro-stock-module-signers.pem).

### Pitfalls

- A tree out of the source directory (OUT_DIR elsewhere) with Siso 1.5.8
  fails the kernel .config step: use `SOONG_NINJA=ninja`.
- `cmd | grep -q` under `set -o pipefail` fails when grep stops early: use
  here-strings (`grep -q x <<< "$var"`).
- host/build-debs.sh empties `<chroot>/build` with sudo: never bind-mount a
  work tree there.
- Kernel Image options go in ~/work/kleaf/kernel-6.12 arch/arm64/configs/t70pro-halium.config
  (the module fragment cannot set them); check the built Image with
  `scripts/extract-ikconfig`. Options that change structures the stock vendor
  modules use (nf_tables changes struct net) must not be turned on.
- A new GKI module (=m) must also be listed in ~/work/kleaf/t70/build.config.t70pro
  GKI_MODULE_OUTS.
- Waydroid's manifest already brings vendor/gapps; do not add a second one.

## 5. Installing

First install from the bootloader's fastboot: `host/flash-internal.sh --wipe-userdata` (the images in ~/out/t70pro-ut).
Later builds: reboot to the UBports recovery on slot A, `adb reboot sideload`,
`adb sideload ~/out/t70pro-ut/t70pro-ut-update-<date>.zip`, answer Yes to "Install anyway?"
(the recovery has no OTA keys). Only slot A's OS partitions are written; the
firmware partitions, slot B and userdata are never touched. The T70's own
packages come only with a new image: the image pins them at its versions
(`/etc/apt/preferences.d/image-builds.pref`), so apt on a read-write root does
not replace them with archive builds.

Pass the project release public certificate and its pinned DER SHA-256 to the
boot-image build to enable automatic verification of signed recovery updates.

```sh
T70_RECOVERY_OTA_CERT=/path/to/releasekey.x509.pem \
    T70_RECOVERY_OTA_CERT_SHA256="$release_certificate_sha256" \
    T70_RECOVERY_RAMDISK=~/out/t70pro-halium/ramdisk-recovery.img \
    ./build.sh
```

Use the certificate fingerprint from the signed release's build record. The
build checks for the exact one-certificate trust archive in the recovery
fragment before packaging it into `vendor_boot.img`. Deploying that recovery
establishes trust for later OTA packages signed with the corresponding private key.

Waydroid on the tablet: copy the channel to /home/phablet/waydroid-ota, then
`sudo waydroid init -f -c file:///home/phablet/waydroid-ota/system -v file:///home/phablet/waydroid-ota/vendor -s GAPPS`
(without `-s GAPPS` for the vanilla build).

### Widevine L1 recovery releases

Build the Ubuntu Touch rootfs with `host/build-rootfs.sh` and the device
tarball and UBports recovery with `build.sh`. Use the pinned Halium GSI and
the adaptation tools' `prepare-fake-ota.sh` and
`system-image-from-ota.sh` to produce the installable images. Keep the
component tarballs, OTA command file and checksums with the full images
so the delivery can be installed from the port's supported initial state.

Build and publish the matching Waydroid images through the port's Waydroid
OTA tooling. Test a fresh Waydroid initialization, official Widevine
provisioning and protected playback on the physical panel.

Firefox DRM video (Widevine L3): `widevine-arm64 install` on the tablet
(package in the image); it fetches the module from Google and checks it.

## 6. Not in any repository

- The stock V1.08 firmware RAR (Teclast's download; kept by the owner). Only
  tests/qemu-recovery.sh and extracting the stock vendor for a full LineageOS
  build need it; the Ubuntu Touch build does not.
- Build outputs, caches, the package repository and images: all of them are
  made again by the steps above.
