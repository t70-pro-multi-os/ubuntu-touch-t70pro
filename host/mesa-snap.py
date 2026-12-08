#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Build an opt-in ARM64 Mesa content snap for core24 or core26."""

import argparse
import hashlib
import json
from pathlib import Path
import platform
import re
import runpy
import shutil
import subprocess
import sys
import tarfile
import tempfile


HOST = Path(__file__).resolve().parent
NAME = "t70-gpu-provider"
BASES = {
    "core24": ("24.04", NAME, "gpu-2404"),
    "core26": ("26.04", f"{NAME}-2604", "gpu-2604"),
}
PREFIX = Path("/opt/t70-mesa")
LIBDIR = PREFIX / "lib64"
VULKAN = PREFIX / "share/vulkan/icd.d/panfrost_icd.aarch64.json"
EGL = PREFIX / "share/glvnd/egl_vendor.d/50_mesa.json"
CORE26_PREFIX = Path("mesa-2604/usr")
ARM64_LIBDIR = Path("lib/aarch64-linux-gnu")
COMMON_RUNTIME_PACKAGES = (
    "libbsd0", "libdrm-common", "libdrm2", "libegl1", "libexpat1",
    "libffi8", "libgcc-s1", "libgl1", "libgles2", "libglvnd0", "libglx0", "libmd0",
    "libsensors5", "libstdc++6", "libudev1", "libva2", "libva-drm2", "libva-wayland2",
    "libva-x11-2", "libvdpau1", "libvulkan1", "libwayland-client0", "libwayland-cursor0",
    "libwayland-egl1", "libwayland-server0", "libx11-6", "libx11-data", "libx11-xcb1", "libxau6",
    "libxcb1", "libxcb-dri2-0", "libxcb-dri3-0", "libxcb-glx0", "libxcb-present0", "libxcb-randr0",
    "libxcb-shm0", "libxcb-sync1", "libxcb-xfixes0", "libxdamage1", "libxdmcp6", "libxext6",
    "libxfixes3", "libxshmfence1", "libxxf86vm1", "libzstd1", "zlib1g",
)
RUNTIME_PACKAGES = {
    "core24": (*COMMON_RUNTIME_PACKAGES, "libdisplay-info1", "libglapi-mesa", "libicu74", "liblzma5", "libxml2"),
    "core26": (*COMMON_RUNTIME_PACKAGES, "libdisplay-info3", "libxml2-16"),
}
# The stock graphics content supplies these to linked apps independently of
# the Mesa driver's own DT_NEEDED entries. Keep the base's real SONAMEs.
COMMON_CLIENT_SONAMES = (
    "libXdamage.so.1", "libXfixes.so.3", "libsensors.so.5", "libva.so.2", "libva-drm.so.2",
    "libva-wayland.so.2", "libva-x11.so.2", "libvdpau.so.1", "libwayland-cursor.so.0", "libxcb-dri2.so.0",
)
CLIENT_SONAMES = {
    "core24": (*COMMON_CLIENT_SONAMES, "libglapi.so.0", "libicudata.so.74", "libicui18n.so.74",
               "libicuuc.so.74", "liblzma.so.5", "libxml2.so.2"),
    "core26": (*COMMON_CLIENT_SONAMES, "libxml2.so.16"),
}

WRAPPER = """#!/bin/sh
set -eu
provider=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd -P)
export DRIRC_CONFIGDIR="$provider/drirc.d"
export XLOCALEDIR="$provider/X11/locale"
exec "$provider/bin/mesa-run" --prefix "$provider/t70-mesa" -- "$@"
"""
CORE26_WRAPPER = """#!/bin/sh
set -eu
provider=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd -P)
prefix="$provider/mesa-2604/usr"
export XLOCALEDIR="$prefix/share/X11/locale"
export XDG_DATA_DIRS="$prefix/share:${XDG_DATA_DIRS:-/usr/local/share:/usr/share}"
exec "$provider/bin/mesa-run" --prefix "$prefix" -- "$@"
"""


def stage_provider(archive, provider, work, sha256, version, base="core24"):
    with archive.open("rb") as source:
        if hashlib.file_digest(source, "sha256").hexdigest() != sha256.lower():
            raise ValueError("Mesa archive SHA-256 does not match")
        source.seek(0)
        with tarfile.open(fileobj=source, mode="r:gz") as bundle:
            bundle.extractall(work / "mesa", filter="data")

    mesa = work / "mesa"
    stage_mesa = runpy.run_path(str(HOST / "stage-mesa.py"))
    libraries = [LIBDIR / name for name in (
        "libGLX_mesa.so.0", "libgbm.so.1", "dri/panfrost_dri.so", "dri/zink_dri.so",
        "gbm/dri_gbm.so",
    )]
    stage_mesa["check_stage"](mesa, LIBDIR, VULKAN, EGL, libraries)

    _, name, interface = BASES[base]
    if base == "core26":
        prefix = provider / CORE26_PREFIX
        libdir = prefix / ARM64_LIBDIR
        wrapper_text = CORE26_WRAPPER
        slots = "$SNAP/bin, $SNAP/mesa-2604"
    else:
        prefix = provider / PREFIX.name
        libdir = prefix / LIBDIR.name
        wrapper_text = WRAPPER
        slots = "$SNAP/bin, $SNAP/t70-mesa, $SNAP/drirc.d, $SNAP/libdrm, $SNAP/X11"
    libdir.parent.mkdir(parents=True)
    source = mesa / PREFIX.relative_to("/")
    shutil.move(source / "lib64", libdir)
    shutil.move(source / "share", prefix)
    manifest = prefix / VULKAN.relative_to(PREFIX)
    document = json.loads(manifest.read_text(encoding="utf-8"))
    # The provider is mounted at a different path in each consumer revision.
    document["ICD"]["library_path"] = "libvulkan_panfrost.so"
    manifest.write_text(json.dumps(document, indent=4) + "\n", encoding="utf-8")
    if base == "core26":
        # Moving lib64 to the Core 26 multiarch directory also relocates EGL.
        stage_mesa["rewrite_manifest"](prefix / EGL.relative_to(PREFIX), "libEGL_mesa.so.0")

    for shim in libdir.glob("*drm_shim*.so*"):
        shim.unlink()
    shutil.rmtree(libdir / "pkgconfig", ignore_errors=True)
    if base == "core24":
        shutil.copytree(prefix / "share/drirc.d", provider / "drirc.d")
    bin_dir = provider / "bin"
    bin_dir.mkdir()
    shutil.copy2(HOST / "mesa-run", bin_dir)
    wrapper = bin_dir / f"{interface}-provider-wrapper"
    wrapper.write_text(wrapper_text, encoding="utf-8")
    wrapper.chmod(0o755)

    meta = provider / "meta"
    meta.mkdir()
    (meta / "snap.yaml").write_text(f"""name: {name}
version: '{version}'
summary: T70 Mesa GPU provider for {base}
description: Panfrost, PanVK and Zink for local ARM64 {base} consumers.
base: {base}
architectures: [arm64]
grade: devel
confinement: strict
slots:
  {interface}:
    interface: content
    source:
      read: [{slots}]
""", encoding="utf-8")
    return libdir


def stage_runtime(provider, libdir, work, base="core24"):
    downloads = work / "debs"
    downloads.mkdir()
    subprocess.run(["apt-get", "download", *RUNTIME_PACKAGES[base]], cwd=downloads, check=True)
    closure = work / "runtime"
    for package in sorted(downloads.glob("*.deb")):
        subprocess.run(["dpkg-deb", "--extract", str(package), str(closure)], check=True)

    for directory in ("usr/lib/aarch64-linux-gnu", "lib/aarch64-linux-gnu"):
        for library in (closure / directory).glob("lib*.so*"):
            target = libdir / library.name
            if target.exists() or target.is_symlink():
                raise ValueError(f"runtime library conflicts with staged Mesa: {library.name}")
            shutil.copy2(library, target, follow_symlinks=False)
    share = provider / CORE26_PREFIX / "share" if base == "core26" else provider
    for directory in ("libdrm", "X11"):
        shutil.copytree(closure / "usr/share" / directory, share / directory)
    for link in provider.rglob("*"):
        if link.is_symlink() and (not link.exists() or not link.resolve().is_relative_to(provider)):
            raise ValueError(f"invalid provider symlink: {link.relative_to(provider)}")
    check_client_runtime(libdir, base)


def check_client_runtime(libdir, base):
    missing = [library for library in CLIENT_SONAMES[base] if not (libdir / library).is_file()]
    if missing:
        raise ValueError(f"missing {base} client runtime libraries: {', '.join(missing)}")


def build_provider(archive, output, sha256, version, base="core24"):
    release, name, _ = BASES[base]
    if (platform.system(), platform.machine()) != ("Linux", "aarch64") or (
        platform.freedesktop_os_release().get("ID"),
        platform.freedesktop_os_release().get("VERSION_ID"),
    ) != ("ubuntu", release):
        raise ValueError(f"build the {base} provider on Ubuntu {release} ARM64 using matching APT sources")
    if not re.fullmatch(r"[0-9a-fA-F]{64}", sha256):
        raise ValueError("--sha256 must be a 64-digit hexadecimal SHA-256")
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9.+~-]{0,31}", version):
        raise ValueError("provide a Snap version of up to 32 ASCII characters")
    filename = f"{name}_{version}_arm64.snap"
    destination = output / filename
    if destination.exists() or destination.is_symlink():
        raise ValueError(f"output already exists: {destination}")
    with tempfile.TemporaryDirectory(prefix=".mesa-snap-", dir=output) as temporary:
        work = Path(temporary)
        provider = work / "provider"
        libdir = stage_provider(archive, provider, work, sha256, version, base)
        stage_runtime(provider, libdir, work, base)
        subprocess.run(["snap", "pack", str(provider), str(work)], check=True)
        destination.hardlink_to(work / filename)
    return destination


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path, help="matching Ubuntu ARM64 Mesa archive containing opt/t70-mesa")
    parser.add_argument("output_dir", type=Path, help="existing directory for the local .snap")
    parser.add_argument("--sha256", required=True, help="SHA-256 of the Mesa archive")
    parser.add_argument("--version", required=True, help="Snap version, preferably including the Mesa revision")
    parser.add_argument("--base", choices=BASES, default="core24",
                        help="Snap base and graphics content interface (default: core24)")
    args = parser.parse_args()
    try:
        destination = build_provider(
            args.archive.resolve(), args.output_dir.resolve(), args.sha256, args.version, args.base,
        )
    except (KeyError, OSError, TypeError, ValueError, tarfile.TarError,
            subprocess.CalledProcessError) as error:
        sys.exit(f"mesa-snap: {error}")
    print(f"Snap built at {destination}")


if __name__ == "__main__":
    main()
