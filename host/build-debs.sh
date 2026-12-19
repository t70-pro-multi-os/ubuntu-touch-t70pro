#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
#
# The T70's own Debian packages, built from source in a clean Ubuntu 26.04
# chroot with the UBports 26.04-1.x repository (the archives the rootfs is
# made from), into a flat apt repository for host/build-rootfs.sh:
#   host/build-debs.sh <repository directory> [package...]
#
#   repowerd       lexia/t70pro-repowerd: upstream repowerd with the binder
#                  booster driving the AIDL power HAL (the T70's
#                  android.hardware.power.IPower), which upstream's build
#                  never reaches without deviceinfo configuration; the
#                  screen state as Android sends it (INTERACTIVE while on,
#                  DISPLAY_INACTIVE while off), INTERACTION and LAUNCH
#                  boosts, and uclamp.min for Lomiri, its compositor, the
#                  keyboard and the foreground app (deviceinfo
#                  RepowerdAppPerformance)
#   libhybris      t70-pro-multi-os/libhybris-packaging: UBports' packaging
#                  at a commit with debian/patches/0025 ("egl: share the
#                  loaded ws display for surfaceless and default displays"),
#                  on the upstream commit it packages, plus 0026 (the native
#                  buffer of client-allocated android_wlegl buffers, a new
#                  call only lomiri-system-compositor's overlay planes use);
#                  the 26.04-1.x archive's build lacks 0025, and without it
#                  QtWebEngine falls back to llvmpipe
#   hybris-vulkan  t70-pro-multi-os/ubuntu-touch-apps hybris-vulkan/: the Khronos Vulkan loader
#                  and the libhybris (Mali) wrapper ICD, for X11 programs as
#                  well as Wayland ones
#   mesa-vulkan-panvk-v9
#                  t70-pro-multi-os/ubuntu-touch-apps mesa-vulkan-panvk-v9/
#                  (packaging only) over t70-pro-multi-os/mesa at
#                  panvk_mesa_rev: PanVK, Mesa's Vulkan driver, with the
#                  Valhall v9 series (Mali-G57 on the panfrost kernel
#                  driver), for graphics mode K. Only the driver; GL comes
#                  from mesa-gl-v9. Its manifest is outside the loader's
#                  search path, so mode H never loads it; mode K names it
#                  (usr/share/t70pro/gfx-mode-kms-vulkan.env)
#   mesa-gl-v9     t70-pro-multi-os/ubuntu-touch-apps mesa-gl-v9/ (packaging
#                  only) over the same Mesa tree: panfrost (with kmsro),
#                  llvmpipe, softpipe, virgl and zink, Mesa's EGL, GLX and GBM,
#                  as the distribution's binary packages (mesa-libgallium,
#                  libgbm1, libgbm-dev, libegl-mesa0, libgl1-mesa-dri,
#                  libglx-mesa0) with a version above Ubuntu's, so the rootfs
#                  takes them in place of Ubuntu's Mesa
#   lomiri-telephony-service
#                  t70-pro-multi-os/lomiri-telephony-service: upstream with calls
#                  routed to the speaker when the sink has no earpiece port;
#                  upstream skips such a sink, the MediaTek HAL then never
#                  opens the call path and VoLTE calls end after 10 s
#                  ("RTP timeout"), leaving all audio output suspended
#   pulseaudio-modules-droid
#                  lexia/t70pro-pulseaudio-modules-droid: UBports' packaging
#                  with patches for MediaTek's HAL (its volume index, held at
#                  the top, and the voice volume set again once the call
#                  path is routed; the volume of each stream from the stock
#                  gain table, as stock Android's audio policy does), on
#                  the upstream tag the packaging names (mer-hybris 14.2.111)
#   ayatana-indicator-sound
#                  t70-pro-multi-os/ayatana-indicator-sound-packaging: UBports' packaging
#                  with the output choice in the sound menu (speaker, wired
#                  or USB headphones, Bluetooth devices), as Android's volume
#                  panel has, on the upstream tag it packages (24.5.3)
#   ayatana-indicator-bluetooth
#                  t70-pro-multi-os/ayatana-indicator-bluetooth-packaging: UBports'
#                  packaging with its pairing agent exported without the
#                  system bus name the image's policy does not grant (with
#                  it BlueZ has an agent that does not exist, and bonded
#                  devices cannot reconnect without Settings open), bonded
#                  devices trusted, the paired devices with one-tap connect
#                  and battery level in the phone menu, the last audio
#                  device connected when Bluetooth turns on, Korean prompts
#   libertine      t70-pro-multi-os/libertine t70pro: upstream with chroot
#                  containers extracting the Ubuntu base tarball as before
#                  Python 3.14, whose default 'data' filter refuses its
#                  absolute symlinks; container apps drawn at Mir's
#                  x11-scale; the container registry written atomically and
#                  created containers kept registered; Resolute chroots
#                  bootstrapped with a usable locale and without the GTK2
#                  input plug-in; and the host's hardware Mesa bound into
#                  chroot apps
#   lomiri-keyboard
#                  t70-pro-multi-os/lomiri-keyboard: upstream at the archive's
#                  commit, reading a language's prediction database from a
#                  dictionary module in /usr/share/lomiri-keyboard/dictionaries
#   lomiri-keyboard-dict-ko
#                  t70-pro-multi-os/ubuntu-touch-korean lomiri-keyboard-dict-ko/: Korean word prediction from
#                  the OpenSubtitles2018 subtitles (fetched and checked by its
#                  tools/fetch-corpus.sh), in place of the Korean plugin's
#                  database of one short story
#   lomiri-system-settings-extras
#                  t70-pro-multi-os/lomiri-system-settings-extras: System Settings pages
#                  Ubuntu Touch lacks (Keyboard: PC keys row, height, split;
#                  Sound details: where media plays, volume of each kind;
#                  App permissions: click, snap and Flatpak apps, Android-style;
#                  Saved networks: each network's IP, DNS, metered, MAC, as on
#                  Android; Location services; Power options: stay awake charging)
#   lomiri-system-settings
#                  t70-pro-multi-os/lomiri-system-settings: upstream at the
#                  archive's commit with Android's "Stay awake" as a switch on
#                  the Battery page and network location (BeaconDB) as an
#                  option of the Location page, both through
#                  lomiri-system-settings-extras; built without the tests
#   lomiri-indicator-network
#                  t70-pro-multi-os/lomiri-indicator-network: upstream at the
#                  archive's commit with quick VPN settings in the network
#                  menu: WireGuard profiles' switches, Tailscale (switch, this
#                  device's address to copy, subnets, DNS, exit node, LAN
#                  access, through System Settings' operator helper), "VPN
#                  settings" always, a lock in the panel while a VPN is up
#   lomiri-indicator-location
#                  t70-pro-multi-os/lomiri-indicator-location: upstream at
#                  the archive's commit (060da71) with Android's location
#                  modes in the location menu: high accuracy (GPS and network
#                  location), battery saving (network location, GPS off), GPS
#                  only; greyed out while location is off, the GPS choice set
#                  again when lomiri-location-service restarts (it always
#                  starts with GPS on), Korean strings
#   lomiri-system-compositor
#                  t70-pro-multi-os/lomiri-system-compositor: upstream at the
#                  archive's commit with the mouse and touchpad settings
#                  Settings offers applied through libinput: reverse
#                  scrolling for each, pointer acceleration on or off,
#                  touchpad edge scrolling and bottom-right secondary click
#   mir1           Mir 1.8.3 (lomiri-system-compositor's Mir) with
#                  t70-pro-multi-os/mir1-packaging: UBports' packaging plus
#                  tablet tools (pens: libinput's tablet events with pressure,
#                  tilt, hover, eraser and buttons, served as
#                  tablet-unstable-v2; always on) and the overlay path's
#                  wl_subsurface stacking and wp_viewporter (off unless
#                  /var/lib/lomiri-system-compositor/hwc2-device-composition)
#   mir-android2-platform
#                  t70-pro-multi-os/mir-android2-platform: upstream at the
#                  archive's commit (72f96d2) with HWC2 device composition
#                  (overlay planes), off unless
#                  /var/lib/lomiri-system-compositor/hwc2-device-composition
#                  exists; on, protected buffers go only to overlay planes
#                  and client-allocated buffers can use them too; off it runs
#                  the upstream code unchanged
#   lomiri-schemas t70-pro-multi-os/lomiri-schemas: upstream at the archive's
#                  commit with those settings as AccountsService properties
#   lxc-android-config
#                  lexia/t70pro-lxc-android-config: upstream with the AppArmor
#                  cache wipe (apparmor.service's ExecStartPre) succeeding when
#                  there is nothing to do; upstream's fails on images with no
#                  system-image build number, as the fake OTA ones are, and
#                  then no profile in /etc/apparmor.d loads at boot
#                  and the polkit actions directory synced in writable-paths
#                  (snapd adds the polkit actions of snaps there)
#   ofono-apndb-plugin
#                  t70-pro-multi-os/ofono-apndb-plugin: UBports' apndb
#                  provisioning plugin at the archive's commit (8585296) with
#                  the MMS context provisioned from an APN of combined types
#                  ("default,mms,supl,..."), the only kind LineageOS's
#                  apns-conf.xml has for SKT, KT and LG U+ (and about 110
#                  MCC/MNC pairs in all), unless the carrier has an APN of
#                  type mms; and, once when ofonod starts, a SIM's stored MMS
#                  context that earlier provisioning left empty removed, so
#                  oFono provisions it again. Without these the MMS context
#                  has no APN, MMSC or proxy, and MMS never downloads
#   media-hub      t70-pro-multi-os/media-hub: upstream at the archive's
#                  commit (f5e8d38) with a "dmabuf" backend for graphics mode
#                  K: playbin's video sink hands each decoded frame to the
#                  app as dma-bufs with their DRM format, modifier and plane
#                  layout (GStreamer's V4L2 decoders on the SoC's
#                  mtk-vcodec-dec: NV12 in MediaTek's 16x32 tiles), and
#                  libMediaHub imports them with Mesa's EGL as an external
#                  texture; no copy, no libhybris. Only with
#                  CORE_MEDIA_SERVICE_BACKEND=dmabuf, which mode K sets
#                  (usr/share/t70pro/gfx-mode-kms-video.env); mode H keeps
#                  its hybris backend. Its AppArmor profile lets
#                  the service open V4L2 decoders for writing
#   qtvideo-node   UBports Qt 5 video plugin with PQ and HLG tone mapping.
#   gst-plugins-good1.0
#                  Ubuntu's pinned source plus the MediaTek V4L2 fixes for
#                  coded dimensions and contiguous tiled NV12 capture (M21S)
#   flatpak       Ubuntu Flatpak with per-launch selection of an installed,
#                  runtime-compatible T70 Mesa extension in K mode
#   plymouth      Keep the boot scanout during the handoff to the compositor
#   secure-video-blit
#                  lexia/secure-video-blit (private; host/private-sources.sh
#                  names the commit and the mirror it is read from): the
#                  client library of the Android container's blitter
#                  service (libsecure-video-blit0), the protected buffer
#                  converter module that Mir's atomic-kms display loads
#                  through MIR_PROTECTED_BUFFER_CONVERTER
#                  (secure-video-blit-mir), and svb-tool
#                  (secure-video-blit-tools). Graphics mode K with client
#                  buffers on the display's planes names the module
#                  (usr/share/t70pro/gfx-mode-kms-planes.env); nothing
#                  loads it otherwise
#   lomiri-appimage
#                  t70-pro-multi-os/ubuntu-touch-apps lomiri-appimage/: app list entries for AppImages in
#                  ~/Applications and ~/Downloads (read without running them)
#                  and lomiri-appimage-run, which makes them executable
#   filemanager    the File Manager click from t70-pro-multi-os/lomiri-filemanager-app
#                  (upstream main, Qt 5), with per-user and direct removable
#                  mounts under /run/media and /media. It tracks Linux mount
#                  table notifications for SD cards and USB drives.
#   openstore      the OpenStore app v4.2.0 as a click for
#                  ubuntu-touch-26.04-1.x, built as upstream's 26.04 CI does
#                  (clickable-qt6.yaml: Qt 6), into <repository>/clicks (the
#                  rootfs recipe installs those in place of the OpenStore's
#                  download): the OpenStore only serves a 20.04 build, which
#                  bundles libsoup 2.4 and needs libxml2.so.2, gone in 26.04;
#                  with patches/openstore-app (the Qt 6 snapd library), which
#                  the click carries as clickable's install_lib does: the
#                  rootfs has only the Qt 5 one
#
# Built only when named (not in the image yet):
#   libva-v4l2     lexia/va-v4l2 (Halhadus/va-v4l2 with the T70's change;
#                  host/private-sources.sh names the commit): a VA-API
#                  driver (v4l2_drv_video.so) on the V4L2 decoders. On the
#                  MT6789 it takes the H.264, HEVC and VP9 profiles of
#                  mtk-vcodec-dec, which has no profile controls. libva
#                  loads it only with LIBVA_DRIVER_NAME=v4l2. Not tried on
#                  the tablet yet
#
# Every source is pinned to a commit: the public ones below, the private
# ones in host/private-sources.sh, which also says how their mirror on this
# machine is filled. The chroot (debootstrap, ports mirror)
# is kept in T70_DEBS_CHROOT (host/paths.sh) and brought up to date on each run; build
# dependencies are installed with mk-build-deps and removed afterwards.
set -euo pipefail
here="$(cd -- "$(dirname -- "$0")/.." && pwd)"
. "$here/host/paths.sh"
repo="$(realpath -m "${1:?repository directory}")"; shift
packages=("$@")
[ ${#packages[@]} -gt 0 ] || packages=(repowerd libhybris mir1 mir maliit-framework qtmir media-hub qtvideo-node gst-plugins-good1.0 flatpak plymouth secure-video-blit lomiri-app-launch lomiri-ui-toolkit lomiri lomiri-notifications ubuntu-touch-korean widevine-arm64 hybris-vulkan mesa-vulkan-panvk-v9 mesa-gl-v9 lomiri-telephony-service pulseaudio-modules-droid ayatana-indicator-sound ayatana-indicator-bluetooth libertine lomiri-keyboard lomiri-keyboard-dict-ko lomiri-system-settings lomiri-system-settings-phone lomiri-system-settings-cellular lomiri-system-settings-extras lomiri-url-dispatcher lomiri-indicator-network lomiri-indicator-location lomiri-system-compositor mir-android2-platform lomiri-schemas lxc-android-config ofono-apndb-plugin waydroid waydroid-sensors lomiri-appimage filemanager openstore)

# The private sources' mirror and commit, read before any work: a mirror
# without the pinned commit stops the run here, and the last line it prints
# is the command that fills the mirror.
for p in "${packages[@]}"; do
    if [ "$p" = secure-video-blit ]; then
        secure_video_blit_url=$("$here/host/private-sources.sh" path secure-video-blit)
        secure_video_blit_rev=$("$here/host/private-sources.sh" rev secure-video-blit)
    fi
    if [ "$p" = libva-v4l2 ]; then
        va_v4l2_url=$("$here/host/private-sources.sh" path va-v4l2)
        va_v4l2_rev=$("$here/host/private-sources.sh" rev va-v4l2)
    fi
done

chroot="$T70_DEBS_CHROOT"
mirror=http://ports.ubuntu.com/ubuntu-ports
suite=resolute
ubports_repo=http://repo.ubports.com/
ubports_archive=26.04-1.x

repowerd_url=https://github.com/t70-pro-multi-os/repowerd.git
repowerd_rev=fc56553eedce5e2154a6c1911327e5a3d6662140
libhybris_packaging_url=https://github.com/t70-pro-multi-os/libhybris-packaging.git
libhybris_packaging_rev=75f0a5a30353a038f5f8b62b4e8c9047056a9192
libhybris_url=https://github.com/libhybris/libhybris.git
libhybris_rev=7079712a42ea2754adf747e70c6cc75764c8596e
telephony_url=https://github.com/t70-pro-multi-os/lomiri-telephony-service.git
telephony_rev=9f9a0dfd8296c1ff5d21f97c61ae023cf8f9b361
padroid_packaging_url=https://github.com/t70-pro-multi-os/pulseaudio-modules-droid-packaging.git
padroid_packaging_rev=9377c5dcbd9b53912c944e5149eb25b0db382b9e
padroid_url=https://github.com/mer-hybris/pulseaudio-modules-droid.git
padroid_rev=2bffd33f7927809e0444cccd50a455a0a34b3195
sound_indicator_packaging_url=https://github.com/t70-pro-multi-os/ayatana-indicator-sound-packaging.git
sound_indicator_packaging_rev=25d74fcd3b72d8aca59dcb54399df32f4cf4799f
sound_indicator_url=https://github.com/AyatanaIndicators/ayatana-indicator-sound.git
sound_indicator_rev=b4bf93ae9bed4d97c13426c10c5e0471260ff405
bt_indicator_packaging_url=https://github.com/t70-pro-multi-os/ayatana-indicator-bluetooth-packaging.git
bt_indicator_packaging_rev=1322af123ed7b947c1e673926f2ed8e16595b8c5
bt_indicator_url=https://github.com/AyatanaIndicators/ayatana-indicator-bluetooth.git
bt_indicator_rev=a4c9d40d00c2d4821210651a105d7d4a4b814c06
libertine_url=https://github.com/t70-pro-multi-os/libertine.git
libertine_rev=3b355d80097009f3079a5a9fccf6c50d89df3fa3
keyboard_url=https://github.com/t70-pro-multi-os/lomiri-keyboard.git
keyboard_rev=933b05ef357a94312ef0075577dd49b2409b6b2c
settings_extras_url=https://github.com/t70-pro-multi-os/lomiri-system-settings-extras.git
settings_extras_rev=0112b961788c2ab1fea2aa68e0de64e5d78d979d
lss_phone_url=https://github.com/t70-pro-multi-os/lomiri-system-settings-phone.git
lss_phone_rev=76e85697ce47070bda861f8bb5609557250b58bd
lss_cell_url=https://github.com/t70-pro-multi-os/lomiri-system-settings-cellular.git
lss_cell_rev=4122e226df36589b63155bf9acd7ab55bbbefae5
url_dispatcher_url=https://github.com/t70-pro-multi-os/lomiri-url-dispatcher.git
url_dispatcher_rev=4b50f75583b99d843ef225b4979caf64c9987542
lin_url=https://github.com/t70-pro-multi-os/lomiri-indicator-network.git
lin_rev=416cb83000311490d8e56b6d666be3c7606836e0
lil_url=https://github.com/t70-pro-multi-os/lomiri-indicator-location.git
lil_rev=bdf136bf50f9f097271eb167d71ab23565ce4646
lsc_url=https://github.com/t70-pro-multi-os/lomiri-system-compositor.git
lsc_rev=5603ce22c0a018a3f59eb41f3ef1e433e04399e6
mir_android2_url=https://github.com/t70-pro-multi-os/mir-android2-platform.git
mir_android2_rev=3591d940efd82cc3954c754289223db5a39d4c76
schemas_url=https://github.com/t70-pro-multi-os/lomiri-schemas.git
schemas_rev=48eb891501b7840d22a4bad0a834919e84f8e88a
# Upstream main at the archive's commit (a694cdc) with the component status
# connections of AsyncLoader and PageWrapper tied to the loader or wrapper
# (otherwise the messaging app crashes at start when its bottom edge goes
# away).
lut_url=https://github.com/t70-pro-multi-os/lomiri-ui-toolkit.git
lut_rev=1844a756c8885742d202cfa7b6b73b985407f930
lomiri_url=https://github.com/t70-pro-multi-os/lomiri.git
lomiri_rev=59e2bb04368832a1fac08d6f4aca0b1c23a9cb11
lomiri_notifications_url=https://github.com/t70-pro-multi-os/lomiri-notifications.git
lomiri_notifications_rev=c84034aee0865787e165a084cc25d107539f772b
qtmir_url=https://github.com/t70-pro-multi-os/qtmir.git
qtmir_rev=45d519b97c3eca3899c8cd823de70c9b90397825
waydroid_url=https://github.com/waydroid/waydroid.git
waydroid_rev=5b7e2e71be3f6bfaaaab3b461251dacaf1ce4991
waydroid_packaging_url=https://github.com/t70-pro-multi-os/waydroid-packaging.git
waydroid_packaging_rev=85886ecba4548a9e648a02caa155f147fee984f6
# Upstream waydroid-sensors master with timestamps, units and batch()
# fixed (UBports' 26.04 build predates the fixes), built for 26.04.
waydroid_sensors_url=https://github.com/t70-pro-multi-os/waydroid-sensors.git
waydroid_sensors_rev=552a532634f523860c82c36d83f4d4ce64ff6333
korean_url=https://github.com/t70-pro-multi-os/ubuntu-touch-korean.git
korean_rev=158fca2af52a312b899c078542104d40047fe711
# Our own packages by area, one directory each: lomiri-appimage, widevine-arm64,
# hybris-vulkan, mesa-vulkan-panvk-v9 and mesa-gl-v9 (packaging only).
apps_url=https://github.com/t70-pro-multi-os/ubuntu-touch-apps.git
apps_rev=f0de39cc0767a98ff2b42f17a210ae85cb4d4035
# The Mesa tree for mesa-vulkan-panvk-v9 and mesa-gl-v9: t70-pro-multi-os/mesa
# feat/integration-3, the Valhall v9 job-manager series (panvk-v9) with the
# GL and Vulkan work merged on it. The packaging takes any Mesa tree:
# PANVK_MESA_URL and PANVK_MESA_REV in the environment build another commit
# without editing this file.
panvk_mesa_url=${PANVK_MESA_URL:-https://github.com/t70-pro-multi-os/mesa.git}
panvk_mesa_rev=${PANVK_MESA_REV:-62de8639934198b2133e2bf1206674f907cdfb84}
lss_url=https://github.com/t70-pro-multi-os/lomiri-system-settings.git
lss_rev=453f45c1502082cd2a1141ae454a39d9bb6e9127
lxc_android_config_url=https://github.com/t70-pro-multi-os/lxc-android-config.git
lxc_android_config_rev=66f6c41307d54197b79d075b3402c96edd27f2e0
apndb_plugin_url=https://github.com/t70-pro-multi-os/ofono-apndb-plugin.git
apndb_plugin_rev=d202426d55c6d2bfd68d76149e1c4278badd114e
# Mir 2.28.0, the release UBports' 26.04-1.x packages, with UBports'
# packaging plus the input method fixes, client buffer pass-through to
# lomiri-system-compositor, scaled with its wp_viewporter (4001-4003; off unless
# /var/lib/lomiri-system-compositor/hwc2-device-composition exists), and
# tablet tools (5001-5003: the tool's state on pointer events and in miroil,
# the host's tablet tools in the Wayland platform, tablet-unstable-v2 in the
# frontend; always on), YUV client buffers (Waydroid video in per-app
# windows) drawn into RGBA textures (4004), and for graphics mode K
# protected dma-bufs, client buffers on the display's planes with
# atomic-kms and the protected buffer converter hook (4006-4015), and the
# compositor timing switches (6001-6003, off unless set). Also: clipboard
# observers hear a send request (2013), keys the shell hands to a surface
# reach its client (3004), touchscreen positions follow the output scale
# (3005), a buffer import that fails for want of memory skips its frame
# (4016), buffer transforms undone when drawn (4017), errors that end a
# client logged (4018), the gbm-kms first framebuffer covers the mode
# (4019), the latest surface state applied (4020), and for protected
# buffers on atomic-kms: fence status checked before scanout (4021), the
# active framebuffer kept when every commit fails (4022), discarded
# conversions kept until their fence completes (4023), the converter loaded
# before the first frame (4024); and input devices the console released
# acquired again when udev adds them (4025). This is +t70pro16+l1.4, the
# Mir the T70 Pro runs.
mir_url=https://github.com/canonical/mir.git
mir_rev=393acd89c724fe2c8797e6a50248a5ed1b6f79b6
mir_packaging_url=https://github.com/t70-pro-multi-os/mir2-packaging.git
mir_packaging_rev=ca8e3c58a1fcc91cafe06ce13cca8c77d3056f49
# Mir 1.8.3 (tag v1.8.3), the release UBports' 26.04-1.x mir1 packages,
# with the mir1 packaging fork.
mir1_url=https://github.com/canonical/mir.git
mir1_rev=4da92331904248aae5a940403dfad43711a1df9a
mir1_packaging_url=https://github.com/t70-pro-multi-os/mir1-packaging.git
mir1_packaging_rev=97201f1875bd2558c344ead1cdee1ce8a10cc2e2
maliit_url=https://github.com/t70-pro-multi-os/maliit-framework-packaging.git
maliit_rev=386872f00fdce16a691c49503e8402497f03785f
lal_url=https://github.com/t70-pro-multi-os/lomiri-app-launch.git
lal_rev=d6f5294b71aa065d64686b8e39f3f6f5e999c3b8
filemanager_url=https://github.com/t70-pro-multi-os/lomiri-filemanager-app.git
filemanager_rev=f228b70182241bc667911c0c68f59b2e13443cb3
filemanager_build_deps="cmake, g++, pkg-config, gettext, intltool, click, qtbase5-dev,
 qtdeclarative5-dev, libtag1-dev, libsmbclient-dev"
openstore_url=https://gitlab.com/theopenstore/openstore-app.git
openstore_rev=820d9bab82b93561a1f07eae68534e98392d838a
openstore_tag=v4.2.0
# clickable-qt6.yaml's dependencies_target (with the Qt 6 snapd library),
# and the build tools.
openstore_build_deps="cmake, g++, pkg-config, gettext, intltool, click, qt6-base-dev,
 qt6-declarative-dev, qt6-webengine-dev, libclick-0.4-dev, libpam0g-dev, libglib2.0-dev,
 libsnapd-qt6-dev, libsnapd-glib-dev"
# media-hub f5e8d38 (the archive's 4.7~20260903184602.34~f5e8d38) with the
# dmabuf backend (t70pro2: a player's sinks share its socket; its test does
# not depend on how fast the build machine draws).
media_hub_url=https://github.com/t70-pro-multi-os/media-hub.git
media_hub_rev=09983520981a1003899eefc9675db0456d758b6d
qtvideo_node_url=https://gitlab.com/ubports/development/core/qtvideo-node.git
qtvideo_node_rev=85d6bd07b0dfe4570a2245a4fbc3fd92d9cc0af2
# The pinned .dsc records the source archive checksums. Keep the version in
# host/build-rootfs.sh in sync with this source baseline and port revision.
gst_good_version=1.28.2-2ubuntu0.6
gst_good_t70pro=2
gst_good_dsc_sha256=13e9caae229165361646a21850d8edb24ae0ec8e54630aef4047b9f599d6b405
gst_good_url=https://launchpad.net/ubuntu/+archive/primary/+sourcefiles/gst-plugins-good1.0/$gst_good_version
flatpak_version=1.16.6-1
flatpak_dsc_sha256=2c55d0e3cc9323fa65de536a4c2df038ccb91b6dc240aae5a60355d7bbb8dc9f
flatpak_url=https://archive.ubuntu.com/ubuntu/pool/universe/f/flatpak
plymouth_version=24.004.60+git20250831.4a3c171d-0ubuntu8
plymouth_dsc_sha256=5f3f5e9b84f838427e924ce01e49399c6e30a545f7ceded2b430b92b451d0b43
plymouth_url=https://ports.ubuntu.com/ubuntu-ports/pool/main/p/plymouth

in_chroot() { sudo chroot "$chroot" /usr/bin/env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin \
    HOME=/root LC_ALL=C.UTF-8 DEBIAN_FRONTEND=noninteractive \
    DEBEMAIL=build@localhost DEBFULLNAME="t70 build" "$@"; }

mounted=()
cleanup() {
    local m
    for m in "${mounted[@]}"; do sudo umount -l "$m" 2>/dev/null || true; done
}
trap cleanup EXIT

setup_chroot() {
    if [ ! -x "$chroot/usr/bin/apt-get" ]; then
        sudo debootstrap --variant=buildd --components=main,universe \
            "$suite" "$chroot" "$mirror"
    fi
    for m in proc dev dev/pts sys; do
        mountpoint -q "$chroot/$m" || { sudo mount --bind "/$m" "$chroot/$m"; mounted=("$chroot/$m" "${mounted[@]}"); }
    done
    sudo cp /etc/resolv.conf "$chroot/etc/resolv.conf"
    # The rootfs's archives: Ubuntu 26.04 and UBports 26.04-1.x, pinned as
    # rootfs-builder-debos pins it.
    sudo tee "$chroot/etc/apt/sources.list" > /dev/null <<EOF
deb $mirror $suite main universe
deb $mirror $suite-updates main universe
deb $mirror $suite-security main universe
deb $ubports_repo $ubports_archive main
EOF
    sudo tee "$chroot/etc/apt/preferences.d/ubports.pref" > /dev/null <<EOF
Package: *
Pin: release o=UBports,a=$ubports_archive
Pin-Priority: 2000
EOF
    [ -f "$chroot/etc/apt/trusted.gpg.d/ubports.gpg" ] ||
        curl -fsSL https://repo.ubports.com/keyring.gpg | sudo tee "$chroot/etc/apt/trusted.gpg.d/ubports.gpg" > /dev/null
    in_chroot apt-get update -q
    in_chroot apt-get dist-upgrade -y -q --allow-downgrades
    in_chroot apt-get install -y -q --no-install-recommends devscripts equivs git quilt ca-certificates
}

# fetch <name> <url> <rev> <dir>
fetch() {
    local name="$1" url="$2" rev="$3" dir="$4"
    rm -rf "$dir"
    git init -q "$dir"
    git -C "$dir" fetch -q --depth 1 "$url" "$rev"
    git -C "$dir" checkout -q FETCH_HEAD
}

# fetch_subdir <name> <url> <rev> <subdir> <dir> [submodules]: one package
# directory of a repository that holds several, each with its own debian/
# (ubuntu-touch-korean, ubuntu-touch-apps). The repository is fetched once
# per run into $work/repos/<name>; with "submodules", the submodules under
# <subdir> are checked out first.
fetch_subdir() {
    local name="$1" url="$2" rev="$3" subdir="$4" dir="$5" src="$work/repos/$1"
    if [ "$(git -C "$src" rev-parse HEAD 2>/dev/null)" != "$rev" ]; then
        mkdir -p "$work/repos"
        fetch "$name" "$url" "$rev" "$src"
    fi
    if [ "${6:-}" = submodules ]; then
        git -C "$src" submodule update -q --init --depth 1 -- "$subdir"
    fi
    rm -rf "$dir"
    cp -a "$src/$subdir" "$dir"
}

# install_mir2_dev: this Mir 2's libraries and development packages in the
# chroot, from this run or from an earlier run's repository. qtmir builds
# against them: it reads a pen's state through miroil, whose headers and
# EventInfo this Mir changes, and uses the client buffer pass-through header;
# its system compositor services use the server's internal headers
# (libmirserver-internal-dev, which needs this Mir's libmirserver exactly).
install_mir2_dev() {
    [ "$(git -C "$work/mir-packaging" rev-parse HEAD 2>/dev/null)" = "$mir_packaging_rev" ] ||
        fetch mir2-packaging "$mir_packaging_url" "$mir_packaging_rev" "$work/mir-packaging"
    local v p d a f c found=()
    v=$(dpkg-parsechangelog -l "$work/mir-packaging/debian/changelog" -S Version)
    for p in libmircore2t64 libmircommon12 libmirplatform34 libmirserver67 libmiral7 libmiroil9 \
             libmirwayland6 libmirwayland-bin libmircore-dev libmircommon-dev libmirplatform-dev \
             libmirserver-dev libmirserver-internal-dev libmiral-dev libmiroil-dev libmirwayland-dev \
             mir-renderer-gl-dev; do
        f=""
        for d in "$work" "$repo"; do
            for a in arm64 all; do
                # miral's own version comes first in its packages' (5.8.0.<Mir's>)
                for c in "$d/${p}_${v}_$a.deb" "$d/${p}"_*."${v}_$a.deb"; do
                    [ -f "$c" ] && { f="$c"; break 3; }
                done
            done
        done
        [ -n "$f" ] || { echo "install_mir2_dev: no ${p} ${v}; build mir first" >&2; exit 1; }
        found+=("$f")
    done
    rm -rf "$work/mir2-dev-debs"; mkdir -p "$work/mir2-dev-debs"
    cp "${found[@]}" "$work/mir2-dev-debs/"
    in_chroot sh -ec "cd /build/mir2-dev-debs && apt-get install -y -q --no-install-recommends --allow-downgrades ./*.deb"
}

# use_lut_fork <source being built>: this port's lomiri-ui-toolkit in place of
# the archive's, for those of its packages the build dependencies installed.
# The rootfs has the port's build of the toolkit (lut_rev), and what links
# against it has to be built against it: the toolkit's packages declare
# "this version or later" to their users (dh_makeshlibs -V), so a package
# built while the archive is ahead of lut_rev depends on a toolkit the rootfs
# does not have.
use_lut_fork() {
    [ "$1" != lomiri-ui-toolkit ] || return 0
    local installed v p d a f found=()
    installed=$(in_chroot dpkg-query -W -f '${Package} ${source:Package} ${db:Status-Status}\n' |
        awk '$2 == "lomiri-ui-toolkit" && $3 == "installed" {print $1}')
    [ -n "$installed" ] || return 0
    [ "$(git -C "$work/lomiri-ui-toolkit" rev-parse HEAD 2>/dev/null)" = "$lut_rev" ] ||
        fetch t70pro-lomiri-ui-toolkit "$lut_url" "$lut_rev" "$work/lomiri-ui-toolkit"
    v=$(dpkg-parsechangelog -l "$work/lomiri-ui-toolkit/debian/changelog" -S Version)
    for p in $installed; do
        f=""
        for d in "$work" "$repo"; do
            for a in arm64 all; do
                [ -f "$d/${p}_${v}_$a.deb" ] && { f="$d/${p}_${v}_$a.deb"; break 2; }
            done
        done
        [ -n "$f" ] || { echo "use_lut_fork: no ${p} ${v}; build lomiri-ui-toolkit first" >&2; exit 1; }
        found+=("$f")
    done
    rm -rf "$work/lut-debs"; mkdir -p "$work/lut-debs"
    cp "${found[@]}" "$work/lut-debs/"
    in_chroot sh -ec "cd /build/lut-debs && apt-get install -y -q --no-install-recommends --allow-downgrades ./*.deb"
    # Still build dependencies: they go when the build's are removed.
    # shellcheck disable=SC2086
    in_chroot apt-mark auto $installed > /dev/null
    echo "use_lut_fork: $1 builds against lomiri-ui-toolkit $v ($(echo $installed | wc -w) packages)"
}

# use_qtmir_fork <source being built>: this port's qtmir in place of the
# archive's, for those of its packages the build dependencies installed
# (lomiri: libqt5mir2server-dev and what it pulls in), and this Mir 2
# (install_mir2_dev) with it: the port's qtmir uses symbols only this Mir has,
# so what links against it links against this Mir as well. The rootfs has the
# port's builds of both, and qtmir's packages declare "this version or later"
# to their users (dh_makeshlibs -V), so a package built while the archive is
# ahead of qtmir_rev depends on a qtmir the rootfs does not have. As
# use_lut_fork, from this run or from an earlier run's repository.
use_qtmir_fork() {
    [ "$1" != qtmir ] || return 0
    local installed v p d a f found=()
    installed=$(in_chroot dpkg-query -W -f '${Package} ${source:Package} ${db:Status-Status}\n' |
        awk '$2 == "qtmir" && $3 == "installed" {print $1}')
    [ -n "$installed" ] || return 0
    [ "$(git -C "$work/qtmir" rev-parse HEAD 2>/dev/null)" = "$qtmir_rev" ] ||
        fetch qtmir "$qtmir_url" "$qtmir_rev" "$work/qtmir"
    v=$(dpkg-parsechangelog -l "$work/qtmir/debian/changelog" -S Version)
    for p in $installed; do
        f=""
        for d in "$work" "$repo"; do
            for a in arm64 all; do
                [ -f "$d/${p}_${v}_$a.deb" ] && { f="$d/${p}_${v}_$a.deb"; break 2; }
            done
        done
        [ -n "$f" ] || { echo "use_qtmir_fork: no ${p} ${v}; build qtmir first" >&2; exit 1; }
        found+=("$f")
    done
    install_mir2_dev
    rm -rf "$work/qtmir-debs"; mkdir -p "$work/qtmir-debs"
    cp "${found[@]}" "$work/qtmir-debs/"
    in_chroot sh -ec "cd /build/qtmir-debs && apt-get install -y -q --no-install-recommends --allow-downgrades ./*.deb"
    # Still build dependencies: they go when the build's are removed. This
    # Mir's packages stay, as when qtmir is built.
    # shellcheck disable=SC2086
    in_chroot apt-mark auto $installed > /dev/null
    echo "use_qtmir_fork: $1 builds against qtmir $v ($(echo $installed | wc -w) packages)" \
        "and Mir $(dpkg-parsechangelog -l "$work/mir-packaging/debian/changelog" -S Version)"
}

# build <source tree in the chroot under /build> [DEB_BUILD_OPTIONS] [DEB_BUILD_PROFILES]
build() {
    local src="$1" options="${2:-}" profiles="${3:-}"
    in_chroot sh -ec "cd /build/$src
        export DEB_BUILD_PROFILES='$profiles'
        mk-build-deps -i -r -t 'apt-get -y -q --no-install-recommends' debian/control"
    use_lut_fork "$src"
    use_qtmir_fork "$src"
    in_chroot sh -ec "cd /build/$src
        export DEB_BUILD_PROFILES='$profiles'
        DEB_BUILD_OPTIONS='$options' dpkg-buildpackage -b -uc -us -j\$(nproc)
        apt-get purge -y -q \$(dpkg-parsechangelog -S Source)-build-deps
        apt-get autoremove -y -q --purge"
}

# build_click <source tree in the chroot under /build> <build dependencies>
# A CMake click project: dependencies through an equivs package (removed
# afterwards, as mk-build-deps does for the Debian packages), installed into
# a staging directory, packed by click build. The AppArmor manifests get the
# framework's policy version where they leave it to the build environment
# ($ENV{APPARMOR_POLICY} or "@APPARMOR_POLICY@", which Clickable fills in).
click_policy=2604.1
# build_click <src> <build dependencies> [cmake arguments] [libraries to carry]
build_click() {
    local src="$1" deps="$2" f cmake_args="${3:-}" carry="${4:-}"
    mkdir -p "$work/$src-deps"
    printf 'Source: %s-click\nMaintainer: t70 build <build@localhost>\nBuild-Depends: %s\n\nPackage: %s-click\nArchitecture: all\nDescription: %s click build\n' \
        "$src" "$deps" "$src" "$src" > "$work/$src-deps/control"
    in_chroot sh -ec "git config --global --add safe.directory /build/$src
        cd /build/$src-deps
        mk-build-deps -i -r -t 'apt-get -y -q --no-install-recommends' control
        cd /build/$src; mkdir build; cd build
        CLICK_FRAMEWORK_BASE=26.04 cmake .. -DCMAKE_BUILD_TYPE=Release -DCLICK_MODE=ON \
            -DCLICK_FRAMEWORK=ubuntu-touch-26.04-1.x -DCMAKE_INSTALL_PREFIX=/ $cmake_args
        make -j\$(nproc)
        make DESTDIR=/build/$src/stage install
        t=\$(dpkg-architecture -qDEB_HOST_MULTIARCH)
        for l in $carry; do cp -a /usr/lib/\$t/\$l /build/$src/stage/lib/\$t/; done"
    for f in "$work/$src/stage"/*.apparmor; do
        [ -e "$f" ] || continue
        sudo sed -i -e 's/\$ENV{APPARMOR_POLICY}/'"$click_policy"'/' \
            -e 's/"@APPARMOR_POLICY@"/'"$click_policy"'/' "$f"
        if grep -Eq 'ENV\{|@APPARMOR_POLICY@' "$f"; then echo "$f: unfilled placeholder" >&2; exit 1; fi
    done
    in_chroot sh -ec "cd /build; click build /build/$src/stage
        apt-get purge -y -q $src-click-build-deps
        apt-get autoremove -y -q --purge"
}

setup_chroot
for p in "${packages[@]}"; do
    if [ "$p" = gst-plugins-good1.0 ]; then
        # A newer archive release must be rebased before the local package
        # can take precedence in the target rootfs.
        candidate=$(in_chroot apt-cache policy gstreamer1.0-plugins-good | sed -n 's/^  Candidate: //p')
        if [[ -z $candidate || $candidate == '(none)' ]] || dpkg --compare-versions "$candidate" gt "$gst_good_version"; then
            printf 'gst-plugins-good1.0: archive candidate %s, pinned source %s\n' "$candidate" "$gst_good_version" >&2
            exit 1
        fi
    fi
    if [ "$p" = flatpak ]; then
        candidate=$(in_chroot apt-cache policy flatpak | sed -n 's/^  Candidate: //p')
        if [[ -z $candidate || $candidate == '(none)' ]] || dpkg --compare-versions "$candidate" gt "$flatpak_version"; then
            printf 'flatpak: archive candidate %s, pinned source %s\n' "$candidate" "$flatpak_version" >&2
            exit 1
        fi
    fi
done

work="$chroot/build"
sudo rm -rf "$work"
sudo install -d -o "$(id -u)" -g "$(id -g)" "$work"

for p in "${packages[@]}"; do
    case "$p" in
        repowerd)
            fetch t70pro-repowerd "$repowerd_url" "$repowerd_rev" "$work/repowerd"
            build repowerd ;;
        libhybris)
            fetch libhybris "$libhybris_url" "$libhybris_rev" "$work/libhybris"
            fetch libhybris-packaging "$libhybris_packaging_url" "$libhybris_packaging_rev" "$work/libhybris-packaging"
            cp -a "$work/libhybris-packaging/debian" "$work/libhybris/"
            grep -q '^0025-egl-share-the-loaded-ws-display' "$work/libhybris/debian/patches/series"
            # A binary build does not unpack a source package: apply the
            # 3.0 (quilt) patches here.
            (cd "$work/libhybris" && QUILT_PATCHES=debian/patches quilt push -a -q)
            build libhybris ;;
        mir)
            fetch mir "$mir_url" "$mir_rev" "$work/mir"
            fetch mir2-packaging "$mir_packaging_url" "$mir_packaging_rev" "$work/mir-packaging"
            # Upstream's own debian/ is replaced by UBports' packaging.
            rm -rf "$work/mir/debian"
            cp -a "$work/mir-packaging/debian" "$work/mir/"
            (cd "$work/mir" && QUILT_PATCHES=debian/patches quilt push -a -q)
            build mir nocheck ;;
        maliit-framework)
            fetch maliit-framework-packaging "$maliit_url" "$maliit_rev" "$work/maliit-framework"
            (cd "$work/maliit-framework" && QUILT_PATCHES=debian/patches quilt push -a -q)
            build maliit-framework nocheck ;;
        lomiri-app-launch)
            fetch lomiri-app-launch "$lal_url" "$lal_rev" "$work/lomiri-app-launch"
            git -C "$work/lomiri-app-launch" apply "$here"/patches/lomiri-app-launch/*.patch
            # nocheck: upstream (3981d49) does not pass helper-test,
            # liblal-cpp-test, list-apps and desktop-hook-test in a 26.04
            # chroot, with or without the patch (click manifests, app lists);
            # the patch has a PID test of its own.
            build lomiri-app-launch nocheck ;;
        qtmir)
            fetch qtmir "$qtmir_url" "$qtmir_rev" "$work/qtmir"
            install_mir2_dev
            build qtmir nocheck ;;
        media-hub)
            fetch media-hub "$media_hub_url" "$media_hub_rev" "$work/media-hub"
            git -C "$work/media-hub" apply "$here"/patches/media-hub/*.patch
            # Without the API documentation (libmedia-hub-doc: doxygen and
            # graphviz), which the image does not have.
            build media-hub nodoc nodoc ;;
        qtvideo-node)
            fetch qtvideo-node "$qtvideo_node_url" "$qtvideo_node_rev" "$work/qtvideo-node"
            git -C "$work/qtvideo-node" apply "$here"/patches/qtvideo-node/*.patch
            build qtvideo-node ;;
        gst-plugins-good1.0)
            gst_downloads="$work/gst-plugins-good1.0-dl"
            gst_source="$work/gst-plugins-good1.0"
            dsc="gst-plugins-good1.0_$gst_good_version.dsc"
            mkdir "$gst_downloads"
            curl -fsSL -o "$gst_downloads/$dsc" "$gst_good_url/$dsc"
            printf '%s  %s\n' "$gst_good_dsc_sha256" "$gst_downloads/$dsc" | sha256sum -c --quiet
            while IFS= read -r source_file; do
                curl -fsSL -o "$gst_downloads/$source_file" "$gst_good_url/$source_file"
            done < <(awk '/^Checksums-Sha256:/ { read_files = 1; next } /^[^ ]/ { read_files = 0 } read_files { print $3 }' "$gst_downloads/$dsc")
            dpkg-source -x "$gst_downloads/$dsc" "$gst_source"
            for gst_patch in "$here"/patches/gst-plugins-good1.0/*.patch; do
                gst_patch_name="t70pro-${gst_patch##*/}"
                cp "$gst_patch" "$gst_source/debian/patches/$gst_patch_name"
                printf '%s\n' "$gst_patch_name" >> "$gst_source/debian/patches/series"
            done
            (cd "$gst_source" && QUILT_PATCHES=debian/patches quilt push -a -q --fuzz=0)
            # Reuse the archive changelog date for SOURCE_DATE_EPOCH.
            gst_date=$(dpkg-parsechangelog -l "$gst_source/debian/changelog" -S Date)
            {
                printf 'gst-plugins-good1.0 (%s+t70pro%s) resolute; urgency=medium\n\n' "$gst_good_version" "$gst_good_t70pro"
                printf '  * V4L2 patches of the T70 port (patches/gst-plugins-good1.0).\n\n'
                printf ' -- t70 build <build@localhost>  %s\n\n' "$gst_date"
                cat "$gst_source/debian/changelog"
            } > "$gst_source/debian/changelog.new"
            mv "$gst_source/debian/changelog.new" "$gst_source/debian/changelog"
            build gst-plugins-good1.0 nocheck ;;
        flatpak)
            flatpak_downloads="$work/flatpak-dl"
            flatpak_source="$work/flatpak"
            dsc="flatpak_$flatpak_version.dsc"
            mkdir "$flatpak_downloads"
            curl -fsSL -o "$flatpak_downloads/$dsc" "$flatpak_url/$dsc"
            printf '%s  %s\n' "$flatpak_dsc_sha256" "$flatpak_downloads/$dsc" | sha256sum -c --quiet
            while IFS= read -r source_file; do
                curl -fsSL -o "$flatpak_downloads/$source_file" "$flatpak_url/$source_file"
            done < <(awk '/^Checksums-Sha256:/ { read_files = 1; next } /^[^ ]/ { read_files = 0 } read_files { print $3 }' "$flatpak_downloads/$dsc")
            dpkg-source -x "$flatpak_downloads/$dsc" "$flatpak_source"
            flatpak_patch=0001-select-t70-mesa-at-launch.patch
            cp "$here/patches/flatpak/$flatpak_patch" "$flatpak_source/debian/patches/"
            printf '%s\n' "$flatpak_patch" >> "$flatpak_source/debian/patches/series"
            (cd "$flatpak_source" && QUILT_PATCHES=debian/patches quilt push -a -q --fuzz=0)
            date=$(dpkg-parsechangelog -l "$flatpak_source/debian/changelog" -S Date)
            {
                printf 'flatpak (%s+t70pro1) resolute; urgency=medium\n\n' "$flatpak_version"
                printf '  * Select the compatible T70 Mesa extension at normal app launch.\n\n'
                printf ' -- t70 build <build@localhost>  %s\n' "$date"
                cat "$flatpak_source/debian/changelog"
            } > "$flatpak_source/debian/changelog.new"
            mv "$flatpak_source/debian/changelog.new" "$flatpak_source/debian/changelog"
            build flatpak 'nocheck nodoc' 'nocheck nodoc noinsttest' ;;
        plymouth)
            plymouth_downloads="$work/plymouth-dl"
            plymouth_source_name="plymouth-${plymouth_version%-*}"
            plymouth_source="$work/$plymouth_source_name"
            dsc="plymouth_$plymouth_version.dsc"
            mkdir "$plymouth_downloads"
            curl -fsSL -o "$plymouth_downloads/$dsc" "$plymouth_url/$dsc"
            printf '%s  %s\n' "$plymouth_dsc_sha256" "$plymouth_downloads/$dsc" | sha256sum -c --quiet
            while IFS= read -r source_file; do
                curl -fsSL -o "$plymouth_downloads/$source_file" "$plymouth_url/$source_file"
            done < <(awk '/^Checksums-Sha256:/ { read_files = 1; next } /^[^ ]/ { read_files = 0 } read_files { print $3 }' "$plymouth_downloads/$dsc")
            dpkg-source -x "$plymouth_downloads/$dsc" "$plymouth_source"
            plymouth_patch=0001-retain-boot-scanout-on-drm-handoff.patch
            cp "$here/patches/plymouth/$plymouth_patch" "$plymouth_source/debian/patches/"
            printf '%s\n' "$plymouth_patch" >> "$plymouth_source/debian/patches/series"
            (cd "$plymouth_source" && QUILT_PATCHES=debian/patches quilt push -a -q --fuzz=0)
            plymouth_date=$(dpkg-parsechangelog -l "$plymouth_source/debian/changelog" -S Date)
            {
                printf 'plymouth (%s+t70pro1) resolute; urgency=medium\n\n' "$plymouth_version"
                printf '  * Preserve the boot scanout when a compositor retains the splash.\n\n'
                printf ' -- T70 Pro build <build@localhost>  %s\n\n' "$plymouth_date"
                cat "$plymouth_source/debian/changelog"
            } > "$plymouth_source/debian/changelog.new"
            mv "$plymouth_source/debian/changelog.new" "$plymouth_source/debian/changelog"
            build "$plymouth_source_name" nocheck ;;
        secure-video-blit)
            fetch secure-video-blit "$secure_video_blit_url" "$secure_video_blit_rev" "$work/secure-video-blit"
            build secure-video-blit ;;
        libva-v4l2)
            fetch va-v4l2 "$va_v4l2_url" "$va_v4l2_rev" "$work/libva-v4l2"
            build libva-v4l2 ;;
        ubuntu-touch-korean)
            fetch_subdir ubuntu-touch-korean "$korean_url" "$korean_rev" ubuntu-touch-korean "$work/ubuntu-touch-korean"
            build ubuntu-touch-korean ;;
        waydroid)
            # Waydroid 1.6.3 (tag) with UBports' packaging and patch 0013:
            # the session tells Android how Lomiri turned the shell.
            fetch waydroid "$waydroid_url" "$waydroid_rev" "$work/waydroid"
            fetch waydroid-packaging "$waydroid_packaging_url" "$waydroid_packaging_rev" "$work/waydroid-packaging"
            rm -rf "$work/waydroid/debian"
            cp -a "$work/waydroid-packaging/debian" "$work/waydroid/"
            for waydroid_patch in "$here"/patches/waydroid/*.patch; do
                cp "$waydroid_patch" "$work/waydroid/debian/patches/"
                basename "$waydroid_patch" >> "$work/waydroid/debian/patches/series"
            done
            (cd "$work/waydroid" && QUILT_PATCHES=debian/patches quilt push -a -q)
            changelog="$work/waydroid/debian/changelog"
            {
                cat <<'CHANGELOG'
waydroid (1.6.3-0ubports1+t70pro32) unstable; urgency=medium

  * Request host fullscreen for the complete Android UI opened by show-full-ui.

 -- T70 Mesa integration <t70-mesa@localhost>  Tue, 08 Dec 2026 20:33:00 +0900

waydroid (1.6.3-0ubports1+t70pro31) unstable; urgency=medium

  * Report Helio G100 on the verified T70 Pro when the host model is missing
    or identifies the legacy Helio G99 board.

 -- T70 Mesa integration <t70-mesa@localhost>  Tue, 08 Dec 2026 20:00:00 +0900

waydroid (1.6.3-0ubports1+t70pro30) unstable; urgency=medium

  * Report the host SoC manufacturer and model in the guest.

 -- T70 Mesa integration <t70-mesa@localhost>  Tue, 08 Dec 2026 12:15:00 +0900

waydroid (1.6.3-0ubports1+t70pro29) unstable; urgency=medium

  * Select the paired Mesa vendor on Mesa-only T70 images.

 -- T70 Mesa integration <t70-mesa@localhost>  Tue, 08 Dec 2026 09:00:00 +0900

waydroid (1.6.3-0ubports1+t70pro28) unstable; urgency=medium

  * Reuse the matching Waydroid vendor image and retain overlays on no-op updates.
  * Check the running Mesa compositor before selecting protected playback defaults.

 -- T70 Mesa integration <t70-mesa@localhost>  Mon, 07 Dec 2026 14:00:00 +0900

CHANGELOG
                cat "$changelog"
            } > "$changelog.new"
            mv "$changelog.new" "$changelog"
            build waydroid ;;
        widevine-arm64)
            fetch_subdir ubuntu-touch-apps "$apps_url" "$apps_rev" widevine-arm64 "$work/widevine-arm64"
            build widevine-arm64 ;;
        waydroid-sensors)
            fetch waydroid-sensors "$waydroid_sensors_url" "$waydroid_sensors_rev" "$work/waydroid-sensors"
            build waydroid-sensors ;;
        lomiri-ui-toolkit)
            fetch t70pro-lomiri-ui-toolkit "$lut_url" "$lut_rev" "$work/lomiri-ui-toolkit"
            # nocheck: the full suite needs Xvfb and takes long; the
            # AsyncLoader, PageWrapper, BottomEdge, AdaptivePageLayout,
            # PageStack and SplitView suites can be run on their own.
            # nodoc: no documentation package.
            build lomiri-ui-toolkit 'nocheck nodoc' 'nocheck nodoc' ;;
        lomiri)
            fetch lomiri "$lomiri_url" "$lomiri_rev" "$work/lomiri"
            git -C "$work/lomiri" apply "$here"/patches/lomiri/*.patch
            # nocheck: the full QML suite takes hours; the suites the T70
            # changes touch (Drawer, Launcher, the stages, Shell, the home
            # screen) can be run on their own.
            build lomiri nocheck ;;
        lomiri-notifications)
            fetch lomiri-notifications "$lomiri_notifications_url" "$lomiri_notifications_rev" "$work/lomiri-notifications"
            build lomiri-notifications ;;
        hybris-vulkan)
            # The loader, its headers and the wrapper's Mesa, pinned as submodules.
            fetch_subdir ubuntu-touch-apps "$apps_url" "$apps_rev" hybris-vulkan "$work/hybris-vulkan" submodules
            build hybris-vulkan ;;
        mesa-vulkan-panvk-v9)
            # The Mesa tree at panvk_mesa_rev with the packaging's debian/
            # laid over it; set-version names the build after the Mesa
            # commit. The build fetches wayland-protocols 1.50 and Kraid's
            # Rust crates through Mesa's wraps (hash-checked).
            fetch mesa "$panvk_mesa_url" "$panvk_mesa_rev" "$work/mesa-vulkan-panvk-v9"
            fetch_subdir ubuntu-touch-apps "$apps_url" "$apps_rev" mesa-vulkan-panvk-v9 "$work/mesa-vulkan-panvk-v9-packaging"
            cp -a "$work/mesa-vulkan-panvk-v9-packaging/debian" "$work/mesa-vulkan-panvk-v9/"
            (cd "$work/mesa-vulkan-panvk-v9" && debian/set-version)
            build mesa-vulkan-panvk-v9 ;;
        mesa-gl-v9)
            # The same Mesa tree with mesa-gl-v9's debian/, the build
            # without profiles: the distribution's binary package names.
            fetch mesa "$panvk_mesa_url" "$panvk_mesa_rev" "$work/mesa-gl-v9"
            fetch_subdir ubuntu-touch-apps "$apps_url" "$apps_rev" mesa-gl-v9 "$work/mesa-gl-v9-packaging"
            cp -a "$work/mesa-gl-v9-packaging/debian" "$work/mesa-gl-v9/"
            (cd "$work/mesa-gl-v9" && debian/set-version)
            build mesa-gl-v9 ;;
        lomiri-telephony-service)
            fetch t70pro-lomiri-telephony-service "$telephony_url" "$telephony_rev" "$work/lomiri-telephony-service"
            build lomiri-telephony-service ;;
        pulseaudio-modules-droid)
            fetch pulseaudio-modules-droid "$padroid_url" "$padroid_rev" "$work/pulseaudio-modules-droid"
            fetch t70pro-pulseaudio-modules-droid "$padroid_packaging_url" "$padroid_packaging_rev" "$work/padroid-packaging"
            cp -a "$work/padroid-packaging/debian" "$work/pulseaudio-modules-droid/"
            (cd "$work/pulseaudio-modules-droid" && QUILT_PATCHES=debian/patches quilt push -a -q)
            build pulseaudio-modules-droid ;;
        ayatana-indicator-sound)
            fetch ayatana-indicator-sound "$sound_indicator_url" "$sound_indicator_rev" "$work/ayatana-indicator-sound"
            fetch t70pro-ayatana-indicator-sound "$sound_indicator_packaging_url" "$sound_indicator_packaging_rev" "$work/sound-indicator-packaging"
            # The upstream tree has a debian/ of its own (not in the release
            # tarball UBports packages): the packaging's replaces it.
            rm -rf "$work/ayatana-indicator-sound/debian"
            cp -a "$work/sound-indicator-packaging/debian" "$work/ayatana-indicator-sound/"
            git -C "$work/ayatana-indicator-sound" apply "$here/patches/ayatana-indicator-sound/changelog.patch"
            sound_patch=2007-remember-media-volume-by-output.patch
            cp "$here/patches/ayatana-indicator-sound/$sound_patch" "$work/ayatana-indicator-sound/debian/patches/"
            printf '%s\n' "$sound_patch" >> "$work/ayatana-indicator-sound/debian/patches/series"
            (cd "$work/ayatana-indicator-sound" && QUILT_PATCHES=debian/patches quilt push -a -q)
            build ayatana-indicator-sound ;;
        ayatana-indicator-bluetooth)
            fetch ayatana-indicator-bluetooth "$bt_indicator_url" "$bt_indicator_rev" "$work/ayatana-indicator-bluetooth"
            fetch t70pro-ayatana-indicator-bluetooth "$bt_indicator_packaging_url" "$bt_indicator_packaging_rev" "$work/bt-indicator-packaging"
            rm -rf "$work/ayatana-indicator-bluetooth/debian"
            cp -a "$work/bt-indicator-packaging/debian" "$work/ayatana-indicator-bluetooth/"
            (cd "$work/ayatana-indicator-bluetooth" && QUILT_PATCHES=debian/patches quilt push -a -q)
            build ayatana-indicator-bluetooth ;;
        libertine)
            fetch t70pro-libertine "$libertine_url" "$libertine_rev" "$work/libertine"
            # nocheck: upstream's test_libertine_container_manager does not
            # pass on 26.04 (Python 3.14), with or without the patch.
            build libertine nocheck ;;
        lomiri-keyboard)
            fetch t70pro-lomiri-keyboard "$keyboard_url" "$keyboard_rev" "$work/lomiri-keyboard"
            build lomiri-keyboard ;;
        lomiri-keyboard-dict-ko)
            fetch_subdir ubuntu-touch-korean "$korean_url" "$korean_rev" lomiri-keyboard-dict-ko "$work/lomiri-keyboard-dict-ko"
            (cd "$work/lomiri-keyboard-dict-ko" && tools/fetch-corpus.sh)
            build lomiri-keyboard-dict-ko ;;
        lomiri-system-settings-extras)
            fetch lomiri-system-settings-extras "$settings_extras_url" "$settings_extras_rev" "$work/lomiri-system-settings-extras"
            build lomiri-system-settings-extras ;;
        lomiri-system-settings)
            fetch t70pro-lomiri-system-settings "$lss_url" "$lss_rev" "$work/lomiri-system-settings"
            git -C "$work/lomiri-system-settings" apply "$here"/patches/lomiri-system-settings/*.patch
            build lomiri-system-settings nocheck ;;
        lomiri-system-settings-phone)
            fetch lomiri-system-settings-phone "$lss_phone_url" "$lss_phone_rev" "$work/lomiri-system-settings-phone"
            build lomiri-system-settings-phone ;;
        lomiri-system-settings-cellular)
            fetch lomiri-system-settings-cellular "$lss_cell_url" "$lss_cell_rev" "$work/lomiri-system-settings-cellular"
            build lomiri-system-settings-cellular ;;
        lomiri-url-dispatcher)
            fetch lomiri-url-dispatcher "$url_dispatcher_url" "$url_dispatcher_rev" "$work/lomiri-url-dispatcher"
            build lomiri-url-dispatcher ;;
        lomiri-indicator-network)
            fetch t70pro-lomiri-indicator-network "$lin_url" "$lin_rev" "$work/lomiri-indicator-network"
            build lomiri-indicator-network nocheck ;;
        lomiri-indicator-location)
            fetch t70pro-lomiri-indicator-location "$lil_url" "$lil_rev" "$work/lomiri-indicator-location"
            build lomiri-indicator-location ;;
        lomiri-system-compositor)
            fetch t70pro-lomiri-system-compositor "$lsc_url" "$lsc_rev" "$work/lomiri-system-compositor"
            build lomiri-system-compositor ;;
        mir1)
            fetch mir1 "$mir1_url" "$mir1_rev" "$work/mir1"
            fetch mir1-packaging "$mir1_packaging_url" "$mir1_packaging_rev" "$work/mir1-packaging"
            rm -rf "$work/mir1/debian"
            cp -a "$work/mir1-packaging/debian" "$work/mir1/"
            (cd "$work/mir1" && QUILT_PATCHES=debian/patches quilt push -a -q)
            # noinsttest: nocheck alone still compiles the test suites (and
            # mir1-test-tools, which the rootfs leaves out anyway).
            build mir1 nocheck noinsttest ;;
        mir-android2-platform)
            fetch t70pro-mir-android2-platform "$mir_android2_url" "$mir_android2_rev" "$work/mir-android2-platform"
            build mir-android2-platform ;;
        lomiri-schemas)
            fetch t70pro-lomiri-schemas "$schemas_url" "$schemas_rev" "$work/lomiri-schemas"
            build lomiri-schemas ;;
        lxc-android-config)
            fetch t70pro-lxc-android-config "$lxc_android_config_url" "$lxc_android_config_rev" "$work/lxc-android-config"
            build lxc-android-config ;;
        ofono-apndb-plugin)
            fetch t70pro-ofono-apndb-plugin "$apndb_plugin_url" "$apndb_plugin_rev" "$work/ofono-apndb-plugin"
            # Native package: ofono-sailfish-apndb-plugin, which the rootfs
            # installs, and ofono-ubports-apndb-plugin.
            build ofono-apndb-plugin ;;
        lomiri-appimage)
            fetch_subdir ubuntu-touch-apps "$apps_url" "$apps_rev" lomiri-appimage "$work/lomiri-appimage"
            git -C "$work/lomiri-appimage" apply "$here"/patches/lomiri-appimage/*.patch
            build lomiri-appimage ;;
        filemanager)
            fetch lomiri-filemanager-app "$filemanager_url" "$filemanager_rev" "$work/filemanager"
            git -C "$work/filemanager" apply "$here"/patches/filemanager/*.patch
            build_click filemanager "$filemanager_build_deps" -DQT_MAJOR_VERSION=5 ;;
        openstore)
            fetch openstore-app "$openstore_url" "$openstore_rev" "$work/openstore"
            # The version comes from the release tag on HEAD (git describe).
            git -C "$work/openstore" tag "$openstore_tag"
            git -C "$work/openstore" submodule update -q --init --depth 1
            git -C "$work/openstore" apply "$here"/patches/openstore-app/*.patch
            build_click openstore "$openstore_build_deps" -DENABLE_QT6=ON 'libsnapd-qt6-2.so*' ;;
        *) echo "unknown package $p" >&2; exit 1 ;;
    esac
done

mkdir -p "$repo"
if compgen -G "$work/*.deb" > /dev/null; then cp "$work"/*.deb "$repo"/; fi
if compgen -G "$work/*.click" > /dev/null; then mkdir -p "$repo/clicks"; cp "$work"/*.click "$repo/clicks/"; fi
# The rootfs installer processes every Click in this directory, including old
# versions produced by an earlier run of this script.
for click in "$work"/filemanager.ubports_*_arm64.click; do
    [ -f "$click" ] || continue
    version="${click##*/filemanager.ubports_}"
    version="${version%_arm64.click}"
    for previous in "$repo"/clicks/filemanager.ubports_*_arm64.click; do
        [ -f "$previous" ] || continue
        previous_version="${previous##*/filemanager.ubports_}"
        previous_version="${previous_version%_arm64.click}"
        if dpkg --compare-versions "$previous_version" lt "$version"; then
            rm -f -- "$previous"
        fi
    done
done
# A flat repository that apt can pin by its Release file (o=t70pro).
(cd "$repo" && dpkg-scanpackages --multiversion . > Packages 2>/dev/null && gzip -9kf Packages &&
    { printf 'Origin: t70pro\nLabel: t70pro\nSuite: t70pro\nCodename: t70pro\nDate: %s\nSHA256:\n' \
          "$(LC_ALL=C date -u -R)"
      for f in Packages Packages.gz; do printf ' %s %s %s\n' "$(sha256sum "$f" | cut -d' ' -f1)" "$(stat -c %s "$f")" "$f"; done
    } > Release)
ls -l "$repo"
