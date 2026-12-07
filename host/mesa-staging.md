# Stage Mesa for a native Linux ARM64 package

Build on the target distribution or use its ARM64 Linux toolchain and sysroot.
Build-time libraries and the resulting package's runtime dependencies must
match the target distribution's libc and libraries. Use the distribution's
normal build and package dependency resolver.

```sh
meson setup mesa-build /path/to/t70-mesa \
  --prefix=/usr --libdir=lib \
  -Dplatforms=wayland,x11 -Dglx=dri \
  -Degl=enabled -Dglvnd=enabled -Dgbm=enabled \
  -Dgallium-drivers=panfrost,zink -Dvulkan-drivers=panfrost \
  -Dvulkan-icd-dir=/usr/share/mesa-vulkan-panvk-v9/icd.d
meson compile -C mesa-build
host/stage-mesa.py mesa-build mesa-package-root
```

Use the target package's library directory, such as `lib`, `lib64`, or
`lib/aarch64-linux-gnu`. The staging tool runs Meson's normal install for the
completed build, checks its PanVK and EGL vendor manifests and ARM64 libraries
including Gallium, GBM, and any configured X11 DRI libraries, and publishes the
new staging directory. Run it with Python 3.9 or newer. The package should
preserve the install destinations configured in Meson.

The staged tree contains Mesa's own install targets. Package its dependencies
separately if you build any of them as Meson subprojects.

For a target that ships standalone EGL, configure with
`-Degl=enabled -Dglvnd=disabled`. When X11 is unavailable, use
`-Dplatforms=wayland -Dglx=disabled`. The staging tool checks the standalone
EGL and GLES libraries in the chosen library directory. If GLX is enabled,
it also checks the standalone desktop OpenGL library.

Panfrost, Zink and PanVK can be built without an LLVM runtime dependency.
For that build, use `-Dllvm=disabled -Ddraw-use-llvm=false` and provide
`mesa_clc`, `vtn_bindgen2` and `panfrost_compile` from the same Mesa revision
as build-machine tools with `-Dmesa-clc=system -Dprecomp-compiler=system`.
The output still needs the target's libc and shared libraries.

For a package that replaces the distribution's Mesa, preserve the package
split and dependency metadata used by that distribution. For example, Fedora's
Mesa packages own files under `/usr/lib64/dri`, `/usr/lib64/gbm`, and
`/usr/share/drirc.d`. To install the T70 build alongside those packages, use
a private prefix such as `/opt/t70-mesa` and select its manifests as shown below.
Set `--prefix=/opt/t70-mesa --libdir=lib64` and
`-Dvulkan-icd-dir=share/vulkan/icd.d` in the Meson setup command to place the
entire installation under that prefix.
To distribute this tree as an archive, package the `opt` directory from the
staging root and extract it at the same prefix on the target. Build the tree
against the target distribution's libraries before packaging it.

Keep PanVK's Vulkan manifest in the private directory shown above on T70 images
that switch between Panfrost/KMS and the vendor/HWC stack. The system Vulkan
loader searches its usual directories, typically `/usr/share/vulkan/icd.d` for
a native package, when you omit `-Dvulkan-icd-dir`. If using a custom prefix or
manifest directory on the T70, configure the installed PanVK and EGL manifest
paths in `/etc/t70pro/mesa-runtime.conf` with `PANVK_MANIFEST` and
`MESA_EGL_MANIFEST`. The normal Mesa GLVND manifest is
`share/glvnd/egl_vendor.d/50_mesa.json` under the selected prefix. Set
`MESA_LIB_DIR` to the private library directory so the K session and
greeter resolve the Mesa EGL SONAME from that installation.

```ini
MESA_EGL_MANIFEST=/opt/t70-mesa/share/glvnd/egl_vendor.d/50_mesa.json
PANVK_MANIFEST=/opt/t70-mesa/share/vulkan/icd.d/panfrost_icd.aarch64.json
MESA_LIB_DIR=/opt/t70-mesa/lib64
```

For a custom prefix, the package must also make its libraries available to
the target's dynamic linker according to the distribution's conventions.
Use `host/mesa-run` to select an installed private prefix for a single
command. It checks the manifests against the prefix and selects compatible
GLVND or standalone EGL libraries. Other applications keep their existing
loader settings.

```sh
host/mesa-run --prefix /opt/t70-mesa -- vulkaninfo --summary
```

Use `--driver panfrost` or `--driver zink` to select a Gallium driver for
an OpenGL test, and pass the prefix used to build the archive.

### Relocatable application bundle

For an extracted archive or an application bundle with a variable install
path, configure Meson with `-Dvulkan-icd-dir=share/vulkan/icd.d` and the
default `--datadir=share`. Keep any X11 DRI drivers in `<libdir>/dri`. Stage
with `--relocatable` and copy the staged Mesa prefix into the bundle. The launcher
locates PanVK, EGL, GBM and the driver configuration under the moved prefix.

```sh
host/stage-mesa.py mesa-build application-mesa-root --relocatable
```

For example, when the Meson prefix is `/opt/t70-mesa`, copy the contents of
`application-mesa-root/opt/t70-mesa/` into `AppDir/usr/`. If the application
is at `AppDir/usr/bin/my-app`, its `AppRun` can select the bundled Mesa:

```sh
#!/bin/sh
set -eu
appdir=$(dirname -- "$(readlink -f "$0")")
exec "$appdir/usr/bin/mesa-run" -- "$appdir/usr/bin/my-app" "$@"
```

Build against the application's Linux runtime ABI and supply its dependencies,
including a Vulkan loader when the app uses Vulkan or Zink. The app still needs
access to the device's DRM render node.

For strict `core24` applications, see [the ARM64 Snap GPU provider](mesa-snap.md).

### Use a private archive with Nix

On glibc AArch64 Linux, `host/mesa-private.nix` packages the tested
no-LLVM GLVND build with Panfrost, PanVK and Zink. Its input archive
contains `opt/t70-mesa`, with libraries under `lib64` and the PanVK
and GLVND manifests under `share`. The recipe checks the supplied SHA-256,
moves the libraries into the Nix output, and points the manifests and
Zink's Vulkan loader search at the store.

```sh
mesa=$(nix-build host/mesa-private.nix --no-out-link \
  --arg archive /absolute/path/to/t70-mesa-linux-arm64-no-llvm.tar.gz \
  --argstr sha256 2e37a991815f505beca026413a7fc70dacad6a09f2d62dc9afde335784a0a2df)
"$mesa/bin/mesa-run" -- vulkaninfo --summary
```

Use the SHA-256 of your archive. The verified archive in the example
requires `GLIBC_2.43` symbols and was tested with glibc 2.44. The launcher
selects the private drivers for the command and its children.

### Build a Flatpak GL extension

Build and stage in the ARM64 Freedesktop SDK for the branch used by the
application. `flatpak info --show-runtime APP_ID` shows its runtime. Use the
same Freedesktop branch for export, including for applications on a derived
runtime that uses the Freedesktop GL extension point. The extension uses the
runtime's loader, libraries and GL extension directories. See the
[Flatpak extension documentation](https://docs.flatpak.org/en/latest/extension.html)
and the [Freedesktop Mesa layout](https://freedesktop-sdk.gitlab.io/documentation/reference/api-reference/fdsdk/elements/flatpak-images/mesa.html).

The Freedesktop 26.08 example uses the matching Rust SDK extension for
`rustc` and `bindgen`. Make the Mesa source, this checkout and a PyYAML wheel
for the SDK's ARM64 Python accessible in the sandbox. For an offline build,
place any required Meson wrap archives in Mesa's `subprojects/packagecache`.
Prepare the same-revision build tools `mesa_clc`, `vtn_bindgen2` and
`panfrost_compile` described above. They must run in the SDK, with their
shared libraries and any required Clang resource headers available there.

```sh
flatpak install --user flathub org.freedesktop.Sdk//26.08 \
  org.freedesktop.Sdk.Extension.rust-stable//26.08
flatpak run --command=sh --filesystem="$PWD" --cwd="$PWD" org.freedesktop.Sdk//26.08
```

In the SDK shell, enter the packaging checkout. The example places the
build tools in `bin` and their libraries, including libclang for `bindgen`,
in `lib` under the same directory. Use the Clang resource directory that
matches that libclang build. The example uses Clang 21.

```sh
. /usr/lib/sdk/rust-stable/enable.sh
python3 -m pip install --no-index --target "$PWD/.mesa-flatpak-python" /path/to/pyyaml-wheel.whl
export PYTHONPATH="$PWD/.mesa-flatpak-python${PYTHONPATH:+:$PYTHONPATH}"
tools=/path/to/mesa-build-tools
export PATH="$tools/bin:$PATH"
export LD_LIBRARY_PATH="$tools/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
export LIBCLANG_PATH="$tools/lib"
export BINDGEN_EXTRA_CLANG_ARGS="-resource-dir=$tools/lib/clang/21"

meson setup mesa-flatpak-build /path/to/t70-mesa \
  --prefix=/usr/lib/aarch64-linux-gnu/GL/t70 --libdir=lib --datadir=. \
  -Dplatforms=wayland,x11 -Dglx=dri -Degl=enabled -Dglvnd=enabled -Dgbm=enabled \
  -Dgallium-drivers=panfrost,zink -Dvulkan-drivers=panfrost \
  -Dvulkan-icd-dir=vulkan/icd.d -Dvulkan-manifest-per-architecture=true \
  -Ddisplay-info=disabled -Dllvm=disabled -Ddraw-use-llvm=false \
  -Dmesa-clc=system -Dprecomp-compiler=system
meson compile -C mesa-flatpak-build
python3 host/stage-mesa.py mesa-flatpak-build mesa-flatpak-root
```

On the host, export the staged tree and install a local bundle for testing.

```sh
python3 host/mesa-flatpak.py mesa-flatpak-root mesa-flatpak-repo 26.08
flatpak build-bundle --runtime mesa-flatpak-repo t70-mesa-26.08.flatpak \
  org.freedesktop.Platform.GL.t70 26.08
flatpak install --user --bundle t70-mesa-26.08.flatpak
```

In KMS mode with the Panfrost kernel driver active, select the extension for
an application with `FLATPAK_GL_DRIVERS=t70`. Give the application access to
the DRM render node. Select the extension's exact Vulkan manifest to avoid
including drivers from other Vulkan search paths. PanVK on Mali-G57 also
requires the opt-in Vulkan switch.

```sh
gl=/usr/lib/aarch64-linux-gnu/GL/t70
FLATPAK_GL_DRIVERS=t70 flatpak run --device=dri \
  --env=VK_DRIVER_FILES="$gl/vulkan/icd.d/panfrost_icd.aarch64.json" \
  --env=PAN_I_WANT_A_BROKEN_VULKAN_DRIVER=1 org.freedesktop.Platform.VulkanInfo --summary
```

Use a VulkanInfo build on the matching runtime branch and verify that the
device is Mali-G57 and the driver is PanVK. For OpenGL, check the Mali
renderer using a matching build of `org.freedesktop.Platform.GlxInfo -B`.

The T70 Flatpak package built by `host/build-debs.sh … flatpak` selects an
installed, compatible ARM64 `GL.t70` extension when an app starts in K mode
with an active Panfrost render node. The app's existing DRI permission is
required. The selector respects explicit GL or Vulkan overrides and falls back
to the normal runtime drivers when the extension is unavailable for that
runtime branch. The same launch path serves the `flatpak run` command and
GNOME Software's Open button. `FLATPAK_GL_DRIVERS=t70` also keeps the local
extension selected during `flatpak uninstall --unused`.

### Verify an installed native package

After installing the native package over a compatible Panfrost-enabled kernel,
check EGL/GBM with the T70's `gpu-panfrost-test` and check Vulkan using
`kms-vulkan run vulkaninfo --summary` in KMS mode. Verify the renderer reports
Mali hardware on the target. Sandboxed applications also need access to the
render node and compatible Mesa libraries in their own runtime.

The Debian, Arch ARM, Alpine, and Fedora recipes install `t70-mesa-run`.
Invoke `t70-mesa-run -- COMMAND` to select the packaged driver for that
command. Use `--driver panfrost` or `--driver zink` to select a Gallium driver.

### Build a Debian or Ubuntu ARM64 package

Use `dpkg-dev` and `binutils` in the target distribution with Mesa's runtime
dependency packages installed. Build the Mesa archive for that distribution
under `/opt/t70-mesa` with GLVND EGL, GBM and PanVK. The recipe reads the
archive's ARM64 ELF dependencies and resolves them against the target's
package metadata. It also declares the GLVND and Vulkan loaders opened at
runtime, with GLX included when installed in the archive.

```sh
mkdir -p out
host/build-deb-package.sh \
  /path/to/t70-mesa-linux-arm64.tar.gz \
  2e37a991815f505beca026413a7fc70dacad6a09f2d62dc9afde335784a0a2df \
  27.0.0~git20261206.98d14f2b4bd4-1~ubuntu26.04.1 out
sudo apt install ./out/t70-mesa-private_27.0.0~git20261206.98d14f2b4bd4-1~ubuntu26.04.1_arm64.deb
t70-mesa-run -- vulkaninfo --summary
```

Use the SHA-256 and version of your archive. The example ABI was tested on
Ubuntu 26.04 ARM64. Rebuild the archive for older releases or distributions
with different runtime libraries.

### Build an Arch ARM package

Build the native package on an Arch Linux ARM64 machine with the distribution's
normal `makepkg` tool and dependencies. The recipe installs under
`/opt/t70-mesa`, preserving Arch's system Mesa files. Pass the archive made
from the target's Meson staging tree, its SHA-256, a package version, and an
existing output directory. Pass a final release number when rebuilding the
same Mesa version with packaging changes. The default is `1`.

```sh
mkdir -p out
host/build-arch-package.sh \
  /path/to/t70-mesa-linux-arm64.tar.gz \
  2e37a991815f505beca026413a7fc70dacad6a09f2d62dc9afde335784a0a2df \
  27.0.0.r20261206.g98d14f2b4bd4 out 2
sudo pacman -U out/t70-mesa-private-27.0.0.r20261206.g98d14f2b4bd4-2-aarch64.pkg.tar.zst
t70-mesa-run -- vulkaninfo --summary
```

Use the SHA-256 and Mesa revision of the archive you built. The Arch recipe
declares its runtime dependencies so pacman resolves them on the target
distribution.

### Build an Alpine APK

Build the Mesa archive against Alpine ARM64's musl libraries with standalone
EGL and the private prefix `/opt/t70-mesa-alpine`. On Alpine ARM64 with
`apk-tools` 3 and `pax-utils`, run the recipe as root inside the build
environment so the package records root ownership for the installed files.

```sh
mkdir -p out
host/build-alpine-package.sh \
  /path/to/t70-mesa-linux-arm64-musl.tar.gz \
  9fa0444c02d5bdde8bcee28d1c3f76bbdfaae056f062201f154e0d2e3f60535f \
  27.0.0_pre20261206-r0 out
apk add --allow-untrusted out/t70-mesa-alpine-27.0.0_pre20261206-r0.apk
t70-mesa-run -- vulkaninfo --summary
```

Use the SHA-256 and version of the archive you built. The recipe derives APK
dependencies from the staged ARM64 musl libraries and includes the Vulkan
loader used by Zink. The example installs an unsigned local test package.
For distribution, sign the APK and use the target's normal trust settings.

### Build a Fedora ARM64 RPM

Build the native package on Fedora ARM64 with rpmbuild installed. Use a
Mesa archive built against Fedora's runtime libraries and staged at
/opt/t70-mesa. The RPM installs the private tree there and records the
Fedora GLVND and Vulkan loader dependencies, preserving Fedora's system
Mesa packages. Pass a final release number when rebuilding the same Mesa
version with packaging changes. The default is `1`, with the distribution's
suffix applied by rpmbuild.

~~~sh
archive=t70-mesa-linux-arm64-fedora.tar.gz
tar -C mesa-package-root -czf "$archive" opt/t70-mesa
sha256=$(sha256sum "$archive" | cut -d ' ' -f 1)
version=27.0.0~git20261206.98d14f2b4bd4
mkdir -p out
host/build-rpm-package.sh \
  "$archive" "$sha256" "$version" out 2
sudo dnf install "out/t70-mesa-private-$version-2.fc44.aarch64.rpm"
t70-mesa-run -- vulkaninfo --summary
~~~

Use the SHA-256 and version of your archive. RPM derives additional shared
library dependencies from the packaged ELF files.

Run the staging fixture tests with `python3 host/tests/test_stage_mesa.py`
the private loader tests with `sh host/tests/test_mesa_run.sh`, and the
session selection tests with `sh tests/mesa-runtime-test.sh`.
