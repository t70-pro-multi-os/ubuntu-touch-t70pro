#!/usr/bin/env python3
"""Check the installed session helper without requiring a real display."""

import importlib.util
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch


class ProtectedDisplayTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.rootfs = Path(temp.name)
        self.composer = self.rootfs / "vendor/lib64/hw/hwcomposer.waydroid.so"
        self.composer.parent.mkdir(parents=True)
        self.composer.write_bytes(b"\0ro.waydroid.protected_display_ready\0")
        self.session = {
            "xdg_runtime_dir": "/run/user/32011",
            "wayland_display": "wayland-1",
            "user_id": "32011",
        }

    def test_ready_requires_both_actual_peer_and_blitter(self):
        with (patch.object(protected_display.os, "access", return_value=True),
              patch.object(protected_display, "kms_lomiri_peer", return_value=True) as peer,
              patch.object(protected_display.subprocess, "run") as probe):
            probe.return_value.returncode = 0
            self.assertTrue(protected_display.ready(self.session, self.rootfs))
            peer.assert_called_once_with(Path("/run/user/32011/wayland-1"), 32011)
            self.assertEqual(probe.call_args.args[0], [protected_display.KMS_PLANES, "blitter-ready"])
            for code in (1, 127):
                probe.return_value.returncode = code
                self.assertFalse(protected_display.ready(self.session, self.rootfs))
            probe.side_effect = subprocess.TimeoutExpired("blitter-ready", 5)
            self.assertFalse(protected_display.ready(self.session, self.rootfs))
            probe.reset_mock()
            peer.return_value = False
            self.assertFalse(protected_display.ready(self.session, self.rootfs))
            probe.assert_not_called()

    def test_older_vendor_and_invalid_sessions_do_not_probe(self):
        with patch.object(protected_display, "kms_lomiri_peer") as peer:
            for key, value in (("wayland_display", "../wayland-1"),
                               ("wayland_display", "/tmp/wayland-1"),
                               ("xdg_runtime_dir", "/tmp"),
                               ("user_id", "0")):
                self.assertFalse(protected_display.ready({**self.session, key: value}, self.rootfs))
            self.composer.write_bytes(b"\0persist.waydroid.protected_overlay\0")
            self.assertFalse(protected_display.ready(self.session, self.rootfs))
            peer.assert_not_called()


if __name__ == "__main__":
    helper = Path(sys.argv.pop(1)) / "tools/helpers/protected_display.py"
    spec = importlib.util.spec_from_file_location("protected_display", helper)
    protected_display = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(protected_display)
    unittest.main()
