# Use T70 Mesa from a core24 Snap

Build the local `gpu-2404` content provider on Ubuntu 24.04 ARM64 with
Python 3.12, `dpkg-deb`, and `snap pack`. Use signed Ubuntu Noble APT sources
with `main` and `universe` enabled. The recipe downloads the ARM64 runtime
libraries and stages them inside the provider. It uses Noble's
`libdisplay-info.so.1`, GCC 14.2 `libstdc++.so.6`, GLVND, libdrm, and the
Vulkan loader. The `core24` base supplies glibc 2.39. Use a Mesa archive
built against Noble's libraries. The verified archive requires glibc
symbols through `GLIBC_2.38`.

Apps also use the content provider's X11, Wayland, VA-API, VDPAU and XML
libraries. The recipe stages these client libraries and checks their SONAMEs
before packing. Core 24 keeps Noble's `libxml2.so.2` and ICU 74. Core 26 uses
Resolute's `libxml2.so.16`.

Use [Mesa staging](mesa-staging.md) with `--prefix=/opt/t70-mesa`,
`--libdir=lib64`, `-Dvulkan-icd-dir=share/vulkan/icd.d`, and
`-Dvulkan-manifest-per-architecture=true`. Keep GLVND, X11 DRI, Wayland,
GBM, Panfrost, Zink, and PanVK enabled. Package the staged `opt/t70-mesa`
tree as a gzip archive, or supply an existing Noble archive with that
layout. The recipe checks the archive SHA-256, makes the PanVK manifest
relocatable, and uses `mesa-run` to select the driver's libraries from the
content mount.

```sh
mkdir -p out
python3 host/mesa-snap.py /path/to/t70-mesa-linux-arm64-ubuntu2404-glibc239.tar.gz out \
  --sha256 27bd452e82e2cc86412a659e624f149cbb3ec96fc143e83a026c5e8708b75cde \
  --version 27.0.0-a8c5e72c7e6
```

Use the SHA-256 and revision for your own input when they differ from this
example. The command creates a local test snap in `out`.

## Connect a strict consumer

For a consumer that uses the Snapcraft GPU extension on `core24`, keep its
`gpu-2404` launcher. A consumer with its own launcher can declare the
following in `snapcraft.yaml`. Package the Canonical consumer wrapper at
`bin/gpu-2404-wrapper` with executable permissions. Add the `x11` or
`wayland` plug if your application uses that display protocol.
[Snapcraft GPU extension](https://ubuntu.com/docs/snapcraft/9/reference/extensions/gpu-extension/) ·
[Canonical command-chain wrapper](https://github.com/canonical/gpu-snap/blob/main/bin/gpu-2404-wrapper)

```yaml
base: core24
confinement: strict
plugs:
  gpu-2404:
    interface: content
    target: $SNAP/gpu-2404
layout:
  /usr/share/X11/XErrorDB:
    symlink: $SNAP/gpu-2404/X11/XErrorDB
apps:
  my-app:
    command: bin/my-app
    command-chain: [bin/gpu-2404-wrapper]
    plugs: [gpu-2404, opengl]
```

Install `core24` if needed, then install the local provider and connect the
consumer. If `snap connections my-app` shows an existing `gpu-2404` provider,
disconnect that connection first. `--dangerous` accepts the unsigned local
file while retaining strict confinement. [Snap install modes](https://snapcraft.io/docs/explanation/snap-development/install-modes/)

```sh
sudo snap install core24
sudo snap install --dangerous out/t70-gpu-provider_27.0.0-a8c5e72c7e6_arm64.snap
sudo snap connect my-app:gpu-2404 t70-gpu-provider:gpu-2404
snap connections my-app
```

On the T70 Ubuntu Touch image, the per-app connector can check the installed
consumer and show the `gpu-2404` connection before applying it in K mode.
Use `--replace` with the exact current slot when switching providers. It
requires the consumer's existing OpenGL connection and keeps that interface
untouched. Normal app startup then uses the connected provider.

```sh
/usr/libexec/t70pro/snap-gpu-connect my-app --replace mesa-2404:gpu-2404
sudo /usr/libexec/t70pro/snap-gpu-connect my-app --replace mesa-2404:gpu-2404 --apply
```

The proof ran in an Ubuntu 24.04 ARM64 QEMU guest with `core24` revision
2308, snapd 2.78, an enforcing AppArmor profile, seccomp filtering, and a
read-only `gpu-2404` content mount. With a test-only Mali-G57 DRM shim in
the consumer, Panfrost and Zink passed desktop GL and GLES FBO smoke tests,
PanVK reported Vulkan 1.4.368, and GBM passed allocation and emulated PRIME
sharing. A disconnected consumer refused to start and reconnecting
restored the results. A physical render node, compositor presentation, and
GPU execution require separate hardware validation.

## Core 26 consumers

Use an Ubuntu 26.04 ARM64 builder and a Mesa archive linked against the matching
Ubuntu 26.04 runtime. Add `--base core26` to the build command. The resulting
`t70-gpu-provider-2604` provides the `gpu-2604` content slot. Apps such as the
Core 26 Firefox Snap already declare this plug and their launchers use the
provider at `$SNAP/gpu-2604/mesa-2604/usr`.

Select the Core 26 interface explicitly when previewing or applying a connection.
Use the exact slot shown by `snap connections firefox` for `--replace`.

```sh
/usr/libexec/t70pro/snap-gpu-connect firefox --base core26 --replace mesa-2604:gpu-2604
sudo /usr/libexec/t70pro/snap-gpu-connect firefox --base core26 --replace mesa-2604:gpu-2604 --apply
```

The ARM64 provider was tested with a simulated Mali-G57 render node using the
relocated EGL and Vulkan command chain. A Store installation requires the
Store's revision assertion for the provider build.
