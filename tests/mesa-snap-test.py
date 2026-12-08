#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Test both ARM64 Mesa Snap provider layouts and the core26 command chain."""

from hashlib import sha256
import json
from pathlib import Path
import runpy
import struct
import subprocess
import tarfile
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch


SCRIPT = Path(__file__).resolve().parents[1] / "host/mesa-snap.py"
MODULE = runpy.run_path(str(SCRIPT))
STAGE = MODULE["stage_provider"]
STAGE_RUNTIME = MODULE["stage_runtime"]
BUILD = MODULE["build_provider"]


class ProviderTests(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory(prefix="mesa-snap-test-")
        self.addCleanup(scratch.cleanup)
        self.work = Path(scratch.name).resolve()
        prefix = self.work / "fixture/opt/t70-mesa"
        library = b"\x7fELF\x02\x01\x01" + bytes(9) + struct.pack("<HH", 3, 183)
        for name in ("libvulkan_panfrost.so", "libEGL_mesa.so.0", "libGLX_mesa.so.0", "libgbm.so.1",
                     "libgallium-fixture.so", "dri/panfrost_dri.so", "dri/zink_dri.so", "gbm/dri_gbm.so",
                     "libtest_drm_shim.so", "pkgconfig/mesa.pc"):
            path = prefix / "lib64" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(library)
        for header, library_name in (("share/glvnd/egl_vendor.d/50_mesa.json", "libEGL_mesa.so.0"),
                                     ("share/vulkan/icd.d/panfrost_icd.aarch64.json", "libvulkan_panfrost.so")):
            path = prefix / header
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({"ICD": {"library_path": f"/opt/t70-mesa/lib64/{library_name}"}}))
        (prefix / "share/drirc.d").mkdir()
        self.archive = self.work / "mesa.tar.gz"
        with tarfile.open(self.archive, "w:gz") as archive:
            archive.add(prefix, arcname="opt/t70-mesa")
        self.checksum = sha256(self.archive.read_bytes()).hexdigest()
        self.provider = self.work / "provider"

    def test_default_core24_layout(self):
        library = STAGE(self.archive, self.provider, self.work, self.checksum, "1")
        self.assertEqual(library, self.provider / "t70-mesa/lib64")
        metadata = (self.provider / "meta/snap.yaml").read_text()
        self.assertIn("name: t70-gpu-provider\n", metadata)
        self.assertIn("base: core24\n", metadata)
        self.assertIn("  gpu-2404:\n", metadata)
        self.assertTrue((self.provider / "drirc.d").is_dir())
        self.assertTrue((self.provider / "bin/gpu-2404-provider-wrapper").exists())

    def test_core26_layout_and_command_chain(self):
        library = STAGE(self.archive, self.provider, self.work, self.checksum, "1", "core26")
        prefix = self.provider / "mesa-2604/usr"
        self.assertEqual(library, prefix / "lib/aarch64-linux-gnu")
        metadata = (self.provider / "meta/snap.yaml").read_text()
        self.assertIn("name: t70-gpu-provider-2604\n", metadata)
        self.assertIn("base: core26\n", metadata)
        self.assertIn("  gpu-2604:\n", metadata)
        self.assertIn("      read: [$SNAP/bin, $SNAP/mesa-2604]\n", metadata)
        self.assertFalse((library / "libtest_drm_shim.so").exists())
        self.assertFalse((library / "pkgconfig").exists())

        # Canonical's consumer invokes this entry point inside its content mount.
        command = self.provider / "bin/gpu-2604-provider-wrapper"
        env = subprocess.check_output([command, "/usr/bin/env"], text=True)
        settings = dict(row.split("=", 1) for row in env.splitlines() if "=" in row)
        self.assertEqual(settings["LD_LIBRARY_PATH"].split(":")[0], str(library))
        self.assertEqual(settings["PAN_I_WANT_A_BROKEN_VULKAN_DRIVER"], "1")
        self.assertEqual(settings["LIBGL_DRIVERS_PATH"], str(library / "dri"))
        self.assertEqual(settings["DRIRC_CONFIGDIR"], str(prefix / "share/drirc.d"))
        for variable, libname in (("VK_DRIVER_FILES", "libvulkan_panfrost.so"),
                                  ("__EGL_VENDOR_LIBRARY_FILENAMES", "libEGL_mesa.so.0")):
            manifest = Path(settings[variable])
            self.assertTrue(manifest.is_relative_to(prefix / "share"))
            self.assertEqual(json.loads(manifest.read_text())["ICD"]["library_path"], libname)

    def test_runtime_assets_and_package_names(self):
        common_packages = ("libwayland-cursor0", "libxdamage1", "libxfixes3", "libxcb-dri2-0",
                           "libva2", "libva-drm2", "libva-wayland2", "libva-x11-2", "libvdpau1",
                           "libsensors5")
        cases = (
            ("core24", ("libdisplay-info1", "libglapi-mesa", "libicu74", "liblzma5", "libxml2"), "libxml2-16"),
            ("core26", ("libdisplay-info3", "libxml2-16"), "libxml2"),
        )

        for base, packages, incompatible_xml in cases:
            with self.subTest(base=base):
                work = self.work / base
                work.mkdir()
                provider = work / "provider"
                library = STAGE(self.archive, provider, work, self.checksum, "1", base)

                def commands(args, **kwargs):
                    if args[:2] == ["apt-get", "download"]:
                        for package in (*common_packages, *packages):
                            self.assertIn(package, args)
                        self.assertNotIn(incompatible_xml, args)
                        (kwargs["cwd"] / "fixture.deb").touch()
                    else:
                        self.assertEqual(args[:2], ["dpkg-deb", "--extract"])
                        closure = Path(args[-1])
                        for dirname in ("usr/lib/aarch64-linux-gnu", "usr/share/libdrm", "usr/share/X11/locale"):
                            (closure / dirname).mkdir(parents=True)
                        for soname in MODULE["CLIENT_SONAMES"][base]:
                            (closure / "usr/lib/aarch64-linux-gnu" / soname).touch()

                with patch.object(subprocess, "run", side_effect=commands):
                    STAGE_RUNTIME(provider, library, work, base)
                for soname in ("libXdamage.so.1", "libXfixes.so.3", "libwayland-cursor.so.0"):
                    self.assertTrue((library / soname).is_file())
                share = provider / "mesa-2604/usr/share" if base == "core26" else provider
                self.assertTrue((share / "libdrm").is_dir())
                self.assertTrue((share / "X11/locale").is_dir())

    def test_client_runtime_rejects_missing_and_wrong_soname(self):
        library = STAGE(self.archive, self.provider, self.work, self.checksum, "1")
        for soname in MODULE["CLIENT_SONAMES"]["core24"]:
            (library / soname).touch()
        (library / "libxml2.so.2").unlink()
        (library / "libxml2.so.16").touch()
        (library / "libXdamage.so.1").unlink()
        (library / "libXdamage.so.1").symlink_to("libXdamage.so.1.1.0")
        with self.assertRaisesRegex(ValueError, r"core24.*libXdamage\.so\.1.*libxml2\.so\.2"):
            MODULE["check_client_runtime"](library, "core24")

    def test_core26_rejects_noble_runtime(self):
        with patch.multiple("platform", system=lambda: "Linux", machine=lambda: "aarch64",
                            freedesktop_os_release=lambda: {"ID": "ubuntu", "VERSION_ID": "24.04"}):
            with self.assertRaisesRegex(ValueError, "Ubuntu 26.04 ARM64"):
                BUILD(self.archive, self.work, self.checksum, "1", "core26")


if __name__ == "__main__":
    unittest.main()
