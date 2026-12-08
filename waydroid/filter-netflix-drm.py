#!/usr/bin/env python3
"""Summarize app-scoped Widevine metrics from two read-only stdout streams.

Pass the before/after guest clock snapshots as arguments. Stdin must start
with the complete package list for the already resolved Netflix UID
(`cmd package list packages -U --user USER --uid UID`), followed by
`dumpsys media.metrics --prefix mediadrm. --since START_SECONDS`.
Keep the streams local to the observation host and do not save the input.
"""

from collections import Counter
import datetime as dt
import re
import sys


APP = "com.netflix.mediaclient"
PREFIX = "mediadrm."
WIDEVINE_SCHEME = "Widevine Content Protection"
WIDEVINE_UUID = tuple(
    str(int.from_bytes(bytes.fromhex(half), "big", signed=True))
    for half in ("edef8ba979d64ace", "a3c827dcd51d21ed")
)
CLOCK = re.compile(
    r"([0-9]{10})\.([0-9]{3}) ([0-9]{4}-[0-9]{2}-[0-9]{2} "
    r"[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}) ([+-][0-9]{4})"
)
STAMP = r"[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}"
EVENT = r"mediadrm\.(created|session_opened|errored)"
ROW_PREFIX = re.compile(rf"\s*[0-9]+: \{{{EVENT}(?:,|\b)")
ROW = re.compile(
    rf"\s*[0-9]+: \{{{EVENT}, \(({STAMP})\), "
    r"\([^,]*, -?[0-9]+, ([0-9]+)\), \((.*)\)\}"
)
PACKAGE = re.compile(rf"package:{re.escape(APP)} uid:([1-9][0-9]{{0,9}})")
FIELDS = {
    "scheme", "uuid_msb", "uuid_lsb", "requested_security_level",
    "opened_security_level", "api", "error_code", "security_level",
}
APIS = {
    "createPlugin", "openSession", "getSecurityLevel", "getKeyRequest",
    "provideKeyResponse", "requiresSecureDecoder", "requiresSecureDecoderLevel",
    "getProvisionRequest", "provideProvisionResponse", "getHdcpLevels",
    "getPropertyString", "setPropertyString", "isCryptoSchemeSupported",
}


def clock(value):
    """Validate the dual clock format used by the previous recorder."""
    parts = CLOCK.fullmatch(value)
    if parts is None:
        raise ValueError("Invalid guest clock snapshot")
    seconds, millis, wall, offset = parts.groups()
    try:
        sample = dt.datetime.strptime(f"{wall} {offset}", "%Y-%m-%d %H:%M:%S.%f %z")
    except ValueError as error:
        raise ValueError("Invalid guest clock snapshot") from error
    elapsed = sample - dt.datetime(1970, 1, 1, tzinfo=dt.timezone.utc)
    if (elapsed.days * 86400 + elapsed.seconds, elapsed.microseconds // 1000) != (
        int(seconds), int(millis),
    ):
        raise ValueError("Guest clock fields disagree")
    return int(seconds), sample


def in_window(stamp, start, end):
    valid = []
    for year in {start.year, end.year}:
        try:
            instant = dt.datetime.strptime(f"{year}-{stamp}", "%Y-%m-%d %H:%M:%S.%f")
        except ValueError:
            continue
        valid.append(instant.replace(tzinfo=start.tzinfo))
    if not valid:
        raise ValueError("Invalid metrics timestamp")
    return any(start < instant < end for instant in valid)


def summarize_event(event, payload):
    fields = {}
    for entry in payload.split(", "):
        key, sep, value = entry.partition("=")
        if sep and key in FIELDS:
            if key in fields:
                raise ValueError("Duplicate DRM metrics fields")
            fields[key] = value

    uuid = fields.get("uuid_msb"), fields.get("uuid_lsb")
    scheme = fields.get("scheme")
    if scheme != WIDEVINE_SCHEME and uuid != WIDEVINE_UUID:
        return None
    if scheme != WIDEVINE_SCHEME or uuid != WIDEVINE_UUID:
        raise ValueError("DRM scheme and UUID disagree")

    if event == "created":
        return "drm_plugin_created"

    if event == "session_opened":
        request = fields.get("requested_security_level", "")
        opened = fields.get("opened_security_level", "")
        if not re.fullmatch(r"[1-6]", request) or not re.fullmatch(r"[0-5]", opened):
            raise ValueError("Unrecognized Widevine session levels")
        # Level 0 means the framework did not learn the actual level.
        return f"session_opened requested={request} opened={opened}"

    api = fields.get("api")
    if api not in APIS:
        return None
    code = fields.get("error_code", "")
    if not re.fullmatch(r"[0-9]{1,3}", code):
        raise ValueError("Unrecognized Widevine error code")
    level = fields.get("security_level")
    if level is not None and not re.fullmatch(r"[0-5]", level):
        raise ValueError("Unrecognized Widevine error session level")
    session = f" session_level={level}" if level is not None else ""
    return f"drm_error api={api} error_code={code}{session}"


def analyze(start_arg, end_arg, lines):
    start_seconds, start = clock(start_arg)
    _, end = clock(end_arg)
    if start.utcoffset() != end.utcoffset() or not dt.timedelta(0) < end - start <= dt.timedelta(minutes=3):
        raise ValueError("Guest clock window is inconsistent or exceeds three minutes")

    required = {
        f"Restricting to prefix {PREFIX}",
        f"Emitting Queue entries more recent than: {start_seconds}000000000",
        "Metrics gathering: enabled",
    }
    headers = set()
    uid = None
    counts = Counter()
    for raw in lines:
        line = raw.rstrip("\r\n")
        if line.startswith("package:"):
            match = PACKAGE.fullmatch(line)
            if headers or uid is not None or match is None or not 10000 <= int(match[1]) <= 2147483647:
                raise ValueError("Expected Netflix as the sole package for the resolved UID")
            uid = match[1]
        elif line in required:
            if line in headers:
                raise ValueError("Duplicate media.metrics header")
            headers.add(line)
        elif ROW_PREFIX.match(line):
            match = ROW.fullmatch(line)
            if match is None or uid is None or headers != required:
                raise ValueError("Unrecognized metrics row or unverified UID/dump")
            event, stamp, row_uid, payload = match.groups()
            if row_uid == uid and in_window(stamp, start, end):
                summary = summarize_event(event, payload)
                if summary is not None:
                    counts[summary] += 1

    if headers != required or uid is None:
        raise ValueError("Missing verified package identity or time-filtered metrics dump")
    if not counts:
        raise ValueError("No attributable Netflix Widevine event in the observation window")
    return counts


def main():
    if len(sys.argv) != 3:
        sys.exit("Expected two quoted guest clock snapshots")
    try:
        counts = analyze(sys.argv[1], sys.argv[2], sys.stdin)
    except ValueError as error:
        sys.exit(error)
    for summary, count in counts.items():
        print(f"{summary} events={count}")


if __name__ == "__main__":
    main()
