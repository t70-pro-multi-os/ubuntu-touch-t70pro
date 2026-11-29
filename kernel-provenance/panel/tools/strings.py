#!/usr/bin/env python3
"""List every string of .rodata.str1.1 with the code that references it."""
import sys

sys.path.insert(0, __import__('os').path.dirname(__file__))
from elfko import Elf  # noqa: E402

e = Elf(sys.argv[1])
raw = e.section_bytes('.rodata.str1.1')
users = {}
for sec in ('.text', '.init.text', '.exit.text', '.data', '.rodata'):
    idx = e.by_name[sec]['idx']
    fn = sorted((s['value'], s['size'], s['name']) for s in e.symbols
                if s['shndx'] == idx and (s['info'] & 0xf) in (1, 2) and s['size'])
    for off, (typ, sym, add) in sorted(e.relocs.get(sec, {}).items()):
        if sym != '.rodata.str1.1' or typ == 277:  # skip ADD_ABS_LO12 twin
            continue
        owner = next((n for v, sz, n in fn if v <= off < v + sz), sec)
        users.setdefault(add, []).append('%s@%s+0x%x' % (owner, sec, off))
off = 0
while off < len(raw):
    end = raw.index(b'\0', off)
    s = raw[off:end].decode('latin-1').replace('\x01', '\\001').replace('\n', '\\n')
    print('0x%03x  %-60s %s' % (off, '"%s"' % s, ', '.join(users.get(off, ['(unreferenced)']))))
    off = end + 1
