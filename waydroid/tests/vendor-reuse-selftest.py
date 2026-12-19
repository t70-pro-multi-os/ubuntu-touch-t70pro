#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Exercise Waydroid's packaged vendor and OTA transitions without a tablet."""

from contextlib import contextmanager
from hashlib import sha256
from importlib.machinery import ModuleSpec
from io import BytesIO
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import ModuleType, SimpleNamespace
from unittest.mock import patch
from zipfile import BadZipFile, ZipFile

source = Path(sys.argv[1])

# Load real configuration and OTA helpers without the UI/DBus entry point.
for name in ("tools", "tools.helpers"):
    package = ModuleType(name)
    package.__path__ = [str(source.joinpath(*name.split(".")))]
    package.__spec__ = ModuleSpec(name, loader=None, is_package=True)
    sys.modules[name] = package
    if name == "tools.helpers":
        sys.modules["tools"].helpers = package
for name in ("gpu", "http"):
    module = ModuleType("tools.helpers." + name)
    sys.modules[module.__name__] = module
    setattr(sys.modules["tools.helpers"], name, module)
sys.modules["tools.helpers.gpu"].MESA_VENDOR_TYPE = "MAINLINE"
# A dual-mode image: no /usr/share/t70pro/mesa-only, so both vendors stay.
sys.modules["tools.helpers.gpu"].mesa_only = lambda settings: False

import tools.config
from tools.helpers import images


@contextmanager
def fixture(*, newer_system=False, persistent=False, bundled=True, mesa_status=200, mesa_time=None):
    with TemporaryDirectory(prefix="t70-vendor-reuse-") as scratch:
        root = Path(scratch)
        image_dir = root / "images"
        image_dir.mkdir()
        system = image_dir / "system.img"
        vendor = image_dir / "vendor.img"
        system.write_bytes(b"original system")
        vendor.write_bytes(b"original H vendor")
        packaged = root / "packaged.img"
        if bundled:
            packaged.write_bytes(b"packaged K vendor")
        persistent_vendor = image_dir / "mesa/vendor.img"
        if persistent:
            persistent_vendor.parent.mkdir()
            persistent_vendor.write_bytes(b"persistent K vendor")
        upper, work = root / "overlay_rw", root / "overlay_work"
        upper.mkdir()
        work.mkdir()
        sentinel = upper / "existing-overlay"
        sentinel.write_bytes(b"existing overlay")
        data = root / "data"
        data.write_bytes(b"Android app data")
        args = SimpleNamespace(config=str(root / "waydroid.cfg"), work=str(root),
                               images_path=str(image_dir))
        cfg = tools.config.load(args)
        system_date = images.T70_MESA_SYSTEM_DATETIME
        mesa_date = images.T70_MESA_VENDOR_DATETIME
        cfg["waydroid"].update(images_path=str(image_dir), vendor_type="HALIUM_16", graphics="auto",
                               system_ota="test/system.json", vendor_ota="test/HALIUM_16.json",
                               system_datetime=str(system_date), vendor_datetime="100",
                               vendor_mesa_datetime=str(mesa_date if persistent else 0))
        tools.config.save(args, cfg)

        def zip_bytes(member, payload):
            archive = BytesIO()
            with ZipFile(archive, "w") as output:
                output.writestr(member, payload)
            return archive.getvalue()

        archives = {
            "system": zip_bytes("system.img", b"new system"),
            "HALIUM_16": zip_bytes("vendor.img", b"new H vendor"),
            "MAINLINE": zip_bytes("vendor.img", b"new persistent K vendor"),
        }
        dates = {"system": system_date + newer_system, "HALIUM_16": 100,
                 "MAINLINE": mesa_time if mesa_time is not None else mesa_date}

        def retrieve(url):
            image = Path(url).stem
            if image == "MAINLINE" and mesa_status != 200:
                return mesa_status, b""
            return 200, json.dumps({"response": [{"url": image, "filename": image + ".zip",
                                                   "datetime": dates[image],
                                                   "id": sha256(archives[image]).hexdigest()}]}).encode()

        downloads = []

        def download(_args, url, filename, cache):
            assert not cache
            downloads.append(url)
            item = root / filename
            item.write_bytes(archives[url])
            return str(item)

        with (
            patch.object(images, "T70_MESA_VENDOR", str(packaged)),
            patch.object(images, "T70_MESA_SYSTEM_SIZE", system.stat().st_size),
            patch.object(images, "T70_MESA_SYSTEM_SHA256", sha256(system.read_bytes()).hexdigest()),
            patch.object(images.helpers.gpu, "mesa_graphics", return_value=True, create=True) as gpu,
            patch.object(images.helpers.http, "retrieve", side_effect=retrieve, create=True),
            patch.object(images.helpers.http, "download", side_effect=download, create=True),
            patch.dict(tools.config.defaults, overlay_rw=str(upper), overlay_work=str(work)),
        ):
            yield SimpleNamespace(args=args, cfg=cfg, root=root, image_dir=image_dir,
                                  downloads=downloads, archives=archives, dates=dates,
                                  system=system, vendor=vendor, packaged=packaged,
                                  persistent_vendor=persistent_vendor, sentinel=sentinel,
                                  work=work, gpu=gpu, data=data)


with fixture() as f:
    images.get(f.args)
    assert f.downloads == [] and f.sentinel.is_file() and f.work.is_dir()
    assert not f.persistent_vendor.exists()
    assert images.mesa_vendor_for_mount(str(f.image_dir), f.cfg) == str(f.packaged)
    f.system.write_bytes(b"altered  system")
    assert len(f.system.read_bytes()) == len(b"original system")
    assert images.mesa_vendor_for_mount(str(f.image_dir), f.cfg) == str(f.persistent_vendor)
print("PASS verified packaged K reuse, untouched overlays, and rejection of an unrelated same-size system")

with fixture(persistent=True, bundled=False) as f:
    images.get(f.args)
    assert f.downloads == [] and f.sentinel.is_file()
    assert f.persistent_vendor.read_bytes() == b"persistent K vendor"
print("PASS existing K image and overlay reused by a no-op OTA")

with fixture(newer_system=True, mesa_status=404) as f:
    try:
        images.get(f.args)
    except RuntimeError as error:
        assert "persistent Mesa vendor image" in str(error)
    else:
        raise AssertionError("expected an unavailable replacement vendor to keep the paired system")
    assert f.system.read_bytes() == b"original system" and f.sentinel.is_file()
    assert f.downloads == ["system"] and not (f.root / "system.zip").exists()
print("PASS unavailable fallback cannot displace the working system and bundled K pair")

with fixture(newer_system=True, mesa_time=images.T70_MESA_VENDOR_DATETIME - 1) as f:
    try:
        images.get(f.args)
    except RuntimeError:
        pass
    else:
        raise AssertionError("accepted an older K vendor as a fallback")
    assert f.system.read_bytes() == b"original system" and f.sentinel.is_file()
    assert f.downloads == ["system"]
print("PASS older OTA cannot replace the bundled K pair")

with fixture(newer_system=True, persistent=True, mesa_status=404) as f:
    f.cfg["waydroid"]["vendor_mesa_datetime"] = str(f.dates["MAINLINE"] - 1)
    tools.config.save(f.args, f.cfg)
    try:
        images.get(f.args)
    except RuntimeError:
        pass
    else:
        raise AssertionError("accepted a stale installed K vendor as a fallback")
    assert f.system.read_bytes() == b"original system" and f.sentinel.is_file()
    assert f.persistent_vendor.read_bytes() == b"persistent K vendor"
print("PASS stale persistent image cannot replace the bundled K pair")

with fixture(newer_system=True) as f:
    f.gpu.return_value = False
    images.get(f.args)
    assert f.downloads == ["system", "MAINLINE"]
    assert f.system.read_bytes() == b"new system"
    assert f.vendor.read_bytes() == b"original H vendor"
    assert f.persistent_vendor.read_bytes() == b"new persistent K vendor"
    assert not f.sentinel.exists() and f.data.read_bytes() == b"Android app data"
    assert images.mesa_vendor_for_mount(str(f.image_dir), tools.config.load(f.args)) == str(f.persistent_vendor)
print("PASS H-mode system upgrade prepares K fallback without reinstalling the unchanged H vendor")

with fixture(mesa_time=images.T70_MESA_VENDOR_DATETIME + 1) as f:
    images.get(f.args)
    assert f.downloads == ["MAINLINE"] and not f.sentinel.exists()
    assert f.persistent_vendor.read_bytes() == b"new persistent K vendor"
    assert images.mesa_vendor_for_mount(str(f.image_dir), tools.config.load(f.args)) == str(f.persistent_vendor)
    assert f.system.read_bytes() == b"original system" and f.vendor.read_bytes() == b"original H vendor"
print("PASS a newer validated K vendor is installed independently")

with fixture(newer_system=True, mesa_time=images.T70_MESA_VENDOR_DATETIME + 1) as f:
    f.archives["system"] = f.archives["system"].replace(b"new system", b"bad system")
    try:
        images.get(f.args)
    except BadZipFile:
        pass
    else:
        raise AssertionError("accepted a defective Android system ZIP")
    assert f.downloads == ["system"] and not f.persistent_vendor.exists()
    assert f.system.read_bytes() == b"original system" and f.sentinel.is_file()
print("PASS damaged system ZIP never activates or downloads a replacement K vendor")

with fixture(newer_system=True, mesa_time=images.T70_MESA_VENDOR_DATETIME + 1) as f:
    real_replace = os.replace

    def fail_system_swap(source, destination):
        if Path(destination) == f.system:
            raise OSError("simulated write failure")
        real_replace(source, destination)

    with patch.object(images.os, "replace", side_effect=fail_system_swap):
        try:
            images.get(f.args)
        except OSError:
            pass
        else:
            raise AssertionError("expected the simulated system swap to fail")
    current = tools.config.load(f.args)
    assert current["waydroid"]["vendor_mesa_datetime"] == "0"
    assert images.mesa_vendor_for_mount(str(f.image_dir), current) == str(f.packaged)
    assert f.system.read_bytes() == b"original system"
    images.get(f.args)
    current = tools.config.load(f.args)
    assert current["waydroid"]["vendor_mesa_datetime"] == str(f.dates["MAINLINE"])
    assert images.mesa_vendor_for_mount(str(f.image_dir), current) == str(f.persistent_vendor)
    assert f.system.read_bytes() == b"new system"
print("PASS a failed system swap leaves the old K pair selected and can be retried")

with fixture(persistent=True) as f:
    system = f.root / "update-system.zip"
    vendor = f.root / "update-vendor.zip"
    system.write_bytes(f.archives["system"])
    vendor.write_bytes(f.archives["MAINLINE"])
    images.replace(f.args, str(system), f.dates["system"], str(vendor), f.dates["MAINLINE"])
    assert f.downloads == [] and f.sentinel.is_file()
    assert f.persistent_vendor.read_bytes() == b"persistent K vendor"
    assert f.system.read_bytes() == b"original system"
print("PASS Android updater no-op leaves the current images and overlays alone")

with fixture(newer_system=True, persistent=True) as f:
    system = f.root / "update-system.zip"
    vendor = f.root / "update-vendor.zip"
    system.write_bytes(f.archives["system"])
    images.replace(f.args, str(system), f.dates["system"] + 1, str(vendor), 0)
    assert f.downloads == [] and f.sentinel.is_file()
    assert f.system.read_bytes() == b"original system"
print("PASS Android updater cannot claim a newer time for an existing channel payload")

with fixture(newer_system=True, mesa_time=images.T70_MESA_VENDOR_DATETIME + 1) as f:
    system = f.root / "update-system.zip"
    vendor = f.root / "update-vendor.zip"
    system.write_bytes(b"unexpected system ZIP")
    vendor.write_bytes(f.archives["MAINLINE"])
    images.replace(f.args, str(system), f.dates["system"], str(vendor), f.dates["MAINLINE"])
    assert vendor.is_file() and not f.persistent_vendor.exists() and f.sentinel.is_file()
    system.write_bytes(f.archives["system"])
    images.replace(f.args, str(system), f.dates["system"], str(vendor), f.dates["MAINLINE"])
    assert not vendor.exists() and f.downloads == []
    assert f.system.read_bytes() == b"new system"
    assert f.persistent_vendor.read_bytes() == b"new persistent K vendor"
print("PASS joint Android updater rejects a bad pair and reuses an already downloaded valid vendor")

with fixture() as f:
    damaged_archive = f.archives["system"].replace(b"new system", b"bad system")
    try:
        images.install_image(f.args, BytesIO(damaged_archive), str(f.system))
    except BadZipFile:
        pass
    else:
        raise AssertionError("accepted an image with a damaged ZIP member")
    assert f.system.read_bytes() == b"original system" and f.sentinel.is_file()
    assert not list(f.image_dir.glob(".system.img.*"))
print("PASS incomplete extraction leaves the existing image and overlay intact")
