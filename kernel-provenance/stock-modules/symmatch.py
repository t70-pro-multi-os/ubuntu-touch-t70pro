#!/usr/bin/env python3
"""Share of each stock module's own functions (defined text symbols) whose
names occur as identifiers in a source tree.
  symmatch.py <name> <tree>... -> sym-<name>.json next to this script"""
import json, os, re, subprocess, sys
from pathlib import Path
name, trees = sys.argv[1], sys.argv[2:]
ident = re.compile(rb"\b[A-Za-z_][A-Za-z0-9_]{3,}\b")
pool = set()
for t in trees:
    for f in Path(t).rglob("*"):
        if f.suffix in (".c", ".h", ".S") and f.is_file():
            try:
                pool.update(ident.findall(f.read_bytes()))
            except OSError:
                pass
skip = re.compile(rb"^(__|\$|\.L|init_module$|cleanup_module$|_sub_|.*\.cfi|.*\.llvm\.|.*\.isra|.*\.constprop|.*\.part)")
here = Path(__file__).resolve().parent
# The stock modules: the port's vendor ramdisk lists name them, the
# stock vendor_dlkm image has them (T70_STOCK, ../README.md).
stock = Path(os.environ.get("T70_STOCK", Path.home() / "out/t70pro-stock"))
mods = {}
for root in [here.parents[1] / "vendor-ramdisk-overlay/lib/modules", stock / "vendor_dlkm"]:
    for ko in root.rglob("*.ko"):
        mods.setdefault(ko.name, ko)
out = {}
for mod, ko in sorted(mods.items()):
    nm = subprocess.run(["nm", "--defined-only", str(ko)], capture_output=True).stdout.splitlines()
    syms = set()
    for line in nm:
        parts = line.split()
        if len(parts) == 3 and parts[1] in (b"T", b"t") and not skip.match(parts[2]):
            syms.add(parts[2].split(b".")[0])
    out[mod] = [round(sum(s in pool for s in syms) / len(syms), 3), len(syms)] if syms else [None, 0]
(here / f"sym-{name}.json").write_text(json.dumps(out, indent=1))
vals = [v for v, n in out.values() if v is not None]
print(name, "scored:", len(vals), "100%:", sum(v == 1 for v in vals), ">=95%:", sum(v >= .95 for v in vals),
      "80-95%:", sum(.8 <= v < .95 for v in vals), "<80%:", sum(v < .8 for v in vals),
      "no symbols:", sum(1 for v, n in out.values() if v is None))
