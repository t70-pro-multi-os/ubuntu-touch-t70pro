#!/usr/bin/env python3
"""Apply a translation table to a .po file.

usage: ko-apply.py PO TABLE.py
TABLE.py defines T = {msgid or (msgctxt, msgid): msgstr} for entries already in
the po (fuzzy flags dropped), and NEW = [(msgid, msgstr, refs, extracted
comments[, msgctxt[, plural]])] for strings to append. Obsolete entries are
dropped. Fails if a key of T is not found or a NEW msgid is already present.
"""
import importlib.util
import sys

spec = importlib.util.spec_from_file_location("kolib", "/home/builder/ko-lib.py")
kolib = importlib.util.module_from_spec(spec)
spec.loader.exec_module(kolib)

po, table = sys.argv[1], sys.argv[2]
ns = {}
exec(open(table, encoding="utf-8").read(), ns)
T, NEW, DROP = ns.get("T", {}), ns.get("NEW", []), set(ns.get("DROP", []))

entries = kolib.parse(open(po, encoding="utf-8").read())
live = [e for e in entries if not e.obsolete]
dropped = [e.msgid for e in live if e.msgid in DROP]
if len(dropped) != len(DROP):
    raise SystemExit("DROP not found: %r" % (DROP - set(dropped)))
live = [e for e in live if e.msgid not in DROP]
used = set()
for e in live:
    if e.msgid == "" and e.msgctxt is None:
        continue
    key = (e.msgctxt, e.msgid) if e.msgctxt is not None else e.msgid
    if key in T:
        e.translate(T[key])
        used.add(key)
have = {(e.msgctxt, e.msgid) for e in live}
for item in NEW:
    msgid, msgstr, refs, extracted = item[:4]
    ctx = item[4] if len(item) > 4 else None
    plural = item[5] if len(item) > 5 else None
    flags = item[6] if len(item) > 6 else ()
    if (ctx, msgid) in have:
        raise SystemExit("already in the po: %r" % msgid)
    e = kolib.new_entry(msgid, msgstr, refs, extracted, flags=flags, msgctxt=ctx)
    if plural is not None:
        e.fields.pop("msgstr")
        e.order = [o for o in e.order if o[0] != "msgstr"]
        e.fields["msgid_plural"] = kolib.escape(plural)
        e.order.append(("msgid_plural", ['msgid_plural "%s"' % kolib.escape(plural)]))
        e.fields["msgstr[0]"] = kolib.escape(msgstr)
        e.order.append(("msgstr[0]", ['msgstr[0] "%s"' % kolib.escape(msgstr)]))
    live.append(e)
    have.add((ctx, msgid))
unused = [k for k in T if k not in used]
if unused:
    raise SystemExit("not found in the po: %r" % unused)
left = [e.msgid for e in live if e.msgid and ("fuzzy" in e.flags or not any(e.msgstrs()))]
print("obsolete dropped: %d, changed: %d, added: %d, still fuzzy/untranslated: %r"
      % (len(entries) - len(live) + len(NEW) - len(DROP), len(used), len(NEW), left))
if DROP:
    print("removed (source string changed):", sorted(DROP))
open(po, "w", encoding="utf-8").write(kolib.write(live))
