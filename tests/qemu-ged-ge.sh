#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
#
# ged_ge, the kernel module that serves /proc/ged in the panfrost GPU mode
# (modules/panfrost.vendor_dlkm.add), under QEMU with the image's kernel:
#
#   tests/qemu-ged-ge.sh prepare <work> [<Kleaf dist>]   Linux arm64: gcc and a static libc,
#                                                        busybox-static, depmod, cpio
#   tests/qemu-ged-ge.sh run <work>                      qemu-system-aarch64
#
# prepare packs an initramfs with busybox, tests/ged-ge/ged_ge_test.c (built
# with the kernel tree's ged_bridge_id.h; T70_KDM names the tree, default
# kernel_device_modules-6.12 of the dist's Kleaf workspace) and, from the
# dist (default T70_KLEAF_DIST, host/paths.sh), ged_ge.ko, ged.ko and the modules
# ged.ko needs, in their load order. run boots it three times:
# - ged_ge alone, after system_heap only: the test's checks of /proc/ged pass
#   (the gralloc_extra commands as MediaTek's user space sends them, the
#   dma-buf name, the other commands' answers, what is refused);
# - ged first: the kernel refuses ged_ge (both export ged_get_segment_id);
# - ged_ge first: the kernel refuses ged the same way, and /proc/ged still
#   passes the checks.
# QEMU has no MediaTek GPU, so ged registers its driver and probes nothing;
# its module is loaded all the same, which is what the refusal is about.
set -euo pipefail
port="$(cd -- "$(dirname -- "$0")/.." && pwd)"
. "$port/host/paths.sh"
cmd="${1:?prepare or run}"
work="$(realpath -m "${2:?work directory}")"

prepare() {
    local dist kdm root m
    dist="$(realpath "${1:-$T70_KLEAF_DIST}")"
    kdm="${T70_KDM:-$(dirname "$(dirname "$(dirname "$dist")")")/kernel_device_modules-6.12}"
    for m in Image ged.ko ged_ge.ko system_heap.ko; do
        [ -f "$dist/$m" ] || { echo "no $dist/$m" >&2; exit 1; }
    done
    [ -f "$kdm/drivers/gpu/mediatek/ged/include/ged_bridge_id.h" ] ||
        { echo "no kernel_device_modules tree in $kdm (T70_KDM)" >&2; exit 1; }
    rm -rf "$work"
    root="$work/root"
    mkdir -p "$root/bin" "$root/mod" "$root/proc" "$root/sys" "$root/dev" "$work/depmod/lib/modules/0.0"
    cp "$(command -v busybox)" "$root/bin/busybox"
    "${CC:-gcc}" -static -O2 -Wall -I"$kdm/drivers/gpu/mediatek/ged/include" \
        -o "$root/ged_ge_test" "$port/tests/ged-ge/ged_ge_test.c"

    # What ged.ko needs, first to last.
    ln -s "$dist"/*.ko "$work/depmod/lib/modules/0.0/"
    depmod -b "$work/depmod" 0.0 2> /dev/null
    grep '^ged\.ko:' "$work/depmod/lib/modules/0.0/modules.dep" | cut -d: -f2 | tr ' ' '\n' |
        grep . | tac > "$root/mod/before.list"
    rm -rf "$work/depmod"
    for m in ged.ko ged_ge.ko $(cat "$root/mod/before.list"); do
        cp -L "$dist/$m" "$root/mod/$m"
        # Unsigned modules without their debug info, as tools/dlkm-modules.py.
        [ "$(tail -c 28 "$root/mod/$m" | tr -d '\000')" = "~Module signature appended~" ] ||
            "${STRIP:-llvm-strip}" --strip-debug "$root/mod/$m"
    done
    cat > "$root/init" <<'INIT'
#!/bin/busybox sh
b=/bin/busybox
$b mount -t proc proc /proc
$b mount -t sysfs sys /sys
$b mount -t devtmpfs dev /dev
order=$($b sed -n 's/.*ged_test=\([a-z_]*\).*/\1/p' /proc/cmdline)
echo "VM kernel $($b uname -r), order $order"
ins() {
    if $b insmod "/mod/$1"; then echo "VM insmod $1: loaded"; else echo "VM insmod $1: REFUSED"; fi
}
needed() { for m in $($b cat /mod/before.list); do ins "$m"; done; }
case "$order" in
    ge) ins system_heap.ko; ins ged_ge.ko ;;
    ged_first) needed; ins ged.ko; ins ged_ge.ko ;;
    ge_then_ged) needed; ins ged_ge.ko; ins ged.ko ;;
esac
echo "VM modules: $($b sed -n 's/^\(ged[a-z_]*\) .*/\1/p' /proc/modules | $b tr '\n' ' ')"
if [ -e /proc/ged ] && $b grep -q '^ged_ge ' /proc/modules; then
    /ged_ge_test
    echo "VM test exit $?"
fi
$b dmesg | $b grep -E "duplicate symbol|ged_ge:|WARNING|BUG:|Oops|Call trace" | $b sed 's/^/VM kernel: /'
echo "VM done"
$b poweroff -f
INIT
    chmod 755 "$root/init"
    (cd "$root" && find . | LC_ALL=C sort | cpio -o -H newc --quiet | gzip -1) > "$work/initramfs.cpio.gz"
    cp "$dist/Image" "$work/Image"
    echo "prepared $work: ged_ge.ko, and ged.ko with the $(grep -c . "$root/mod/before.list") modules it needs"
    rm -rf "$root"
}

boot() {
    local order="$1" accel log="$work/serial-$1.log" qemu
    if [ "$(uname -s)" = Darwin ]; then accel="-accel hvf -cpu host"
    elif [ -w /dev/kvm ]; then accel="-accel kvm -cpu host"
    else accel="-accel tcg,thread=multi -cpu max"; fi
    # shellcheck disable=SC2086
    qemu-system-aarch64 -M virt,gic-version=3 $accel -m 2048 -smp 4 -nographic -no-reboot \
        -kernel "$work/Image" -initrd "$work/initramfs.cpio.gz" \
        -append "console=ttyAMA0 earlycon=pl011,mmio32,0x09000000 printk.devkmsg=on panic=5 rdinit=/init ged_test=$order" \
        < /dev/null > "$log" 2>&1 &
    qemu=$!
    for _ in $(seq 300); do
        kill -0 $qemu 2> /dev/null || break
        sleep 1
    done
    kill $qemu 2> /dev/null && echo "FAIL: $order: no power off within 300 s" || true
    wait $qemu 2> /dev/null || true
}

run() {
    local ok=1 order marker
    [ -f "$work/Image" ] && [ -f "$work/initramfs.cpio.gz" ] || { echo "$work: not prepared" >&2; exit 1; }
    expect() {
        order="$1"
        shift
        for marker in "$@"; do
            if grep -aqF "$marker" "$work/serial-$order.log"; then echo "ok: $order: $marker"
            else echo "FAIL: $order: $marker"; ok=0; fi
        done
        if grep -aq "Kernel panic\|VM kernel: .*\(WARNING\|BUG:\|Oops\|Call trace\)" "$work/serial-$order.log"; then
            echo "FAIL: $order: kernel trouble"; grep -a -m5 "Kernel panic\|VM kernel: " "$work/serial-$order.log"; ok=0
        fi
    }
    for order in ge ged_first ge_then_ged; do boot "$order"; done
    expect ge "VM insmod ged_ge.ko: loaded" "VM modules: ged_ge " "GED_GE_TEST ok" "VM done"
    expect ged_first "VM insmod ged.ko: loaded" \
        "ged_ge: exports duplicate symbol ged_get_segment_id (owned by ged)" \
        "VM insmod ged_ge.ko: REFUSED" "VM modules: ged " "VM done"
    expect ge_then_ged "VM insmod ged_ge.ko: loaded" \
        "ged: exports duplicate symbol ged_get_segment_id (owned by ged_ge)" \
        "VM insmod ged.ko: REFUSED" "VM modules: ged_ge " "GED_GE_TEST ok" "VM done"
    grep -ah "GED_GE_TEST [0-9]" "$work"/serial-*.log | sort -u
    [ $ok = 1 ] && echo "T70_QEMU_GED_GE ok"
}

case "$cmd" in
    prepare) prepare "${3:-}" ;;
    run) run ;;
    *) echo "unknown command $cmd" >&2; exit 2 ;;
esac
