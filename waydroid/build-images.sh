#!/usr/bin/env bash
# Waydroid images for an Android 16 (HALIUM_16) host, from the Halium 16 tree
# (LineageOS 23.2): Waydroid's own lineage-23.2 manifests and patches at
# android_vendor_waydroid 3258696f1c06ad9d304220ad977f6f4331d65cfa, the Halium patches taken off for the build.
#   waydroid/build-images.sh sync|build|restore
# T70_WAYDROID_GAPPS=1 (for build) adds Google apps: ANDROID_USE_GAPPS=true,
# which the device tree turns into vendor/gapps/arm64/arm64-vendor.mk. Waydroid's
# own manifest already brings vendor/gapps (WayDroid-ATV/android_vendor_gapps,
# branch baklava, MindTheGapps' layout), as for Waydroid's GAPPS images. Its OTA
# channel type is then GAPPS instead of VANILLA.
# The tree is T70_HALIUM_TREE (default ~/halium-16) with the arm64 host port
# (native builds on an arm64 host, Rosetta-free); the build log of Waydroid's
# patch step and the tree's pinned manifest from before the first sync are
# kept in T70_WAYDROID_STATE (default ~). The images end up in
# out/target/product/waydroid_arm64_only (system.img, vendor.img).
#
# Patches this applies on top of Waydroid's (waydroid/patches):
#   system-core-0020-ashmem-memfd-eperm.patch
#                  Waydroid's system/core 0020 rebased on the Halium tree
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
#   vendor-extra-hostaidls-widevine.patch
#                  routes android.hardware.drm.IDrmFactory/widevine to the
#                  host (the T70's Widevine HAL and TEE); Waydroid declares it
#                  in its generated VINTF fragment (waydroid-packaging 0016)
#   frameworks-av-waydroid-widevine-l3.patch
#                  MediaDrm asks Widevine for level 3: level 1 decrypts into
#                  protected buffers that the container's GPU composition can
#                  only show as black (persist.waydroid.widevine_l1 keeps L1)
set -euo pipefail
patches="$(cd -- "$(dirname -- "$0")" && pwd)/patches"
tree="${T70_HALIUM_TREE:-$HOME/halium-16}"
state="${T70_WAYDROID_STATE:-$HOME}"
wd_rev=3258696f1c06ad9d304220ad977f6f4331d65cfa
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
# The arm64 host port (native builds on this arm64 host) is uncommitted work
# in a few projects: set it aside (git stash "t70-arm64-host") while their
# commits change, and put it back after.
stash_host() {
    repo forall -c 'if [ -n "$(git status --porcelain --untracked-files=no)" ]; then git stash push -q -m t70-arm64-host && echo "stashed $REPO_PATH"; fi' || true
}
unstash_host() {
    repo forall -c 'if git stash list | grep -q t70-arm64-host; then git stash pop -q && echo "restored $REPO_PATH"; fi' || true
}
cd "$tree"
case "${1:?sync, build or restore}" in
sync)
    [ -f "$state/halium16-pinned.xml" ] || repo manifest -r -o "$state/halium16-pinned.xml"
    tmp=$(mktemp -d)
    for f in 00-remotes.xml 01-removes.xml 02-waydroid.xml; do curl -fsSL "$raw/$f" -o "$tmp/$f"; done
    # The Halium manifest has no TvSettings to remove; pin vendor/extra to wd_rev.
    python3 - "$tmp" "$lm" "$wd_rev" <<'PY'
import sys, re
from pathlib import Path
d, out, rev = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
body = []
for f in ("00-remotes.xml", "01-removes.xml", "02-waydroid.xml"):
    t = (d / f).read_text()
    t = re.sub(r"<\?xml[^>]*\?>", "", t).replace("<manifest>", "").replace("</manifest>", "")
    t = re.sub(r"\s*<remove-project name=\"LineageOS/android_packages_apps_TvSettings\" />", "", t)
    # The Halium manifest has its own "gitlab" remote; Waydroid's projects use only "ghub".
    t = re.sub(r"\s*<remote name=\"gitlab\"[^>]*/>", "", t)
    body.append(t.strip())
x = "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n<manifest>\n" + "\n".join(body) + "\n</manifest>\n"
x = x.replace('name="waydroid/android_vendor_waydroid" remote="ghub" clone-depth="1" revision="refs/heads/dev/lineage-23.2"',
              'name="waydroid/android_vendor_waydroid" remote="ghub" revision="' + rev + '"')
out.write_text(x)
PY
    rm -rf "$tmp"
    # Halium comments out the apps, providers, services and tests it does not
    # need (131 projects in default.xml); a Waydroid image is a whole Android
    # system, so the non-test ones come back, shallow (clone-depth 1).
    python3 - .repo/manifests/default.xml "$extra" "$lm" <<'PY2'
import re, sys
t = open(sys.argv[1]).read()
# Not the ones Waydroid's manifest takes out (it puts its own in their place)
# nor the ones it adds itself (TvSettings).
wd = open(sys.argv[3]).read()
removed = set(re.findall(r'<remove-project name="([^"]+)"', wd))
own_paths = set(re.findall(r'<project [^>]*?path="([^"]+)"', wd))
removed |= set(re.findall(r'<project [^>]*?name="([^"]+)"', wd))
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
    repo sync -c -j8 --force-sync --no-tags --no-clone-bundle $paths
    ;;
build)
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
        git -C system/core am -q "$patches"/system-core-0020-ashmem-memfd-eperm.patch
        grep -v "$p0020" "$state/waydroid16-patches.log" > "$state/waydroid16-patches.log.new" && mv "$state/waydroid16-patches.log.new" "$state/waydroid16-patches.log"
        echo "system/core 0020: applied the rebased patch"
    fi
    # Cronet's libc++ says glibc for every target; the host tools it builds
    # need musl on this arm64 host (Soong's ANDROID_HOST_MUSL).
    git -C external/cronet am -q "$patches"/external-cronet-libcxx-musl-host.patch
    # fmt's format.h uses malloc and free without <cstdlib>, which clang 22's
    # libc++ no longer pulls in (tools/rootcanal failed). Upstream includes it.
    grep -q "<cstdlib>" external/fmtlib/include/fmt/format.h \
        || git -C external/fmtlib am -q "$patches"/external-fmtlib-cstdlib.patch
    # reference-ril sends an uninitialized AT command pointer for a request
    # its switch does not know; clang 22 makes that an error.
    grep -q "char\* atCommand = NULL;" hardware/ril/reference-ril/reference-ril.c \
        || git -C hardware/ril am -q "$patches"/hardware-ril-reference-ril-uninit.patch
    # Rotation: Waydroid takes its window as it stands for the natural
    # orientation, while the T70's camera HAL and sensors report against the
    # device's (portrait). The host session sets persist.waydroid.display_rotation
    # and sensor_rotation from Lomiri's shell angle (waydroid-packaging 0013);
    # cameraserver reports SENSOR_ORIENTATION and SensorService turns the motion
    # sensor axes against the window. Without those properties nothing changes.
    git -C frameworks/av am -q "$patches"/frameworks-av-waydroid-sensor-orientation.patch
    git -C frameworks/native am -q "$patches"/frameworks-native-waydroid-sensor-axes.patch
    # Widevine: the host's HAL (TrustKernel TEE, the device's keybox) through
    # the host binder, at level 3 so that apps decrypt into buffers the
    # container can show. vendor/extra is not reset by the sync above.
    git -C frameworks/av am -q "$patches"/frameworks-av-waydroid-widevine-l3.patch
    grep -q "IDrmFactory/widevine" vendor/extra/hostaidls.conf \
        || git -C vendor/extra am -q "$patches"/vendor-extra-hostaidls-widevine.patch
    # repo sync -d also took the arm64 host port's commits off the projects
    # Waydroid patches too (prebuilts/build-tools: bison, flex, m4 on arm64).
    # Put back each one that is missing.
    hp=device/teclast/t70pro/host/patches
    for patch in $(cd "$hp" && find . -name '*.patch' | sed 's|^\./||' | sort); do
        proj=${patch%/*}
        subj=$(sed -n 's/^Subject: \[PATCH[^]]*\] //p' "$hp/$patch" | head -1)
        if ! git -C "$proj" log --format=%s -100 | grep -qF "$subj"; then
            git -C "$proj" am -q "$tree/$hp/$patch"
            echo "$proj: host patch back on"
        fi
    done
    trap - EXIT
    unstash_host
    if grep -qE '^\s+Conflicts\s+\S+\.patch' "$state/waydroid16-patches.log"; then
        echo "Waydroid patches conflict:"; grep -E '^\s+Conflicts\s+\S+\.patch' "$state/waydroid16-patches.log"; exit 1
    fi
    # envsetup.sh again, now with the arm64 host port back in build/make: the
    # functions read before (for apply-waydroid-patches) run the x86 tools.
    set +u
    source build/envsetup.sh > /dev/null
    if [ "$(uname -m)" = aarch64 ]; then
        export LLVM_PREBUILTS_VERSION=clang-r584948b LLVM_RELEASE_VERSION=22 \
            LLVM_BINDGEN_PREBUILTS_VERSION=clang-r584948b SKIP_ABI_CHECKS=true \
            THINLTO_USE_MLGO=false ALLOW_MISSING_DEPENDENCIES=true
    fi
    # Halium vendor: the host's EGL and gralloc, no Mesa.
    export TARGET_USE_MESA=false
    if [ "$gapps" = 1 ]; then
        [ -f vendor/gapps/arm64/arm64-vendor.mk ] || { echo "vendor/gapps missing: run sync first"; exit 1; }
        export ANDROID_USE_GAPPS=true
    else
        unset ANDROID_USE_GAPPS
    fi
    lunch lineage_$product-bp4a-userdebug
    set -u
    # -k: go on past a failure, so one run shows every target that still
    # fails with the arm64 host's clang 22.
    m -k systemimage vendorimage
    ls -l out/target/product/$product/system.img out/target/product/$product/vendor.img
    ;;
restore)
    # Back to the tree as pinned before the first sync: repo manifest -r
    # recorded each project's commit, the Halium patches included.
    rm -f "$lm" "$extra" "$lineage_extra"
    stash_host
    # Put the arm64 host port back even if a sync fails.
    trap 'rm -f .repo/manifests/t70-halium16-pinned.xml; unstash_host' EXIT
    switch_paths
    cp "$state/halium16-pinned.xml" .repo/manifests/t70-halium16-pinned.xml
    # The Halium projects at the replaced paths were never fetched into this
    # checkout's .repo/projects (switch_paths removed them): fetch those
    # first, the rest checks out from what is here.
    repo sync -n -j8 -m t70-halium16-pinned.xml $replaced
    repo sync -d -l -m t70-halium16-pinned.xml
    ;;
esac
