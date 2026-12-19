#!/usr/bin/env python3
"""Prove that the T70 Pro device tree sources compile to the stock trees.

  compare.py [--no-build]        run build.sh, then compare
                                   out/t70pro-mt6789.dtb with stock dtb.0  (SoC base)
                                   out/t70pro.dtbo       with stock dtbo.0 (board overlay)
  compare.py MINE STOCK [-L MINE_L] [--label NAME]
                                 compare any two blobs; MINE_L is MINE compiled
                                 with `dtc -L` (tells where MINE has phandles)

Where the phandles are
  A phandle number says nothing by itself; only the node it points to counts.
  Which cells are phandles comes from __local_fixups__: an overlay carries its
  own, and for a base tree build.sh compiles the same source once more with
  `dtc -L`, which adds __local_fixups__.  So the positions are exactly the
  `&label` references dtc resolved in my source, not a guess.  The stock cell
  at such a position must be a phandle of the node with the same path.

Three checks per tree
  1. Structural: both blobs are parsed; nodes, properties and values are
     compared, phandle cells by target path, every other byte exactly.  An
     overlay's external references (__fixups__) are compared as label -> set
     of "path:property:offset"; `phandle` properties by presence only.  Node
     and property ORDER is reported separately (dtc -s ignores it, the kernel
     does not care) and is not counted.  -> "real differences"
  2. dtc -s: phandles in both blobs are renumbered the same way (from the
     target node's path), then both are decompiled with `dtc -s` and diffed.
     The .dts files are left in out/compare/.  -> "dtc -s diff lines"
  3. Bytes: whether the blobs are identical; if not, whether they become
     identical once both strings blocks are rebuilt the way dtc lays them out
     (libfdt appends the name of a property it adds to an existing blob).

Exit status 0 when no real difference and no dtc -s diff line remains.
"""
import argparse, difflib, os, struct, subprocess, sys, zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
STOCK = Path(os.environ.get("STOCK_DTS", Path(os.environ.get("T70_STOCK", Path.home() / "out/t70pro-stock")) / "dts"))
FDT_BEGIN_NODE, FDT_END_NODE, FDT_PROP, FDT_NOP, FDT_END = 1, 2, 3, 4, 9


class Node:
    def __init__(self, name, path):
        self.name, self.path = name, path
        self.props = {}      # name -> bytes (blob order)
        self.offs = {}       # name -> offset of the value in the blob
        self.children = {}   # name -> Node (blob order)


def parse_dtb(data):
    h = struct.unpack(">10I", data[:40])
    if h[0] != 0xD00DFEED:
        raise SystemExit("not a flattened device tree")
    off_struct, off_str, off_rsv, boot_cpu, size_str = h[2], h[3], h[4], h[7], h[8]
    rsv, p = [], off_rsv
    while True:
        addr, size = struct.unpack(">QQ", data[p:p + 16])
        p += 16
        if addr == 0 and size == 0:
            break
        rsv.append((addr, size))
    strings = data[off_str:off_str + size_str]
    p, stack, root = off_struct, [], None
    while True:
        tag, = struct.unpack(">I", data[p:p + 4])
        p += 4
        if tag == FDT_BEGIN_NODE:
            e = data.index(b"\0", p)
            name = data[p:e].decode()
            p = (e + 4) & ~3
            if not stack:
                node = root = Node("", "/")
            else:
                node = Node(name, stack[-1].path.rstrip("/") + "/" + name)
                stack[-1].children[name] = node
            stack.append(node)
        elif tag == FDT_END_NODE:
            stack.pop()
        elif tag == FDT_PROP:
            ln, nameoff = struct.unpack(">II", data[p:p + 8])
            pname = strings[nameoff:strings.index(b"\0", nameoff)].decode()
            stack[-1].props[pname] = data[p + 8:p + 8 + ln]
            stack[-1].offs[pname] = p + 8
            p = (p + 8 + ln + 3) & ~3
        elif tag == FDT_END:
            break
        elif tag != FDT_NOP:
            raise SystemExit("bad FDT tag %d" % tag)
    return root, rsv, boot_cpu


def walk(node):
    yield node
    for c in node.children.values():
        yield from walk(c)


def lookup(root, path):
    node = root
    for part in [x for x in path.split("/") if x]:
        node = node.children.get(part)
        if node is None:
            return None
    return node


def local_positions(root):
    """__local_fixups__ -> {(path, prop): set(byte offsets of phandle cells)}"""
    lf = root.children.get("__local_fixups__")
    pos = {}
    if lf:
        for n in walk(lf):
            path = "/" + n.path[len(lf.path):].lstrip("/")
            for pname, val in n.props.items():
                pos[(path, pname)] = set(struct.unpack(">%dI" % (len(val) // 4), val))
    return pos


class Tree:
    def __init__(self, blob, positions=None):
        self.blob = blob
        self.root, self.rsv, self.boot_cpu = parse_dtb(blob)
        self.ph = {}  # phandle -> path
        for n in walk(self.root):
            for k in ("phandle", "linux,phandle"):
                if k in n.props:
                    self.ph[struct.unpack(">I", n.props[k])[0]] = n.path
        own = local_positions(self.root)
        self.local = own if own else (positions or {})
        self.ext = {}  # (path, prop) -> {offset: label}, overlays only
        fx = self.root.children.get("__fixups__")
        if fx:
            for label, val in fx.props.items():
                for ent in val.rstrip(b"\0").split(b"\0"):
                    path, prop, off = ent.decode().rsplit(":", 2)
                    self.ext.setdefault((path, prop), {})[int(off)] = label

    def norm(self, path, pname, val):
        """Value with phandle cells as '&path' and fixup cells as '$label'."""
        if pname in ("phandle", "linux,phandle"):
            return ("<phandle>",)
        loc, ext = self.local.get((path, pname), ()), self.ext.get((path, pname), {})
        if not loc and not ext:
            return (val,)
        out, raw = [], bytearray()
        for o in range(0, len(val) - len(val) % 4, 4):
            if o in loc or o in ext:
                if raw:
                    out.append(bytes(raw))
                    raw = bytearray()
                v = struct.unpack(">I", val[o:o + 4])[0]
                out.append("$" + ext[o] if o in ext else "&" + self.ph.get(v, "?0x%x" % v))
            else:
                raw += val[o:o + 4]
        raw += val[len(val) - len(val) % 4:]
        if raw:
            out.append(bytes(raw))
        return tuple(out)

    def renumbered(self):
        """The blob with every phandle replaced by a number derived from the
        target node's path (CRC-32), the same rule for both trees, so that a
        node present in only one tree does not shift the others."""
        rank = {p: zlib.crc32(p.encode()) for p in set(self.ph.values())}
        if len(set(rank.values())) != len(rank) or set(rank.values()) & {0, 0xFFFFFFFF}:
            rank = {p: i + 1 for i, p in enumerate(sorted(rank))}
        out = bytearray(self.blob)
        for n in walk(self.root):
            for k in ("phandle", "linux,phandle"):
                if k in n.props:
                    out[n.offs[k]:n.offs[k] + 4] = struct.pack(">I", rank[n.path])
        for (path, pname), offs in self.local.items():
            n = lookup(self.root, path)
            if n is None or pname not in n.props:
                continue
            for o in offs:
                if o + 4 <= len(n.props[pname]):
                    v = struct.unpack(">I", n.props[pname][o:o + 4])[0]
                    if v in self.ph:
                        a = n.offs[pname] + o
                        out[a:a + 4] = struct.pack(">I", rank[self.ph[v]])
        return bytes(out)


def fmt_bytes(b):
    if not b:
        return ""
    if b.endswith(b"\0") and b[0] != 0 and b"\0\0" not in b and all(32 <= c < 127 or c == 0 for c in b):
        return ", ".join('"%s"' % s.decode() for s in b[:-1].split(b"\0"))
    if len(b) % 4 == 0:
        return "<" + " ".join("0x%x" % c for c in struct.unpack(">%dI" % (len(b) // 4), b)) + ">"
    return "[" + " ".join("%02x" % c for c in b) + "]"


def fmt_norm(t):
    return " ".join(x if isinstance(x, str) else fmt_bytes(x) for x in t)


def fixup_sets(tree):
    fx = tree.root.children.get("__fixups__")
    return {k: sorted(v.rstrip(b"\0").split(b"\0")) for k, v in fx.props.items()} if fx else {}


def structural(mine, stock, label):
    real, order = [], []

    def cmp_node(a, b):
        if a.path == "/__fixups__":
            fa, fb = fixup_sets(mine), fixup_sets(stock)
            for k in sorted(set(fa) | set(fb)):
                if fa.get(k) != fb.get(k):
                    real.append("__fixups__ %s: mine %s stock %s" % (k, fa.get(k), fb.get(k)))
            if list(a.props) != list(b.props) and set(a.props) == set(b.props):
                order.append("property order in " + a.path)
            return
        pa, pb = a.props, b.props
        for k in pa:
            if k not in pb:
                real.append("only in mine: %s:%s = %s" % (a.path, k, fmt_norm(mine.norm(a.path, k, pa[k]))))
        for k in pb:
            if k not in pa:
                real.append("only in stock: %s:%s = %s" % (b.path, k, fmt_norm(stock.norm(b.path, k, pb[k]))))
        for k in pa:
            if k in pb:
                na, nb = mine.norm(a.path, k, pa[k]), stock.norm(b.path, k, pb[k])
                if na != nb:
                    real.append("differs: %s:%s\n      mine : %s\n      stock: %s"
                                % (a.path, k, fmt_norm(na), fmt_norm(nb)))
        if [k for k in pa if k in pb] != [k for k in pb if k in pa]:
            order.append("property order in " + a.path)
        ca, cb = a.children, b.children
        for k in ca:
            if k not in cb:
                real.append("node only in mine: %s (%d nodes)" % (ca[k].path, sum(1 for _ in walk(ca[k]))))
        for k in cb:
            if k not in ca:
                real.append("node only in stock: %s (%d nodes)" % (cb[k].path, sum(1 for _ in walk(cb[k]))))
        common = [k for k in ca if k in cb]
        if common != [k for k in cb if k in ca]:
            order.append("child order in " + a.path)
        for k in common:
            cmp_node(ca[k], cb[k])

    cmp_node(mine.root, stock.root)
    if mine.rsv != stock.rsv:
        real.append("memory reserve map: %s vs %s" % (mine.rsv, stock.rsv))
    if mine.boot_cpu != stock.boot_cpu:
        real.append("boot cpu id differs")
    return real, order


def dtc_s(blob, path):
    path.write_bytes(blob)
    dts = path.with_suffix(".dts")
    subprocess.run(["dtc", "-q", "-s", "-I", "dtb", "-O", "dts", "-o", str(dts), str(path)], check=True)
    path.unlink()
    return dts.read_text().splitlines()


def canonical_strings(blob):
    """The blob with its strings block rebuilt the way dtc lays it out: names
    in first-use order, reusing a match also as the tail of a longer name
    (dtc's stringtable_insert).  libfdt instead appends the name of a property
    it adds to an existing blob; this undoes only that."""
    h = struct.unpack(">10I", blob[:40])
    off_struct, off_str, size_str, size_struct = h[2], h[3], h[8], h[9]
    strings = blob[off_str:off_str + size_str]
    st = bytearray(blob[off_struct:off_struct + size_struct])
    new, index, p = bytearray(), {}, 0
    while p < len(st):
        tag, = struct.unpack(">I", st[p:p + 4])
        p += 4
        if tag == FDT_BEGIN_NODE:
            p = (st.index(b"\0", p) + 4) & ~3
        elif tag == FDT_PROP:
            ln, nameoff = struct.unpack(">II", st[p:p + 8])
            name = strings[nameoff:strings.index(b"\0", nameoff)]
            if name not in index:
                at = bytes(new).find(name + b"\0")
                if at < 0:
                    at = len(new)
                    new += name + b"\0"
                index[name] = at
            st[p + 4:p + 8] = struct.pack(">I", index[name])
            p = (p + 8 + ln + 3) & ~3
        elif tag == FDT_END:
            break
    if len(new) != size_str:
        return None
    out = bytearray(blob)
    out[off_struct:off_struct + size_struct] = st
    out[off_str:off_str + size_str] = new
    return bytes(out)


def string_names(blob):
    h = struct.unpack(">10I", blob[:40])
    return [s.decode() for s in blob[h[3]:h[3] + h[8]].split(b"\0") if s]


def run_pair(mine_dtb, stock_dtb, mine_l, label, workdir):
    mb, sb = Path(mine_dtb).read_bytes(), Path(stock_dtb).read_bytes()
    pos = local_positions(parse_dtb(Path(mine_l).read_bytes())[0]) if mine_l else None
    mine, stock = Tree(mb, pos), Tree(sb, pos)
    real, order = structural(mine, stock, label)

    workdir.mkdir(parents=True, exist_ok=True)
    ta = dtc_s(mine.renumbered(), workdir / (label + "-mine.dtb"))
    tb = dtc_s(stock.renumbered(), workdir / (label + "-stock.dtb"))
    diff = [l for l in difflib.unified_diff(tb, ta, "stock", "mine", lineterm="", n=0)
            if l[:1] in "+-" and l[:3] not in ("+++", "---")]

    count = lambda t: (sum(1 for _ in walk(t.root)), sum(len(n.props) for n in walk(t.root)))
    print("== %s: %s vs %s" % (label, mine_dtb, stock_dtb))
    print("   mine : %d nodes, %d properties, %d bytes" % (count(mine) + (len(mb),)))
    print("   stock: %d nodes, %d properties, %d bytes" % (count(stock) + (len(sb),)))
    print("   phandle cells compared by target path: %d" % sum(len(v) for v in mine.local.values()))
    print("   1. real differences: %d" % len(real))
    for r in real:
        print("      - " + r)
    print("      order-only differences (not counted): %d" % len(order))
    for o in order[:20]:
        print("      . " + o)
    print("   2. dtc -s diff lines after phandle renumbering: %d  (%s, %d lines each)"
          % (len(diff), workdir.relative_to(HERE) if workdir.is_relative_to(HERE) else workdir, len(ta)))
    for l in diff[:40]:
        print("      " + l)
    ident = mb == sb
    print("   3. byte-identical: %s" % ("yes" if ident else "no"))
    if not ident:
        ca, cb = canonical_strings(mb), canonical_strings(sb)
        same = ca is not None and ca == cb
        print("      byte-identical with both strings blocks in dtc layout: %s" % ("yes" if same else "no"))
        if same:
            na, nb = string_names(mb), string_names(sb)
            moved = [x for x in set(nb) if [n for n in na if n != x] == [n for n in nb if n != x]]
            print("      the only difference is where the strings block holds %s" % moved)
    return len(real) + len(diff)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("mine", nargs="?")
    ap.add_argument("stock", nargs="?")
    ap.add_argument("-L", dest="mine_l", help="MINE compiled with dtc -L (phandle positions)")
    ap.add_argument("--label", default="tree")
    ap.add_argument("--no-build", action="store_true", help="use the existing out/ blobs")
    a = ap.parse_args()
    work = HERE / "out/compare"
    if a.mine:
        sys.exit(1 if run_pair(a.mine, a.stock, a.mine_l, a.label, work) else 0)
    if not a.no_build:
        subprocess.run([str(HERE / "build.sh")], check=True, stdout=subprocess.DEVNULL)
    out = HERE / "out"
    n = run_pair(out / "t70pro-mt6789.dtb", STOCK / "dtb.0", out / "t70pro-mt6789.L.dtb", "base", work)
    n += run_pair(out / "t70pro.dtbo", STOCK / "dtbo.0", None, "overlay", work)
    print("TOTAL: %d real differences / dtc -s diff lines" % n)
    sys.exit(1 if n else 0)


if __name__ == "__main__":
    main()
