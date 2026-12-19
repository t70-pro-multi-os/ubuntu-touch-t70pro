// SPDX-License-Identifier: GPL-3.0-or-later
//
// hwcomposer/gralloc_dmabuf_fds.h
// (hardware-waydroid-hwcomposer-validate-plane-fds.patch), with stand-ins
// for fstatfs and fstat so that numbered descriptors act as a metadata fd,
// a clear dma-buf, two descriptors of one protected dma-buf, a second
// protected dma-buf and a dma-buf whose identity cannot be read:
//
//   c++ -std=c++17 -I <hardware/waydroid tree> -o gralloc-plane-fds-test \
//       waydroid/tests/gralloc-plane-fds-test.cpp && ./gralloc-plane-fds-test
//
// gralloc_data_fds keeps the dma-bufs of a handle in order, once each,
// skips other descriptors and fails on one it cannot identify.
// gralloc_layout_planes gives every plane of the mapper's layout a dma-buf:
// one buffer for all planes, or one per plane when the counts match, and
// refuses layouts that disagree with the descriptors or do not fit the
// protocol's 32-bit offsets and strides.
#include <cassert>
#include <cerrno>
#include <fcntl.h>
#include <sys/eventfd.h>
#include <sys/stat.h>
#include <sys/vfs.h>
#include <unistd.h>

#include <linux/magic.h>

namespace {
constexpr int metadata = 10010;
constexpr int clear_buffer = 10011;
constexpr int secure_luma = 10012;
constexpr int secure_luma_duplicate = 10013;
constexpr int secure_chroma = 10014;
constexpr int broken_identity = 10015;

int fixture_fstatfs(int fd, struct statfs *fs) {
    if (fd < metadata || fd > broken_identity)
        return fstatfs(fd, fs);
    *fs = {};
    fs->f_type = fd == metadata ? ANON_INODE_FS_MAGIC : DMA_BUF_MAGIC;
    return 0;
}

int fixture_fstat(int fd, struct stat *info) {
    assert(fd != metadata);
    if (fd < metadata || fd > broken_identity)
        return fstat(fd, info);
    if (fd == broken_identity) {
        errno = EIO;
        return -1;
    }
    *info = {};
    info->st_dev = 12;
    info->st_ino = fd == secure_luma_duplicate ? secure_luma : fd;
    return 0;
}
}

#define fstatfs fixture_fstatfs
#define fstat fixture_fstat
#include "hwcomposer/gralloc_dmabuf_fds.h"
#undef fstatfs
#undef fstat

struct layout {
    int64_t offsetInBytes;
    int64_t strideInBytes;
};

int main() {
    using namespace waydroid::gralloc;

    const int host_file = open("/proc/self/status", O_RDONLY | O_CLOEXEC);
    const int event = eventfd(0, EFD_CLOEXEC);
    assert(host_file >= 0 && event >= 0);
    const int ordinary[] = {metadata, clear_buffer};
    const auto ordinary_fds = gralloc_data_fds(ordinary, 2);
    assert((ordinary_fds == std::vector<int>{clear_buffer}));
    const auto rgba = gralloc_layout_planes(std::vector<layout>{{0, 7680}}, *ordinary_fds);
    assert(rgba && rgba->size() == 1 && rgba->front().fd == clear_buffer);

    const int shared[] = {metadata, secure_luma, secure_luma_duplicate};
    const auto shared_fds = gralloc_data_fds(shared, 3);
    assert((shared_fds == std::vector<int>{secure_luma}));
    const auto tiled = gralloc_layout_planes(
        std::vector<layout>{{0, 1920}, {2088960, 1920}}, *shared_fds);
    assert(tiled && tiled->size() == 2 && tiled->back().fd == secure_luma);
    assert(tiled->back().offset == 2088960 && tiled->back().stride == 1920);
    assert(!gralloc_layout_planes(std::vector<layout>{{0, 1920}, {0, 1920}}, *shared_fds));

    const int split[] = {metadata, secure_chroma, event, secure_luma, secure_luma_duplicate};
    const auto split_fds = gralloc_data_fds(split, 5);
    assert((split_fds == std::vector<int>{secure_chroma, secure_luma}));
    const auto split_planes = gralloc_layout_planes(
        std::vector<layout>{{128, 1920}, {0, 960}}, *split_fds);
    assert(split_planes && split_planes->front().fd == secure_chroma &&
           split_planes->back().fd == secure_luma);
    assert(!gralloc_layout_planes(std::vector<layout>{{0, 1920}, {4096, 960}}, *split_fds));
    assert(!gralloc_layout_planes(std::vector<layout>{{0, 1920}}, *split_fds));

    const int metadata_only[] = {metadata, host_file, event};
    const auto rejected = gralloc_data_fds(metadata_only, 3);
    assert(rejected && rejected->empty());
    const int bad_fd[] = {metadata, clear_buffer, -1};
    assert(!gralloc_data_fds(bad_fd, 3));
    const int bad_identity[] = {metadata, clear_buffer, broken_identity};
    assert(!gralloc_data_fds(bad_identity, 3));

    assert(!gralloc_layout_planes(std::vector<layout>{}, *ordinary_fds));
    assert(!gralloc_layout_planes(std::vector<layout>{{-1, 1920}}, *ordinary_fds));
    assert(!gralloc_layout_planes(std::vector<layout>{{0, 0}}, *ordinary_fds));
    assert(!gralloc_layout_planes(std::vector<layout>{{INT64_MAX, 1920}}, *ordinary_fds));
    assert(!gralloc_layout_planes(std::vector<layout>{{0, INT64_MAX}}, *ordinary_fds));
    assert(!gralloc_layout_planes(std::vector<layout>(5, {2, 2}), *ordinary_fds));
    assert(close(event) == 0 && close(host_file) == 0);
}
