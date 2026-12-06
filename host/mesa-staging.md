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

After installing the native package over a compatible Panfrost-enabled kernel,
check EGL/GBM with the T70's `gpu-panfrost-test` and check Vulkan using
`kms-vulkan run vulkaninfo --summary` in KMS mode. Verify the renderer reports
Mali hardware on the target. Sandboxed applications also need access to the
render node and compatible Mesa libraries in their own runtime.

Run the staging fixture tests with `python3 host/tests/test_stage_mesa.py`
the private loader tests with `sh host/tests/test_mesa_run.sh`, and the
session selection tests with `sh tests/mesa-runtime-test.sh`.
