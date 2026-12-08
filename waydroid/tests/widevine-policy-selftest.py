#!/usr/bin/env python3
"""Exercise the Widevine policy from the patched Android framework source."""

import argparse
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory


PATCH = Path(__file__).resolve().parents[1] / "patches/frameworks-av-waydroid-widevine-l3.patch"
SOURCE = Path("drm/libmediadrm/DrmHalAidl.cpp")

MOCKS = r"""
#include <cassert>
#include <cstdint>
#include <cstring>

constexpr int OK = 0;
struct ScopedAStatus {
    bool isOk() const { return true; }
    int getExceptionCode() const { return 0; }
    int getServiceSpecificError() const { return 0; }
};
namespace ndk { using ::ScopedAStatus; }
void ALOGW(char const*, int, int) {}

struct Plugin {
    ndk::ScopedAStatus setPropertyString(char const* property, char const* value) {
        assert(strcmp(property, "securityLevel") == 0);
        assert(strcmp(value, "L3") == 0);
        ++requests;
        return {};
    }
    int requests = 0;
};

bool displayReady;
int widevineOverride;
int overlayOverride;
bool property_get_bool(char const* key, bool fallback) {
    if (strcmp(key, "ro.waydroid.protected_display_ready") == 0)
        return displayReady;
    if (strcmp(key, "persist.waydroid.widevine_l1") == 0)
        return widevineOverride < 0 ? fallback : widevineOverride != 0;
    assert(strcmp(key, "persist.waydroid.protected_overlay") == 0);
    return overlayOverride < 0 ? fallback : overlayOverride != 0;
}
"""

CASES = r"""
int main() {
    constexpr uint8_t widevine[] = {
        0xed, 0xef, 0x8b, 0xa9, 0x79, 0xd6, 0x4a, 0xce,
        0xa3, 0xc8, 0x27, 0xdc, 0xd5, 0x1d, 0x21, 0xed
    };
    constexpr uint8_t clearKey[] = {
        0xe2, 0x71, 0x9d, 0x58, 0xa9, 0x85, 0xb3, 0xc9,
        0x78, 0x1a, 0xb0, 0x30, 0xaf, 0x78, 0xd3, 0x0e
    };
    for (int ready = 0; ready <= 1; ++ready) {
        displayReady = ready != 0;
        for (widevineOverride = -1; widevineOverride <= 1; ++widevineOverride) {
            for (overlayOverride = -1; overlayOverride <= 1; ++overlayOverride) {
                Plugin plugin;
                const bool allowL1 = widevineOverride < 0 ? displayReady : widevineOverride != 0;
                const bool allowOverlay = overlayOverride < 0 ? displayReady : overlayOverride != 0;
                applyPolicy(clearKey, OK, &plugin);
                applyPolicy(widevine, -1, &plugin);
                assert(plugin.requests == 0);
                applyPolicy(widevine, OK, &plugin);
                assert(plugin.requests == int(!allowL1 || !allowOverlay));
            }
        }
    }
}
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("drm_hal", type=Path, help="unpatched AOSP DrmHalAidl.cpp")
    args = parser.parse_args()
    with TemporaryDirectory() as scratch:
        directory = Path(scratch)
        drm_hal = directory / SOURCE
        drm_hal.parent.mkdir(parents=True)
        drm_hal.write_bytes(args.drm_hal.read_bytes())
        subprocess.run(["git", "apply", PATCH], cwd=directory, check=True)
        source = drm_hal.read_text()
        policy = re.search(
            r"^    static const(?:expr)? uint8_t kWidevineUuid.*?(?=^    return DrmStatus)",
            source, re.MULTILINE | re.DOTALL,
        )
        if policy is None:
            raise RuntimeError("Patched Android Widevine policy missing")
        program = directory / "verify.cpp"
        program.write_text(
            MOCKS + "void applyPolicy(uint8_t const* uuid, int mInitCheck, Plugin* mPlugin) {\n"
            + policy.group(0) + "}\n" + CASES
        )
        binary = directory / "verify"
        subprocess.run(["c++", "-std=c++17", "-Wall", "-Wextra", "-Werror", program, "-o", binary],
                       check=True)
        subprocess.run([binary], check=True)
    print("Widevine UUID recognition and 18 protected-display policy combinations passed")


if __name__ == "__main__":
    main()
