#!/usr/bin/env python3
"""How well stock T70 modules match a source tree: the share of each stock
module's string literals (printk formats and the like) found verbatim among
the string literals of the tree's C sources.
  match.py <name> <tree>... -> <name>.json next to this script"""
import json, os, re, subprocess, sys
from pathlib import Path
name, trees = sys.argv[1], sys.argv[2:]
lit = re.compile(r'"((?:[^"\\\n]|\\.){8,})"')
pool = set()
for t in trees:
    for f in Path(t).rglob("*.[ch]"):
        try:
            text = f.read_text(errors="ignore")
        except OSError:
            continue
        for m in lit.finditer(text):
            s = m.group(1).replace("\\n", "\n").replace('\\"', '"').replace("\\t", "\t")
            pool.add(s.rstrip("\n"))
mods = {}
here = Path(__file__).resolve().parent
# The stock modules: the port's vendor ramdisk lists name them, the
# stock vendor_dlkm image has them (T70_STOCK, ../README.md).
stock = Path(os.environ.get("T70_STOCK", Path.home() / "out/t70pro-stock"))
for root in [here.parents[1] / "vendor-ramdisk-overlay/lib/modules", stock / "vendor_dlkm"]:
    for ko in root.rglob("*.ko"):
        mods.setdefault(ko.name, ko)
out = {}
for mod, ko in sorted(mods.items()):
    raw = subprocess.run(["strings", "-a", "-n", "10", str(ko)], capture_output=True, text=True).stdout.splitlines()
    cand = [s.lstrip("0123456789") if s[:1].isdigit() and len(s) > 1 and s[1:2] in "<%[" else s for s in raw]
    cand = [s for s in set(cand) if ("%" in s or " " in s) and not s.startswith(("../", "/", "GCC", "Android ("))]
    if not cand:
        out[mod] = None
        continue
    def found(s):
        s = s.rstrip("\n")
        # printk level, then pr_fmt and similar prefixes before the literal
        for i in range(len(s) - 7):
            if (i == 0 or s[i - 1] in " ]:)>|" or i == 1) and s[i:] in pool:
                return True
        return False
    hit = sum(1 for s in cand if found(s))
    out[mod] = round(hit / len(cand), 3)
(here / f"{name}.json").write_text(json.dumps(out, indent=1))
vals = [v for v in out.values() if v is not None]
print(name, "modules:", len(out), "scored:", len(vals),
      ">=90%:", sum(v >= 0.9 for v in vals), "50-90%:", sum(0.5 <= v < 0.9 for v in vals),
      "<50%:", sum(v < 0.5 for v in vals), "pool:", len(pool))
