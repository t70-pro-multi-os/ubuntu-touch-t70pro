#!/usr/bin/env python3
"""Minimal .po reader/writer that keeps untouched entries byte-for-byte.

parse(text) -> header lines + list of Entry. Entries are split by tokens, not
by blank lines, so two entries written without a blank line between them are
still read as two. write() puts one blank line between all entries.
"""
import re

KW = re.compile(r'^(msgctxt|msgid_plural|msgid|msgstr(?:\[\d+\])?) "(.*)"\s*$')


def unescape(s):
    out, i = [], 0
    while i < len(s):
        c = s[i]
        if c == "\\" and i + 1 < len(s):
            n = s[i + 1]
            out.append({"n": "\n", "t": "\t", '"': '"', "\\": "\\"}.get(n, "\\" + n))
            i += 2
        else:
            out.append(c)
            i += 1
    return "".join(out)


def escape(s):
    return s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\t", "\\t")


class Entry:
    def __init__(self):
        self.lines = []      # original lines
        self.comments = []   # comment lines, in order
        self.fields = {}     # keyword -> raw (escaped) joined string
        self.order = []      # keyword order with their raw lines
        self.changed = False

    @property
    def obsolete(self):
        # "#~" lines and no live keyword (comments such as "#, fuzzy" may precede)
        return not self.fields and any(l.startswith("#~") for l in self.lines)

    @property
    def flags(self):
        for c in self.comments:
            if c.startswith("#,"):
                return [f.strip() for f in c[2:].split(",") if f.strip()]
        return []

    def set_flags(self, flags):
        rest = [c for c in self.comments if not c.startswith("#,")]
        if flags:
            # flags go after #. #: comments and before #| lines
            idx = len(rest)
            for i, c in enumerate(rest):
                if c.startswith("#|"):
                    idx = i
                    break
            rest.insert(idx, "#, " + ", ".join(flags))
        self.comments = rest

    @property
    def msgctxt(self):
        return unescape(self.fields["msgctxt"]) if "msgctxt" in self.fields else None

    @property
    def msgid(self):
        return unescape(self.fields.get("msgid", ""))

    @property
    def msgid_plural(self):
        return unescape(self.fields["msgid_plural"]) if "msgid_plural" in self.fields else None

    def msgstrs(self):
        return [unescape(v) for k, v in self.fields.items() if k.startswith("msgstr")]

    def translate(self, text):
        """Set every msgstr form to text, drop fuzzy and the #| previous ids."""
        self.comments = [c for c in self.comments if not c.startswith("#|")]
        self.set_flags([f for f in self.flags if f != "fuzzy"])
        new_order = []
        done = False
        for kw, raw in self.order:
            if kw.startswith("msgstr"):
                if not done:
                    if self.msgid_plural is not None:
                        new_order.append(("msgstr[0]", ['msgstr[0] "%s"' % escape(text)]))
                    else:
                        new_order.append(("msgstr", ['msgstr "%s"' % escape(text)]))
                    done = True
                continue
            new_order.append((kw, raw))
        self.order = new_order
        self.fields = {k: v for k, v in self.fields.items() if not k.startswith("msgstr")}
        self.fields["msgstr[0]" if self.msgid_plural is not None else "msgstr"] = escape(text)
        self.changed = True

    def render(self):
        if not self.changed:
            return self.lines
        out = list(self.comments)
        for kw, raw in self.order:
            out.extend(raw)
        return out


def parse(text):
    lines = text.split("\n")
    entries = []
    cur = Entry()
    state = "start"   # start | comments | fields
    last_kw = None

    def flush():
        nonlocal cur
        if cur.lines:
            entries.append(cur)
        cur = Entry()

    for l in lines:
        if not l.strip():
            if cur.lines:
                flush()
            state, last_kw = "start", None
            continue
        if l.startswith("#~"):
            if state == "fields":
                flush()
            cur.lines.append(l)
            state = "comments"
            continue
        if l.startswith("#"):
            if state == "fields":
                flush()
            cur.lines.append(l)
            cur.comments.append(l)
            state = "comments"
            continue
        m = KW.match(l)
        if m:
            kw = m.group(1)
            # A msgctxt/msgid after a msgstr starts a new entry.
            if state == "fields" and kw in ("msgctxt", "msgid") and any(k.startswith("msgstr") for k in cur.fields):
                flush()
            cur.lines.append(l)
            cur.fields[kw] = m.group(2)
            cur.order.append((kw, [l]))
            last_kw = kw
            state = "fields"
            continue
        if l.startswith('"') and last_kw:
            cur.lines.append(l)
            cur.fields[last_kw] += l.strip()[1:-1]
            cur.order[-1][1].append(l)
            continue
        raise SystemExit("unparsed line: %r" % l)
    flush()
    return entries


def write(entries):
    blocks = ["\n".join(e.render()) for e in entries]
    return "\n\n".join(blocks) + "\n"


def new_entry(msgid, msgstr, refs=(), extracted=(), flags=(), msgctxt=None):
    e = Entry()
    for c in extracted:
        e.comments.append("#. " + c)
    if refs:
        e.comments.append("#: " + " ".join(refs))
    if flags:
        e.comments.append("#, " + ", ".join(flags))
    if msgctxt is not None:
        e.fields["msgctxt"] = escape(msgctxt)
        e.order.append(("msgctxt", ['msgctxt "%s"' % escape(msgctxt)]))
    e.fields["msgid"] = escape(msgid)
    e.order.append(("msgid", ['msgid "%s"' % escape(msgid)]))
    e.fields["msgstr"] = escape(msgstr)
    e.order.append(("msgstr", ['msgstr "%s"' % escape(msgstr)]))
    e.changed = True
    e.lines = ["(new)"]
    return e
