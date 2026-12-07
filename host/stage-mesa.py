#!/usr/bin/env python3
"""Stage an existing Linux ARM64 Mesa build for the T70's Panfrost GPU."""

import argparse
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import struct
import subprocess
import sys
import tempfile


def read_json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise ValueError(f"cannot read {path}: {error}") from error


def runtime_layout(build):
    info = build / "meson-info"
    machine = read_json(info / "intro-machines.json")["host"]
    if (machine["system"], machine["cpu_family"], machine["endian"]) != (
        "linux", "aarch64", "little"
    ):
        raise ValueError("Mesa build must target 64-bit little-endian ARM Linux")

    options = {
        item["name"]: item["value"] for item in read_json(info / "intro-buildoptions.json")
    }
    if not {"panfrost", "zink"}.issubset(options["gallium-drivers"]):
        raise ValueError("configure Mesa with -Dgallium-drivers=panfrost,zink")
    if "panfrost" not in options["vulkan-drivers"]:
        raise ValueError("configure Mesa with -Dvulkan-drivers=panfrost")
    if options["gbm"] == "disabled" or options.get("libgbm-external"):
        raise ValueError("configure Mesa with -Dgbm=enabled -Dlibgbm-external=false")
    if options.get("egl") == "disabled":
        raise ValueError("configure Mesa with -Degl=enabled")

    prefix = PurePosixPath(options["prefix"])
    libdir = prefix / options["libdir"]
    datadir = prefix / options["datadir"]
    icd_dir = prefix / options["vulkan-icd-dir"] if options["vulkan-icd-dir"] else (
        datadir / "vulkan/icd.d"
    )
    icd_name = ("panfrost_icd.aarch64.json" if options["vulkan-manifest-per-architecture"]
                else "panfrost_icd.json")
    libraries = [libdir / "libgbm.so.1", libdir / "gbm/dri_gbm.so"]
    egl_manifest = datadir / "glvnd/egl_vendor.d/50_mesa.json"
    if options.get("glvnd") == "disabled":
        egl_manifest = None
        libraries.append(libdir / f'libEGL{options.get("egl-lib-suffix", "")}.so.1')
        if options.get("gles2", "enabled") != "disabled":
            libraries.append(libdir / f'libGLESv2{options.get("gles-lib-suffix", "")}.so.2')
    if options.get("glx") == "dri" or "x11" in options.get("platforms", []):
        dri_dir = prefix / options["dri-drivers-path"] if options["dri-drivers-path"] else (
            libdir / "dri"
        )
        libraries += [dri_dir / "panfrost_dri.so", dri_dir / "zink_dri.so"]
    if options.get("glx") == "dri":
        libraries.append(libdir / ("libGLX_mesa.so.0" if egl_manifest else "libGL.so.1"))
    return prefix, libdir, icd_dir / icd_name, egl_manifest, libraries


def staged_path(stage, path):
    if not path.is_absolute() or ".." in path.parts:
        raise ValueError(f"invalid install path: {path}")
    return stage.joinpath(*path.parts[1:])


def staged_file(stage, path):
    resolved = path.resolve()
    if not resolved.is_relative_to(stage):
        raise ValueError(f"{path.relative_to(stage)} points outside the staging directory")
    if not resolved.is_file():
        raise ValueError(f"missing staged file: {path.relative_to(stage)}")
    return resolved


def check_library(stage, path):
    with staged_file(stage, path).open("rb") as library:
        header = library.read(20)
    # ELF class, byte order and version, followed by e_type and e_machine.
    if (len(header) < 20 or header[:7] != b"\x7fELF\x02\x01\x01"
            or struct.unpack_from("<HH", header, 16) != (3, 183)):
        raise ValueError(f"{path.relative_to(stage)} is not an ARM64 shared library")


def check_manifest(stage, libdir, manifest, library_name):
    icd = read_json(staged_file(stage, manifest))["ICD"]
    link = PurePosixPath(icd["library_path"])
    if link.name != library_name or icd.get("library_arch", "64") != "64":
        raise ValueError(f"{manifest.relative_to(stage)} does not select {library_name} for ARM64")
    if link.is_absolute():
        library = staged_path(stage, link)
    elif "/" in icd["library_path"]:
        library = manifest.parent / link
    else:
        library = libdir / link
    check_library(stage, library)
    return library.resolve()


def check_stage(stage, libdir, vulkan_manifest, egl_manifest, libraries):
    for path in stage.rglob("*"):
        if path.is_symlink() and (not path.resolve().is_relative_to(stage) or not path.exists()):
            raise ValueError(f"invalid staged symlink: {path.relative_to(stage)}")

    libdir = staged_path(stage, libdir)
    check_manifest(stage, libdir, staged_path(stage, vulkan_manifest), "libvulkan_panfrost.so")
    if egl_manifest is not None:
        check_manifest(stage, libdir, staged_path(stage, egl_manifest), "libEGL_mesa.so.0")
    for path in libraries:
        check_library(stage, staged_path(stage, path))

    gallium = sorted(libdir.glob("libgallium*.so"))
    if not gallium:
        raise ValueError(f"no Gallium library installed under {libdir.relative_to(stage)}")
    for path in gallium:
        check_library(stage, path)


def rewrite_manifest(manifest, library_path):
    document = read_json(manifest)
    document["ICD"]["library_path"] = library_path
    manifest.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")


def make_relocatable(stage, prefix, libdir, vulkan_manifest, egl_manifest, libraries):
    # Use the conventional manifest and backend locations selected by mesa-run.
    if vulkan_manifest.parent != prefix / "share/vulkan/icd.d":
        raise ValueError("relocatable Mesa requires the Vulkan manifest under <prefix>/share/vulkan/icd.d")
    if egl_manifest is not None and egl_manifest != prefix / "share/glvnd/egl_vendor.d/50_mesa.json":
        raise ValueError("relocatable Mesa requires the EGL manifest under <prefix>/share/glvnd/egl_vendor.d")
    if libdir == prefix or not libdir.is_relative_to(prefix):
        raise ValueError("relocatable Mesa requires its libraries in a directory under the prefix")
    if any(path.name.endswith("_dri.so") and path.parent != libdir / "dri" for path in libraries):
        raise ValueError("relocatable Mesa requires DRI drivers in <libdir>/dri")
    if egl_manifest is None:
        for library in libraries:
            if library.name.startswith("libEGL") and library.name != "libEGL.so.1":
                raise ValueError("relocatable standalone EGL requires libEGL.so.1")
            if library.name.startswith("libGLESv2") and library.name != "libGLESv2.so.2":
                raise ValueError("relocatable standalone GLES requires libGLESv2.so.2")

    installed_prefix = staged_path(stage, prefix)
    for path in installed_prefix.rglob("*"):
        if not path.is_symlink():
            continue
        target = path.resolve()
        if not target.is_relative_to(installed_prefix):
            raise ValueError(f"relocatable symlink exits the prefix: {path.relative_to(stage)}")
        if Path(os.readlink(path)).is_absolute():
            path.unlink()
            path.symlink_to(os.path.relpath(target, path.parent))

    libroot = staged_path(stage, libdir)
    vk_path = staged_path(stage, vulkan_manifest)
    vk_library = libroot / "libvulkan_panfrost.so"
    if check_manifest(stage, libroot, vk_path, vk_library.name) != vk_library.resolve():
        raise ValueError("relocatable Mesa needs PanVK in its configured library directory")
    rewrite_manifest(vk_path, os.path.relpath(vk_library, vk_path.parent))
    if egl_manifest is not None:
        egl_path = staged_path(stage, egl_manifest)
        egl_library = libroot / "libEGL_mesa.so.0"
        if check_manifest(stage, libroot, egl_path, egl_library.name) != egl_library.resolve():
            raise ValueError("relocatable Mesa needs GLVND EGL in its configured library directory")
        rewrite_manifest(egl_path, egl_library.name)

    launcher = installed_prefix / "bin/mesa-run"
    launcher.parent.mkdir(exist_ok=True)
    if os.path.lexists(launcher):
        raise ValueError("Mesa installation already contains bin/mesa-run")
    shutil.copyfile(Path(__file__).with_name("mesa-run"), launcher)
    launcher.chmod(0o755)


def stage_mesa(build, destination, relocatable=False):
    if os.path.lexists(destination):
        raise ValueError(f"destination already exists: {destination}")
    prefix, *layout = runtime_layout(build)
    # Publish only after both Meson install and validation succeed.
    with tempfile.TemporaryDirectory(prefix=".mesa-stage-", dir=destination.parent) as work:
        stage = Path(work) / "root"
        stage.mkdir()
        subprocess.run(["meson", "install", "-C", str(build), "--no-rebuild", "--destdir",
                        str(stage), "--skip-subprojects=*"], check=True)
        check_stage(stage, *layout)
        if relocatable:
            make_relocatable(stage, prefix, *layout)
            check_stage(stage, *layout)
        destination.mkdir()
        try:
            stage.rename(destination)
        finally:
            if stage.exists():
                destination.rmdir()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("builddir", type=Path, help="completed Mesa Meson build directory")
    parser.add_argument("destdir", type=Path, help="new staging directory, below an existing directory")
    parser.add_argument("--relocatable", action="store_true",
                        help="make the installed prefix usable from other paths and include mesa-run")
    args = parser.parse_args()
    try:
        # Resolve the parent without following any symlink at the destination.
        destination = args.destdir.parent.resolve() / args.destdir.name
        stage_mesa(args.builddir.resolve(), destination, relocatable=args.relocatable)
    except (KeyError, OSError, RuntimeError, TypeError, ValueError, subprocess.CalledProcessError) as error:
        sys.exit(f"stage-mesa: {error}")
    print(f"Mesa staged in {destination}")


if __name__ == "__main__":
    main()
