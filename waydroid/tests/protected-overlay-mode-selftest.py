#!/usr/bin/env python3
"""Exercise startup decisions from the patched HWC and SurfaceFlinger sources."""

import argparse
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory


PATCHES = Path(__file__).resolve().parents[1] / 'patches'
SF_FILE = Path('services/surfaceflinger/WaydroidTaskStreams.cpp')
HWC_FILE = Path('hwcomposer.cpp')


def apply_to_copy(directory, path, text, patch, strip):
    file = directory / path
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(text)
    subprocess.run(['git', 'apply', strip, PATCHES / patch], cwd=directory, check=True)
    return file.read_text()


def hwc_decision(source):
    match = re.search(r'^\s*pdev->task_streams = [^;]+;', source, re.MULTILINE)
    if match is None:
        raise ValueError('HWC startup assignment missing')
    return ('bool hwcEnabled() { Device device{}; Device* pdev = &device;\n' + match[0]
            + '\nreturn device.task_streams; }')


def sf_decision(source):
    match = re.search(r'^bool WaydroidTaskStreams::enabledByProp\(\) \{.*?^\}', source, re.MULTILINE | re.DOTALL)
    if match is None:
        raise ValueError('SurfaceFlinger startup decision missing')
    return match[0]


def verify(directory, hwc, sf, should_pass):
    source = directory / 'verify.cpp'
    source.write_text(r'''
#include <string>

static int task = -1;
static int overlay = -1;
bool property_get_bool(const std::string& key, bool fallback) {
    int value = key == "persist.waydroid.task_streams" ? task : overlay;
    return value < 0 ? fallback : value != 0;
}
namespace base { constexpr auto GetBoolProperty = property_get_bool; }
struct Device { bool task_streams; };
struct WaydroidTaskStreams { static bool enabledByProp(); };
bool protected_overlay_enabled() { return property_get_bool("persist.waydroid.protected_overlay", false); }
''' + hwc + '\n' + sf + r'''
int main() {
    for (task = -1; task <= 1; ++task) {
        for (overlay = -1; overlay <= 1; ++overlay) {
            bool expected = task == 1 && overlay != 1;
            if (hwcEnabled() != expected || WaydroidTaskStreams::enabledByProp() != expected)
                return 1;
        }
    }
}
''')
    executable = directory / 'verify'
    subprocess.run(['c++', '-std=c++17', '-Wall', '-Wextra', '-Werror', source, '-o', executable], check=True)
    assert subprocess.run([executable]).returncode == (0 if should_pass else 1)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('surfaceflinger', type=Path, help='original WaydroidTaskStreams.cpp')
    parser.add_argument('hwc', type=Path, nargs='+', help='original H or K hwcomposer.cpp files')
    inputs = parser.parse_args()
    original_sf = inputs.surfaceflinger.read_text()
    with TemporaryDirectory() as scratch:
        directory = Path(scratch)
        sf = apply_to_copy(directory, SF_FILE, original_sf,
                           'frameworks-native-waydroid-protected-overlay-mode.patch', '-p1')
        for original_hwc in inputs.hwc:
            original = original_hwc.read_text()
            hwc = apply_to_copy(directory, HWC_FILE, original,
                                'hardware-waydroid-hwcomposer-protected-overlay-mode.patch', '-p2')
            verify(directory, hwc_decision(original), sf_decision(original_sf), should_pass=False)
            verify(directory, hwc_decision(hwc), sf_decision(sf), should_pass=True)
            print(f'PASS {original_hwc.parent} startup selection for all nine property combinations')


if __name__ == '__main__':
    main()
