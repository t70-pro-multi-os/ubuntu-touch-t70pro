# SPDX-License-Identifier: GPL-3.0-or-later
#
# Where the build keeps everything that is not source; ./build.sh, the host
# scripts and the tests source this file. The checkout holds source only:
# nothing a build fetches, prepares or makes is written into it. Each place
# follows its variable when that is set; the defaults are the builder's
# layout (~/src for checkouts, ~/work for build environments, ~/out for
# outputs):
#   T70_WORK             build environments                       ~/work
#   T70_KLEAF            the Kleaf workspace (repo + Bazel)       ~/work/kleaf
#   T70_KLEAF_DIST       its dist dir, the kernel ./build.sh takes
#   T70_UT_WORK          this port's other build environments    ~/work/t70pro-ut
#   T70_DEVICE_WORK      ./build.sh's build tree and the build tools'
#                        work dir                                 <T70_UT_WORK>/device
#   T70_TOOLCHAINS       clang r536225 with its build tree, Rust 1.82.0
#                                                                 <T70_UT_WORK>/toolchains
#   T70_DEBS_CHROOT      host/build-debs.sh's chroot              <T70_UT_WORK>/debs-chroot
#   T70_ROOTFS_WORK      host/build-rootfs.sh's rootfs-builder-debos
#                                                                 <T70_UT_WORK>/rootfs-builder-debos
#   T70_PRIVATE_SOURCES  the private sources' mirror              <T70_UT_WORK>/private-sources
#   T70_BUILD_TOOLS_DIR  halium-generic-adaptation-build-tools checkout
#                                                     ~/src/halium-generic-adaptation-build-tools
#   T70_HALIUM_TREE      the Halium 16 tree                       ~/work/halium-16
#   T70_OUT              boot images, device tarball, system image,
#                        vbmeta, userdata, update.zip             ~/out/t70pro-ut
#   T70_DEBS_OUT         the package repository                   ~/out/t70pro-debs
#   T70_ROOTFS_OUT       the rootfs tarball                       ~/out/t70pro-rootfs
#   T70_HALIUM_OUT       the Halium GSI tarball and recovery ramdisk
#                                                                 ~/out/t70pro-halium
: "${T70_WORK:=$HOME/work}"
: "${T70_KLEAF:=$T70_WORK/kleaf}"
: "${T70_KLEAF_DIST:=$T70_KLEAF/out/mgk_64_k612/dist}"
: "${T70_UT_WORK:=$T70_WORK/t70pro-ut}"
: "${T70_DEVICE_WORK:=$T70_UT_WORK/device}"
: "${T70_TOOLCHAINS:=$T70_UT_WORK/toolchains}"
: "${T70_DEBS_CHROOT:=$T70_UT_WORK/debs-chroot}"
: "${T70_ROOTFS_WORK:=$T70_UT_WORK/rootfs-builder-debos}"
: "${T70_PRIVATE_SOURCES:=$T70_UT_WORK/private-sources}"
: "${T70_BUILD_TOOLS_DIR:=$HOME/src/halium-generic-adaptation-build-tools}"
: "${T70_HALIUM_TREE:=$T70_WORK/halium-16}"
: "${T70_OUT:=$HOME/out/t70pro-ut}"
: "${T70_DEBS_OUT:=$HOME/out/t70pro-debs}"
: "${T70_ROOTFS_OUT:=$HOME/out/t70pro-rootfs}"
: "${T70_HALIUM_OUT:=$HOME/out/t70pro-halium}"
