"""Adds Korean translations to a .po file: a msgid that is there gets its
empty msgstr filled (a translated one is kept); a missing one is appended.
  po_add.py <ko.po> <entries.py>
entries.py defines ENTRIES = [(msgid, msgstr) or ((msgid, msgid_plural), msgstr)].
"""
import re
import sys


def quote(s):
    return '"' + s.replace('\\', '\\\\').replace('"', '\\"').replace('\n', '\\n') + '"'


po_path, entries_path = sys.argv[1], sys.argv[2]
ns = {}
exec(open(entries_path, encoding="utf-8").read(), ns)
entries = ns["ENTRIES"]
text = open(po_path, encoding="utf-8").read()

added = filled = kept = 0
for msgid, msgstr in entries:
    plural = None
    if isinstance(msgid, tuple):
        msgid, plural = msgid
    key = "\nmsgid " + quote(msgid) + "\n"
    i = text.find(key)
    if i >= 0:
        # Fill an empty translation.
        j = i + len(key)
        if plural:
            m = re.compile(r'msgid_plural ".*"\nmsgstr\[0\] ""\n').match(text, j)
            if m:
                text = text[:j] + "msgid_plural " + quote(plural) + "\nmsgstr[0] " + quote(msgstr) + "\n" + text[m.end():]
                filled += 1
            else:
                kept += 1
        else:
            m = re.compile(r'msgstr ""\n(?!")').match(text, j)
            if m:
                text = text[:j] + "msgstr " + quote(msgstr) + "\n" + text[m.end():]
                filled += 1
            else:
                kept += 1
        continue
    if plural:
        text += "\nmsgid " + quote(msgid) + "\nmsgid_plural " + quote(plural) + "\nmsgstr[0] " + quote(msgstr) + "\n"
    else:
        text += "\nmsgid " + quote(msgid) + "\nmsgstr " + quote(msgstr) + "\n"
    added += 1

if not text.endswith("\n"):
    text += "\n"
open(po_path, "w", encoding="utf-8").write(text)
print("added %d, filled %d, kept %d" % (added, filled, kept))
