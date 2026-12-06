#!/usr/bin/env python3
"""Check the RPM private SONAME filter across Mesa/Gallium revisions."""

from pathlib import Path
import re


SPEC = Path(__file__).resolve().parents[1] / "rpm/t70-mesa-private.spec.in"


def main():
    prefix = "%global __requires_exclude "
    line, = [item for item in SPEC.read_text().splitlines() if item.startswith(prefix)]
    pattern = re.compile(line.removeprefix(prefix))

    private = (
        "libgallium-27.0.0-devel.so()(64bit)",
        "libgallium-28.1.2-devel.so()(64bit)",
        "libgallium-29.0.0-devel.so.1()(64bit)",
        "libgallium-28.1.2.so()(64bit)",
        "libgallium-29.0.0-rc2.so()(64bit)",
        "libgallium_dri.so()(64bit)",
        "libgbm.so.1()(64bit)",
        "libEGL_mesa.so.0()(64bit)",
        "libGLX_mesa.so.0()(64bit)",
    )
    public = (
        "libdrm.so.2()(64bit)",
        "libEGL.so.1()(64bit)",
        "libvulkan.so.1()(64bit)",
        "libdrm.so.2(LIBDRM_2.4)(64bit)",
    )

    for requirement in private:
        assert pattern.search(requirement), requirement
    for requirement in public:
        assert not pattern.search(requirement), requirement


if __name__ == "__main__":
    main()
