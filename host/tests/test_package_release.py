#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Check native builder release arguments and output selection without package tools."""

import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
from tempfile import TemporaryDirectory
import unittest


HOST = Path(__file__).resolve().parents[1]

MAKEPKG = """\
#!/usr/bin/env bash
set -euo pipefail
source ./PKGBUILD
actual_rel=$pkgrel
if [[ ${FIXTURE_WRONG_RELEASE:-0} == 1 ]]; then actual_rel=${pkgrel}0; fi
printf '%s\n' "$pkgname $pkgver $pkgrel" > "${PKGDEST}/$pkgname-$pkgver-$actual_rel-aarch64.pkg.tar.zst"
"""

RPMBUILD = """\
#!/usr/bin/env bash
set -euo pipefail
dist=${FIXTURE_RPM_DIST-.fc44}
if [[ $1 == --define ]]; then
    [[ $3 == --eval && $4 == '%{?dist}' ]]
    printf '%s\n' "$dist"
    exit 0
fi
[[ $1 == -bb && $2 == --define ]]
top=${3#_topdir }
version=$(awk '/^Version:/ {print $2}' "$4")
release=$(awk '/^Release:/ {print $2}' "$4")
pkgrel=${release%'%{?dist}'}
[[ "$release" == "$pkgrel%{?dist}" ]]
actual_rel=$pkgrel
if [[ ${FIXTURE_WRONG_RELEASE:-0} == 1 ]]; then actual_rel=${pkgrel}0; fi
mkdir -p "$top/RPMS/aarch64"
printf '%s\n' "t70-mesa-private $version $pkgrel$dist" > \
    "$top/RPMS/aarch64/t70-mesa-private-$version-$actual_rel$dist.aarch64.rpm"
"""


class PackageReleaseTest(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        bin_path = self.root / "bin"
        bin_path.mkdir()
        self.output = self.root / "out"
        self.output.mkdir()
        self.archive = self.root / "mesa.tar.gz"
        with tarfile.open(self.archive, "w:gz") as package:
            package.addfile(tarfile.TarInfo("opt/t70-mesa"))
        self.checksum = hashlib.sha256(self.archive.read_bytes()).hexdigest()
        self.env = dict(os.environ, PATH=f"{bin_path}:{os.environ['PATH']}",
                        TMPDIR=str(self.root), LC_ALL="C")
        self.env.pop("FIXTURE_WRONG_RELEASE", None)
        self.env.pop("FIXTURE_RPM_DIST", None)
        real_cp = shutil.which("cp")
        for name, command in {
            "uname": '#!/bin/sh\n[ "$1" = -m ] && printf "aarch64\\n"\n',
            "id": '#!/bin/sh\n[ "$1" = -u ] && printf "1000\\n"\n',
            "cp": f'#!/bin/sh\nif [ "$2" = /etc/makepkg.conf ]; then : > "$3"; else exec "{real_cp}" "$@"; fi\n',
            "makepkg": MAKEPKG,
            "rpmbuild": RPMBUILD,
        }.items():
            tool = bin_path / name
            tool.write_text(command)
            tool.chmod(0o755)

    def build(self, kind, version, *release, **environment):
        return subprocess.run([HOST / f"build-{kind}-package.sh", self.archive, self.checksum,
                               version, self.output, *release], check=False, text=True,
                              errors="backslashreplace", capture_output=True,
                              env={**self.env, **environment})

    def test_arch_retains_old_package_and_builds_new_release(self):
        version = "27.0.0.r20261206.g98d14f2b4bd4"
        original = self.output / f"t70-mesa-private-{version}-1-aarch64.pkg.tar.zst"
        upgraded = self.output / f"t70-mesa-private-{version}-2-aarch64.pkg.tar.zst"
        result = self.build("arch", version)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), str(original))
        before = original.read_bytes()
        result = self.build("arch", version, "2", FIXTURE_WRONG_RELEASE="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(upgraded.name, result.stderr)
        self.assertEqual(list(self.output.iterdir()), [original])
        result = self.build("arch", version, "2")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), str(upgraded))
        self.assertEqual(upgraded.read_text(), f"t70-mesa-private {version} 2\n")
        self.assertEqual(original.read_bytes(), before)
        result = self.build("arch", version, "2")
        self.assertIn("output already exists", result.stderr)

    def test_rpm_preserves_distribution_suffix_and_selects_exact_release(self):
        version = "27.0.0~git20261206.98d14f2b4bd4"
        result = self.build("rpm", version)
        self.assertEqual(result.returncode, 0, result.stderr)
        original = self.output / f"t70-mesa-private-{version}-1.fc44.aarch64.rpm"
        self.assertEqual(result.stdout.strip(), str(original))
        before = original.read_bytes()
        result = self.build("rpm", version, "2", FIXTURE_WRONG_RELEASE="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(f"{version}-2.fc44.aarch64.rpm", result.stderr)
        self.assertEqual(list(self.output.iterdir()), [original])
        result = self.build("rpm", version, "2")
        self.assertEqual(result.returncode, 0, result.stderr)
        upgraded = self.output / f"t70-mesa-private-{version}-2.fc44.aarch64.rpm"
        self.assertEqual(result.stdout.strip(), str(upgraded))
        self.assertEqual(upgraded.read_text(), f"t70-mesa-private {version} 2.fc44\n")
        self.assertEqual(original.read_bytes(), before)
        result = self.build("rpm", version, "2")
        self.assertIn("output already exists", result.stderr)
        result = self.build("rpm", version, "2", FIXTURE_RPM_DIST="")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), str(self.output / f"t70-mesa-private-{version}-2.aarch64.rpm"))

    def test_rejects_invalid_release(self):
        for kind in ("arch", "rpm"):
            for release in ("", "0", "01", "-2", "2.fc44"):
                with self.subTest(kind=kind, release=release):
                    result = self.build(kind, "27.0.0", release)
                    self.assertEqual(result.returncode, 2)
                    self.assertIn("release must be a positive integer", result.stderr)
        self.assertEqual(list(self.output.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
