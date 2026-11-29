"""Flatten C struct layouts from `llvm-dwarfdump --debug-info` text output.

Produces leaf fields (byte offset, size, C path, type name, bit info) so the
stock module's initialised data can be decoded field by field.
"""
import re

DIE_RE = re.compile(r'^(0x[0-9a-f]+):(\s+)(DW_TAG_\w+|NULL)')
ATTR_RE = re.compile(r'^\s+(DW_AT_\w+)\s+\((.*)\)\s*$')


class Die:
    __slots__ = ('off', 'tag', 'attrs', 'children', 'parent')

    def __init__(self, off, tag, parent):
        self.off, self.tag, self.attrs, self.children, self.parent = off, tag, {}, [], parent


def parse(path):
    dies = {}
    stack = []  # (indent, die)
    cur = None
    for line in open(path):
        m = DIE_RE.match(line)
        if m:
            off, ind, tag = int(m.group(1), 16), len(m.group(2)), m.group(3)
            while stack and stack[-1][0] >= ind:
                stack.pop()
            if tag == 'NULL':
                cur = None
                continue
            parent = stack[-1][1] if stack else None
            d = Die(off, tag, parent)
            if parent:
                parent.children.append(d)
            dies[off] = d
            stack.append((ind, d))
            cur = d
            continue
        m = ATTR_RE.match(line)
        if m and cur is not None:
            cur.attrs[m.group(1)] = m.group(2)
    return dies


def _int(v):
    v = v.split()[0]
    return int(v, 0)


def _ref(v):
    return int(v.split()[0], 16)


def _name(d):
    n = d.attrs.get('DW_AT_name')
    return n.strip('"') if n else None


class Layout:
    def __init__(self, path):
        self.dies = parse(path)
        self.structs = {}
        for d in self.dies.values():
            if d.tag in ('DW_TAG_structure_type', 'DW_TAG_union_type') and _name(d) \
                    and 'DW_AT_declaration' not in d.attrs:
                self.structs.setdefault(_name(d), d)

    def strip(self, d):
        while d.tag in ('DW_TAG_typedef', 'DW_TAG_const_type', 'DW_TAG_volatile_type',
                        'DW_TAG_atomic_type'):
            if 'DW_AT_type' not in d.attrs:
                return d
            d = self.dies[_ref(d.attrs['DW_AT_type'])]
        return d

    def size(self, d):
        d = self.strip(d)
        if 'DW_AT_byte_size' in d.attrs:
            return _int(d.attrs['DW_AT_byte_size'])
        if d.tag == 'DW_TAG_array_type':
            n = 1
            for c in d.children:
                n *= self._count(c)
            return n * self.size(self.dies[_ref(d.attrs['DW_AT_type'])])
        if d.tag == 'DW_TAG_pointer_type':
            return 8
        raise ValueError(d.tag)

    @staticmethod
    def _count(sub):
        if 'DW_AT_count' in sub.attrs:
            return _int(sub.attrs['DW_AT_count'])
        if 'DW_AT_upper_bound' in sub.attrs:
            return _int(sub.attrs['DW_AT_upper_bound']) + 1
        return 0

    def tname(self, d):
        d0 = d
        d = self.strip(d)
        if d.tag == 'DW_TAG_pointer_type':
            return 'ptr'
        return _name(d) or _name(d0) or d.tag

    def flatten(self, d, base=0, path=''):
        """Yield (offset, size, path, kind, typename, bitsize, bitoff)."""
        d = self.strip(d)
        if d.tag in ('DW_TAG_structure_type', 'DW_TAG_union_type'):
            for m in d.children:
                if m.tag != 'DW_TAG_member':
                    continue
                mt = self.dies[_ref(m.attrs['DW_AT_type'])]
                nm = _name(m) or '<anon>'
                p = (path + '.' + nm) if path else nm
                if _name(m) is None:
                    p = path
                if 'DW_AT_bit_size' in m.attrs:
                    bo = _int(m.attrs['DW_AT_data_bit_offset'])
                    bs = _int(m.attrs['DW_AT_bit_size'])
                    yield (base, 0, p, 'bits', self.tname(mt), bs, base * 8 + bo)
                    continue
                off = _int(m.attrs.get('DW_AT_data_member_location', '0'))
                yield from self.flatten(mt, base + off, p)
        elif d.tag == 'DW_TAG_array_type':
            et = self.dies[_ref(d.attrs['DW_AT_type'])]
            dims = [self._count(c) for c in d.children if c.tag == 'DW_TAG_subrange_type']
            esz = self.size(et)
            # iterate over all index tuples
            def rec(level, prefix, off):
                if level == len(dims):
                    yield from self.flatten(et, off, path + prefix)
                    return
                stride = esz
                for k in dims[level + 1:]:
                    stride *= k
                for i in range(dims[level]):
                    yield from rec(level + 1, prefix + '[%d]' % i, off + i * stride)
            yield from rec(0, '', base)
        else:
            kind = 'ptr' if d.tag == 'DW_TAG_pointer_type' else \
                   'enum' if d.tag == 'DW_TAG_enumeration_type' else 'base'
            yield (base, self.size(d), path, kind, self.tname(d), None, None)

    def enum_names(self, typename):
        for d in self.dies.values():
            if d.tag == 'DW_TAG_enumeration_type' and _name(d) == typename:
                return {_int(c.attrs['DW_AT_const_value']): _name(c) for c in d.children
                        if c.tag == 'DW_TAG_enumerator'}
        return {}
