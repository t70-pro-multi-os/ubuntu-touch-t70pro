#!/usr/bin/env python3
"""Render the T70 AV1 policy for a vendor with no working FFmpeg AV1 backend."""

import argparse
from pathlib import Path
import sys
from xml.etree import ElementTree as ET


FFMPEG_LIST = "media_codecs_ffmpeg_c2.xml"
AV1_POLICY = "media_codecs_waydroid_av1_limits.xml"
AV1_NAME = "c2.ffmpeg.av1.decoder"
AV1_MIME = "video/av01"


def disabled_policy(vendor_etc, ffmpeg_list):
    codec_list = ET.parse(vendor_etc / "media_codecs.xml").getroot()
    includes = [node.get("href") for node in codec_list.findall("Include")]
    if includes.count(FFMPEG_LIST) != 1 or includes.count(AV1_POLICY) != 1:
        raise ValueError("Expected one FFmpeg codec list and one AV1 policy include")
    if includes.index(AV1_POLICY) <= includes.index(FFMPEG_LIST):
        raise ValueError("The AV1 policy must follow the FFmpeg codec declaration")

    declarations = ET.parse(ffmpeg_list).findall(f"./Decoders/MediaCodec[@name='{AV1_NAME}']")
    if len(declarations) != 1 or declarations[0].get("type") != AV1_MIME:
        raise ValueError("Expected one FFmpeg AV1 decoder declaration")
    if "update" in declarations[0].attrib or "domain" in declarations[0].attrib:
        raise ValueError("Unexpected FFmpeg AV1 declaration with an update or enabling domain")

    policy_path = vendor_etc / AV1_POLICY
    policy = ET.parse(policy_path).getroot()
    updates = policy.findall(f"./Decoders/MediaCodec[@name='{AV1_NAME}']")
    if (policy.tag != "Included" or len(policy) != 1 or len(policy[0]) != 1
            or len(updates) != 1 or updates[0].get("type") != AV1_MIME
            or updates[0].get("update") != "true" or "domain" in updates[0].attrib):
        raise ValueError("Expected an AV1-only update without an enabling domain")

    if updates[0].get("enabled") == "false":
        return policy_path.read_text(encoding="utf-8")

    updates[0].set("enabled", "false")
    return (
        '<?xml version="1.0" encoding="utf-8" ?>\n'
        '<!-- This T70 FFmpeg ARM64 build has no working AV1 decoder backend. -->\n'
        + ET.tostring(policy, encoding="unicode") + "\n"
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("vendor_etc", type=Path)
    parser.add_argument("--ffmpeg-codec-list", type=Path)
    args = parser.parse_args()
    try:
        sys.stdout.write(disabled_policy(args.vendor_etc, args.ffmpeg_codec_list or args.vendor_etc / FFMPEG_LIST))
    except (ET.ParseError, OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
