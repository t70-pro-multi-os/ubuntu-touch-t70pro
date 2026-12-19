#!/usr/bin/env bash
# Waydroid images for an Android 16 (HALIUM_16) host, from the Halium 16 tree
# (LineageOS 23.2): Waydroid's own lineage-23.2 manifests and patches at
# android_vendor_waydroid 3258696f1c06ad9d304220ad977f6f4331d65cfa, the Halium patches taken off for the build.
#   waydroid/build-images.sh sync|prepare|build|images|m|restore
#   waydroid/build-images.sh prepare       apply the patches before an m build
#   waydroid/build-images.sh images        after build: the images again, in
#                                          the tree as it is (a change made
#                                          there since; the patches are not
#                                          applied again)
#   waydroid/build-images.sh m <targets>   after build: m for those targets
#                                          alone, to see a module compile
# T70_WAYDROID_GAPPS=1 (for build) adds Google apps: ANDROID_USE_GAPPS=true,
# which the device tree turns into vendor/gapps/arm64/arm64-vendor.mk. Waydroid's
# own manifest already brings vendor/gapps (WayDroid-ATV/android_vendor_gapps,
# branch baklava, MindTheGapps' layout), as for Waydroid's GAPPS images. Its OTA
# channel type is then GAPPS instead of VANILLA.
# The tree is T70_HALIUM_TREE (default ~/work/halium-16) with the arm64 host port
# (native builds on an arm64 host, Rosetta-free); the build log of Waydroid's
# patch step and the tree's pinned manifest from before the first sync are
# kept in T70_WAYDROID_STATE (default .t70-waydroid in the tree). The images end up in
# ${OUT_DIR:-out}/target/product/waydroid_arm64_only (system.img, vendor.img).
# T70_WAYDROID_SOURCE_MIRROR can supply local bare repositories named by
# project, such as t70-pro-multi-os/mesa.git, for the pinned dependencies.
# vendor/securevideoblit, which host/build-halium.sh keeps in the tree for the
# Halium GSI outside every manifest, stays where it is in the Waydroid layout
# and is not part of these images: Soong does not read it (.find-ignore).
#
# Patches this applies on top of Waydroid's (waydroid/patches):
#   system-core-0020-ashmem-memfd-eperm.patch
#                  Waydroid's system/core 0020 rebased on the Halium tree
#   frameworks-base-waydroid-hide-app-handle.patch
#                  WM Shell decorates freeform tasks only: their captions stay,
#                  and no app handle is drawn over fullscreen and split tasks
#   system-core-waydroid-ueventd-game-controllers.patch
#                  game controllers (gamepads, joysticks, wheels; USB, host
#                  Bluetooth or Android's own Bluetooth) reach Android: ueventd
#                  makes their event nodes, which Waydroid's ueventd otherwise
#                  drops with every input device not named in
#                  persist.waydroid.uevent.whitelist, and replays those already
#                  connected at start (waydroid/INPUT.md)
#   system-core-waydroid-ueventd-host-nodes.patch
#                  ueventd leaves alone the host's device nodes LXC binds in
#                  (/dev/bus/usb, GPU, DRM, binder, uhid, ...: another file
#                  system than the container's /dev): no chown, unlink or
#                  mknod on the host's devtmpfs at a hot plug; and replays the
#                  USB MIDI ports (/dev/snd/midiC*, made in the container)
#                  connected before Waydroid started
#   system-core-waydroid-ueventd-coldboot-read-only.patch
#                  cold boot reads each device's uevent file from a read-only
#                  walk of /sys/devices instead of writing "add" into it (which
#                  sent an add uevent for every device to the host's udev at
#                  every Waydroid start); the input and MIDI replay goes, cold
#                  boot has every device again
#   system-apex-waydroid-sysfs-mount-once.patch
#                  apexd makes its detached sysfs mount and switches the
#                  superblock to read-write once, before any of its threads
#                  takes the mount. Waydroid's 0001 hands the descriptor out
#                  before the switch, and with the cold boot above nothing
#                  switches sysfs earlier: a thread could get EROFS for
#                  read_ahead_kb, which ends apexd-bootstrap and with it the
#                  container's start
#   external-cronet-libcxx-musl-host.patch
#                  cronet's libc++ for the musl host tools (ANDROID_HOST_MUSL)
#   external-fmtlib-cstdlib.patch
#                  fmt's format.h includes <cstdlib> for malloc and free,
#                  which clang 22's libc++ no longer pulls in (upstream fmt
#                  does the same)
#   hardware-ril-reference-ril-uninit.patch
#                  reference-ril answers an unknown call-selection request
#                  instead of sending an uninitialized AT command pointer
#                  (clang 22: -Wsometimes-uninitialized)
#   frameworks-av-waydroid-sensor-orientation.patch
#   frameworks-native-waydroid-sensor-axes.patch
#                  camera sensor orientation and motion sensor axes against
#                  the Waydroid window, from persist.waydroid.display_rotation
#                  and sensor_rotation (set by the host session)
#   frameworks-native-waydroid-tablet-axes.patch
#                  the tablet pipe (/dev/input/wl_tablet_events) gets tilt
#                  (-90..90 degrees) and distance (0..65535) ranges: a pen's
#                  tilt and hover reach Android (waydroid/INPUT.md)
#   vendor-extra-hostaidls-widevine.patch
#                  routes android.hardware.drm.IDrmFactory/widevine to the
#                  host (the T70's Widevine HAL and TEE); Waydroid declares it
#                  in its generated VINTF fragment (waydroid-packaging 0016)
#   hardware-interfaces-bluetooth-waydroid-broker.patch
#   device-waydroid-bluetooth-host-controller.patch
#                  Bluetooth for Android apps: Waydroid's simulated controller
#                  replaced by the AIDL default HAL, which takes the host's
#                  controller (HCI user channel) from waydroid-bt-broker on the
#                  host (waydroid-packaging 0021): the container's network
#                  namespace has no Bluetooth sockets. Turning Bluetooth on
#                  in Android is the opt-in: it is off at every boot, so
#                  starting Waydroid never takes the controller, and the host
#                  gets it back when Android turns it off or Waydroid stops
#                  (waydroid-bluetooth off refuses it; waydroid/BLUETOOTH.md)
#   frameworks-av-waydroid-widevine-l3.patch
#                  MediaDrm keeps the HAL default with a protected display
#                  route. Without one, it asks for software security.
#   vendor-extra-gnss-host-location.patch
#                  android.hardware.gnss-service.waydroid: the emulator's GNSS
#                  HAL reading the host's fixes from a socket instead of a QEMU
#                  pipe; waydroid-packaging 0020 forwards the host location
#                  service's fixes to it (the host keeps the GNSS hardware)
#   frameworks-av-waydroid-codec-lists.patch
#                  Codec2InfoBuilder reads the container's media_codecs.xml
#                  (the one that includes the ffmpeg store's list) next to the
#                  host's, which /vendor_extra puts first in the search path
#                  and which hid it; the ffmpeg store's CPU decoders are
#                  marked software only, so apps prefer the host's hardware
#                  decoders (waydroid-packaging 0025 ranks them last)
#   hardware-waydroid-audio-usb-to-host.patch
#                  no USB module in the audio policy: the host plays Android's
#                  audio on USB headsets and DACs; with USB devices passed to
#                  Android (waydroid-packaging 0018) Android would otherwise
#                  try to move its audio to a USB output it cannot open
#   hardware-waydroid-hwcomposer-shm-readback-imported.patch
#                  gralloc "android": SHM buffers (the pointer's) are read
#                  back through an imported handle; the EGL readback handed
#                  MediaTek's gralloc5 mapper an unimported handle and the
#                  hwcomposer died in getMetadata whenever a pointer showed
#   hardware-interfaces-hwc2on1-surface-damage.patch and
#   hardware-waydroid-hwcomposer-cursor-readback-on-change.patch
#                  hwc2on1adapter passes each layer's surface damage on to
#                  HWC 1.5, and the hwcomposer reads the pointer's SHM buffer
#                  back only when its frame changed, instead of at every
#                  composition while a pointer shows
#   hardware-waydroid-hwcomposer-protected-overlay.patch
#                  with persist.waydroid.protected_overlay=true (default
#                  false): protected layers (a secure decoder's output,
#                  Widevine L1) on their own subsurface below SurfaceFlinger's
#                  frame, their android_wlegl buffers marked
#                  GRALLOC_USAGE_PROTECTED, for Lomiri to pass on to the
#                  system compositor's overlay planes instead of the black
#                  GPU composition shows them as
#   hardware-waydroid-hwcomposer-protected-release.patch
#                  hold protected window attachments until Wayland releases them
#   hardware-waydroid-hwcomposer-protected-scene-release.patch
#                  use compositor release events for protected task scenes
#   frameworks-native-waydroid-protected-overlay-mode.patch and
#   hardware-waydroid-hwcomposer-protected-overlay-mode.patch
#                  use the regular multi-window layer path when protected
#                  overlays are enabled, avoiding unprotected task capture
#   hardware-waydroid-hwcomposer-gralloc-dmabuf.patch
#                  gralloc "android" without android_wlegl on the compositor
#                  (the host's GPU runs a mainline driver, Lomiri draws with
#                  Mesa): each buffer over linux-dmabuf, described by the
#                  mapper's metadata (DRM format, modifier, every plane);
#                  MediaTek's tiled NV12 with its modifier; each kind of
#                  buffer logged once; minigbm buffers with all their planes
#                  (waydroid/GRAPHICS.md)
#   hardware-waydroid-hwcomposer-validate-plane-fds.patch
#                  select the dma-bufs in each handle, skipping metadata fds,
#                  and require them to match the mapper's plane layout
#   hardware-waydroid-hwcomposer-linear-p010.patch
#                  use the verified linear layout for standard Android P010
#                  when the allocator omits its DRM FourCC
#   hardware-waydroid-hwcomposer-protected-display-default.patch
#                  use the host capability for the protected-overlay default
#   hardware-waydroid-hwcomposer-validate-reported-p010.patch
#                  require the same layout evidence for reported P010 FourCCs
#   hardware-waydroid-hwcomposer-surfaceview-task-window.patch
#                  an app's SurfaceView layers (a video, a camera preview, a
#                  game's surface) go to its task's window in the per-app
#                  window mode, by the package and activity in their names.
#                  Without "TID:" in the name they reached no window there,
#                  and as that mode claims every layer, nothing drew them
#                  (waydroid/tests/hwcomposer-surfaceview-test.sh)
#   hardware-waydroid-hwcomposer-input-region-per-frame.patch
#                  each frame a window's input region is a new, empty region
#                  that its layers add to; it was emptied with
#                  wl_region.subtract, which Mir ignores, so there it kept
#                  the rectangles of every frame
#   hardware-waydroid-hwcomposer-keep-wl-buffers.patch
#                  the wl_buffer cache outlives geometry changes (Android 16's
#                  SurfaceFlinger flags most frames so, and every layer got a
#                  new wl_buffer to import); a reused handle is caught by the
#                  allocation's id, idle entries go, and
#                  persist.waydroid.keep_wl_buffers=false brings back the old
#                  clearing (waydroid/tests/hwcomposer-buffer-cache-test.sh)
#   hardware-waydroid-hwcomposer-release-fences.patch
#                  a layer composed by the host is released when the host
#                  says so (wl_buffer.release), or after
#                  persist.waydroid.release_timeout_ms, instead of at the
#                  next frame: a host that samples the buffer when it
#                  composes read a buffer a decoder was writing again
#                  (waydroid/tests/hwcomposer-release-fence-test.sh)
#   hardware-waydroid-hwcomposer-idle-wl-buffers-by-time.patch
#                  a cached wl_buffer goes once no composition has used it
#                  for two seconds, instead of after 300 compositions: the
#                  host keeps each cached buffer imported, and so the memory
#                  of a buffer Android freed, also while the screen is still
#                  (waydroid/tests/hwcomposer-buffer-cache-test.sh)
#   hardware-waydroid-hwcomposer-log-connection-end.patch
#                  the log says why the host ended a connection: a protocol
#                  error, with its code and the interface and id of the
#                  object, or the socket's error
#   hardware-waydroid-hwcomposer-release-per-attachment.patch
#                  each wl_buffer.release signals one release fence point,
#                  the oldest: Mir 2 releases a buffer attached again for its
#                  earlier attachment while still showing it. The release
#                  timeout starts when a composition no longer attaches the
#                  buffer (waydroid/tests/hwcomposer-release-fence-test.sh)
#   hardware-waydroid-hwcomposer-crop-per-transform.patch
#                  a layer's crop goes to wp_viewport in the surface's
#                  coordinates for every transform (it was only transposed,
#                  which names other pixels for a crop off the buffer's
#                  middle), and FLIP_H and FLIP_V get the buffer transform
#                  of their own flip
#                  (waydroid/tests/hwcomposer-crop-transform-test.sh)
#   hardware-waydroid-hwcomposer-fractional-vsync-period.patch
#                  the guest's vsync period from the host's refresh rate in
#                  millihertz, not rounded down to whole hertz first
#   hardware-waydroid-hwcomposer-close-touch-fifo-on-resize.patch
#                  a display change closes the touch pipe's writer it
#                  replaces (one descriptor leaked each time), and touch
#                  writes wait for that reset
#                  (waydroid/tests/touch-fifo-selftest.py)
#   hardware-waydroid-hwcomposer-keep-protected-usage.patch
#                  a buffer's protected usage stays marked whatever window
#                  its layer goes to, and protected or unclassified buffers
#                  are kept from the ordinary export and from CPU copies
#   hardware-waydroid-hwcomposer-wait-before-submitting.patch and
#   hardware-waydroid-hwcomposer-wait-for-task-scenes.patch
#                  a layer's acquire fence is waited for before its buffer
#                  is looked up, read back or attached, and a task scene is
#                  committed only when every producer fence in it has
#                  signalled; after a failed fence the surface or scene
#                  shown before stays
#   hardware-waydroid-hwcomposer-full-ui-fullscreen.patch
#                  the full Android UI asks the host for fullscreen when the
#                  host tools asked for it (waydroid.full_ui_fullscreen, set
#                  by waydroid show-full-ui)
#   hardware-waydroid-hwcomposer-single-app-fullscreen.patch
#                  a single app's window asks the host for fullscreen while
#                  its task is the selected package's (waydroid.active_apps)
#                  and the display size is automatic
#                  (waydroid/tests/full-ui-fullscreen-selftest.py)
#   mesa-android-rgb-egl-import.patch
#                  EGL imports clear RGB buffers with the default YUV hints
#                  when the mapper leaves out chroma siting or dataspace
#   mesa-android-egl-single-layer-layout.patch
#                  EGL asks the mapper only for the format, modifier and
#                  plane layout of a clear single-layer buffer, not for the
#                  allocation size and layer count Vulkan's arrays need
#   mesa-android-verify-gralloc-dmabuf-fds.patch
#                  only the dma-bufs of a gralloc handle, matched to the
#                  mapper's plane layout, reach EGL and Vulkan; a handle's
#                  metadata descriptors do not
#   mesa-android-validate-linear-yuv-planes.patch
#                  a clear linear YUV420 EGL image is checked by the span
#                  each plane is sampled over: some MediaTek YV12 buffers
#                  report a chroma plane longer than the dma-buf
#   vendor-extra-init-mesa-on-android-vendor-hosts.patch
#                  waydroid-init takes a host for Halium only with the host's
#                  vendor bound over /vendor_extra (the bare directory is in
#                  every image, so its GPU detection never ran); and it takes
#                  the Vulkan features back when the image has no Vulkan HAL
#                  for the GPU or the settings file names none
#   device-waydroid-mesa-drivers-panvk.patch
#                  the Mesa drivers to build from the environment
#                  (WAYDROID_MESA_GALLIUM_DRIVERS, WAYDROID_MESA_VULKAN_DRIVERS);
#                  init exports PAN_I_WANT_A_BROKEN_VULKAN_DRIVER, which PanVK
#                  asks for on Mali-G57 (Valhall with the job manager)
#   device-waydroid-software-av1-limits.patch and
#   device-waydroid-apply-software-av1-limits-in-order.patch
#                  the ffmpeg store's software AV1 decoder offered up to
#                  1280x1280 and 1280x720 at 30 frames a second: its list
#                  gave 2048x2048 and no rate, so players took it for 1080p
#                  AV1 over a host's hardware decoders for other formats.
#                  The limits are read right after the ffmpeg store's list,
#                  which declares the decoder they update
#   device-waydroid-display-ignores-orientation-requests.patch
#                  the display ignores an app's orientation request whatever
#                  its size (vendor display_settings.xml): the host shell
#                  decides its shape, and Android 16 ignores such requests by
#                  itself only on a large screen
#
# Two vendor images (T70_WAYDROID_GRAPHICS, for build):
#   host  system.img and vendor.img: the host's EGL, gralloc and
#         HALs (libhybris hosts: the stock Mali driver). No Mesa.
#   mesa  (default) system.img and vendor-mesa.img: Mesa for a host whose GPU runs a mainline
#         kernel driver (panfrost: GLES by panfrost, Vulkan by PanVK), the
#         minigbm allocator on the render node, buffers to the compositor as
#         dma-bufs. Waydroid's MAINLINE vendor type; it goes with the same
#         system.img.
#   both  the two, Mesa first.
# T70_WAYDROID_VENDOR_ONLY=1 leaves system.img as it is, for a change in the
# vendor image only, such as the hwcomposer.
# T70_WAYDROID_BUILD_VARIANT=user selects the production Android variant.
# The development variant is userdebug.
# Mesa is t70-pro-multi-os/mesa (mesa_rev below): the Mesa of the host's
# packages (panvk_mesa_rev in host/build-debs.sh: upstream main with the
# PanVK and Panfrost work for Mali-G57) with the
# Android build commits of Waydroid's Mesa (WayDroid-ATV/android_external_mesa3d)
# on top, so the container and the host draw with the same drivers. On an
# arm64 build host its build-time compilers come from
# waydroid/mesa-host-tools.sh.
set -euo pipefail
action=${1:?sync, prepare, build, images, m or restore}
here="$(cd -- "$(dirname -- "$0")" && pwd)"
patches="$here/patches"
tree=$(realpath -- "${T70_HALIUM_TREE:-$HOME/work/halium-16}")
state="${T70_WAYDROID_STATE:-$tree/.t70-waydroid}"
mkdir -p "$state"
graphics="${T70_WAYDROID_GRAPHICS:-mesa}"
vendor_only="${T70_WAYDROID_VENDOR_ONLY:-0}"
variant="${T70_WAYDROID_BUILD_VARIANT:-userdebug}"
case "$graphics" in host|mesa|both) ;; *) echo "T70_WAYDROID_GRAPHICS: host, mesa or both" >&2; exit 1 ;; esac
case "$variant" in user|userdebug) ;; *) echo "T70_WAYDROID_BUILD_VARIANT: user or userdebug" >&2; exit 1 ;; esac
wd_rev=3258696f1c06ad9d304220ad977f6f4331d65cfa
# Bases for the tested composer and device patch series.
wd_hardware_rev=2341e5769885920412526c0fb4d9885912842308
wd_device_rev=3d278f51c57b7369dd273c4908538c2fce4a0305
wd_vndk_rev=abe57d2399e143ca59692d2ca47f1e26d6e9802d
wd_rust_rev=a0fe673b5f877fb0caff27afc014ed89a010cb0d
wd_ffmpeg_rev=c5b53ceda3390c614bc10095d31f7be6b29337eb
# t70-pro-multi-os/mesa, a commit in the history of t70pro: panvk_mesa_rev of
# host/build-debs.sh with the Android build commits. t70pro has those commits
# and the fixes of patches/mesa-android-*.patch, so moving mesa_rev onto it
# drops those patches.
mesa_rev=12ca1e44a71aa2f643eb406518ff6f7bf9f731ba
mesa_tools="mesa_clc vtn_bindgen2 panfrost_compile"
# Waydroid's 64-bit-only arm64 product. The T70's stock vendor is 64-bit only
# (/vendor/lib/egl has no libGLES_mali.so), and Waydroid binds the host's
# /vendor/lib{,64}/egl into the container, so a 32-bit zygote of the
# waydroid_arm64 product (zygote64_32) cannot load GLES and aborts in its
# preload; Android then never finishes booting.
product=waydroid_arm64_only
gapps="${T70_WAYDROID_GAPPS:-0}"
raw=https://raw.githubusercontent.com/waydroid/android_vendor_waydroid/$wd_rev/manifest_scripts/manifests-36
halium_patched="bionic build/blueprint build/make build/soong frameworks/av frameworks/native packages/modules/adb prebuilts/misc system/apex system/core system/hwservicemanager system/libhwbinder system/linkerconfig system/vold vendor/lineage"
lm=$tree/.repo/local_manifests/t70-waydroid.xml
extra=$tree/.repo/local_manifests/t70-waydroid-apps.xml
lineage_extra=$tree/.repo/local_manifests/t70-waydroid-lineage.xml
# LineageOS/android at the lineage-23.2 commit the Halium tree follows.
lineage_manifest_rev=84e40f4b7f32360505019b1fc468392766e5003c
# Paths where Waydroid's manifest puts a different project than Halium's: repo
# cannot switch a path's project in place, so the checkout and its
# .repo/projects entry go first (the objects stay in .repo/project-objects).
replaced="external/drm_hwcomposer external/libdrm external/libva external/libva-utils external/mesa3d external/minigbm external/rust/android-crates-io external/rust/ninja-to-soong prebuilts/vndk/v34"
switch_paths() { for p in $replaced; do rm -rf "$tree/$p" "$tree/.repo/projects/$p.git"; done; }
# The arm64 host port's local changes in a few projects are set aside (git
# stash "t70-arm64-host") while their commits change, and put back after.
stash_host() {
    repo forall -c 'if [ -n "$(git status --porcelain --untracked-files=no)" ]; then git stash push -q -m t70-arm64-host && echo "stashed $REPO_PATH"; fi' || true
}
unstash_host() {
    repo forall -c 'if git stash list | grep -q t70-arm64-host; then git stash pop -q && echo "restored $REPO_PATH"; fi' || true
}
# am_patch <project> <patch>: git am, without leaving a stopped sequence. A
# failed git am stays in the middle of the patch: repo sync then refuses to
# check the project out, and the next git am there refuses to start. Only the
# sequence this call started is ended; one that was already there stops the
# build.
am_patch() {
    local project=$1 git_dir
    git_dir=$(git -C "$project" rev-parse --absolute-git-dir) || return 1
    if [ -d "$git_dir/rebase-apply" ] || [ -d "$git_dir/rebase-merge" ]; then
        echo "$project already has a Git patch or rebase in progress" >&2
        return 1
    fi
    git -C "$project" am -q "$2" && return 0
    if [ -f "$git_dir/rebase-apply/applying" ]; then
        git -C "$project" am --abort || true
    fi
    echo "$project: $(basename "$2") does not apply" >&2
    return 1
}
# build_env <false|true>: the build's environment for one vendor image,
# without Mesa (the host's EGL and gralloc) or with it.
build_env() {
    set +u
    source build/envsetup.sh > /dev/null
    if [ "$(uname -m)" = aarch64 ]; then
        export LLVM_PREBUILTS_VERSION=clang-r584948b LLVM_RELEASE_VERSION=22 \
            LLVM_BINDGEN_PREBUILTS_VERSION=clang-r584948b SKIP_ABI_CHECKS=true \
            THINLTO_USE_MLGO=false ALLOW_MISSING_DEPENDENCIES=true
    fi
    if [ "$gapps" = 1 ]; then
        [ -f vendor/gapps/arm64/arm64-vendor.mk ] || { echo "vendor/gapps missing: run sync first"; exit 1; }
        export ANDROID_USE_GAPPS=true
    else
        unset ANDROID_USE_GAPPS
    fi
    export TARGET_USE_MESA=$1
    if [ "$1" = true ]; then
        # The drivers for Mali with the panfrost kernel driver only: GLES by
        # panfrost, Vulkan by PanVK. No llvmpipe, radeonsi or lavapipe (they
        # need LLVM built for Android), none of the Rust ones, and not
        # panfrost's own Rust compiler (kraid, not what Mali-G57 uses).
        export WAYDROID_MESA_GALLIUM_DRIVERS=panfrost WAYDROID_MESA_VULKAN_DRIVERS=panfrost \
            WAYDROID_MESA_MESON_ARGS=-Dpanfrost-rust=false
    else
        unset WAYDROID_MESA_GALLIUM_DRIVERS WAYDROID_MESA_VULKAN_DRIVERS WAYDROID_MESA_MESON_ARGS
    fi
    lunch "lineage_$product-bp4a-$variant"
    set -u
}
# Mesa's build-time compilers. Waydroid's patch links the x86-64 ones of
# prebuilts/mesa-tools into the build's PATH (path/linux-x86); an arm64 host
# gets its own, built from the tree's Mesa, in path/linux-arm64.
mesa_tools_arm64() {
    [ "$(uname -m)" = aarch64 ] || return 0
    "$here/mesa-host-tools.sh" external/mesa3d "$out_dir/mesa-tools-arm64"
    for t in $mesa_tools; do
        ln -sfn "$out_dir/mesa-tools-arm64/bin/$t" "prebuilts/build-tools/path/linux-arm64/$t"
    done
}
# The images T70_WAYDROID_GRAPHICS asks for, from the tree as it is.
build_images() {
    # build_env reads envsetup.sh again, now with the arm64 host port back in
    # build/make: the functions read before (for apply-waydroid-patches) run
    # the x86 tools.
    o="$out_dir/target/product/$product"
    # vendor <false|true> <targets>: one vendor image, without Mesa or with it
    vendor() {
        build_env "$1"
        shift
        # The vendor directory is filled anew for each image: nothing removes
        # what the other one installed there (Mesa, the minigbm allocators).
        # That also takes vendor/build.prop along, a Make target that depends
        # on the build ID and the prop files but not on out/build_date.txt
        # (the Soong-built system, product, system_ext and odm ones do), so an
        # incremental build would keep the date of the run that first wrote
        # it. package-ota.sh takes the vendor channel's datetime from it, and
        # waydroid upgrade installs an image only when that datetime is newer
        # than the installed one.
        rm -rf "$o/vendor" "$o/vendor.img"
        # -k: go on past a failure, so one run shows every target that still
        # fails with the arm64 host's clang 22.
        m -k "$@"
    }
    if [ "$graphics" != host ]; then
        mesa_tools_arm64
        if [ "$graphics" = mesa ] && [ "$vendor_only" != 1 ]; then
            vendor true systemimage vendorimage
        else
            vendor true vendorimage
        fi
        mv "$o/vendor.img" "$o/vendor-mesa.img"
        ls -l "$o/vendor-mesa.img"
    fi
    if [ "$graphics" != mesa ]; then
        if [ "$vendor_only" = 1 ]; then
            vendor false vendorimage
        else
            vendor false systemimage vendorimage
        fi
        ls -l "$o/system.img" "$o/vendor.img"
    fi
}
cd "$tree"
# Follow Soong's standard output controls. Relative paths are based on the
# Android checkout so the script and Soong see the same target directory.
out_dir=${OUT_DIR:-${OUT_DIR_COMMON_BASE:+$OUT_DIR_COMMON_BASE/${PWD##*/}}}
export OUT_DIR=${out_dir:-out}
out_dir=$(realpath -m -- "$OUT_DIR")
# host/build-halium.sh hides vendor/securevideoblit from Soong when it ends;
# the same here, for a run of it that was killed before it could.
[ ! -d vendor/securevideoblit ] || : > vendor/securevideoblit/.find-ignore
case "$action" in
sync)
    # Without the projects of other local manifests (the GSI build's
    # t70-gsi-extra.xml): those stay in place for the restore, and repo
    # refuses a path that the pinned manifest and a local one both define.
    [ -f "$state/halium16-pinned.xml" ] || repo manifest -r --no-local-manifests -o "$state/halium16-pinned.xml"
    tmp=$(mktemp -d)
    for f in 00-remotes.xml 01-removes.xml 02-waydroid.xml; do curl -fsSL "$raw/$f" -o "$tmp/$f"; done
    # The Halium manifest has no TvSettings to remove. Pin the projects
    # carrying our patches and take Mesa from the T70 fork.
    python3 - "$tmp" "$lm" "$wd_rev" "$mesa_rev" "$wd_hardware_rev" "$wd_device_rev" \
        "$wd_vndk_rev" "$wd_rust_rev" "$wd_ffmpeg_rev" "${T70_WAYDROID_SOURCE_MIRROR:-}" <<'PY'
import sys, re
from pathlib import Path
from xml.etree import ElementTree as ET
d, out = map(Path, sys.argv[1:3])
rev, mesa_rev, hw_rev, device_rev, vndk_rev, rust_rev, ffmpeg_rev, source_mirror = sys.argv[3:]
body = []
for f in ("00-remotes.xml", "01-removes.xml", "02-waydroid.xml"):
    t = (d / f).read_text()
    t = re.sub(r"<\?xml[^>]*\?>", "", t).replace("<manifest>", "").replace("</manifest>", "")
    t = re.sub(r"\s*<remove-project name=\"LineageOS/android_packages_apps_TvSettings\" />", "", t)
    # The Halium manifest has its own "gitlab" remote; Waydroid's projects use only "ghub".
    t = re.sub(r"\s*<remote name=\"gitlab\"[^>]*/>", "", t)
    body.append(t.strip())
manifest = ET.fromstring("<manifest>\n" + "\n".join(body) + "\n</manifest>")
mirror = Path(source_mirror).resolve(strict=True) if source_mirror else None
if mirror:
    if not mirror.is_dir():
        raise ValueError(f"Expected a local Git mirror directory: {mirror}")
    manifest.insert(0, ET.Element("remote", name="t70-local-source", fetch=mirror.as_uri() + "/"))

def source_remote(project):
    if mirror and (mirror / (project + ".git")).is_dir():
        return "t70-local-source"
    return "ghub"

def get_project(name, branch):
    entries = manifest.findall(f"./project[@name='{name}']")
    if len(entries) != 1 or entries[0].get("revision") != f"refs/heads/{branch}":
        raise ValueError(f"Unexpected manifest entry for {name}")
    return entries[0]

for name, branch, revision in (
    ("waydroid/android_vendor_waydroid", "dev/lineage-23.2", rev),
    ("waydroid/android_hardware_waydroid", "dev/lineage-23.2", hw_rev),
    ("waydroid/android_device_waydroid_waydroid", "dev/lineage-23.2", device_rev),
    ("waydroid/android_prebuilts_vndk_v34", "dev/lineage-23.2", vndk_rev),
    ("WayDroid-ATV/android_external_rust_android-crates-io", "android16-qpr2-release", rust_rev),
    ("waydroid/android_external_ffmpeg", "dev/lineage-23.2", ffmpeg_rev),
):
    project = get_project(name, branch)
    project.set("remote", source_remote(name))
    project.set("revision", revision)
    if name == "waydroid/android_vendor_waydroid":
        project.attrib.pop("clone-depth", None)
mesa = get_project("WayDroid-ATV/android_external_mesa3d", "lineage-18.1")
assert mesa.get("path") == "external/mesa3d", "Unexpected Waydroid Mesa path"
mesa.set("name", "t70-pro-multi-os/mesa")
mesa.set("remote", source_remote("t70-pro-multi-os/mesa"))
mesa.set("revision", mesa_rev)
ET.indent(manifest, space="  ")
ET.ElementTree(manifest).write(out, encoding="utf-8", xml_declaration=True)
PY
    rm -rf "$tmp"
    # Halium comments out the apps, providers, services and tests it does not
    # need (131 projects in default.xml); a Waydroid image is a whole Android
    # system, so the non-test ones come back, shallow (clone-depth 1).
    python3 - .repo/manifests/default.xml "$extra" "$lm" "$lineage_extra" .repo/local_manifests <<'PY2'
import re, sys
t = open(sys.argv[1]).read()
# Not the ones Waydroid's manifest takes out (it puts its own in their place)
# nor the ones it adds itself (TvSettings).
wd = open(sys.argv[3]).read()
removed = set(re.findall(r'<remove-project name="([^"]+)"', wd))
own_paths = set(re.findall(r'<project [^>]*?path="([^"]+)"', wd))
removed |= set(re.findall(r'<project [^>]*?name="([^"]+)"', wd))
# Nor the ones another local manifest already has (the GSI build's
# t70-gsi-extra.xml keeps packages/providers/MediaProvider): repo refuses
# a path that two manifests define.
import os
ours = {os.path.abspath(x) for x in sys.argv[2:5]}
for f in sorted(os.listdir(sys.argv[5])):
    f = os.path.join(sys.argv[5], f)
    if f.endswith('.xml') and os.path.abspath(f) not in ours:
        own_paths |= set(re.findall(r'<project [^>]*?path="([^"]+)"', open(f).read()))
skip = ("cts", "test/", "tools/test", "tools/tradefederation", "developers/", "pdk")
lines = []
for c in re.findall(r"<!--(.*?)-->", t, re.S):
    for m in re.finditer(r"<project [^>]*?/>|<project [^>]*?>.*?</project>", c, re.S):
        e = m.group(0)
        path = re.search(r'path="([^"]+)"', e).group(1)
        name = re.search(r'name="([^"]+)"', e).group(1)
        # Two of them the build needs outside tests: test/app_compat/csuite
        # defines csuite_test (art, frameworks/base), and cts has jsonlib
        # (cts/libs/json), which protologtool (SystemUI's WM Shell) uses.
        if (path.startswith(skip) and path not in ("test/app_compat/csuite", "cts")) or name in removed or path in own_paths:
            continue
        e = re.sub(r'\s*clone-depth="[^"]*"', "", e)
        lines.append(e.replace("<project ", '<project clone-depth="1" ', 1))
open(sys.argv[2], "w").write('<?xml version="1.0" encoding="UTF-8"?>\n<manifest>\n  '
                             + "\n  ".join(lines) + "\n</manifest>\n")
print(len(lines), "projects back from the Halium manifest's comments")
PY2
    # Halium also drops some LineageOS projects outright (sepolicy, the
    # LineageOS apps and overlays, SetupWizard, the WebView prebuilts, the
    # command line tools); Waydroid's patches and its image need them. The
    # ones LineageOS's manifest has and the tree does not come back, shallow,
    # but not the Qualcomm and other SoC hardware, tests, LineageOS's own
    # infrastructure, nor the x86 host prebuilts for kernel builds.
    tmp=$(mktemp -d)
    git -C "$tmp" init -q
    git -C "$tmp" fetch -q --depth 1 https://github.com/LineageOS/android.git "$lineage_manifest_rev"
    git -C "$tmp" checkout -q FETCH_HEAD
    python3 - "$tmp" "$tree/.repo" "$lm" "$lineage_extra" <<'PY3'
import os, re, sys
up_dir, repo_dir, lm, out = sys.argv[1:]
def projects(text):
    found = {}
    for m in re.finditer(r"<project [^>]*?/>|<project [^>]*?>.*?</project>", re.sub(r"<!--.*?-->", "", text, flags=re.S), re.S):
        e = m.group(0)
        name = re.search(r'name="([^"]+)"', e).group(1)
        path = re.search(r'path="([^"]+)"', e)
        found[path.group(1) if path else name] = (name, e)
    return found
upstream = {}
for f in ("default.xml", "snippets/lineage.xml"):
    upstream.update(projects(open(os.path.join(up_dir, f)).read()))
have = {}
for root in ("manifests", "local_manifests"):
    for dp, _, files in os.walk(os.path.join(repo_dir, root)):
        for f in files:
            if f.endswith(".xml") and os.path.join(dp, f) != out:
                have.update(projects(open(os.path.join(dp, f)).read()))
removed = set(re.findall(r'<remove-project name="([^"]+)"', open(lm).read()))
skip = ("cts", "test/", "tools/test", "tools/tradefederation", "tools/extract-utils",
        "developers/", "lineage/", "vendor/crowdin", "device/qcom/", "hardware/qcom", "vendor/qcom/",
        "hardware/knowles/", "hardware/samsung/", "hardware/synaptics/", "hardware/ti/",
        "device/google_car", "device/lineage/car", "device/google/contexthub",
        "external/chromium-webview/prebuilt/x86", "prebuilts/gcc/", "prebuilts/clang/kernel/", "prebuilts/kernel-build-tools", "prebuilts/extract-tools")
lines = []
for path, (name, e) in sorted(upstream.items()):
    if path in have or name in removed or path == "android" or path.startswith(skip):
        continue
    e = re.sub(r'\s*clone-depth="[^"]*"', "", e)
    lines.append(e.replace("<project ", '<project clone-depth="1" ', 1))
open(out, "w").write('<?xml version="1.0" encoding="UTF-8"?>\n<manifest>\n  ' + "\n  ".join(lines) + "\n</manifest>\n")
print(len(lines), "LineageOS projects the Halium manifest drops")
PY3
    rm -rf "$tmp"
    paths="$(grep -ho 'path="[^"]*"' "$lm" "$extra" "$lineage_extra" | cut -d'"' -f2 | tr '\n' ' ')"
    switch_paths
    repo sync -c -j8 --force-sync --no-tags --no-clone-bundle --optimized-fetch $paths
    ;;
build|prepare)
    # Back to the manifest's revisions: the Halium patches off, and the
    # Waydroid ones an earlier run applied, which do not apply twice.
    stash_host
    # Put the arm64 host port back even if a step below fails.
    trap unstash_host EXIT
    wd_patched="$(cd vendor/extra/waydroid-patches/base-patches-36 && find . -name '*.patch' -printf '%h\n' | sed 's|^\./||' | sort -u | tr '\n' ' ')"
    repo sync -d -l $halium_patched $wd_patched external/cronet
    set +u
    source build/envsetup.sh > /dev/null
    # git am needs an identity; this user has none set globally.
    export GIT_AUTHOR_NAME="t70 build" GIT_AUTHOR_EMAIL=build@localhost \
        GIT_COMMITTER_NAME="t70 build" GIT_COMMITTER_EMAIL=build@localhost
    # The helper exits the shell after a conflict: run it in a subshell, put
    # the host port back either way, then stop on a conflict.
    # It ends non-zero after any conflict; the log is checked below.
    (apply-waydroid-patches) 2>&1 | sed 's/\x1b\[[0-9;]*m//g; s/\x1b(B//g' | tee "$state/waydroid16-patches.log" || true
    # Waydroid's system/core 0020 predates AOSP's seal check in
    # is_memfd_fd() (b/498720726); the same change rebased onto it.
    p0020="Conflicts .*system/core/0020-ashmem-Fallback-to-old-method-for-checking-memfd-whe.patch"
    if grep -q "$p0020" "$state/waydroid16-patches.log"; then
        am_patch system/core "$patches"/system-core-0020-ashmem-memfd-eperm.patch
        grep -v "$p0020" "$state/waydroid16-patches.log" > "$state/waydroid16-patches.log.new" && mv "$state/waydroid16-patches.log.new" "$state/waydroid16-patches.log"
        echo "system/core 0020: applied the rebased patch"
    fi
    # Keep freeform captions without adding a handle to other Waydroid tasks.
    am_patch frameworks/base "$patches"/frameworks-base-waydroid-hide-app-handle.patch
    # Game controllers: ueventd hands their event nodes to Android (Waydroid
    # drops every input device but a whitelist) and replays the ones already
    # connected, which cold boot cannot do on the container's read-only /sys.
    am_patch system/core "$patches"/system-core-waydroid-ueventd-game-controllers.patch
    # Host nodes: ueventd leaves the nodes LXC binds in from the host alone
    # (hot plugs reach the container: /dev/bus/usb); USB MIDI ports replayed.
    am_patch system/core "$patches"/system-core-waydroid-ueventd-host-nodes.patch
    # Cold boot without writing the kernel's uevent files (no add uevents
    # sent to the host's udev at every start).
    am_patch system/core "$patches"/system-core-waydroid-ueventd-coldboot-read-only.patch
    # apexd: its detached sysfs mount is switched to read-write before any of
    # its threads takes it. The cold boot above does not switch sysfs, so
    # apexd is the first to, and its threads would race for the mount (EROFS
    # for read_ahead_kb ends apexd-bootstrap).
    am_patch system/apex "$patches"/system-apex-waydroid-sysfs-mount-once.patch
    # Cronet's libc++ says glibc for every target; the host tools it builds
    # need musl on this arm64 host (Soong's ANDROID_HOST_MUSL).
    am_patch external/cronet "$patches"/external-cronet-libcxx-musl-host.patch
    # fmt's format.h uses malloc and free without <cstdlib>, which clang 22's
    # libc++ no longer pulls in (tools/rootcanal does not build otherwise).
    # Upstream includes it.
    grep -q "<cstdlib>" external/fmtlib/include/fmt/format.h \
        || am_patch external/fmtlib "$patches"/external-fmtlib-cstdlib.patch
    # reference-ril sends an uninitialized AT command pointer for a request
    # its switch does not know; clang 22 makes that an error.
    grep -q "char\* atCommand = NULL;" hardware/ril/reference-ril/reference-ril.c \
        || am_patch hardware/ril "$patches"/hardware-ril-reference-ril-uninit.patch
    # Rotation: Waydroid takes its window as it stands for the natural
    # orientation, while the T70's camera HAL and sensors report against the
    # device's (portrait). The host session sets persist.waydroid.display_rotation
    # and sensor_rotation from Lomiri's shell angle (waydroid-packaging 0013);
    # cameraserver reports SENSOR_ORIENTATION and SensorService turns the motion
    # sensor axes against the window. Without those properties nothing changes.
    am_patch frameworks/av "$patches"/frameworks-av-waydroid-sensor-orientation.patch
    am_patch frameworks/native "$patches"/frameworks-native-waydroid-sensor-axes.patch
    # Pen: the tablet pipe's tilt and hover distance ranges, which Waydroid's
    # EventHub left at 0..0 (no tilt, no distance for a pen in Android)
    am_patch frameworks/native "$patches"/frameworks-native-waydroid-tablet-axes.patch
    am_patch frameworks/native "$patches"/frameworks-native-waydroid-protected-overlay-mode.patch
    # Widevine: the host's HAL (TrustKernel TEE, the device's keybox) through
    # the host binder. Select the HAL default only with the protected path
    # enabled. vendor/extra is not reset by the sync above.
    am_patch frameworks/av "$patches"/frameworks-av-waydroid-widevine-l3.patch
    grep -q "IDrmFactory/widevine" vendor/extra/hostaidls.conf \
        || am_patch vendor/extra "$patches"/vendor-extra-hostaidls-widevine.patch
    # Location: a GNSS HAL fed with the host's fixes (waydroid-packaging 0020
    # runs the host side); Waydroid already declares the GPS feature.
    [ -d vendor/extra/gnss ] \
        || am_patch vendor/extra "$patches"/vendor-extra-gnss-host-location.patch
    # Bluetooth: Android's own stack on the host's controller, handed over
    # by waydroid-bt-broker on the host when the user turns Bluetooth on in
    # Android (waydroid/BLUETOOTH.md). Neither project is reset by the sync
    # above, so apply each once.
    grep -q "openHciFromBroker" hardware/interfaces/bluetooth/aidl/default/net_bluetooth_mgmt.cpp \
        || am_patch hardware/interfaces "$patches"/hardware-interfaces-bluetooth-waydroid-broker.patch
    grep -q "android.hardware.bluetooth-service.default" device/waydroid/waydroid/device.mk \
        || am_patch device/waydroid/waydroid "$patches"/device-waydroid-bluetooth-host-controller.patch
    # Codec lists: the container's own media_codecs.xml next to the host's
    # (from /vendor_extra, first in the search path), so the ffmpeg store's
    # decoders are listed; they are marked software only.
    am_patch frameworks/av "$patches"/frameworks-av-waydroid-codec-lists.patch
    # USB audio stays with the host. hardware/waydroid is not reset by the
    # sync above, so apply once.
    if grep -q 'href="usb_audio_policy_configuration.xml"' hardware/waydroid/audio/audio_policy_configuration.xml; then
        am_patch hardware/waydroid "$patches"/hardware-waydroid-audio-usb-to-host.patch
    fi
    # Protected layers on their own subsurface (off unless
    # persist.waydroid.protected_overlay); not reset by the sync either.
    grep -q "protected_overlay_enabled" hardware/waydroid/hwcomposer/gralloc_handler.h \
        || am_patch hardware/waydroid "$patches"/hardware-waydroid-hwcomposer-protected-overlay.patch
    # The pointer's SHM buffer through an imported handle (after the patch
    # above, which it applies on); not reset by the sync either.
    grep -q "update_shm_buffer_android" hardware/waydroid/hwcomposer/gralloc_handler.cpp \
        || am_patch hardware/waydroid "$patches"/hardware-waydroid-hwcomposer-shm-readback-imported.patch
    # The pointer read back only when its frame changed, from each layer's
    # surface damage, which hwc2on1adapter now passes on to HWC 1.5. Neither
    # project is reset by the sync above, so apply each once.
    grep -q "hwc1Damage" hardware/interfaces/graphics/composer/2.1/utils/hwc2on1adapter/HWC2On1Adapter.cpp \
        || am_patch hardware/interfaces "$patches"/hardware-interfaces-hwc2on1-surface-damage.patch
    grep -q "layer_content_changed" hardware/waydroid/hwcomposer/hwcomposer.cpp \
        || am_patch hardware/waydroid "$patches"/hardware-waydroid-hwcomposer-cursor-readback-on-change.patch
    # The host's gralloc buffers as dma-bufs, for a compositor without
    # android_wlegl (after the three hwcomposer patches above).
    grep -q "create_gralloc_dmabuf_wl_buffer" hardware/waydroid/hwcomposer/gralloc_handler.cpp \
        || am_patch hardware/waydroid "$patches"/hardware-waydroid-hwcomposer-gralloc-dmabuf.patch
    # An app's SurfaceView layers in its task's window (per-app window mode).
    grep -q "adopt_surface_views" hardware/waydroid/hwcomposer/modes/waydroid_mode.cpp \
        || am_patch hardware/waydroid "$patches"/hardware-waydroid-hwcomposer-surfaceview-task-window.patch
    # A new input region each frame (Mir ignores wl_region.subtract).
    grep -q "input_region = wl_compositor_create_region" hardware/waydroid/hwcomposer/wayland-hwc.cpp \
        || am_patch hardware/waydroid "$patches"/hardware-waydroid-hwcomposer-input-region-per-frame.patch
    # wl_buffers kept across geometry changes, checked by the allocation's id.
    [ -f hardware/waydroid/hwcomposer/buffer_cache.h ] \
        || am_patch hardware/waydroid "$patches"/hardware-waydroid-hwcomposer-keep-wl-buffers.patch
    # Release fences from the host's wl_buffer.release.
    [ -f hardware/waydroid/hwcomposer/release_fence.cpp ] \
        || am_patch hardware/waydroid "$patches"/hardware-waydroid-hwcomposer-release-fences.patch
    # A cached wl_buffer goes after two seconds without use.
    grep -q "kIdleTime" hardware/waydroid/hwcomposer/buffer_cache.h \
        || am_patch hardware/waydroid "$patches"/hardware-waydroid-hwcomposer-idle-wl-buffers-by-time.patch
    # Why the host ended a connection, in the log.
    grep -q "log_connection_end" hardware/waydroid/hwcomposer/wayland-hwc.cpp \
        || am_patch hardware/waydroid "$patches"/hardware-waydroid-hwcomposer-log-connection-end.patch
    # One release fence point per wl_buffer.release.
    grep -q "signal_one" hardware/waydroid/hwcomposer/release_fence.cpp \
        || am_patch hardware/waydroid "$patches"/hardware-waydroid-hwcomposer-release-per-attachment.patch
    # A layer's crop in the surface's coordinates for every transform.
    grep -q "uint32_t transform, float width, float height" hardware/waydroid/hwcomposer/hwcomposer.cpp \
        || am_patch hardware/waydroid "$patches"/hardware-waydroid-hwcomposer-crop-per-transform.patch
    # Keep the host's millihertz precision in the guest vsync period.
    grep -Fq "Keep fractional hertz" hardware/waydroid/hwcomposer/hwcomposer.cpp \
        || am_patch hardware/waydroid "$patches"/hardware-waydroid-hwcomposer-fractional-vsync-period.patch
    # Retire the old touch writer on resize and serialize writes with the reset.
    grep -qF 'write_touch_events(struct display*' hardware/waydroid/hwcomposer/wayland-hwc.cpp \
        || am_patch hardware/waydroid "$patches"/hardware-waydroid-hwcomposer-close-touch-fifo-on-resize.patch
    grep -q '"gralloc_dmabuf_fds.h"' hardware/waydroid/hwcomposer/gralloc_handler.cpp \
        || am_patch hardware/waydroid "$patches"/hardware-waydroid-hwcomposer-validate-plane-fds.patch
    grep -q 'query_buffer_protection' hardware/waydroid/hwcomposer/gralloc_handler.h \
        || am_patch hardware/waydroid "$patches"/hardware-waydroid-hwcomposer-keep-protected-usage.patch
    grep -q 'window::skip_next_layer' hardware/waydroid/hwcomposer/wayland-hwc.cpp \
        || am_patch hardware/waydroid "$patches"/hardware-waydroid-hwcomposer-wait-before-submitting.patch
    grep -q 'finish_task_scene_work' hardware/waydroid/hwcomposer/wayland-hwc.h \
        || am_patch hardware/waydroid "$patches"/hardware-waydroid-hwcomposer-wait-for-task-scenes.patch
    grep -q 'pending_protected_buffers' hardware/waydroid/hwcomposer/wayland-hwc.h \
        || am_patch hardware/waydroid "$patches"/hardware-waydroid-hwcomposer-protected-release.patch
    grep -q 'pending_scene_attachments' hardware/waydroid/hwcomposer/wayland-hwc.h \
        || am_patch hardware/waydroid "$patches"/hardware-waydroid-hwcomposer-protected-scene-release.patch
    grep -qF 'pdev->task_streams = !protected_overlay_enabled()' hardware/waydroid/hwcomposer/hwcomposer.cpp \
        || am_patch hardware/waydroid "$patches"/hardware-waydroid-hwcomposer-protected-overlay-mode.patch
    grep -qF 'missing verified linear P010 plane layout' hardware/waydroid/hwcomposer/gralloc_handler.cpp \
        || am_patch hardware/waydroid "$patches"/hardware-waydroid-hwcomposer-linear-p010.patch
    grep -qF 'requires_verified_linear_p010' hardware/waydroid/hwcomposer/gralloc_handler.cpp \
        || am_patch hardware/waydroid "$patches"/hardware-waydroid-hwcomposer-validate-reported-p010.patch
    grep -qF "ro.waydroid.protected_display_ready" hardware/waydroid/hwcomposer/gralloc_handler.cpp \
        || am_patch hardware/waydroid "$patches"/hardware-waydroid-hwcomposer-protected-display-default.patch
    grep -qF 'waydroid.full_ui_fullscreen' hardware/waydroid/hwcomposer/modes/full-ui.cpp \
        || am_patch hardware/waydroid "$patches"/hardware-waydroid-hwcomposer-full-ui-fullscreen.patch
    grep -qF 'window::request_fullscreen' hardware/waydroid/hwcomposer/wayland-hwc.cpp \
        || am_patch hardware/waydroid "$patches"/hardware-waydroid-hwcomposer-single-app-fullscreen.patch
    mesa_patch_subjects=$(git -C external/mesa3d log --format=%s "$mesa_rev..HEAD")
    for mesa_import_patch in "$patches"/mesa-android-rgb-egl-import.patch \
        "$patches"/mesa-android-egl-single-layer-layout.patch \
        "$patches"/mesa-android-verify-gralloc-dmabuf-fds.patch \
        "$patches"/mesa-android-validate-linear-yuv-planes.patch; do
        mesa_patch_subject=$(sed -nE 's/^Subject: (\[PATCH[^]]*\] )?//p' "$mesa_import_patch")
        # Later patches modify earlier hunks, so a reverse apply alone cannot detect them.
        if ! grep -Fxq -- "$mesa_patch_subject" <<<"$mesa_patch_subjects" &&
            ! git -C external/mesa3d apply --reverse --check "$mesa_import_patch" 2>/dev/null; then
            git -C external/mesa3d apply --check "$mesa_import_patch"
            am_patch external/mesa3d "$mesa_import_patch"
        fi
    done
    # Mesa on a host with Android's vendor and a mainline GPU driver:
    # waydroid-init's GPU detection runs unless the host vendor is bound, and
    # Vulkan follows the drivers the image has. Both vendor images carry it
    # (with the host vendor bound nothing changes). Neither project is reset
    # by the sync above, so apply each once; the device tree one goes on the
    # Bluetooth patch above.
    grep -q "hostVendorBound" vendor/extra/init/waydroid-init/main.cpp \
        || am_patch vendor/extra/init "$patches"/vendor-extra-init-mesa-on-android-vendor-hosts.patch
    grep -q "WAYDROID_MESA_GALLIUM_DRIVERS" device/waydroid/waydroid/waydroid_arm64_only/BoardConfig.mk \
        || am_patch device/waydroid/waydroid "$patches"/device-waydroid-mesa-drivers-panvk.patch
    # Apply the software AV1 limits after FFmpeg registers the decoder.
    if ! grep -Fq 'media_codecs_waydroid_av1_limits.xml' device/waydroid/waydroid/configs/media_codecs.xml; then
        if ! grep -Fq 'media_codecs_performance_c2.xml' device/waydroid/waydroid/device.mk; then
            am_patch device/waydroid/waydroid "$patches"/device-waydroid-software-av1-limits.patch
        fi
        am_patch device/waydroid/waydroid "$patches"/device-waydroid-apply-software-av1-limits-in-order.patch
    fi
    # The host shell decides the display's shape: an app's orientation
    # request does not turn the display, whatever the display size.
    grep -q "display_settings.xml" device/waydroid/waydroid/device.mk \
        || am_patch device/waydroid/waydroid "$patches"/device-waydroid-display-ignores-orientation-requests.patch
    # repo sync -d also took the arm64 host port's commits off the projects
    # Waydroid patches too (prebuilts/build-tools: bison, flex, m4 on arm64).
    # Put back each one that is missing.
    hp=device/teclast/t70pro/host/patches
    for patch in $(cd "$hp" && find . -name '*.patch' | sed 's|^\./||' | sort); do
        proj=${patch%/*}
        subj=$(sed -n 's/^Subject: \[PATCH[^]]*\] //p' "$hp/$patch" | head -1)
        # Not "git log | grep -q": under pipefail grep -q quitting early can
        # SIGPIPE git log and the pipeline reads as "missing" (then git am
        # applies the patch a second time and fails).
        subjects=$(git -C "$proj" log --format=%s -100)
        if ! grep -qF "$subj" <<<"$subjects"; then
            am_patch "$proj" "$tree/$hp/$patch"
            echo "$proj: host patch back on"
        fi
    done
    trap - EXIT
    unstash_host
    if grep -qE '^\s+Conflicts\s+\S+\.patch' "$state/waydroid16-patches.log"; then
        echo "Waydroid patches conflict:"; grep -E '^\s+Conflicts\s+\S+\.patch' "$state/waydroid16-patches.log"; exit 1
    fi
    # This FFmpeg revision builds no AV1 hardware acceleration, dav1d or
    # libaom for AArch64. Its native AV1 backend needs hardware acceleration,
    # so the FFmpeg Codec2 AV1 declaration is unusable on the T70.
    if [ "$(git -C external/ffmpeg rev-parse HEAD)" = c5b53ceda3390c614bc10095d31f7be6b29337eb ] &&
        git -C external/ffmpeg diff --quiet HEAD -- android/include libavcodec/av1dec.c; then
        av1_policy=configs/media_codecs_waydroid_av1_limits.xml
        av1_policy_path=device/waydroid/waydroid/$av1_policy
        disabled_av1_policy=$(python3 "$here/disable-unusable-ffmpeg-av1.py" \
            device/waydroid/waydroid/configs \
            --ffmpeg-codec-list external/stagefright-plugins/codec2/media_codecs_ffmpeg_c2.xml)
        if ! cmp -s "$av1_policy_path" <(printf '%s\n' "$disabled_av1_policy"); then
            printf '%s\n' "$disabled_av1_policy" > "$av1_policy_path"
            git -C device/waydroid/waydroid commit -q -m 'Hide the unusable T70 FFmpeg AV1 decoder' -- "$av1_policy"
        fi
    fi
    if [ "$action" = build ]; then
        build_images
    fi
    ;;
images)
    build_images
    ;;
m)
    # m for the given targets in the tree as build left it (its patches on):
    # one module, to see it compile. With T70_WAYDROID_GRAPHICS mesa or both
    # in the Mesa vendor image's configuration.
    shift
    if [ "$graphics" = host ]; then
        build_env false
    else
        mesa_tools_arm64
        build_env true
    fi
    m -k "$@"
    ;;
restore)
    # Back to the tree as pinned before the first sync: repo manifest -r
    # recorded each project's commit, the Halium patches included.
    [ -f "$state/halium16-pinned.xml" ] || {
        echo "no $state/halium16-pinned.xml: the tree was restored already, or never synced" >&2
        exit 1
    }
    rm -f "$lm" "$extra" "$lineage_extra"
    # The arm64 host's links to Mesa's build-time compilers
    for t in $mesa_tools; do rm -f prebuilts/build-tools/path/linux-arm64/$t; done
    stash_host
    # Put the arm64 host port back even if a sync fails.
    trap 'rm -f .repo/manifests/t70-halium16-pinned.xml; unstash_host' EXIT
    switch_paths
    cp "$state/halium16-pinned.xml" .repo/manifests/t70-halium16-pinned.xml
    # The Halium projects at the replaced paths were never fetched into this
    # checkout's .repo/projects (switch_paths removed them): fetch those
    # first, the rest checks out from what is here.
    repo sync -n -j8 --optimized-fetch -m t70-halium16-pinned.xml $replaced
    repo sync -d -l -m t70-halium16-pinned.xml
    # The pin was for this round: the Halium tree may move before the next
    # sync, which then pins it anew. A pin left behind would take the tree
    # back to today's commits.
    rm -f "$state/halium16-pinned.xml"
    ;;
esac
