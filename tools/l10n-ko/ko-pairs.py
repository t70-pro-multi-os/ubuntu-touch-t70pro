#!/usr/bin/env python3
"""Dump msgctxt/msgid/msgstr of a .po file, one entry per line, for review.

usage: ko-pairs.py FILE.po > out.tsv
Skips the header and obsolete entries; marks fuzzy entries with [F].
"""
import re
import sys


def unq(s):
    return bytes(s, "utf-8").decode("unicode_escape").encode("latin-1").decode("utf-8")


def parse(path):
    text = open(path, encoding="utf-8").read()
    for block in re.split(r"\n\s*\n", text):
        lines = block.strip("\n").split("\n")
        if all(l.startswith("#~") or not l.strip() for l in lines):
            continue
        flags = ""
        fields = {}
        cur = None
        for l in lines:
            if l.startswith("#,"):
                flags = l
            elif l.startswith("#"):
                continue
            else:
                m = re.match(r'^(msgctxt|msgid_plural|msgid|msgstr(?:\[\d+\])?) "(.*)"$', l)
                if m:
                    cur = m.group(1)
                    fields[cur] = m.group(2)
                elif l.startswith('"') and cur:
                    fields[cur] += l[1:-1]
        if "msgid" not in fields:
            continue
        yield flags, fields


for flags, f in parse(sys.argv[1]):
    if f["msgid"] == "":
        continue
    strs = [v for k, v in sorted(f.items()) if k.startswith("msgstr")]
    mark = "[F]" if "fuzzy" in flags else ""
    ctx = ("{" + f["msgctxt"] + "} ") if "msgctxt" in f else ""
    plural = (" || " + f["msgid_plural"]) if "msgid_plural" in f else ""
    print(f"{mark}{ctx}{f['msgid']}{plural}\t=> " + " || ".join(strs))
