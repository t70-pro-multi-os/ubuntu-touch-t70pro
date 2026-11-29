#!/usr/bin/env python3
"""Read a module's modversions table (__versions, 64-byte entries) plus the
extended table (__version_ext_crcs / __version_ext_names) if present.

usage: versions.py <module.ko> [--symvers MODULE SYMBOL...]
Without --symvers prints "crc name" lines.  With --symvers prints
Module.symvers lines for the given symbols, attributed to MODULE, so an
out-of-tree build can resolve them (KBUILD_EXTRA_SYMBOLS).
"""
import struct
import sys

sys.path.insert(0, __import__('os').path.dirname(__file__))
from elfko import Elf  # noqa: E402

e = Elf(sys.argv[1])
crcs = {}
v = e.section_bytes('__versions')
for i in range(0, len(v), 64):
    crc, = struct.unpack_from('<Q', v, i)
    name = v[i + 8:i + 64].split(b'\0')[0].decode()
    if name:
        crcs[name] = crc & 0xffffffff
if '__version_ext_crcs' in e.by_name:
    c = e.section_bytes('__version_ext_crcs')
    n = e.section_bytes('__version_ext_names').split(b'\0')
    for i, nm in enumerate(x for x in n if x):
        crcs.setdefault(nm.decode(), struct.unpack_from('<I', c, 4 * i)[0])
if len(sys.argv) > 2 and sys.argv[2] == '--symvers':
    mod = sys.argv[3]
    for s in sys.argv[4:]:
        print('0x%08x\t%s\t%s\tEXPORT_SYMBOL\t' % (crcs[s], s, mod))
else:
    for k in sorted(crcs):
        print('0x%08x %s' % (crcs[k], k))
