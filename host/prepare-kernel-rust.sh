#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Rust for the T70 kernel (CONFIG_RUST, rust_binder) on an arm64 host: the
# rust-lang 1.82.0 toolchain the stock GKI's Android Rust is based on
# (RUSTC_VERSION in the kernel's build.config.constants), with rust-src, and
# bindgen 0.69.5 built from crates.io. host/build-kleaf.sh hands it to the
# Kleaf workspace's prebuilts.
#   host/prepare-kernel-rust.sh [prefix]     (default T70_TOOLCHAINS/rust-1.82.0)
set -euo pipefail
here="$(cd -- "$(dirname -- "$0")/.." && pwd)"
. "$here/host/paths.sh"
version=1.82.0
bindgen=0.69.5
prefix="${1:-$T70_TOOLCHAINS/rust-$version}"
[[ -x "$prefix/bin/rustc" && -x "$prefix/bin/bindgen" ]] && { echo "$prefix"; exit 0; }
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
for package in "rust-$version-aarch64-unknown-linux-gnu" "rust-src-$version"; do
    url="https://static.rust-lang.org/dist/$package.tar.xz"
    curl -fsSL --retry 5 -o "$work/$package.tar.xz" "$url"
    sha=$(curl -fsSL --retry 5 "$url.sha256" | cut -d" " -f1)
    echo "$sha  $work/$package.tar.xz" | sha256sum --check --quiet
    tar -xJf "$work/$package.tar.xz" -C "$work"
    "$work/$package/install.sh" --prefix="$prefix" --disable-ldconfig > /dev/null
done
PATH="$prefix/bin:$PATH" "$prefix/bin/cargo" install --quiet --locked --root "$prefix" bindgen-cli --version "$bindgen"
"$prefix/bin/rustc" --version >&2
"$prefix/bin/bindgen" --version >&2
echo "$prefix"
