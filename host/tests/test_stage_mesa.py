#!/usr/bin/env python3
"""Exercise staging with a synthetic Meson build and native install layouts."""

import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest


STAGE = Path(__file__).resolve().parents[1] / "stage-mesa.py"


def install_fixture(build, stage):
    options = json.loads((build / "fixture.json").read_text())
    prefix = stage / options["prefix"].lstrip("/")
    libdir = prefix / options["libdir"]
    datadir = prefix / options["datadir"]
    icd_dir = options["vulkan-icd-dir"]
    if icd_dir.startswith("/"):
        vulkan = stage / icd_dir.lstrip("/")
    else:
        vulkan = prefix / icd_dir if icd_dir else datadir / "vulkan/icd.d"
    egl = datadir / "glvnd/egl_vendor.d"
    for directory in (libdir / "gbm", vulkan):
        directory.mkdir(parents=True)
    (datadir / "drirc.d").mkdir(parents=True, exist_ok=True)

    arm64 = b"\x7fELF\x02\x01\x01" + bytes(9) + struct.pack("<HH", 3, 183)
    for name in ("libvulkan_panfrost.so", "libgbm.so.1",
                 "gbm/dri_gbm.so", "libgallium-27.0.0-devel.so"):
        (libdir / name).write_bytes(arm64)
    glvnd = options.get("glvnd") != "disabled"
    if glvnd:
        (libdir / "libEGL_mesa.so.0.0.0").write_bytes(arm64)
        (libdir / "libEGL_mesa.so.0").symlink_to("libEGL_mesa.so.0.0.0")
        egl.mkdir(parents=True)
        (egl / "50_mesa.json").write_text(json.dumps({"ICD": {"library_path": "libEGL_mesa.so.0"}}))
    else:
        (libdir / f'libEGL{options.get("egl-lib-suffix", "")}.so.1').write_bytes(arm64)
        if options.get("gles2", "enabled") != "disabled":
            (libdir / f'libGLESv2{options.get("gles-lib-suffix", "")}.so.2').write_bytes(arm64)
    if options.get("glx") == "dri":
        (libdir / ("libGLX_mesa.so.0" if glvnd else "libGL.so.1")).write_bytes(arm64)
        dri_dir = stage / options["dri-drivers-path"].lstrip("/")
        dri_dir.mkdir(parents=True)
        (dri_dir / "panfrost_dri.so").write_bytes(arm64)
        (dri_dir / "zink_dri.so").write_bytes(arm64)

    library = "libvulkan_panfrost.so"
    manifest = "panfrost_icd.json"
    if options["vulkan-manifest-per-architecture"]:
        manifest = "panfrost_icd.aarch64.json"
        library = "/" + str((libdir / library).relative_to(stage))
    (vulkan / manifest).write_text(json.dumps({"ICD": {"library_path": library}}))

    failure = (build / "failure").read_text() if (build / "failure").exists() else ""
    if failure == "missing-gbm":
        (libdir / "gbm/dri_gbm.so").unlink()
    if failure == "missing-dri":
        (dri_dir / "zink_dri.so").unlink()
    if failure == "missing-gles2":
        (libdir / f'libGLESv2{options.get("gles-lib-suffix", "")}.so.2').unlink()
    if failure == "wrong-elf":
        x86_64 = arm64[:-2] + struct.pack("<H", 62)
        (libdir / "libvulkan_panfrost.so").write_bytes(x86_64)
    if failure == "outside-symlink":
        (libdir / "libEGL_mesa.so.0").unlink()
        (libdir / "libEGL_mesa.so.0").symlink_to(build / "fixture.json")
    if failure == "failed-install":
        sys.exit(1)


class StageMesaTest(unittest.TestCase):
    def setUp(self):
        self.work = tempfile.TemporaryDirectory()
        self.addCleanup(self.work.cleanup)
        self.root = Path(self.work.name)
        self.build = self.root / "build"
        (self.build / "meson-info").mkdir(parents=True)
        self.dest = self.root / "stage with spaces"

        fixture_bin = self.root / "bin"
        fixture_bin.mkdir()
        fake_meson = fixture_bin / "meson"
        fake_meson.write_text(f"#!{sys.executable}\n"
                              "import runpy, sys\n"
                              "from pathlib import Path\n"
                              "assert sys.argv[1:3] == ['install', '-C']\n"
                              "assert sys.argv[4:6] == ['--no-rebuild', '--destdir']\n"
                              "assert sys.argv[7:] == ['--skip-subprojects=*']\n"
                              f"runpy.run_path({str(Path(__file__).resolve())!r})"
                              "['install_fixture'](Path(sys.argv[3]), Path(sys.argv[6]))\n")
        fake_meson.chmod(0o755)
        self.env = dict(os.environ, PATH=f"{fixture_bin}:{os.environ['PATH']}")

    def configure(self, libdir="lib", **overrides):
        options = {"prefix": "/usr", "datadir": "share", "libdir": libdir,
                   "vulkan-icd-dir": "", "vulkan-manifest-per-architecture": False,
                   "gallium-drivers": ["panfrost", "zink"], "vulkan-drivers": ["panfrost"],
                   "gbm": "enabled", **overrides}
        machine = {"system": "linux", "cpu_family": "aarch64", "endian": "little"}
        (self.build / "fixture.json").write_text(json.dumps(options))
        (self.build / "meson-info/intro-machines.json").write_text(json.dumps({"host": machine}))
        (self.build / "meson-info/intro-buildoptions.json").write_text(json.dumps([
            {"name": name, "value": value} for name, value in options.items()
        ]))

    def run_stage(self, *options):
        return subprocess.run([sys.executable, str(STAGE), str(self.build), str(self.dest), *options],
                              env=self.env, text=True, capture_output=True)

    def check_failure(self, message):
        result = self.run_stage()
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn(message, result.stderr)
        self.assertFalse(os.path.lexists(self.dest))
        self.assertEqual(list(self.root.glob(".mesa-stage-*")), [])

    def test_native_library_layouts(self):
        for libdir in ("lib", "lib64", "lib/aarch64-linux-gnu"):
            with self.subTest(libdir=libdir):
                self.dest = self.root / libdir.replace("/", "-")
                self.configure(libdir)
                result = self.run_stage()
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertTrue((self.dest / "usr" / libdir / "libEGL_mesa.so.0").is_file())
                self.assertTrue((self.dest / "usr/share/vulkan/icd.d/panfrost_icd.json").is_file())

    def test_private_icd_and_separate_prefix(self):
        private_dir = "/opt/t70mesa/share/t70-vulkan"
        self.configure("lib64", prefix="/opt/t70mesa", **{
            "vulkan-icd-dir": private_dir, "vulkan-manifest-per-architecture": True,
        })
        result = self.run_stage()
        self.assertEqual(result.returncode, 0, result.stderr)
        manifest = self.dest / private_dir.lstrip("/") / "panfrost_icd.aarch64.json"
        self.assertEqual(json.loads(manifest.read_text())["ICD"]["library_path"],
                         "/opt/t70mesa/lib64/libvulkan_panfrost.so")
        self.assertFalse((self.dest / "opt/t70mesa/share/vulkan/icd.d").exists())
        self.assertTrue((self.dest / "opt/t70mesa/share/glvnd/egl_vendor.d/50_mesa.json").is_file())

    def test_relocatable_glvnd_bundle_selects_drivers_after_moving(self):
        self.configure("lib/aarch64-linux-custom", prefix="/opt/t70mesa", **{
            "vulkan-icd-dir": "share/vulkan/icd.d", "vulkan-manifest-per-architecture": True,
        })
        result = self.run_stage("--relocatable")
        self.assertEqual(result.returncode, 0, result.stderr)
        appdir = self.root / "Example with spaces.AppDir"
        appdir.mkdir()
        (self.dest / "opt/t70mesa").rename(appdir / "usr")
        prefix = (appdir / "usr").resolve()
        libdir = prefix / "lib/aarch64-linux-custom"
        launcher = appdir / "AppRun"
        launcher.symlink_to("usr/bin/mesa-run")
        icd = prefix / "share/vulkan/icd.d/panfrost_icd.aarch64.json"
        egl = prefix / "share/glvnd/egl_vendor.d/50_mesa.json"
        vk_entry = json.loads(icd.read_text())["ICD"]["library_path"]
        self.assertEqual((icd.parent / vk_entry).resolve(), libdir / "libvulkan_panfrost.so")
        self.assertEqual(json.loads(egl.read_text())["ICD"]["library_path"], "libEGL_mesa.so.0")
        result = subprocess.run([launcher, "--driver", "zink", "--", "env"],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        env = dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)
        self.assertEqual(env["VK_DRIVER_FILES"], str(icd))
        self.assertEqual(env["LD_LIBRARY_PATH"].split(":")[0], str(libdir))
        self.assertEqual(env["__EGL_VENDOR_LIBRARY_FILENAMES"], str(egl))
        self.assertEqual(env["DRIRC_CONFIGDIR"], str(prefix / "share/drirc.d"))
        self.assertEqual(env["MESA_LOADER_DRIVER_OVERRIDE"], "zink")

    def test_relocatable_standalone_egl_preserves_no_glvnd(self):
        self.configure(glvnd="disabled", prefix="/opt/t70mesa")
        result = self.run_stage("--relocatable")
        self.assertEqual(result.returncode, 0, result.stderr)
        prefix = self.dest / "opt/t70mesa"
        moved = self.root / "relocated"
        prefix.rename(moved)
        result = subprocess.run([moved / "bin/mesa-run", "--", "env"],
                                check=True, capture_output=True, text=True)
        self.assertNotIn("__EGL_VENDOR_LIBRARY_FILENAMES=", result.stdout)
        self.assertIn(f"GBM_BACKENDS_PATH={moved.resolve()}/lib/gbm\n", result.stdout)

    def test_rejects_relocating_manifest_outside_standard_install_dir(self):
        self.configure(**{"vulkan-icd-dir": "/opt/mesa-manifests"})
        result = self.run_stage("--relocatable")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("requires the Vulkan manifest under", result.stderr)
        self.assertFalse(self.dest.exists())

    def test_rejects_wrong_target_before_install(self):
        self.configure()
        (self.build / "meson-info/intro-machines.json").write_text(json.dumps({
            "host": {"system": "linux", "cpu_family": "x86_64", "endian": "little"},
        }))
        self.check_failure("must target 64-bit little-endian ARM Linux")

    def test_rejects_build_without_gbm(self):
        self.configure(gbm="disabled")
        self.check_failure("configure Mesa with -Dgbm=enabled")

    def test_standalone_egl_and_glx(self):
        self.configure(glvnd="disabled", glx="dri", gles2="enabled", **{
            "dri-drivers-path": "/usr/lib/dri",
            "egl-lib-suffix": "_custom",
            "gles-lib-suffix": "_custom",
        })
        result = self.run_stage()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.dest / "usr/lib/libEGL_custom.so.1").is_file())
        self.assertTrue((self.dest / "usr/lib/libGLESv2_custom.so.2").is_file())
        self.assertTrue((self.dest / "usr/lib/libGL.so.1").is_file())
        self.assertFalse((self.dest / "usr/share/glvnd").exists())
        self.dest = self.root / "missing-gles2"
        (self.build / "failure").write_text("missing-gles2")
        self.check_failure("missing staged file: usr/lib/libGLESv2_custom.so.2")

    def test_x11_drivers_in_custom_directory(self):
        self.configure("lib64", glx="dri", **{"dri-drivers-path": "/opt/t70mesa/dri"})
        result = self.run_stage()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.dest / "opt/t70mesa/dri/zink_dri.so").is_file())
        self.dest = self.root / "missing-dri"
        (self.build / "failure").write_text("missing-dri")
        self.check_failure("missing staged file: opt/t70mesa/dri/zink_dri.so")

    def test_removes_failed_stages(self):
        for failure, message in (
            ("missing-gbm", "missing staged file: usr/lib/gbm/dri_gbm.so"),
            ("wrong-elf", "libvulkan_panfrost.so is not an ARM64 shared library"),
            ("outside-symlink", "invalid staged symlink: usr/lib/libEGL_mesa.so.0"),
            ("failed-install", "returned non-zero exit status"),
        ):
            with self.subTest(failure=failure):
                self.configure()
                (self.build / "failure").write_text(failure)
                self.check_failure(message)

    def test_preserves_existing_destination(self):
        self.configure()
        self.dest.mkdir()
        (self.dest / "keep").write_text("previous package")
        result = self.run_stage()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("destination already exists", result.stderr)
        self.assertEqual((self.dest / "keep").read_text(), "previous package")


if __name__ == "__main__":
    unittest.main()
