#!/usr/bin/env python3

from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from xml.etree import ElementTree as ET


HELPER = Path(__file__).resolve().parents[1] / "disable-unusable-ffmpeg-av1.py"
FFMPEG_LIST = "media_codecs_ffmpeg_c2.xml"
AV1_POLICY = "media_codecs_waydroid_av1_limits.xml"
AV1_CODEC = "c2.ffmpeg.av1.decoder"
DECLARATIONS = f"""<MediaCodecs><Decoders>
    <MediaCodec name="c2.ffmpeg.aac.decoder" type="audio/mp4a-latm" />
    <MediaCodec name="{AV1_CODEC}" type="video/av01">
        <Alias name="OMX.ffmpeg.av1.decoder" />
    </MediaCodec>
</Decoders></MediaCodecs>\n"""
POLICY = f"""<Included><Decoders>
    <MediaCodec name="{AV1_CODEC}" type="video/av01" update="true">
        <Limit name="size" min="2x2" max="1280x1280" />
    </MediaCodec>
</Decoders></Included>\n"""


class Av1PolicyTest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.vendor = Path(directory.name)
        self.codec_list = self.vendor / "media_codecs.xml"
        self.ffmpeg_list = self.vendor / FFMPEG_LIST
        self.policy = self.vendor / AV1_POLICY
        self.write_codec_list(FFMPEG_LIST, AV1_POLICY)
        self.ffmpeg_list.write_text(DECLARATIONS, encoding="utf-8")
        self.policy.write_text(POLICY, encoding="utf-8")

    def write_codec_list(self, first, second):
        self.codec_list.write_text(f"""<MediaCodecs>
    <Include href="{first}" />
    <Include href="{second}" />
    <Include href="media_codecs_c2.xml" />
</MediaCodecs>\n""", encoding="utf-8")

    def render(self, *options):
        return subprocess.run([sys.executable, HELPER, self.vendor, *options],
                              capture_output=True, text=True)

    def test_updates_only_av1_in_a_separate_payload(self):
        original_list = self.codec_list.read_bytes()
        rendered = self.render()
        self.assertEqual(rendered.returncode, 0, rendered.stderr)
        updated = ET.fromstring(rendered.stdout)
        codec = updated.find("./Decoders/MediaCodec")
        self.assertEqual(codec.attrib.pop("enabled"), "false")
        self.assertEqual(ET.tostring(updated), ET.tostring(ET.fromstring(POLICY)))
        self.assertEqual(self.codec_list.read_bytes(), original_list)
        self.assertEqual(self.ffmpeg_list.read_text(encoding="utf-8"), DECLARATIONS)
        self.assertEqual(self.policy.read_text(encoding="utf-8"), POLICY)

        self.policy.write_text(rendered.stdout, encoding="utf-8")
        self.assertEqual(self.render().stdout, rendered.stdout)

    def test_accepts_separate_source_codec_list(self):
        source = self.ffmpeg_list.rename(self.vendor / "source_codecs.xml")
        rendered = self.render("--ffmpeg-codec-list", source)
        self.assertEqual(rendered.returncode, 0, rendered.stderr)
        self.assertIn('enabled="false"', rendered.stdout)

    def test_rejects_wrong_include_order(self):
        self.write_codec_list(AV1_POLICY, FFMPEG_LIST)
        rendered = self.render()
        self.assertNotEqual(rendered.returncode, 0)
        self.assertIn("must follow", rendered.stderr)
        self.assertEqual(rendered.stdout, "")

    def test_rejects_codec_with_enabling_domain(self):
        self.ffmpeg_list.write_text(DECLARATIONS.replace('type="video/av01"',
                                                         'type="video/av01" domain="ffmpeg"'),
                                    encoding="utf-8")
        rendered = self.render()
        self.assertNotEqual(rendered.returncode, 0)
        self.assertIn("enabling domain", rendered.stderr)
        self.assertEqual(rendered.stdout, "")


if __name__ == "__main__":
    unittest.main()
