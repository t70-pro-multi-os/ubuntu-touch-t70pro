#!/usr/bin/env python3
import datetime as dt
from pathlib import Path
import subprocess
import sys
import unittest


FILTER = Path(__file__).resolve().parents[1] / "filter-netflix-drm.py"
UID = 10324
START = dt.datetime.fromisoformat("2026-12-31T23:59:58.200+09:00")
END = START + dt.timedelta(seconds=10)
IN_WINDOW = START + dt.timedelta(seconds=4)
WIDEVINE = tuple(
    int.from_bytes(bytes.fromhex(half), "big", signed=True)
    for half in ("edef8ba979d64ace", "a3c827dcd51d21ed")
)
PACKAGE = f"package:com.netflix.mediaclient uid:{UID}"
HEADERS = (
    "Metrics gathering: enabled", "Restricting to prefix mediadrm.",
    f"Emitting Queue entries more recent than: {int(START.timestamp())}000000000",
)


def clock(instant):
    ticks = f"{int(instant.timestamp())}.{instant.microsecond // 1000:03}"
    wall = f"{instant:%Y-%m-%d %H:%M:%S}.{instant.microsecond // 1000:03} {instant:%z}"
    return f"{ticks} {wall}"


def row(event, properties, *, instant=IN_WINDOW, uid=UID, uuid=WIDEVINE,
        scheme="Widevine Content Protection"):
    stamp = f"{instant:%m-%d %H:%M:%S}.{instant.microsecond // 1000:03}"
    return (
        f"    0: {{mediadrm.{event}, ({stamp}), (, 0, {uid}), ("
        "object_nonce=SYNTHETIC_PRIVATE, session_nonce=SYNTHETIC_PRIVATE, "
        f"uuid_msb={uuid[0]}, uuid_lsb={uuid[1]}, scheme={scheme}, {properties})}}"
    )


def opened(request=6, level=5, **kwargs):
    return row("session_opened", f"requested_security_level={request}, opened_security_level={level}", **kwargs)


def errored(api="openSession", code=36, **kwargs):
    return row("errored", f"api={api}, error_code={code}, oem_err=999", **kwargs)


class MediaMetricsFilter(unittest.TestCase):
    def observe(self, *rows, identity=(PACKAGE,), headers=HEADERS, start=START, end=END):
        result = subprocess.run(
            [sys.executable, FILTER, clock(start), clock(end)],
            input="\n".join((*identity, *headers, *rows)) + "\n",
            text=True, capture_output=True, check=False,
        )
        self.assertNotIn("SYNTHETIC_PRIVATE", result.stdout + result.stderr)
        self.assertNotIn(str(UID), result.stdout + result.stderr)
        self.assertNotIn("oem_err", result.stdout + result.stderr)
        return result

    def verify(self, result, *lines):
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines(), list(lines))
        self.assertEqual(result.stderr, "")

    def rejected(self, result, reason):
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(reason, result.stderr)
        self.assertEqual(result.stdout, "")

    def test_distinguishes_default_explicit_and_actual_level(self):
        self.verify(
            self.observe(opened(6, 1), opened(5, 5), opened(5, 2)),
            "session_opened requested=6 opened=1 events=1",
            "session_opened requested=5 opened=5 events=1",
            "session_opened requested=5 opened=2 events=1",
        )

    def test_counts_repeated_pairs_as_events(self):
        self.verify(self.observe(opened(), opened()), "session_opened requested=6 opened=5 events=2")

    def test_retains_unknown_level_separately_from_open_error(self):
        self.verify(
            self.observe(errored(), opened(6, 0), errored("getSecurityLevel", 39)),
            "drm_error api=openSession error_code=36 events=1",
            "session_opened requested=6 opened=0 events=1",
            "drm_error api=getSecurityLevel error_code=39 events=1",
        )

    def test_separates_license_output_and_decoder_requirement_errors(self):
        self.verify(
            self.observe(
                errored("provideKeyResponse", 20), errored("getKeyRequest", 18),
                errored("requiresSecureDecoderLevel", 4),
            ),
            "drm_error api=provideKeyResponse error_code=20 events=1",
            "drm_error api=getKeyRequest error_code=18 events=1",
            "drm_error api=requiresSecureDecoderLevel error_code=4 events=1",
        )

    def test_keeps_plugin_and_provisioning_events_without_private_fields(self):
        self.verify(
            self.observe(
                row("created", "frontend=1"),
                errored("setPropertyString", 7),
                errored("getProvisionRequest", 36),
                row("errored", "api=provideKeyResponse, error_code=20, security_level=1"),
            ),
            "drm_plugin_created events=1",
            "drm_error api=setPropertyString error_code=7 events=1",
            "drm_error api=getProvisionRequest error_code=36 events=1",
            "drm_error api=provideKeyResponse error_code=20 session_level=1 events=1",
        )

    def test_filters_foreign_uids_nonwidevine_and_unrelated_events(self):
        self.verify(
            self.observe(
                opened(5, 5, uid=10555), errored(uid=10555),
                errored("closeSession"), row("unrelated", "filler=1"),
                opened(uuid=(1, 2), scheme="ClearKey"), opened(1, 1),
            ),
            "session_opened requested=1 opened=1 events=1",
        )

    def test_clock_window_crosses_new_year_and_excludes_boundaries(self):
        self.verify(
            self.observe(
                errored(instant=START - dt.timedelta(milliseconds=1)),
                opened(instant=START), opened(instant=END),
                opened(instant=END + dt.timedelta(milliseconds=1)), opened(),
            ),
            "session_opened requested=6 opened=5 events=1",
        )

    def test_no_events_means_missing_evidence(self):
        self.rejected(self.observe(opened(uid=10555)), "No attributable")

    def test_insists_on_uid_ownership_and_enabled_scoped_dump(self):
        problems = [
            (self.observe(opened(), identity=()), "unverified UID"),
            (self.observe(opened(), identity=(PACKAGE, f"package:other uid:{UID}")), "sole package"),
            (self.observe(opened(), identity=(PACKAGE, PACKAGE)), "sole package"),
            (self.observe(opened(), headers=HEADERS[:2]), "unverified UID"),
            (self.observe(opened(), headers=HEADERS + HEADERS[:1]), "Duplicate"),
        ]
        for result, reason in problems:
            with self.subTest(reason=reason):
                self.rejected(result, reason)

    def test_rejects_bad_rows_without_emitting_partial_results(self):
        problems = [
            (opened(6, 6), "Unrecognized Widevine session levels"),
            (opened(uuid=(1, 2)), "scheme and UUID disagree"),
            (row("session_opened", "requested_security_level=6, requested_security_level=1"), "Duplicate"),
            (errored(code="SYNTHETIC_PRIVATE"), "Unrecognized Widevine error code"),
            (row("errored", "api=provideKeyResponse, error_code=20, security_level=6"),
             "Unrecognized Widevine error session level"),
        ]
        for payload, reason in problems:
            with self.subTest(reason=reason):
                self.rejected(self.observe(opened(), payload), reason)

    def test_wrong_clock_offset_or_duration_is_rejected(self):
        self.rejected(self.observe(opened(), end=START + dt.timedelta(minutes=4)), "window")
        self.rejected(self.observe(opened(), end=END.astimezone(dt.timezone.utc)), "window")


if __name__ == "__main__":
    unittest.main()
