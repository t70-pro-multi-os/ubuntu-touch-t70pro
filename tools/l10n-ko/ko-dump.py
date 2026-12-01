#!/usr/bin/env python3
"""List the entries of a .po without Korean, one per line, for translating.
usage: ko-dump.py PO > list.txt   (format: N<TAB>ref<TAB>msgid[ || plural]  #. comments)
"""
import importlib.util
import sys

spec = importlib.util.spec_from_file_location("kolib", "/home/builder/ko-lib.py")
kolib = importlib.util.module_from_spec(spec)
spec.loader.exec_module(kolib)
entries = kolib.parse(open(sys.argv[1], encoding="utf-8").read())
n = 0
for e in entries:
    if e.obsolete or (e.msgid == "" and e.msgctxt is None):
        continue
    if any(e.msgstrs()) and "fuzzy" not in e.flags:
        continue
    n += 1
    refs = " ".join(c[3:].split()[0] for c in e.comments if c.startswith("#: "))[:60]
    notes = " ".join(c[3:] for c in e.comments if c.startswith("#. "))
    mid = e.msgid.replace("\n", "\\n").replace("\t", "\\t")
    pl = (" || " + e.msgid_plural.replace("\n", "\\n")) if e.msgid_plural else ""
    ctx = ("{" + e.msgctxt + "} ") if e.msgctxt else ""
    flags = ",".join(f for f in e.flags if f != "fuzzy")
    print(f"{n}\t{refs}\t{ctx}{mid}{pl}" + (f"\t[{flags}]" if flags else "") + (f"\t#. {notes}" if notes else ""))
