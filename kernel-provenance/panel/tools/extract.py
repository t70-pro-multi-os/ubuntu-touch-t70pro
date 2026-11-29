#!/usr/bin/env python3
"""Decode the initialised data of the stock panel module field by field.

usage: extract.py <stock.ko> <probe.dwarf>
Prints every non-zero leaf of each data object with section+offset, applying
relocations so function/string pointers show up by name.
"""
import struct
import sys

sys.path.insert(0, __import__('os').path.dirname(__file__))
from elfko import Elf          # noqa: E402
from dwarflayout import Layout  # noqa: E402

ko = Elf(sys.argv[1])
lay = Layout(sys.argv[2])

OBJECTS = [
    ('default_mode', 'drm_display_mode'),
    ('jdi_drm_funcs', 'drm_panel_funcs'),
    ('__mod_of__jdi_of_match_device_table', None),
    ('jdi_driver', 'mipi_dsi_driver'),
    ('ext_funcs', 'mtk_panel_funcs'),
    ('ext_params', 'mtk_panel_params'),
]


def describe_ptr(sec, off):
    r = ko.reloc_at(sec, off)
    if not r:
        return None
    typ, sym, add = r
    if sym == '.rodata.str1.1':
        return '&"%s" (.rodata.str1.1+0x%x)' % (ko.cstring(sym, add), add)
    if sym == '.text':
        f = [s for s in ko.symbols if s['shndx'] == ko.by_name['.text']['idx']
             and s['value'] == add and (s['info'] & 0xf) == 2]
        return '%s (.text+0x%x)' % (f[0]['name'] if f else '?', add)
    return '%s+0x%x' % (sym, add)


def dump(objname, sname):
    sec, base, raw = ko.object_bytes(objname)
    print('== %s : struct %s  (%s+0x%x, %d bytes)' % (objname, sname, sec, base, len(raw)))
    if sname is None:
        # of_device_id table: name[32] type[32] compatible[128] data*
        for i in range(len(raw) // 200):
            e = raw[i * 200:(i + 1) * 200]
            comp = e[64:192].split(b'\0')[0].decode()
            print('  [%d] @%s+0x%x compatible="%s" name="%s" type="%s" data=%s' % (
                i, sec, base + i * 200, comp, e[:32].split(b'\0')[0].decode(),
                e[32:64].split(b'\0')[0].decode(), describe_ptr(sec, base + i * 200 + 192)))
        return
    st = lay.structs[sname]
    covered = set()
    nz = 0
    for (off, size, path, kind, tname, bsz, boff) in lay.flatten(st):
        if kind == 'bits':
            byte0 = boff // 8
            word = int.from_bytes(raw[byte0:byte0 + 8].ljust(8, b'\0'), 'little')
            v = (word >> (boff % 8)) & ((1 << bsz) - 1)
            if v:
                print('  %s+0x%05x (bit %d:%d) %-60s = %d' % (sec, base + byte0, boff % 8, bsz, path, v))
                nz += 1
            covered.add(byte0)
            continue
        for b in range(off, off + size):
            covered.add(b)
        if kind == 'ptr':
            d = describe_ptr(sec, base + off)
            if d:
                print('  %s+0x%05x %-60s = %s' % (sec, base + off, path, d))
                nz += 1
            elif any(raw[off:off + 8]):
                print('  %s+0x%05x %-60s = RAW 0x%x' % (sec, base + off, path,
                      int.from_bytes(raw[off:off + 8], 'little')))
            continue
        v = int.from_bytes(raw[off:off + size], 'little', signed=False)
        if v:
            extra = ''
            if kind == 'enum':
                extra = ' (%s)' % lay.enum_names(tname).get(v, '?')
            elif size <= 4 and v >= (1 << (8 * size - 1)) and tname in ('int', 's32', 'short', 'signed char', 'long'):
                extra = ' (signed %d)' % (v - (1 << (8 * size)))
            print('  %s+0x%05x %-60s = %d (0x%x)%s [%s]' % (sec, base + off, path, v, v, extra, tname))
            nz += 1
    # bytes not covered by any field but non-zero (padding) -> should not exist
    stray = [i for i in range(len(raw)) if raw[i] and i not in covered]
    print('  -- %d non-zero fields; stray non-zero padding bytes: %s' % (nz, stray[:20]))
    # relocations inside the object that were not reported
    for o in sorted(ko.relocs.get(sec, {})):
        if base <= o < base + len(raw):
            pass


for o, s in OBJECTS:
    dump(o, s)
