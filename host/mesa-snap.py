#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Build an opt-in core24 ARM64 gpu-2404 content snap from a Noble Mesa archive."""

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
PREFIX = Path("/opt/t70-mesa")
LIBDIR = PREFIX / "lib64"
VULKAN = PREFIX / "share/vulkan/icd.d/panfrost_icd.aarch64.json"
EGL = PREFIX / "share/glvnd/egl_vendor.d/50_mesa.json"
RUNTIME_PACKAGES = (
    "libbsd0", "libdisplay-info1", "libdrm-common", "libdrm2", "libegl1", "libexpat1",
    "libffi8", "libgcc-s1", "libgl1", "libgles2", "libglvnd0", "libglx0", "libmd0",
    "libstdc++6", "libudev1", "libvulkan1", "libwayland-client0", "libwayland-egl1",
    "libwayland-server0", "libx11-6", "libx11-data", "libx11-xcb1", "libxau6", "libxcb1",
    "libxcb-dri3-0", "libxcb-glx0", "libxcb-present0", "libxcb-randr0", "libxcb-shm0",
    "libxcb-sync1", "libxcb-xfixes0", "libxdmcp6", "libxext6", "libxshmfence1", "libxxf86vm1",
    "libzstd1", "zlib1g",
)

WRAPPER = """#!/bin/sh
set -eu
provider=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd -P)
export DRIRC_CONFIGDIR="$provider/drirc.d"
export XLOCALEDIR="$provider/X11/locale"
exec "$provider/bin/mesa-run" --prefix "$provider/t70-mesa" -- "$@"
"""


def stage_provider(archive, provider, work, sha256, version):
    with archive.open("rb") as source:
        if hashlib.file_digest(source, "sha256").hexdigest() != sha256.lower():
            raise ValueError("Mesa archive SHA-256 does not match")
        source.seek(0)
        with tarfile.open(fileobj=source, mode="r:gz") as bundle:
            bundle.extractall(work / "mesa", filter="data")

    mesa = work / "mesa"
    check_stage = runpy.run_path(str(HOST / "stage-mesa.py"))["check_stage"]
    libraries = [LIBDIR / name for name in (
        "libGLX_mesa.so.0", "libgbm.so.1", "dri/panfrost_dri.so", "dri/zink_dri.so",
        "gbm/dri_gbm.so",
    )]
    check_stage(mesa, LIBDIR, VULKAN, EGL, libraries)

    prefix = provider / PREFIX.name
    prefix.mkdir(parents=True)
    source = mesa / PREFIX.relative_to("/")
    shutil.move(source / "lib64", prefix)
    shutil.move(source / "share", prefix)
    manifest = prefix / VULKAN.relative_to(PREFIX)
    document = json.loads(manifest.read_text(encoding="utf-8"))
    # The provider is mounted at a different path in each consumer revision.
    document["ICD"]["library_path"] = "libvulkan_panfrost.so"
    manifest.write_text(json.dumps(document, indent=4) + "\n", encoding="utf-8")

    libdir = prefix / LIBDIR.name
    for shim in libdir.glob("*drm_shim*.so*"):
        shim.unlink()
    shutil.rmtree(libdir / "pkgconfig", ignore_errors=True)
    shutil.copytree(prefix / "share/drirc.d", provider / "drirc.d")
    bin_dir = provider / "bin"
    bin_dir.mkdir()
    shutil.copy2(HOST / "mesa-run", bin_dir)
    wrapper = bin_dir / "gpu-2404-provider-wrapper"
    wrapper.write_text(WRAPPER, encoding="utf-8")
    wrapper.chmod(0o755)

    meta = provider / "meta"
    meta.mkdir()
    (meta / "snap.yaml").write_text(f"""name: {NAME}
version: '{version}'
summary: T70 Mesa GPU provider for core24
description: Panfrost, PanVK and Zink for local ARM64 core24 consumers.
base: core24
architectures: [arm64]
grade: devel
confinement: strict
slots:
  gpu-2404:
    interface: content
    source:
      read: [$SNAP/bin, $SNAP/t70-mesa, $SNAP/drirc.d, $SNAP/libdrm, $SNAP/X11]
""", encoding="utf-8")
    return libdir


def stage_runtime(provider, libdir, work):
    downloads = work / "debs"
    downloads.mkdir()
    subprocess.run(["apt-get", "download", *RUNTIME_PACKAGES], cwd=downloads, check=True)
    closure = work / "runtime"
    for package in sorted(downloads.glob("*.deb")):
        subprocess.run(["dpkg-deb", "--extract", str(package), str(closure)], check=True)

    for directory in ("usr/lib/aarch64-linux-gnu", "lib/aarch64-linux-gnu"):
        for library in (closure / directory).glob("lib*.so*"):
            target = libdir / library.name
            if target.exists() or target.is_symlink():
                raise ValueError(f"runtime library conflicts with staged Mesa: {library.name}")
            shutil.copy2(library, target, follow_symlinks=False)
    for directory in ("libdrm", "X11"):
        shutil.copytree(closure / "usr/share" / directory, provider / directory)
    for link in provider.rglob("*"):
        if link.is_symlink() and (not link.exists() or not link.resolve().is_relative_to(provider)):
            raise ValueError(f"invalid provider symlink: {link.relative_to(provider)}")


def build_provider(archive, output, sha256, version):
    if (platform.system(), platform.machine()) != ("Linux", "aarch64") or (
        platform.freedesktop_os_release().get("ID"),
        platform.freedesktop_os_release().get("VERSION_ID"),
    ) != ("ubuntu", "24.04"):
        raise ValueError("build the provider on Ubuntu 24.04 ARM64 using Noble APT sources")
    if not re.fullmatch(r"[0-9a-fA-F]{64}", sha256):
        raise ValueError("--sha256 must be a 64-digit hexadecimal SHA-256")
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9.+~-]{0,31}", version):
        raise ValueError("provide a Snap version of up to 32 ASCII characters")
    filename = f"{NAME}_{version}_arm64.snap"
    destination = output / filename
    if destination.exists() or destination.is_symlink():
        raise ValueError(f"output already exists: {destination}")
    with tempfile.TemporaryDirectory(prefix=".mesa-snap-", dir=output) as temporary:
        work = Path(temporary)
        provider = work / "provider"
        libdir = stage_provider(archive, provider, work, sha256, version)
        stage_runtime(provider, libdir, work)
        subprocess.run(["snap", "pack", str(provider), str(work)], check=True)
        destination.hardlink_to(work / filename)
    return destination


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path, help="Noble ARM64 Mesa archive containing opt/t70-mesa")
    parser.add_argument("output_dir", type=Path, help="existing directory for the local .snap")
    parser.add_argument("--sha256", required=True, help="SHA-256 of the Mesa archive")
    parser.add_argument("--version", required=True, help="Snap version, preferably including the Mesa revision")
    args = parser.parse_args()
    try:
        destination = build_provider(
            args.archive.resolve(), args.output_dir.resolve(), args.sha256, args.version,
        )
    except (KeyError, OSError, TypeError, ValueError, tarfile.TarError,
            subprocess.CalledProcessError) as error:
        sys.exit(f"mesa-snap: {error}")
    print(f"Snap built at {destination}")


if __name__ == "__main__":
    main()
