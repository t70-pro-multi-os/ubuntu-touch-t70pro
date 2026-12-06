#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
set -eu
set -o pipefail
export LC_ALL=C

fail() {
    printf 'build-alpine-package: %s\n' "$*" >&2
    exit 1
}

[ "$#" -eq 4 ] || fail 'Usage: build-alpine-package.sh MESA_ARCHIVE SHA256 VERSION OUTPUT_DIR'
[ "$(apk --print-arch)" = aarch64 ] || fail 'run this recipe on Alpine ARM64'
host=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)
archive=$(realpath "$1")
expected=$(printf '%s' "$2" | tr 'A-F' 'a-f')
version=$3
output=$(realpath "$4")
[ -f "$archive" ] && [ -d "$output" ] || fail 'the archive and output directory must exist'
[ "${#expected}" -eq 64 ] || fail 'SHA-256 must contain 64 hexadecimal digits'
case "$expected" in *[!0-9a-f]*) fail 'SHA-256 must contain only hexadecimal digits' ;; esac
apk version --check "$version" >/dev/null || fail "invalid APK version: $version"
printf '%s  %s\n' "$expected" "$archive" | sha256sum -cs || fail 'archive SHA-256 mismatch'

work=$(mktemp -d "${TMPDIR:-/tmp}/t70-mesa-apk.XXXXXXXX")
staged=
trap 'rm -rf -- "$work"; if [ -n "$staged" ]; then rm -f -- "$staged"; fi' EXIT
tar -tzf "$archive" > "$work/members"
while IFS= read -r member; do
    case "/$member/" in *'/../'*) fail "unsafe archive path: $member" ;; esac
    case "$member" in
        opt|opt/|opt/t70-mesa-alpine|opt/t70-mesa-alpine/*) ;;
        *) fail "unexpected archive path: $member" ;;
    esac
done < "$work/members"

mkdir "$work/root"
tar -xzf "$archive" --numeric-owner -C "$work/root"
prefix=$work/root/opt/t70-mesa-alpine
for file in libEGL.so.1 libgbm.so.1 libvulkan_panfrost.so; do
    [ -f "$prefix/lib/$file" ] || fail "missing Mesa library: $file"
done
[ -f "$prefix/share/vulkan/icd.d/panfrost_icd.aarch64.json" ] || fail 'missing PanVK ICD manifest'
find "$prefix" -type l -print > "$work/links"
while IFS= read -r link; do
    case "$(realpath "$link" 2>/dev/null)" in
        "$prefix/"*) ;;
        *) fail "link points outside the private Mesa prefix: $link" ;;
    esac
done < "$work/links"

scanelf -ByRF '%a|%S|%n|%F' "$prefix/lib" > "$work/elf"
awk -F '|' '
    $1 != "EM_AARCH64" { bad=1 }
    $2 != "" && $2 != "-" { bundled[$2]=1 }
    {
        count=split($3, libraries, ",")
        for (i=1; i<=count; i++) {
            lib=libraries[i]
            if (lib == "" || lib == "-") continue
            if (lib !~ /^[A-Za-z0-9_.+-]+$/ || lib ~ /^libc\.so\./ || lib ~ /^ld-linux/) bad=1
            needed[lib]=1
        }
    }
    END {
        if (bad || !needed["libc.musl-aarch64.so.1"]) exit 1
        # Zink can open the loader at runtime even without a DT_NEEDED entry.
        needed["libvulkan.so.1"]=1
        for (lib in needed) if (!bundled[lib]) print "so:" lib
    }
' "$work/elf" > "$work/dependencies" || fail 'expected only ARM64 musl ELF libraries'
depends=$(sort "$work/dependencies" | paste -sd ' ' -)

install -Dm755 "$host/mesa-run" "$prefix/bin/mesa-run"
install -d "$work/root/usr/bin"
ln -s ../../opt/t70-mesa-alpine/bin/mesa-run "$work/root/usr/bin/t70-mesa-run"

name=t70-mesa-alpine
package="$output/$name-$version.apk"
[ ! -e "$package" ] && [ ! -L "$package" ] || fail "output already exists: $package"
staged=$(mktemp "$output/.t70-mesa-apk.XXXXXXXX")
apk mkpkg --files "$work/root" --output "$staged" \
    --info "name:$name" --info "version:$version" --info 'arch:aarch64' \
    --info 'description:Private-prefix Panfrost, PanVK and Zink build for Alpine ARM64' \
    --info 'url:https://mesa3d.org/' --info 'license:MIT' --info "depends:$depends"
chmod 0644 "$staged"
ln -- "$staged" "$package"
printf '%s\n' "$package"
