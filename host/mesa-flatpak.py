#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Export staged Mesa as an opt-in Freedesktop Flatpak GL extension."""

import argparse
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile


EXTENSION = "org.freedesktop.Platform.GL.t70"
PREFIX = Path("/usr/lib/aarch64-linux-gnu/GL/t70")


def export_extension(stage, repository, branch):
    if not re.fullmatch(r"[0-9]+\.[0-9]+", branch):
        raise ValueError("use the target Freedesktop SDK's release branch")
    source = stage / PREFIX.relative_to("/")
    if not source.is_dir() or not source.resolve().is_relative_to(stage):
        raise ValueError(f"expected Mesa staged under {PREFIX}")
    source = source.resolve()
    for path in source.rglob("*"):
        if path.is_symlink() and (
            path.readlink().is_absolute()
            or not path.resolve().is_relative_to(source)
            or not path.exists()
        ):
            raise ValueError(f"invalid extension symlink: {path.relative_to(source)}")

    for library in (
        "libvulkan_panfrost.so", "libEGL_mesa.so.0", "libGLX_mesa.so.0", "libgbm.so.1",
        "dri/panfrost_dri.so", "dri/zink_dri.so", "gbm/dri_gbm.so",
    ):
        if not (source / "lib" / library).is_file():
            raise ValueError(f"missing staged library: lib/{library}")
    manifests = {
        "vulkan/icd.d/panfrost_icd.aarch64.json": "libvulkan_panfrost.so",
        "glvnd/egl_vendor.d/50_mesa.json": "libEGL_mesa.so.0",
    }

    with tempfile.TemporaryDirectory(prefix="t70-mesa-flatpak-") as temporary:
        build = Path(temporary)
        files = build / "files"
        shutil.copytree(source, files, symlinks=True)
        # The runtime merges these manifests into shared directories, so use
        # the absolute path inside the sandbox regardless of manifest location.
        for file, library in manifests.items():
            manifest = files / file
            document = json.loads(manifest.read_text(encoding="utf-8"))
            if Path(document["ICD"]["library_path"]).name != library:
                raise ValueError(f"unexpected driver in {file}")
            document["ICD"]["library_path"] = str(PREFIX / "lib" / library)
            manifest.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")

        runtime = f"org.freedesktop.Platform/aarch64/{branch}"
        (build / "metadata").write_text(
            f"[Runtime]\nname={EXTENSION}\nruntime={runtime}\n"
            f"sdk=org.freedesktop.Sdk/aarch64/{branch}\n\n"
            f"[ExtensionOf]\nref=runtime/{runtime}\n", encoding="utf-8")
        subprocess.run(["flatpak", "build-export", "--runtime", "--arch=aarch64",
                        "--exclude=/include", "--exclude=/lib/pkgconfig",
                        str(repository), str(build), branch], check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", type=Path, help="root created by host/stage-mesa.py")
    parser.add_argument("repository", type=Path, help="local Flatpak repository to export into")
    parser.add_argument("branch", help="Freedesktop SDK release used to build Mesa")
    args = parser.parse_args()
    try:
        export_extension(args.stage.resolve(), args.repository.resolve(), args.branch)
    except (KeyError, OSError, RuntimeError, TypeError, ValueError, subprocess.CalledProcessError) as error:
        sys.exit(f"mesa-flatpak: {error}")


if __name__ == "__main__":
    main()
