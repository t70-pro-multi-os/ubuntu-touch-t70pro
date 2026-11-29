# Widevine in Waydroid on the T70 (design, not implemented)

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

## Design: the host's Widevine HAL through the host binder

The Halium container already runs the vendor's HALs, `teed` and the TEE
clients. Waydroid images for Halium hosts reach host AIDL services through
`/dev/host_binder`, using the dual-driver libbinder (android_vendor_waydroid
`base-patches-36/frameworks/native/0015`, `0025`) and the services listed in
`/system/etc/hostaidls.conf`. UBports' Waydroid declares each such host HAL in
a generated VINTF fragment (debian/patches 0009 to 0012); the camera provider,
the allocator and the vendor Codec2 stores go this way already.

Widevine would go the same way:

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

## Limits

- L1 needs the secure path end to end: decryption into `mtk_svp` buffers,
  a secure decoder (host Codec2 has them) and a display that never reads them.
  Waydroid hands frames to Lomiri, which composites with the GPU, and the GPU
  cannot sample protected buffers. So L1 content would decode but show black.
  L3 (software decrypt) content can play.
- Whether the TEE still gives L1 with the bootloader unlocked, and whether
  the keybox is intact, can only be seen on the device
  (`waydroid/check-widevine.sh`).
- Apps also check Play Integrity and device certification, which is a
  separate matter from Widevine.
