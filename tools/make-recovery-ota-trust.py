#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Write the sole pinned certificate used by T70 recovery to verify OTA packages."""

import argparse
import hashlib
from pathlib import Path
import re
import ssl
import subprocess
import zipfile


def create_archive(certificate, expected_digest, output):
    pem = certificate.read_text(encoding="ascii").strip()
    if not re.fullmatch(
        r"-----BEGIN CERTIFICATE-----\n(?:[A-Za-z0-9+/=]+\n)+-----END CERTIFICATE-----", pem
    ):
        raise ValueError("Expected one PEM public certificate")
    der = subprocess.check_output(
        ["openssl", "x509", "-outform", "DER"], input=pem.encode("ascii")
    )
    if hashlib.sha256(der).hexdigest() != expected_digest.lower():
        raise ValueError("Recovery OTA certificate SHA-256 does not match its pin")
    with zipfile.ZipFile(output, "x") as archive:
        archive.writestr(zipfile.ZipInfo("releasekey.x509.pem"), ssl.DER_cert_to_PEM_cert(der))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("certificate", type=Path)
    parser.add_argument("sha256")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    try:
        create_archive(args.certificate, args.sha256, args.output)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"{parser.prog}: {error}\n")
