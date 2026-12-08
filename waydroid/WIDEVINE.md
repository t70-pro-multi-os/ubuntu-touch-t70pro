# Widevine in Waydroid on the T70

## What the stock vendor has (V1.08 vendor_a)

- HAL: APEX `/vendor/apex/com.google.android.widevine.nonupdatable.apex`
  - `bin/hw/android.hardware.drm-service.widevine`, AIDL
    `android.hardware.drm.IDrmFactory/widevine`
    (`etc/vintf/com.google.android.widevine.xml`)
  - started by `etc/com.google.android.widevine.rc` as
    `vendor.drm-widevine-hal` (user media, groups media mediadrm drmrpc system)
  - it links only libbinder_ndk, libcrypto, libc++ and its flags library, and
    loads OEMCrypto itself; without it, or without a valid root of trust, it
    falls back to L3 ("Could not load oemcrypto. Falling back to L3",
    "Bad Level 1 Root of Trust. Falling back to L3").
- OEMCrypto: APEX `/vendor/apex/com.mediatek.oemcrypto.apex`
  - `lib64/liboemcrypto.so` (also `/vendor/lib64/liboemcrypto.so`),
    `libTEECommon.so`, `libion_mtk.so`, `libdmabufheap.so`
  - TAs `firmware/t6/*.ta`, overlaid onto `/vendor/app/t6`
    (`etc/com.mediatek.oemcrypto.rc`)
  - opens `/dev/drm_wv`, `/dev/gz_kree`, `/dev/ion`, `/dev/teeperf`
  - keybox from `/mnt/vendor/persist` (`persist.vendor.mtk_keybox_enable`,
    `libwvkeyboxext.so`)
- TEE: TrustKernel (`etc/init/trustkernel.rc`, `bin/teed`,
  `bin/tee_check_keybox`), with the kernel modules `tkcore.ko`,
  `tkcore_drv.ko` and `teeperf.ko` plus GenieZone (`gz_*`). The nodes are
  `/dev/tkcoredrv`, `/dev/tkcore_client`, `/dev/tkcore_admin` and `/dev/drm_wv`
  (`etc/ueventd.rc`). Storage: `/mnt/vendor/persist/t6`,
  `/mnt/vendor/protect_f/tee`, `/data/vendor/t6`.
  The T70 kernel build ships all of these modules.
- Secure video: `c2.mtk.{avc,hevc,vp9}.decoder.secure`
  (`etc/media_codecs_c2.xml`, service `android.hardware.media.c2-mediatek-64b`),
  secure buffers from `/dev/dma_heap/mtk_svp_*`.

## What is implemented

- Image: `vendor-extra-hostaidls-widevine.patch` adds
  `android.hardware.drm.IDrmFactory/widevine` to `/system/etc/hostaidls.conf`,
  so libbinder sends that name to the host servicemanager. Only that instance:
  the container keeps its own lazy ClearKey.
- Waydroid (waydroid-packaging `0016`): the generated VINTF fragment declares
  every host AIDL `IDrmFactory` instance except ClearKey, from the host VINTF
  and from the host servicemanager's list (the Widevine declaration sits in
  the vendor APEX, which the host VINTF scan does not read).
- Image: `frameworks-av-waydroid-widevine-l3.patch` leaves the host HAL's
  security policy in place when protected overlays and protected Widevine
  playback are both enabled. Otherwise `DrmHalAidl` requests software
  security before opening a session. The HAL and the license decide the
  actual playback level.
- Video in general (waydroid-packaging `0015`, from UBports'
  `personal/notkit/host-codec2`): the host AIDL Codec2 stores are declared
  and `media.c2.hal.selection=aidl` is set. The container's codec XML search
  path (`/vendor_extra/etc` first) finds the host `media_codecs.xml`, which
  lists only the host stores' codecs (`c2.mtk.*`), and Waydroid enables the
  `c2.android` video decoders only with minigbm, so without this the
  container has no video decoder at all.

## Design: the host's Widevine HAL through the host binder

The Halium container already runs the vendor's HALs, `teed` and the TEE
clients. Waydroid images for Halium hosts reach host AIDL services through
`/dev/host_binder`, using the dual-driver libbinder (android_vendor_waydroid
`base-patches-36/frameworks/native/0015`, `0025`) and the services listed in
`/system/etc/hostaidls.conf`. UBports' Waydroid declares each such host HAL in
a generated VINTF fragment (debian/patches 0009 to 0012); the camera provider,
the allocator and the vendor Codec2 stores go this way already.

Widevine goes the same way:

1. Image: add `android.hardware.drm.IDrmFactory/widevine` to
   `vendor/waydroid/hostaidls.conf` (a patch in `waydroid/patches`).
2. Waydroid: a patch in the style of UBports' 0012 (in a fork of
   `waydroid-packaging`) declares `IDrmFactory/widevine` in the host
   fragment. The host VINTF scan reads only `/vendor/etc/vintf` and
   `/odm/etc/vintf`, and the Widevine declaration lives in the APEX, so the
   patch asks the host servicemanager over `/dev/binder` (python3-gbinder, as
   patch 0005 does for gralloc5) whether the service is registered.
3. The guest's media framework then enumerates the declared instance next to
   its own ClearKey. MediaDrm and MediaCrypto calls go to the host HAL, and
   shared buffers pass as file descriptors over the same kernel binder.

There are no TEE nodes, vendor libraries or keybox paths in the guest, and
no second `teed`: TrustKernel's admin node is system-only and its storage
lives in the Halium container's mount namespace. Bind-mounting the HAL into
Waydroid would need all of that, plus vendor APEX activation and the vendor
linker namespace in the guest.

## Protected display and verification

- In HWC mode, protected layers go to the host composer through
  `android_wlegl` with the device-composition switch enabled. In KMS mode,
  Waydroid graphics must be `mesa` with the host MediaTek allocator. The
  port supplies `ged_ge` to run that allocator with Panfrost and selects
  Mir's atomic KMS platform when KMS planes are enabled. The MediaTek DRM
  driver and the secure blitter handle the protected buffers.
- In Mesa mode, the Waydroid host package computes
  `ro.waydroid.protected_display_ready` for each container start. It checks
  the mounted Android composer, the active Lomiri Wayland peer with the
  atomic KMS module and protected-plane configuration, and the blitter's
  protected capability. The Mesa trial requires these components and their
  updated Waydroid system and vendor images. The property describes route
  readiness. MediaDrm still reports the actual session level.
- The two `persist.waydroid.widevine_l1` and
  `persist.waydroid.protected_overlay` settings override their respective
  defaults. The blob path can use both settings for a host-composer trial
  with device composition. Restart the Android session after changing
  them. HWC uses the normal multi-window layer path and SurfaceFlinger
  skips the task capture worker to keep the protected buffers separate
  from unprotected capture targets.
  Run `check-protected-video.sh` before and during an
  authorized protected stream. Look for an active `HW_SECURE_ALL`
  Widevine session, a secure decoder and a protected layer. In KMS mode,
  confirm both captures have the same boot ID, compare the live
  `mediatek_drm_v1` and `mtk_disp_sec` build IDs to the paired build
  artifacts, and compare completed secure frames and errors. Check the
  tablet panel for video in both modes.
- Use `waydroid/mesa-trial-check.sh` during ordinary video playback to check
  the live Panfrost renderer and a currently allocated MediaTek hardware
  decoder before assessing protected playback.
- For Netflix, `waydroid/capture-netflix-widevine.sh` reads one timed start
  of the app over an existing SSH connection, USB ADB, or from the tablet's
  own terminal. It prints only the levels and DRM error codes attributable
  to Netflix. An actual `opened=5` needs to coincide with the secure
  decoder, completed secure KMS frames and visible playback.
- `waydroid/check-widevine.sh` reports service availability, boot state
  and whether TEE storage is present. Its optional `--query` asks the
  host HAL for its advertised levels. To check the level of an Android
  session, read `MediaDrm.getSecurityLevel(sessionId)` and require
  `SECURITY_LEVEL_HW_SECURE_ALL`. That check establishes the session's
  level. Verify secure decoding and panel output during protected playback.
- For native Ubuntu Touch playback, the browser installer supplies the
  Linux Widevine CDM. QtWebEngine 6.11 registers the Linux library CDM as
  software-secure. Native L1 requires a Widevine client and OEMCrypto
  integration approved for the T70's boot configuration, plus a native
  player that maintains the protected path through decoding and display.
  The host HAL forwarding described above serves Android MediaDrm clients.

## Platform signing and app trust

The development image's `framework-res.apk` uses the public AOSP platform
certificate. Android checks app signatures both for updates and for access to
shared application data. Use a separate test data directory for the first
boot with a different platform key. For a release build, sign the Android
target-files package with the project's approved release keys before
extracting its system image. [AOSP release signing](https://source.android.com/docs/core/ota/sign_builds)

Use `build-images.sh sync` and `build-images.sh prepare` to prepare the
Waydroid product checkout before building specific targets. Build its
target-files and matching OTA tools using Android's `user` build variant.
Use Android's `OUT_DIR` to keep these build outputs in a dedicated directory
while using the existing source checkout.
[Android build variants](https://source.android.com/docs/setup/build/building)

```sh
OUT_DIR=/path/to/waydroid-out T70_WAYDROID_BUILD_VARIANT=user T70_WAYDROID_GRAPHICS=mesa \
  waydroid/build-images.sh m target-files-package otatools-package dist
```

If you also build the stock graphics variant, keep the Mesa target-files
before running the same command with `T70_WAYDROID_GRAPHICS=host`. Keep the product
configuration, including the GAPPS selection, consistent across both builds.
Use `sign_target_files_apks` from the matching OTA tools with the project's
approved APK, APEX and applicable AVB key mappings. [AOSP release signing](https://source.android.com/docs/core/ota/sign_builds)

Export the signed Waydroid images with:

```sh
platform_sha=$(openssl x509 -in /path/to/platform.x509.pem -outform DER | sha256sum | cut -d ' ' -f 1)
waydroid/export-signed-images.sh --mesa-only signed-mesa-target_files.zip "$platform_sha" ./signed-images
```

For a paired build, run
`waydroid/export-signed-images.sh signed-host-target_files.zip "$platform_sha" ./signed-images signed-mesa-target_files.zip`.
The export expands Android sparse images when needed, checks the system APK
signature, and reads the build properties from the EROFS system image and ext4
vendor images. Each image must report the Android `user` variant and
`release-keys` build tags without development tags. The paired export requires
an identical expanded signed `system.img` across the host and Mesa target-files
before writing `vendor-mesa.img`. It writes `SHA256SUMS` into the new output
directory.

Release OTA channels require the approved **public certificate** fingerprint:

```sh
export T70_WAYDROID_PLATFORM_SIGNER_SHA256=$(openssl x509 -in /path/to/platform.x509.pem -outform DER | sha256sum | cut -d ' ' -f 1)
waydroid/package-ota.sh /path/to/signed/images https://updates.example.org ./out/waydroid-ota
```

The packager verifies the APK signature in `system.img` with Android SDK
`apksigner`, rejects known AOSP development certificates and checks the actual
signer against the approved fingerprint. It checks the build properties of every
release image. For a paired channel, keep the three images and `SHA256SUMS`
together from the same trusted signed export. The packager checks their hashes
to catch mixed files before replacing the channel directory. `SHA256SUMS`
provides file consistency, while the APK check verifies the platform signer.
Set `APKSIGNER` to the SDK tool's path when it is outside `PATH`. Use
`--development` for a test OTA without an approved platform signer. The Ubuntu
Touch rootfs recovery ZIP updates the host system and leaves the Waydroid system
image on its persistent data path. Use the signed Waydroid channel to replace
that image.

The HWC window and task-scene paths keep submitted protected buffers alive
until Wayland releases them. Task-scene frames have independent release
fences so a later frame can finish first. The ordinary buffer timeout still
supports older compositors.
Check both protected playback and ordinary accelerated playback when validating
the H and K vendor builds on the tablet.

Google Play's device-integrity verdict uses hardware-backed evidence of a
locked bootloader and a certified OS image on Android 13 and later. Netflix
license authorization and real L1 playback require their own observations,
including the app's MediaDrm session and protected frame output. [Play Integrity verdicts](https://developer.android.com/google/play/integrity/setup)
