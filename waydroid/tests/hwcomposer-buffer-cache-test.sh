#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
#
# The rules of the hwcomposer's wl_buffer cache, hwcomposer/buffer_cache.h
# (hardware-waydroid-hwcomposer-keep-wl-buffers.patch and
# hardware-waydroid-hwcomposer-idle-wl-buffers-by-time.patch), compiled from
# the tree as it is and run with stand-ins for the buffer and its metadata:
#   waydroid/tests/hwcomposer-buffer-cache-test.sh <hardware/waydroid tree>
# A cached entry stands for the buffer behind its handle only while the
# metadata and the allocation's id match; entries without an id go at a
# geometry change; entries no composition has used for more than kIdleTime
# go.
set -eu
header="$1/hwcomposer/buffer_cache.h"
[ -f "$header" ] || { echo "no $header" >&2; exit 1; }
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
cat > "$T/t.cpp" <<'C'
#include <chrono>
#include <cstdio>
#include <memory>
#include <unordered_map>
#include "buffer_cache.h"
using Clock = std::chrono::steady_clock;
using std::chrono::milliseconds;
struct Meta {
    unsigned w, h, format;
    bool operator==(const Meta &o) const { return w == o.w && h == o.h && format == o.format; }
};
struct Buf { Meta metadata; uint64_t alloc_id; Clock::time_point last_used; };
using Map = std::unordered_map<const void *, std::shared_ptr<Buf>>;
static int fails = 0;
static void check(const char *what, bool ok) { if (!ok) { std::printf("FAIL %s\n", what); fails++; } }
int main() {
    const Meta m{720, 1280, 842094169}, other{720, 1280, 1};
    const Clock::time_point now = Clock::now();
    const Buf b{m, 42, now};
    check("same metadata and id", buffer_cache::same_buffer(b, m, 42));
    check("another allocation behind the handle", !buffer_cache::same_buffer(b, m, 43));
    check("other metadata", !buffer_cache::same_buffer(b, other, 42));
    check("no id now, an id cached", !buffer_cache::same_buffer(b, m, 0));
    const Buf none{m, 0, now};
    check("no id on either side: metadata only", buffer_cache::same_buffer(none, m, 0));

    int k[6];
    Map map;
    map[&k[0]] = std::make_shared<Buf>(Buf{m, 1, now});
    map[&k[1]] = std::make_shared<Buf>(Buf{m, 2, now - buffer_cache::kIdleTime});
    map[&k[2]] = std::make_shared<Buf>(Buf{m, 3, now - buffer_cache::kIdleTime - milliseconds(1)});
    map[&k[3]] = std::make_shared<Buf>(Buf{m, 0, now});
    map[&k[4]] = std::make_shared<Buf>(Buf{m, 4, now - std::chrono::minutes(5)});
    buffer_cache::evict_idle(map, now);
    check("used by this composition stays", map.count(&k[0]) == 1);
    check("idle exactly kIdleTime stays", map.count(&k[1]) == 1);
    check("idle longer goes", map.count(&k[2]) == 0);
    check("idle for minutes goes", map.count(&k[4]) == 0);
    check("no id, used now, stays the idle sweep", map.count(&k[3]) == 1);
    check("the idle time is two seconds", buffer_cache::kIdleTime == milliseconds(2000));
    buffer_cache::evict_unidentified(map);
    check("no id goes at a geometry change", map.count(&k[3]) == 0);
    check("ids stay at a geometry change", map.count(&k[0]) == 1 && map.count(&k[1]) == 1);
    check("nothing else left", map.size() == 2);
    std::printf(fails ? "BUFFER-CACHE-TEST FAILED (%d)\n" : "BUFFER-CACHE-TEST ok\n", fails);
    return fails != 0;
}
C
g++ -std=c++17 -Wall -Wextra -Werror -I"$(dirname "$header")" -o "$T/t" "$T/t.cpp"
"$T/t"
