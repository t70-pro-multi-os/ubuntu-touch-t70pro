#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Check the real Waydroid property generators without starting a container."""

import ast
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace


MANUFACTURER = "ro.soc.manufacturer"
MODEL = "ro.soc.model"


def load_function(source, name, globals_):
    tree = ast.parse(source.read_text())
    function = next(node for node in tree.body
                    if isinstance(node, ast.FunctionDef) and node.name == name)
    exec(compile(ast.Module(body=[function], type_ignores=[]), str(source), "exec"), globals_)
    return globals_[name]


def generated_properties(tree, mode, host_values, overrides, compatible=None):
    with tempfile.TemporaryDirectory() as directory:
        args = SimpleNamespace(work=directory)
        host = SimpleNamespace(host_get=lambda _, key: host_values.get(key, ""),
                               host_list=lambda *_: {})
        gpu = SimpleNamespace(mainline=lambda _: mode == "mesa-gbm",
                              mesa_graphics=lambda _: mode == "mesa",
                              getDriNode=lambda _: (None, None),
                              graphics=lambda _: mode)
        configuration = {"waydroid": {"images_path": "/images"}, "properties": overrides}
        defaults = {"preinstalled_images_paths": ["/images"], "rootfs": "/rootfs",
                    "container_xdg_runtime_dir": "/runtime",
                    "container_pulse_runtime_path": "/runtime/pulse",
                    "container_wayland_display": "wayland-0"}
        tools = SimpleNamespace(config=SimpleNamespace(defaults=defaults, version="test"),
                                helpers=SimpleNamespace(props=host, gpu=gpu,
                                                        protected_display=SimpleNamespace(ready=lambda *_: False)))
        gbinder = SimpleNamespace(ServiceManager=lambda _: SimpleNamespace(
            list_sync=lambda: ["android.hardware.graphics.allocator.IAllocator/default"]))
        dt_compatible = Path(directory) / "compatible"
        if compatible is not None:
            dt_compatible.write_bytes(compatible)
        lxc = tree / "tools/helpers/lxc.py"
        bindings = {"os": os, "tools": tools, "gbinder": gbinder, "Path": lambda _: dt_compatible,
                    "find_host_codec2_stores": lambda: []}
        load_function(lxc, "t70_host_has_mt6789", bindings)
        base = load_function(lxc, "make_base_props", bindings)
        generate = load_function(tree / "tools/helpers/images.py", "make_prop",
                                 {"os": os, "tools": tools, "which": lambda _: None})
        base(args, configuration)
        session = dict.fromkeys(("user_name", "user_id", "group_id", "waydroid_data", "background_start"), "None")
        session["lcd_density"] = "0"
        guest_props = Path(directory) / "waydroid.prop"
        generate(args, session, guest_props)
        return guest_props.read_text().splitlines()


def main(tree):
    actual_soc = {MANUFACTURER: "MediaTek", MODEL: "MT8781V/CA", "ro.soc.serial_number": "test-only"}
    for mode in ("blob", "mesa", "mesa-gbm"):
        props = generated_properties(tree, mode, actual_soc, {})
        assert props.count(MANUFACTURER + "=MediaTek") == 1, mode
        assert props.count(MODEL + "=MT8781V/CA") == 1, mode
        assert not any(line.startswith("ro.soc.serial_number=") for line in props), mode

    stock = {"ro.product.vendor.device": "T70Pro",
             "ro.vendor.mediatek.platform": "MT6789", "ro.board.platform": "mt6789"}
    expected_stock = [MANUFACTURER + "=MediaTek", MODEL + "=Helio G100"]
    legacy_model = "Helio_G99_Mediatek_MT8781V/CA"
    live = {**stock, MANUFACTURER: "Mediatek", MODEL: legacy_model}
    for mode in ("blob", "mesa", "mesa-gbm"):
        props = generated_properties(tree, mode, stock, {})
        assert [line for line in props if line.startswith("ro.soc.")] == expected_stock, mode
        props = generated_properties(tree, mode, {**stock, MODEL: "MT6789"}, {})
        assert props.count(MODEL + "=MT6789") == 1, mode
        assert MODEL + "=Helio G100" not in props, mode
        props = generated_properties(tree, mode, live, {})
        assert [line for line in props if line.startswith("ro.soc.")] == [
            MANUFACTURER + "=Mediatek", MODEL + "=Helio G100"], mode

    props = generated_properties(tree, "mesa", {"ro.product.vendor.device": "T70Pro"}, {},
                                 compatible=b"mediatek,MT6789\0")
    assert [line for line in props if line.startswith("ro.soc.")] == expected_stock

    for bad in ({"ro.board.platform": "mt8781"}, {"ro.vendor.mediatek.platform": ""},
                {"ro.product.vendor.device": "OtherDevice"}):
        props = generated_properties(tree, "mesa", {**stock, **bad}, {})
        assert not any(line.startswith("ro.soc.") for line in props), bad
        props = generated_properties(tree, "mesa", {**live, **bad}, {})
        assert [line for line in props if line.startswith("ro.soc.")] == [
            MANUFACTURER + "=Mediatek", MODEL + "=" + legacy_model], bad

    props = generated_properties(tree, "mesa", live, {MODEL: "Explicit choice"})
    assert [line for line in props if line.startswith("ro.soc.")] == [
        MANUFACTURER + "=Mediatek", MODEL + "=Explicit choice"]

    props = generated_properties(tree, "mesa", {**stock, **actual_soc}, {MODEL: "User choice", MANUFACTURER: ""})
    assert [line for line in props if line.startswith("ro.soc.")] == [
        MODEL + "=User choice", MANUFACTURER + "="]

    props = generated_properties(tree, "mesa", {MODEL: "   unknown ",
                                                MANUFACTURER: "Bad\nro.soc.extra=bad"}, {})
    assert not any(line.startswith("ro.soc.") for line in props)
    props = generated_properties(tree, "mesa", {**stock, MODEL: "unknown",
                                                MANUFACTURER: "Bad\nro.soc.extra=bad"}, {})
    assert [line for line in props if line.startswith("ro.soc.")] == expected_stock
    print("Waydroid SoC defaults, verified T70 fallbacks, explicit settings and invalid host values passed.")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: python3 tests/check-waydroid-soc.py PATCHED_WAYDROID_TREE")
    main(Path(sys.argv[1]))
