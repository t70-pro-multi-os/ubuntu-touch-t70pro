#!/usr/bin/env bash
# Stage the current AV1 codec policy for an existing Waydroid vendor image.
set -euo pipefail

if [[ $# != 2 ]]; then
    printf 'Usage: %s VENDOR_ETC_DIRECTORY NEW_OUTPUT_DIRECTORY\n' "$0" >&2
    exit 2
fi

vendor_etc=$1
output=$2
patch_dir=$(cd -- "$(dirname -- "$0")/patches" && pwd -P)
test ! -e "$output"
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

list=media_codecs.xml
legacy=media_codecs_performance_c2.xml
limits=media_codecs_waydroid_av1_limits.xml
test ! -e "$vendor_etc/$limits"
mkdir "$work/configs"
cp -- "$vendor_etc/$list" "$vendor_etc/$legacy" "$work/configs/"
git -C "$work" apply --include="configs/$list" --include="configs/$limits" \
    "$patch_dir/device-waydroid-apply-software-av1-limits-in-order.patch"
test ! -e "$work/configs/$legacy"

python3 - "$vendor_etc" "$work/configs" "$list" "$legacy" "$limits" <<'PY'
from pathlib import Path
import sys
from xml.etree import ElementTree as ET

vendor, staged = map(Path, sys.argv[1:3])
list_name, legacy_name, limits_name = sys.argv[3:]
ffmpeg_name = 'media_codecs_ffmpeg_c2.xml'
decoder_name = 'c2.ffmpeg.av1.decoder'


def include_order(path):
    return [node.attrib['href'] for node in ET.parse(path).findall('Include')]


def validate(condition, details):
    if not condition:
        raise SystemExit(details)


before = include_order(vendor / list_name)
after = include_order(staged / list_name)
position = before.index(ffmpeg_name) + 1
validate(after == before[:position] + [limits_name] + before[position:],
         'Expected the AV1 limits directly after the FFmpeg codec list')

decoder = ET.parse(vendor / ffmpeg_name).find(f".//MediaCodec[@name='{decoder_name}']")
validate(decoder is not None and decoder.get('type') == 'video/av01'
         and decoder.get('update') is None, 'Vendor FFmpeg list does not register the AV1 decoder')

old_limits = ET.parse(vendor / legacy_name).getroot()
new_limits = ET.parse(staged / limits_name).getroot()
validate(old_limits.tag == 'MediaCodecs' and new_limits.tag == 'Included'
         and len(new_limits) == 1 and len(new_limits[0]) == 1
         and new_limits[0].tag == 'Decoders', 'Unexpected AV1 update document')
update = new_limits[0][0]
validate(update.tag == 'MediaCodec' and update.attrib == {
    'name': decoder_name, 'type': 'video/av01', 'update': 'true',
}, 'Unexpected AV1 decoder update')
validate(ET.tostring(new_limits[0]) == ET.tostring(old_limits[0]),
         'AV1 decoder limits differ from the existing vendor policy')
PY

mkdir -- "$output"
install -m 0644 -- "$work/configs/$list" "$work/configs/$limits" "$output/"
printf 'Replace /etc/%s and /etc/%s with the staged files and remove /etc/%s.\n' \
    "$list" "$limits" "$legacy"
