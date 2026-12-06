#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Exercise the patched HWC release_fence.cpp with an emulated compositor and sw_sync."""

import argparse
import os
from pathlib import Path
import shlex
import subprocess
from tempfile import TemporaryDirectory


WAYLAND = """\
#pragma once
struct wl_buffer {};
struct wl_buffer_listener { void (*release)(void*, wl_buffer*); };
"""

HWC = """\
#pragma once
#include <mutex>
#include <unordered_map>
#include "release_fence.h"

struct buffer {
    struct wl_buffer *wl_buffer = nullptr;
    wl_conn *conn = nullptr;
    bool isShm = false;
    bool protected_content = false;
    std::shared_ptr<release_timeline> release;
    ~buffer() { forget_release_timeline(this); }
};

struct wl_conn {
    bool proxies_valid = true;
    std::mutex release_mutex;
    std::unordered_map<wl_buffer*, std::shared_ptr<release_timeline>> releases;
    std::unordered_map<wl_buffer*, std::shared_ptr<buffer>> pending_protected_buffers;
    std::unordered_map<wl_buffer*, protected_scene_attachment> pending_scene_attachments;
    uint64_t release_composition = 0;
};
"""

TEST = """\
#include "wayland-hwc.h"
#include <cassert>
#include <cerrno>
#include <fcntl.h>
#include <string_view>
#include <thread>

static bool enable_ordinary = true;
static bool fail_fence = false;
static bool fail_timeline = false;
static unsigned int last_created = 0;
static std::unordered_map<int, unsigned int> increments;

bool property_get_bool(const char*, bool) { return enable_ordinary; }
int property_get_int32(const char*, int) { return 0; }
int sw_sync_timeline_create() {
    if (fail_timeline) {
        errno = ENOSYS;
        return -1;
    }
    return open("/dev/null", O_RDONLY);
}
int sw_sync_fence_create(int, const char*, unsigned int point) {
    if (fail_fence) return -1;
    last_created = point;
    return open("/dev/null", O_RDONLY);
}
int sw_sync_timeline_inc(int fd, unsigned int count) {
    increments[fd] += count;
    return 0;
}

static auto make_buffer(wl_conn& conn, wl_buffer& proxy, bool protected_content) {
    auto buf = std::make_shared<buffer>();
    buf->conn = &conn;
    buf->wl_buffer = &proxy;
    buf->protected_content = protected_content;
    return buf;
}

static void pass_timeout(wl_conn& conn) {
    sweep_release_fences(&conn);
    sweep_release_fences(&conn);
    std::this_thread::sleep_for(std::chrono::milliseconds(2));
    sweep_release_fences(&conn);
}

static void test_window_release() {
    wl_conn conn;
    wl_buffer protected_proxy, ordinary_proxy, failed_proxy;
    auto protected_buf = make_buffer(conn, protected_proxy, true);
    auto ordinary_buf = make_buffer(conn, ordinary_proxy, false);
    assert((buffer_release_fence(ordinary_buf) >= 0) == enable_ordinary);
    fail_fence = true;
    assert(buffer_release_fence(protected_buf) == -1);
    assert(conn.pending_protected_buffers.empty());
    fail_fence = false;
    assert(buffer_release_fence(protected_buf) >= 0 && last_created == 1);
    assert(buffer_release_fence(protected_buf) >= 0 && last_created == 2);
    std::weak_ptr<buffer> pending = protected_buf;
    protected_buf.reset(); // Evict the buffer while the host is still using it.
    pass_timeout(conn);
    assert(!pending.expired());
    assert(pending.lock()->release->signaled == 0);
    if (enable_ordinary) assert(ordinary_buf->release->signaled == 1);
    release_listener.release(&conn, &protected_proxy);
    assert(pending.lock()->release->signaled == 1);
    release_listener.release(&conn, &protected_proxy);
    assert(pending.expired());
    assert(conn.releases.count(&protected_proxy) == 0);

    auto failed = make_buffer(conn, failed_proxy, true);
    fail_timeline = true;
    assert(buffer_release_fence(failed) == -1);
    assert(conn.pending_protected_buffers.empty());
    fail_timeline = false;
    assert(buffer_release_fence(failed) >= 0);
    pending = failed;
    failed.reset();
    conn.proxies_valid = false;
    clear_disconnected_releases(&conn);
    assert(pending.expired());
    assert(conn.releases.empty());
}

static void test_scene_release() {
    wl_conn conn;
    wl_buffer first_proxy, second_proxy, later_proxy;
    auto first = make_buffer(conn, first_proxy, true);
    auto second = make_buffer(conn, second_proxy, true);
    auto later = make_buffer(conn, later_proxy, true);
    fail_fence = true;
    assert(!make_protected_scene_fence());
    fail_fence = false;

    auto first_fence = make_protected_scene_fence();
    auto second_fence = make_protected_scene_fence();
    auto unsubmitted = make_protected_scene_fence();
    assert(first_fence && second_fence && unsubmitted);
    const int unsubmitted_timeline = unsubmitted->timeline.fd;
    const unsigned int prior = increments[unsubmitted_timeline];
    assert(!register_protected_scene_attachments(conn, {{first, first_fence}, {first, unsubmitted}}));
    assert(!register_protected_scene_attachments(conn, {{first, first_fence}, {second, first_fence}}));
    assert(conn.pending_scene_attachments.empty());
    assert(!first_fence->submitted && !unsubmitted->submitted);
    unsubmitted.reset();
    assert(increments[unsubmitted_timeline] == prior + 1);

    assert(register_protected_scene_attachments(conn, {{first, first_fence}, {second, second_fence}}));
    auto blocked = make_protected_scene_fence();
    assert(blocked);
    assert(!register_protected_scene_attachments(conn, {{first, blocked}}));
    assert(!blocked->submitted);
    std::weak_ptr<buffer> first_pending = first;
    std::weak_ptr<buffer> second_pending = second;
    first.reset();
    second.reset();
    pass_timeout(conn);
    assert(!first_pending.expired() && !second_pending.expired());
    assert(first_fence->timeline.signaled == 0 && second_fence->timeline.signaled == 0);

    release_listener.release(&conn, &second_proxy);
    assert(second_pending.expired());
    assert(second_fence->timeline.signaled == 1 && first_fence->timeline.signaled == 0);
    assert(!register_protected_scene_attachments(conn, {{later, second_fence}}));
    release_listener.release(&conn, &first_proxy);
    assert(first_pending.expired() && first_fence->timeline.signaled == 1);

    assert(register_protected_scene_attachments(conn, {{later, blocked}}));
    std::weak_ptr<buffer> later_pending = later;
    later.reset();
    conn.proxies_valid = false;
    clear_disconnected_releases(&conn);
    assert(later_pending.expired() && conn.pending_scene_attachments.empty());
    assert(blocked->timeline.signaled == 0);
}

int main(int argc, char** argv) {
    enable_ordinary = argc == 1 || std::string_view(argv[1]) != "disable-ordinary";
    test_window_release();
    test_scene_release();
}
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('hwcomposer', type=Path, help='source directory after applying the HWC patches')
    source = parser.parse_args().hwcomposer.resolve()
    with TemporaryDirectory(prefix='t70-protected-release-test.') as scratch:
        work = Path(scratch)
        headers = {
            'wayland-client.h': WAYLAND,
            'wayland-hwc.h': HWC,
            'cutils/properties.h': 'bool property_get_bool(const char*, bool);\nint property_get_int32(const char*, int);\n',
            'libsync/sw_sync.h': 'int sw_sync_timeline_create();\nint sw_sync_fence_create(int, const char*, unsigned int);\nint sw_sync_timeline_inc(int, unsigned int);\n',
            'log/log.h': '#define ALOGE(...) ((void)0)\n',
            'release_fence.cpp': (source / 'release_fence.cpp').read_text(),
            'release_fence.h': (source / 'release_fence.h').read_text(),
            'test.cpp': TEST,
        }
        for name, contents in headers.items():
            path = work / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(contents)
        compiler = shlex.split(os.environ.get('CXX', 'c++'))
        subprocess.run([*compiler, '-std=c++20', '-Wall', '-Wextra', '-Werror', '-pthread', '-I.',
                        'release_fence.cpp', 'test.cpp', '-o', 'test'], cwd=work, check=True)
        for args in ([], ['disable-ordinary']):
            subprocess.run([work / 'test', *args], check=True, timeout=10)
    print('Protected Wayland release tests passed')


if __name__ == '__main__':
    main()
