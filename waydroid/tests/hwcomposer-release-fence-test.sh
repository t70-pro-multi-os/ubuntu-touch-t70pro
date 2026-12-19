#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
#
# The release fences of the hwcomposer's ordinary wl_buffers,
# hwcomposer/release_fence.cpp (hardware-waydroid-hwcomposer-release-fences.patch
# and hardware-waydroid-hwcomposer-release-per-attachment.patch; the protected
# buffers of the later patches are protected-release-selftest.py's), compiled
# from the tree as it is and run with stand-ins for sw_sync, the properties
# and the compositor's wl_buffer.release:
#   waydroid/tests/hwcomposer-release-fence-test.sh <hardware/waydroid tree>
# Each attachment gets a fence; each wl_buffer.release signals the oldest
# unsignalled attachment of that buffer and no other's, so a buffer attached
# again and still shown keeps its newest fence; a buffer that compositions no
# longer attach is signalled once the release timeout has passed since it was
# replaced, and one still attached never is; SHM buffers get none; a buffer
# that goes leaves nothing behind.
set -eu
src="$1/hwcomposer"
[ -f "$src/release_fence.cpp" ] || { echo "no $src/release_fence.cpp" >&2; exit 1; }
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
mkdir -p "$T/cutils" "$T/libsync" "$T/log"
# The file and its header as they are, next to a small wayland-hwc.h.
cp "$src/release_fence.cpp" "$src/release_fence.h" "$T/"
cat > "$T/wayland-client.h" <<'H'
#pragma once
struct wl_buffer { int id; };
struct wl_buffer_listener { void (*release)(void *data, struct wl_buffer *buffer); };
H
cat > "$T/wayland-hwc.h" <<'H'
#pragma once
#include <cstdint>
#include <memory>
#include <mutex>
#include <unordered_map>
#include <cerrno>
#include "release_fence.h"
struct buffer {
    struct wl_buffer *wl_buffer = nullptr;
    struct wl_conn *conn = nullptr;
    bool isShm = false;
    bool protected_content = false;
    std::shared_ptr<release_timeline> release;
};
struct wl_conn {
    bool proxies_valid = true;
    std::mutex release_mutex;
    std::unordered_map<struct wl_buffer *, std::shared_ptr<release_timeline>> releases;
    std::unordered_map<struct wl_buffer *, std::shared_ptr<buffer>> pending_protected_buffers;
    std::unordered_map<struct wl_buffer *, protected_scene_attachment> pending_scene_attachments;
    uint64_t release_composition = 0;
};
H
cat > "$T/cutils/properties.h" <<'H'
#pragma once
#include <cstdint>
inline bool property_get_bool(const char *, bool d) { return d; }
inline int32_t property_get_int32(const char *, int32_t d) { return d; }
H
cat > "$T/log/log.h" <<'H'
#pragma once
#include <cstdio>
#define ALOGE(...) (fprintf(stderr, __VA_ARGS__), fputc('\n', stderr))
H
cat > "$T/libsync/sw_sync.h" <<'H'
#pragma once
/* A stand-in: timelines and fences are real file descriptors (so close() works),
 * their values kept here. */
#include <map>
#include <mutex>
#include <utility>
#include <unistd.h>
#include <sys/eventfd.h>
inline std::mutex &fake_mutex() { static std::mutex m; return m; }
inline std::map<int, unsigned> &fake_timelines() { static std::map<int, unsigned> m; return m; }
inline std::map<int, std::pair<int, unsigned>> &fake_fences() { static std::map<int, std::pair<int, unsigned>> m; return m; }
inline int sw_sync_timeline_create() { std::lock_guard l(fake_mutex()); int fd = eventfd(0, 0); fake_timelines()[fd] = 0; return fd; }
inline int sw_sync_timeline_inc(int fd, unsigned count) { std::lock_guard l(fake_mutex()); fake_timelines()[fd] += count; return 0; }
inline int sw_sync_fence_create(int fd, const char *, unsigned value) {
    std::lock_guard l(fake_mutex()); int f = eventfd(0, 0); fake_fences()[f] = {fd, value}; return f;
}
inline bool fake_signalled(int fence) {
    std::lock_guard l(fake_mutex());
    auto [tl, point] = fake_fences().at(fence);
    return fake_timelines()[tl] >= point;
}
H
cat > "$T/t.cpp" <<'C'
#include <atomic>
#include <cstdio>
#include <thread>
#include "wayland-hwc.h"
#include <libsync/sw_sync.h>
using Clock = std::chrono::steady_clock;
static int fails = 0;
static void check(const char *what, bool ok) { if (!ok) { std::printf("FAIL %s\n", what); fails++; } }
int main() {
    wl_conn conn;
    wl_buffer wa{1}, wb{2}, wc{3}, wd{4};
    auto make = [&](wl_buffer *w) {
        auto buf = std::make_shared<buffer>();
        buf->wl_buffer = w;
        buf->conn = &conn;
        return buf;
    };
    const auto a = make(&wa), b = make(&wb), shm = make(&wc), d = make(&wd);
    shm->isShm = true;

    /* Composition 0: a and b. */
    int a1 = buffer_release_fence(a);
    int b1 = buffer_release_fence(b);
    check("a fence for an attachment", a1 >= 0 && b1 >= 0);
    check("not signalled while the host holds it", !fake_signalled(a1) && !fake_signalled(b1));
    check("none for an SHM copy", buffer_release_fence(shm) == -1);
    sweep_release_fences(&conn);

    /* Composition 1: a again (still shown), b replaced. The host drops a's
     * first import. */
    int a2 = buffer_release_fence(a);
    sweep_release_fences(&conn);
    release_listener.release(&conn, &wa);
    check("a release signals the oldest attachment", fake_signalled(a1));
    check("not the attachment still shown", !fake_signalled(a2));
    check("and no other buffer's", !fake_signalled(b1));

    /* Composition 2: a again. b was replaced moments ago. */
    int a3 = buffer_release_fence(a);
    sweep_release_fences(&conn);
    check("a replaced buffer waits for its release a while", !fake_signalled(b1));

    /* Composition 3: a again, long after b went, and after a has been shown
     * a long time. */
    b->release->replaced -= std::chrono::milliseconds(150);
    int a4 = buffer_release_fence(a);
    a->release->replaced = Clock::now() - std::chrono::seconds(1);
    sweep_release_fences(&conn);
    check("past the timeout since it was replaced, it is signalled", fake_signalled(b1));
    check("a buffer still attached never times out", !fake_signalled(a4));

    release_listener.release(&conn, &wa);
    release_listener.release(&conn, &wa);
    check("each release signals one more attachment, oldest first", fake_signalled(a2) && fake_signalled(a3) && !fake_signalled(a4));
    release_listener.release(&conn, &wa);
    release_listener.release(&conn, &wa);
    int a5 = buffer_release_fence(a);
    check("the newest goes with its own release", fake_signalled(a4));
    check("a release before an attachment does not count for it", !fake_signalled(a5));

    /* The buffer goes: its entry goes with it; a late release finds nothing. */
    std::weak_ptr<release_timeline> gone = a->release;
    forget_release_timeline(a.get());
    check("forgotten by the connection", conn.releases.count(&wa) == 0 && conn.releases.size() == 1);
    check("its timeline closed", gone.expired());
    release_listener.release(&conn, &wa);

    /* wl_buffer.release on the dispatch thread for each attachment, while the
     * compose thread attaches the buffer composition after composition. */
    constexpr int n = 2000;
    std::atomic<int> attached{0};
    std::thread dispatch([&] {
        for (int released = 0; released < n;) {
            if (released < attached.load()) {
                release_listener.release(&conn, &wd);
                released++;
            }
        }
    });
    int last = -1;
    for (int i = 0; i < n; i++) {
        last = buffer_release_fence(d);
        attached++;
        sweep_release_fences(&conn);
    }
    dispatch.join();
    check("every attachment signalled once the host released each", fake_signalled(last));
    check("and the count kept", d->release->signaled == d->release->created && d->release->created == n);
    std::printf(fails ? "RELEASE-FENCE-TEST FAILED (%d)\n" : "RELEASE-FENCE-TEST ok\n", fails);
    return fails != 0;
}
C
g++ -std=c++17 -Wall -Wextra -Werror -pthread -I"$T" -o "$T/t" "$T/t.cpp" "$T/release_fence.cpp"
"$T/t"
