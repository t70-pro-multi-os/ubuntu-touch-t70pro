#!/usr/bin/env python3
"""Compare the rebuilt panel module against the stock one.

usage: compare.py <stock.ko> <rebuilt.ko>

Checks, per section that carries code or data:
  * raw bytes (relocation fields are zero in both relocatable objects),
  * every relocation (offset, type, target symbol, addend), with string
    targets compared by the string they point to,
  * the symbol table (name, section, value, size, type, binding),
  * the imported (undefined) symbol set.
Prints a per-function verdict for .text.
"""
import sys

sys.path.insert(0, __import__('os').path.dirname(__file__))
from elfko import Elf  # noqa: E402

a, b = Elf(sys.argv[1]), Elf(sys.argv[2])
SECTIONS = ['.text', '.init.text', '.exit.text', '.rodata', '.rodata.str1.1',
            '.data', '.init.data', '.exit.data']
ok_all = True


def sym_key(e, s):
    sec = e.sections[s['shndx']]['name'] if 0 < s['shndx'] < 0xff00 else s['shndx']
    return (s['name'], sec, s['value'], s['size'], s['info'] & 0xf, s['info'] >> 4)


def reloc_view(e, sec):
    out = {}
    for off, (typ, sym, add) in e.relocs.get(sec, {}).items():
        if sym == '.rodata.str1.1':
            tgt = 'str:' + repr(e.cstring(sym, add))
        else:
            tgt = '%s+0x%x' % (sym, add)
        out[off] = (typ, tgt)
    return out


def funcs(e, sec):
    idx = e.by_name[sec]['idx']
    return sorted((s['value'], s['size'], s['name']) for s in e.symbols
                  if s['shndx'] == idx and (s['info'] & 0xf) == 2)


print('== symbols (name, section, value, size, type, bind)')
skip = ('$', '_note', '____version', '__UNIQUE_ID_vermagic', '__UNIQUE_ID_built_with',
        '__UNIQUE_ID_depends', '__UNIQUE_ID_name', '__UNIQUE_ID___addressable')
def keep(e, s):
    # drop file symbols and debug-section symbols: the stock module carries
    # no debug info, the rebuilt one does (CONFIG_DEBUG_INFO)
    if not s['name'] or s['name'].startswith(skip) or (s['info'] & 0xf) == 4:
        return False
    return not s['name'].startswith('.debug_')


sa = {sym_key(a, s) for s in a.symbols if keep(a, s)}
sb = {sym_key(b, s) for s in b.symbols if keep(b, s)}
# __UNIQUE_ID_* numbering of modinfo entries depends on header line numbers
sa2 = {k for k in sa if not k[0].startswith('__UNIQUE_ID')}
sb2 = {k for k in sb if not k[0].startswith('__UNIQUE_ID')}
for k in sorted(sa2 - sb2, key=str):
    print('  only stock  :', k); ok_all = False
for k in sorted(sb2 - sa2, key=str):
    print('  only rebuilt:', k); ok_all = False
print('  %d symbols compared, %s' % (len(sa2), 'identical' if sa2 == sb2 else 'DIFFER'))

ua = {s['name'] for s in a.symbols if s['shndx'] == 0 and s['name']}
ub = {s['name'] for s in b.symbols if s['shndx'] == 0 and s['name']}
print('== imports: %d stock, %d rebuilt, %s' % (len(ua), len(ub), 'identical' if ua == ub else 'DIFFER'))
for n in sorted(ua ^ ub):
    print('  ', 'stock-only' if n in ua else 'rebuilt-only', n); ok_all = False

for sec in SECTIONS:
    ra, rb = a.section_bytes(sec), b.section_bytes(sec)
    la, lb = reloc_view(a, sec), reloc_view(b, sec)
    same_bytes = ra == rb
    same_rel = la == lb
    print('== %-15s size 0x%x/0x%x bytes %s, %d relocations %s' % (
        sec, len(ra), len(rb), 'identical' if same_bytes else 'DIFFER',
        len(la), 'identical' if same_rel else 'DIFFER'))
    if not (same_bytes and same_rel):
        ok_all = False
        n = 0
        for i in range(min(len(ra), len(rb))):
            if ra[i] != rb[i]:
                print('   byte 0x%x: %02x vs %02x' % (i, ra[i], rb[i]))
                n += 1
                if n > 20:
                    break
        for off in sorted(set(la) | set(lb)):
            if la.get(off) != lb.get(off):
                print('   reloc 0x%x: %s vs %s' % (off, la.get(off), lb.get(off)))
    if sec.endswith('text'):
        for (va, sz, nm) in funcs(a, sec):
            seg_same = ra[va:va + sz] == rb[va:va + sz]
            rel_same = all(la.get(o) == lb.get(o) for o in set(la) | set(lb) if va <= o < va + sz)
            # also the kCFI type hash word right before the function
            h_same = ra[va - 4:va] == rb[va - 4:va] if va >= 4 else True
            print('   %-26s 0x%04x+0x%03x  code %s  relocs %s  cfi-hash %s' % (
                nm, va, sz, 'same' if seg_same else 'DIFF', 'same' if rel_same else 'DIFF',
                'same' if h_same else 'DIFF'))

print('== call targets per function (R_AARCH64_CALL26, in order)')
for (va, sz, nm) in funcs(a, '.text'):
    ca = [t for o, (ty, t) in sorted(reloc_view(a, '.text').items()) if va <= o < va + sz and ty == 283]
    cb = [t for o, (ty, t) in sorted(reloc_view(b, '.text').items()) if va <= o < va + sz and ty == 283]
    print('   %-24s %s %s' % (nm, 'same' if ca == cb else 'DIFF', ', '.join(x.replace('+0x0', '') for x in ca)))

print('== .modinfo')
ma = set(a.section_bytes('.modinfo').decode().split('\0')) - {''}
mb = set(b.section_bytes('.modinfo').decode().split('\0')) - {''}
for x in sorted(ma | mb):
    print('   %-8s %s' % ('both' if x in ma and x in mb else 'stock' if x in ma else 'rebuilt', x))

print('RESULT:', 'IDENTICAL' if ok_all else 'DIFFERENCES FOUND')
