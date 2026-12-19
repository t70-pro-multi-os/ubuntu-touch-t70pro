#!/usr/bin/env python3
"""Run the HWC's gralloc format decision against a mocked mapper."""

import argparse
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory


PATCHES = Path(__file__).resolve().parents[1] / 'patches'
FD_PATCH = 'hardware-waydroid-hwcomposer-validate-plane-fds.patch'
P010_PATCH = 'hardware-waydroid-hwcomposer-linear-p010.patch'
P010_VALIDATION_PATCH = 'hardware-waydroid-hwcomposer-validate-reported-p010.patch'

FIXTURE = r'''
#include <algorithm>
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <optional>
#include <sstream>
#include <string>
#include <vector>
#include <drm_fourcc.h>
#include <system/graphics-base-v1.0.h>
#include <system/graphics-base-v1.1.h>

struct buffer_metadata { uint32_t height, width, pixel_stride, format; };
struct native_handle { int numFds; int data[4]; };
using buffer_handle_t = const native_handle *;

namespace android {
using status_t = int;
constexpr status_t OK = 0;
namespace ui {
struct PlaneLayout {
    int64_t offsetInBytes, strideInBytes, widthInSamples, heightInSamples, sampleIncrementInBits;
};
}
struct GraphicBufferMapper {
    uint32_t format = 0;
    uint64_t modifier = DRM_FORMAT_MOD_LINEAR;
    status_t format_status = -1, modifier_status = OK, layouts_status = OK;
    std::vector<ui::PlaneLayout> layouts;
    static GraphicBufferMapper &get() { static GraphicBufferMapper mapper; return mapper; }
    status_t getPixelFormatFourCC(buffer_handle_t, uint32_t *out) { *out = format; return format_status; }
    status_t getPixelFormatModifier(buffer_handle_t, uint64_t *out) { *out = modifier; return modifier_status; }
    status_t getPlaneLayouts(buffer_handle_t, std::vector<ui::PlaneLayout> *out) {
        *out = layouts;
        return layouts_status;
    }
    status_t getUsage(buffer_handle_t, uint64_t *out) { *out = 0; return OK; }
};
}

namespace waydroid::gralloc {
std::optional<std::vector<int>> gralloc_data_fds(const int *fds, int count) {
    return std::vector<int>(fds, fds + count);
}
'''

CHECKS = r'''
int main() {
    using android::GraphicBufferMapper;
    using android::ui::PlaneLayout;
    auto &mapper = GraphicBufferMapper::get();
    constexpr native_handle handle{1, {-1}};
    constexpr buffer_metadata standard{1080, 1920, 1920, HAL_PIXEL_FORMAT_YCBCR_P010};
    const std::vector<PlaneLayout> p010_layout{{0, 3840, 1920, 1080, 16}, {4147200, 3840, 960, 540, 32}};
    dmabuf_description description;
    std::string report;
    const auto describe = [&](buffer_metadata metadata) {
        return describe_gralloc_buffer(&handle, metadata, &description, &report);
    };
    const buffer_metadata implementation_defined{
            1080, 1920, 1920, HAL_PIXEL_FORMAT_IMPLEMENTATION_DEFINED};

    mapper.layouts = p010_layout;
    if (!describe(standard)) return 1;
    assert(description.fourcc == DRM_FORMAT_P010 && description.modifier == DRM_FORMAT_MOD_LINEAR);
    assert(description.planes.size() == 2 && description.planes[1].offset == 4147200);
    mapper.format_status = android::OK;
    assert(describe(standard));
    mapper.modifier_status = -1;
    assert(!describe(standard));
    mapper.modifier_status = android::OK;
    mapper.modifier = DRM_FORMAT_MOD_INVALID;
    assert(!describe(standard));
    mapper.modifier = kModifierMtk16L32S;
    assert(!describe(standard));
    mapper.modifier = DRM_FORMAT_MOD_LINEAR;
    mapper.layouts[1].strideInBytes = 3838;
    assert(!describe(standard));
    mapper.layouts = p010_layout;
    mapper.layouts[1].sampleIncrementInBits = 16;
    assert(!describe(standard));
    mapper.layouts_status = -1;
    mapper.layouts = p010_layout;
    assert(!describe(standard));
    mapper.layouts_status = android::OK;
    mapper.layouts[1].offsetInBytes = 0;
    assert(!describe(standard));
    mapper.layouts = p010_layout;
    mapper.format = DRM_FORMAT_P010;
    assert(describe(standard));
    assert(describe(implementation_defined));
    mapper.modifier_status = -1;
    if (describe(standard)) return 2;
    assert(!describe(implementation_defined));
    mapper.modifier_status = android::OK;
    mapper.modifier = DRM_FORMAT_MOD_INVALID;
    assert(!describe(standard));
    mapper.modifier = kModifierMtk16L32S;
    assert(!describe(standard));
    mapper.modifier = DRM_FORMAT_MOD_LINEAR;
    mapper.layouts[1].sampleIncrementInBits = 16;
    assert(!describe(standard));
    assert(!describe(implementation_defined));
    mapper.layouts = p010_layout;
    mapper.layouts.pop_back();
    assert(!describe(standard));
    mapper.layouts = p010_layout;
    mapper.format = DRM_FORMAT_NV12;
    assert(!describe(standard));
    mapper.format = DRM_FORMAT_P010;
    for (uint32_t format : {kMtkFormatUfo, kMtkFormatUfo10BitH, kMtkFormatUfo10BitV,
                           kMtkFormatNv12Blk10BitH, kMtkFormatNv12Blk10BitV}) {
        assert(!describe({1080, 1920, 1920, format}));
    }
    mapper.format_status = -1;
    mapper.layouts.clear();
    assert(describe({1080, 1920, 1920, kMtkFormatNv12Blk}));
    assert(description.fourcc == DRM_FORMAT_NV12 && description.modifier == kModifierMtk16L32S);
    assert(description.planes.size() == 2 && description.planes[1].offset == 2088960);
}
'''


def compile_and_run(directory, android, handler, fd_header, expected_status):
    planes = fd_header[fd_header.index('struct dmabuf_plane {'):fd_header.index('inline std::optional')]
    layout = fd_header[fd_header.index('template <typename Layout>'):]
    description = handler[handler.index('namespace {\n/* MediaTek'):handler.index('/* Each kind of buffer once')]
    source = directory / 'verify.cpp'
    source.write_text(FIXTURE + planes + layout + description + '} // namespace\n' + CHECKS)
    binary = directory / 'verify'
    # GCC 15 takes "layout.offsetInBytes < 0 || ... > UINT32_MAX" in the
    # header's template for a template name without its keyword; other
    # compilers do not know the warning's name.
    subprocess.run(['c++', '-std=c++17', '-Wall', '-Wextra', '-Werror',
                    '-Wno-unknown-warning-option', '-Wno-missing-template-keyword',
                    '-I', android / 'external/libdrm/include/drm',
                    '-I', android / 'system/core/libsystem/include', source, '-o', binary], check=True)
    assert subprocess.run([binary]).returncode == expected_status


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('android', type=Path, help='AOSP checkout providing the SDK 36 headers')
    parser.add_argument('hwc', type=Path, nargs='+', help='H/K hwcomposer directories before the patch')
    inputs = parser.parse_args()
    for hwc in inputs.hwc:
        with TemporaryDirectory() as scratch:
            directory = Path(scratch)
            source = directory / 'gralloc_handler.cpp'
            fd_header = directory / 'gralloc_dmabuf_fds.h'
            source.write_bytes((hwc / source.name).read_bytes())
            if (hwc / fd_header.name).is_file():
                fd_header.write_bytes((hwc / fd_header.name).read_bytes())
            else:
                subprocess.run(['git', 'apply', '-p2', PATCHES / FD_PATCH], cwd=directory, check=True)
            compile_and_run(directory, inputs.android, source.read_text(), fd_header.read_text(), 1)
            subprocess.run(['git', 'apply', '-p2', PATCHES / P010_PATCH], cwd=directory, check=True)
            compile_and_run(directory, inputs.android, source.read_text(), fd_header.read_text(), 2)
            subprocess.run(['git', 'apply', '-p2', PATCHES / P010_VALIDATION_PATCH], cwd=directory, check=True)
            compile_and_run(directory, inputs.android, source.read_text(), fd_header.read_text(), 0)
            print(f'PASS {hwc}: inferred and reported P010 require the same layout metadata')


if __name__ == '__main__':
    main()
