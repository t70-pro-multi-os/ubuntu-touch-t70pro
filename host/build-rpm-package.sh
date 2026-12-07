#!/usr/bin/env bash
set -euo pipefail

usage() {
    printf 'Usage: %s MESA_ARCHIVE SHA256 VERSION OUTPUT_DIR [RELEASE]\n' "$(basename "$0")" >&2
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
    printf 'build-rpm-package: run rpmbuild on ARM64 Fedora or RHEL\n' >&2
    exit 2
}
[[ $(id -u) != 0 ]] || {
    printf 'build-rpm-package: rpmbuild must run as an unprivileged user\n' >&2
    exit 2
}
[[ $expected_sha =~ ^[0-9a-f]{64}$ ]] || {
    printf 'build-rpm-package: SHA256 must be 64 hexadecimal digits\n' >&2
    exit 2
}
[[ $version =~ ^[0-9][A-Za-z0-9._~+]*$ ]] || {
    printf 'build-rpm-package: invalid RPM version\n' >&2
    exit 2
}
[[ $release =~ ^[1-9][0-9]*$ ]] || {
    printf 'build-rpm-package: release must be a positive integer\n' >&2
    exit 2
}
[[ -f $archive && -d $output && -x $(command -v rpmbuild) ]] || {
    printf 'build-rpm-package: archive, output directory, or rpmbuild is unavailable\n' >&2
    exit 2
}

actual_sha=$(sha256sum -- "$archive")
actual_sha=$(printf '%s' "$actual_sha" | cut -d ' ' -f 1)
[[ $actual_sha == "$expected_sha" ]] || {
    printf 'build-rpm-package: archive SHA256 mismatch\n' >&2
    exit 1
}

members=$(tar -tzf "$archive")
while IFS= read -r member; do
    [[ $member != /* && /$member/ != *'/../'* ]] || {
        printf 'build-rpm-package: unsafe archive path %s\n' "$member" >&2
        exit 1
    }
    [[ $member == opt || $member == opt/ || $member == opt/t70-mesa ||
        $member == opt/t70-mesa/* ]] || {
        printf 'build-rpm-package: unexpected archive path %s\n' "$member" >&2
        exit 1
    }
done <<< "$members"

work=$(mktemp -d /tmp/t70-mesa-rpm.XXXXXXXX)
trap 'rm -rf -- "$work"' EXIT
topdir=$work/rpmbuild
mkdir -p "$topdir/BUILD" "$topdir/BUILDROOT" "$topdir/RPMS" \
    "$topdir/SOURCES" "$topdir/SPECS" "$topdir/SRPMS"
cp -- "$archive" "$topdir/SOURCES/t70-mesa-linux-arm64.tar.gz"
cp -- "$host/mesa-run" "$topdir/SOURCES/mesa-run"
sed -e "s/@VERSION@/$version/g" -e "s/@RELEASE@/$release/g" -e "s/@SHA256@/$expected_sha/g" \
    "$host/rpm/t70-mesa-private.spec.in" > "$topdir/SPECS/t70-mesa-private.spec"

rpm_topdir=(--define "_topdir $topdir")
dist=$(rpmbuild "${rpm_topdir[@]}" --eval '%{?dist}')
filename="t70-mesa-private-$version-$release$dist.aarch64.rpm"
destination="$output/$filename"
[[ ! -e $destination && ! -L $destination ]] || {
    printf 'build-rpm-package: output already exists: %s\n' "$destination" >&2
    exit 2
}
rpmbuild -bb "${rpm_topdir[@]}" "$topdir/SPECS/t70-mesa-private.spec"

package="$topdir/RPMS/aarch64/$filename"
[[ -f $package ]] || {
    printf 'build-rpm-package: rpmbuild did not create %s\n' "$filename" >&2
    exit 1
}
staged=$(mktemp "$output/.t70-mesa.XXXXXXXX")
trap 'rm -rf -- "$work"; rm -f -- "$staged"' EXIT
install -m 0644 -- "$package" "$staged"
ln -- "$staged" "$destination"
printf '%s\n' "$destination"
