#!/usr/bin/env bash
set -euo pipefail

usage() {
    printf 'Usage: %s MESA_ARCHIVE SHA256 VERSION OUTPUT_DIR [RELEASE]\n' "${0##*/}" >&2
    exit 2
}

[[ $# == 4 || $# == 5 ]] || usage
host=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)
archive=$(realpath -- "$1")
expected_sha=$(printf '%s' "$2" | tr 'A-F' 'a-f')
version=$3
output=$(realpath -- "$4")
release=${5-1}

[[ $(uname -m) == aarch64 ]] || {
    printf 'build-arch-package: run makepkg on Arch ARM64\n' >&2
    exit 2
}
[[ $(id -u) != 0 ]] || {
    printf 'build-arch-package: makepkg must run as an unprivileged user\n' >&2
    exit 2
}
[[ $expected_sha =~ ^[0-9a-f]{64}$ ]] || {
    printf 'build-arch-package: SHA256 must be 64 hexadecimal digits\n' >&2
    exit 2
}
[[ $version =~ ^[0-9][A-Za-z0-9._+]*$ ]] || {
    printf 'build-arch-package: invalid Arch package version\n' >&2
    exit 2
}
[[ $release =~ ^[1-9][0-9]*$ ]] || {
    printf 'build-arch-package: release must be a positive integer\n' >&2
    exit 2
}
[[ -f $archive && -d $output && -x $(command -v makepkg) ]] || {
    printf 'build-arch-package: archive, output directory, or makepkg is unavailable\n' >&2
    exit 2
}
filename="t70-mesa-private-$version-$release-aarch64.pkg.tar.zst"
destination="$output/$filename"
[[ ! -e $destination && ! -L $destination ]] || {
    printf 'build-arch-package: output already exists: %s\n' "$destination" >&2
    exit 1
}

printf '%s  %s\n' "$expected_sha" "$archive" | sha256sum --check --status || {
    printf 'build-arch-package: archive SHA256 mismatch\n' >&2
    exit 1
}

members=$(tar -tzf "$archive")
while IFS= read -r member; do
    [[ $member != /* && /$member/ != *'/../'* ]] || {
        printf 'build-arch-package: unsafe archive path %s\n' "$member" >&2
        exit 1
    }
    [[ $member == opt || $member == opt/ || $member == opt/t70-mesa ||
        $member == opt/t70-mesa/* ]] || {
        printf 'build-arch-package: unexpected archive path %s\n' "$member" >&2
        exit 1
    }
done <<< "$members"

work=$(mktemp -d "${TMPDIR:-/tmp}/t70-mesa-arch.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
cp -- "$archive" "$work/mesa.tar.gz"
cp -- "$host/mesa-run" "$work/mesa-run"
read -r launcher_sha _ < <(sha256sum < "$work/mesa-run")
sed -e "s/@PKGVER@/$version/g" -e "s/@PKGREL@/$release/g" -e "s/@SHA256@/$expected_sha/g" \
    -e "s/@LAUNCHER_SHA256@/$launcher_sha/g" "$host/arch/PKGBUILD.in" > "$work/PKGBUILD"
cp -- /etc/makepkg.conf "$work/makepkg.conf"
printf "\nPKGEXT='.pkg.tar.zst'\n" >> "$work/makepkg.conf"

(
    cd "$work"
    PKGDEST="$work" makepkg --config "$work/makepkg.conf" --cleanbuild --noconfirm
)

package="$work/$filename"
[[ -f $package ]] || {
    printf 'build-arch-package: makepkg did not create %s\n' "${package##*/}" >&2
    exit 1
}
staged=$(mktemp "$output/.t70-mesa.XXXXXXXX")
trap 'rm -rf -- "$work"; rm -f -- "$staged"' EXIT
install -m 0644 -- "$package" "$staged"
ln -- "$staged" "$destination"
printf '%s\n' "$destination"
