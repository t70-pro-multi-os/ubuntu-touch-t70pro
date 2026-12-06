#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
set -euo pipefail
export LC_ALL=C

fail() {
    printf 'build-deb-package: %s\n' "$*" >&2
    exit 1
}

[[ $# == 4 ]] || fail 'Usage: build-deb-package.sh MESA_ARCHIVE SHA256 VERSION OUTPUT_DIR'
[[ $(dpkg --print-architecture) == arm64 ]] || fail 'run this recipe in the target ARM64 distribution'
host=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)
archive=$(realpath -- "$1")
expected=$(printf '%s' "$2" | tr 'A-F' 'a-f')
version=$3
output=$(realpath -- "$4")
[[ -f $archive && -d $output ]] || fail 'the archive and output directory must exist'
[[ $expected =~ ^[0-9a-f]{64}$ ]] || fail 'SHA-256 must be 64 hexadecimal digits'
dpkg --validate-version "$version" || fail "invalid package version: $version"
read -r actual _ < <(sha256sum < "$archive")
[[ $actual == "$expected" ]] || fail 'archive SHA-256 mismatch'

name=t70-mesa-private
package="$output/${name}_${version#*:}_arm64.deb"
[[ ! -e $package && ! -L $package ]] || fail "output already exists: $package"
work=$(mktemp -d "${TMPDIR:-/tmp}/t70-mesa-deb.XXXXXXXX")
staged=
trap 'rm -rf -- "$work"; if [[ -n $staged ]]; then rm -f -- "$staged"; fi' EXIT
cd "$work"
tree=debian/$name
mkdir -p "$tree/DEBIAN"
tar -tzf "$archive" > members
while IFS= read -r member; do
    case "/$member/" in *'/../'*) fail "unsafe archive path: $member" ;; esac
    case "$member" in
        opt|opt/|opt/t70-mesa|opt/t70-mesa/*) ;;
        *) fail "unexpected archive path: $member" ;;
    esac
done < members
tar -xzf "$archive" --no-same-owner -C "$tree"

prefix=$tree/opt/t70-mesa
libdir=
for candidate in "$prefix"/{lib64,lib,lib/aarch64-linux-gnu}; do
    [[ -f $candidate/libvulkan_panfrost.so ]] || continue
    [[ -z $libdir || $candidate -ef $libdir ]] || fail 'multiple PanVK library directories'
    libdir=$candidate
done
[[ -n $libdir && -f $libdir/libgbm.so.1 && -f $libdir/libEGL_mesa.so.0 ]] || fail 'missing PanVK, GBM or GLVND EGL Mesa library'
[[ -f $prefix/share/vulkan/icd.d/panfrost_icd.aarch64.json && -f $prefix/share/glvnd/egl_vendor.d/50_mesa.json ]] \
    || fail 'missing PanVK or EGL loader manifest'
real_prefix=$(realpath "$prefix")
while IFS= read -r -d '' link; do
    case "$(realpath -e "$link")" in
        "$real_prefix/"*) ;;
        *) fail "private library symlink escapes the package: $link" ;;
    esac
done < <(find "$prefix" -type l -print0)

mapfile -d '' -t objects < <(find "$prefix" -type f -name '*.so*' -print0 | sort -z)
readelf -hW "${objects[@]}" | awk '/Machine:/ && $2 != "AArch64" { bad=1 } END { exit bad }' \
    || fail 'expected only ARM64 Mesa libraries'

cat > debian/control <<'CONTROL'
Source: t70-mesa-private
Section: libs
Priority: optional
Maintainer: Local Mesa Integration <local@example.invalid>

Package: t70-mesa-private
Architecture: arm64
Description: Private-prefix Panfrost, PanVK and Zink build for ARM64
CONTROL

# Make shlibdeps resolve versioned private libraries without publishing their SONAMEs.
readelf -dW "${objects[@]}" | awk -v package="$name" '
    /[(]SONAME[)]/ {
        gsub(/[][]/, "", $NF)
        if ($NF ~ /[.]so[.][0-9]/) {
            sub(/[.]so[.]/, " ", $NF)
            print $NF, package
        }
    }
' | sort -u > "$tree/DEBIAN/shlibs"
dependencies=$(dpkg-shlibdeps -O -S"$tree" -l"$libdir" -x"$name" "${objects[@]}")
depends=${dependencies#shlibs:Depends=}
[[ $dependencies == shlibs:Depends=* && $depends == *libc6* ]] || fail 'could not determine glibc dependencies'
rm -- "$tree/DEBIAN/shlibs"

# GLVND dispatch and Zink open these libraries independently of DT_NEEDED.
depends="libegl1, libgles2, libvulkan1, $depends"
if [[ -f $libdir/libGLX_mesa.so.0 ]]; then depends="libgl1, libglx0, $depends"; fi
install -Dm755 "$host/mesa-run" "$prefix/bin/mesa-run"
install -d "$tree/usr/bin"
ln -s ../../opt/t70-mesa/bin/mesa-run "$tree/usr/bin/t70-mesa-run"
installed_size=$(du -sk -c "$tree/opt" "$tree/usr" | awk 'END {print $1}')
cat > "$tree/DEBIAN/control" <<CONTROL
Package: $name
Version: $version
Architecture: arm64
Maintainer: Local Mesa Integration <local@example.invalid>
Section: libs
Priority: optional
Depends: $depends
Installed-Size: $installed_size
Description: Private-prefix Panfrost, PanVK and Zink build for ARM64
 Provides an opt-in Mesa driver build under /opt/t70-mesa.
CONTROL
(
    cd "$tree"
    find opt usr -type f -print0 | sort -z | xargs -0 md5sum > DEBIAN/md5sums
)
staged=$(mktemp "$output/.t70-mesa-deb.XXXXXXXX")
dpkg-deb --root-owner-group --build "$tree" "$staged"
chmod 0644 "$staged"
ln -- "$staged" "$package"
printf '%s\n' "$package"
