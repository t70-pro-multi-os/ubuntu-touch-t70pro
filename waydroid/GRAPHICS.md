# Waydroid graphics on the T70: the vendor's driver or Mesa

The Mesa-only T70 release starts Panfrost and KMS, and Waydroid uses the
paired Mesa vendor with MediaTek's allocator and media HALs.
`/usr/share/t70pro/mesa-only` selects this policy and gives protected KMS
planes a default of on. An explicit `kms-planes off` is retained.

Images without that policy support both `mali_kbase` with the stock Mali
stack and Panfrost with Mesa. They select a driver using
`/etc/writable/t70pro/gpu` and choose a matching Waydroid vendor at startup.

## The two vendor images

Both variants come from the same checkout and use the shared Android system
image. `build-images.sh` defaults to building `system.img` and
`vendor-mesa.img`. Set `T70_WAYDROID_GRAPHICS=both` for a dual-mode build.

| | `vendor.img` | `vendor-mesa.img` |
|---|---|---|
| channel file | `HALIUM_16.json` | `MAINLINE.json` |
| installed as | `<images>/vendor.img` | `<images>/mesa/vendor.img` |
| OpenGL ES | the host's `libGLES_mali.so` (its `egl` directory bound in) | Mesa's panfrost |
| Vulkan | none | Mesa's PanVK |
| allocator | the host's (MediaTek's, through the host binder) | the host's, or minigbm (below) |
| buffers to the compositor | `android_wlegl` (gralloc handles) | linux-dmabuf |

Mesa is `t70-pro-multi-os/mesa` at the commit `build-images.sh` pins
(`mesa_rev`): the Mesa of the host's packages (`panvk_mesa_rev` in
`host/build-debs.sh`: upstream main with the PanVK and Panfrost work for
Mali-G57, Valhall with the job manager) with the Android build commits of
Waydroid's Mesa on top. Both commits are in the history of the branch
`t70pro`, which has the Android build commits merged, so a host Mesa from
`t70pro` has them already. The container and Lomiri then draw with the same
drivers; when the host's Mesa moves, `mesa_rev` follows. Only the Mali drivers are built
(`WAYDROID_MESA_GALLIUM_DRIVERS=panfrost`, `WAYDROID_MESA_VULKAN_DRIVERS=panfrost`).
PanVK still gates Mali-G57 behind `PAN_I_WANT_A_BROKEN_VULKAN_DRIVER`; the
image's init exports it. The interface and the compositor draw with OpenGL ES
either way (`debug.hwui.renderer=skiagl`,
`debug.renderengine.backend=skiaglthreaded`); Vulkan is for the apps that ask
for it. To take Vulkan away without a rebuild: with graphics `mesa`, an empty
`ro.hardware.vulkan =` in `waydroid.cfg [properties]` (the host tools then
name no driver and cover the Vulkan feature files); with `mesa-gbm`,
`ro.hardware.vulkan=` in `/data/misc/waydroid_settings` of the session's
data (the image's waydroid-init does the same there).

## How a start chooses (waydroid-packaging 0027)

On a Mesa-only T70 release the effective setting is `mesa`. On dual-mode
Halium releases, `[waydroid] graphics` in `/var/lib/waydroid/waydroid.cfg`
accepts:

- `auto` (default): `host` when a vendor GPU device node is there
  (`/dev/mali0`). Else, with a render node of a driver Mesa has (panfrost's
  `/dev/dri/renderD128`): `mesa` when the host's allocator service runs,
  `mesa-gbm` when it does not. The port sets nothing: Waydroid follows
  whatever driver the kernel loaded and whatever the Android container
  brought up.
- `host`: `vendor.img`, the host's EGL, gralloc and HALs. As before.
- `mesa`: `vendor-mesa.img`. Mesa draws, but buffers still come from the
  host's MediaTek allocator and mapper, and the host's HALs stay: Codec2
  (hardware decoding), Widevine and the camera hand out and take those
  buffers, as with `host`. Mesa imports them by their mapper metadata
  (`u_gralloc`'s IMapper path), and the hwcomposer sends them to Lomiri as
  dma-bufs described by the same metadata.
- `mesa-gbm`: `vendor-mesa.img` as on a mainline host: minigbm on the render
  node, no host HALs (no hardware decoding, no Widevine, no host camera).
  It is the fallback for a MediaTek allocator that does not work without
  `mali_kbase` and `ged`: the interface still comes up.

`waydroid status` prints the mode (`Graphics:`). Mesa-only T70 releases
use the `MAINLINE` vendor channel while retaining the `HALIUM_16` services.
Dual-mode releases can keep both vendor images installed so switching
GPU drivers needs no network.

With Mesa the host tools also take back what the image declares and
panfrost does not have: the Android Extension Pack feature (geometry and
tessellation shaders), and `ro.opengles.version` is 3.1.

In the image, `waydroid-init` detects the GPU only when the host's vendor is
not bound over `/vendor_extra` (`mesa-gbm`, mainline hosts): it then starts
the minigbm allocator and sets EGL, gralloc and Vulkan. With the host's
vendor bound (`host`, `mesa`) those come from the host tools.

## Buffers of the host's gralloc as dma-bufs (hwcomposer)

With graphics `mesa` Lomiri runs on Mesa and has no `android_wlegl`. The
hwcomposer then describes each buffer by the mapper's standard metadata, the
way Mesa does: DRM format, modifier and every plane's offset and stride
(`hardware-waydroid-hwcomposer-gralloc-dmabuf.patch`).

- MediaTek's decoders write `HAL_PIXEL_FORMAT_NV12_BLK` (0x7F000001): NV12 in
  16x32 tiles, `DRM_FORMAT_NV12` with `DRM_FORMAT_MOD_MTK_16L_32S_TILE`
  (0x0b00000000000001), which panfrost samples (external only). A mapper that
  reports it as linear, or not at all, gets that modifier from a table, and
  planes from the stride if it gives none.
- Android `YCBCR_P010` and mapper-reported `DRM_FORMAT_P010` require an
  explicit linear modifier and both planes with P010 sample geometry, even
  when the mapper already reports the FourCC. The compositor must advertise
  the resulting format and modifier. [Android P010 format](https://android.googlesource.com/platform/hardware/interfaces/%2B/062d1ecc16eec85827934acb70ff585f831b87b4/graphics/common/aidl/android/hardware/graphics/common/PixelFormat.aidl)
- The port still rejects private UFO and packed 10-bit tiles. These use
  device-specific compressed or packed layouts and require a matching
  import or conversion path. [Linux MediaTek tiled format layouts](https://kernel.org/doc/html/v6.15/userspace-api/media/v4l/pixfmt-yuv-planar.html)
- A format and modifier the compositor did not advertise is refused and
  logged instead of sent.
- Each kind of buffer is logged once (`gralloc buffer ...` in logcat, tag
  `hwcomposer`): what the mapper answered and what was sent, with the
  dma-buf's exporter name. With `android_wlegl` the same line is written when
  `persist.waydroid.log_buffer_formats` is true, which reads off a device
  with the vendor's driver what a dma-buf compositor would get.
- Protected layers (a secure decoder's output) keep the structure of the
  protected-overlay patch: their own subsurface below SurfaceFlinger's frame
  (`persist.waydroid.protected_overlay`). Over linux-dmabuf they carry no
  mark; Lomiri knows them by the heap that exported the dma-buf. The
  hwcomposer never maps or samples them.
- minigbm buffers (`mesa-gbm`) now go over with all their planes too.

## Verifying the Mesa video path

- In mode K, the port loads `ged_ge` for the MediaTek allocator when
  the kernel module is present. Confirm the allocator service is running
  and the selected Waydroid mode is `mesa`. For ordinary hardware video
  decoding, confirm Lomiri imports the decoder's tiled NV12 dma-buf.
- For protected video, verify the secure decoder, the protected
  subsurface and the host's atomic KMS plane. The host path depends on
  the MediaTek secure DRM modules, Mir's underlay and the secure MDP
  converter. See [the Widevine verification steps](WIDEVINE.md#protected-display-and-verification).
- Colour information of YUV buffers does not reach the compositor
  (linux-dmabuf has none).

## Tests

- The host tools' modes: `debian/tests/graphics-modes` of waydroid-packaging,
  against a faked host (nodes, properties, images, mounts).
- On the device: `buffer-formats-round.sh` (the vendor's driver: what
  MediaTek's mapper says about window and decoder buffers) and
  `mesa-device-round.sh` (panfrost: the mode `auto` takes, then `mesa-gbm` if
  that was `mesa` and failed).
