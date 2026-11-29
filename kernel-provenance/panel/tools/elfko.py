"""Minimal ELF64 little-endian relocatable reader (sections, symbols, RELA).

Used to read the stock panel module's data with relocations applied, so that
pointer slots are reported as symbol+addend instead of the zero bytes that
sit in the file.
"""
import struct


class Elf:
    def __init__(self, path):
        self.data = open(path, 'rb').read()
        d = self.data
        assert d[:4] == b'\x7fELF' and d[4] == 2 and d[5] == 1
        (self.e_shoff,) = struct.unpack_from('<Q', d, 0x28)
        self.e_shentsize, self.e_shnum, self.e_shstrndx = struct.unpack_from('<HHH', d, 0x3a)
        self.sections = []
        for i in range(self.e_shnum):
            off = self.e_shoff + i * self.e_shentsize
            name, typ, flags, addr, offset, size, link, info, align, entsize = \
                struct.unpack_from('<IIQQQQIIQQ', d, off)
            self.sections.append(dict(idx=i, name_off=name, type=typ, flags=flags,
                                      offset=offset, size=size, link=link,
                                      info=info, entsize=entsize))
        shstr = self.sections[self.e_shstrndx]
        for s in self.sections:
            s['name'] = self._cstr(shstr['offset'] + s['name_off'])
        self.by_name = {s['name']: s for s in self.sections}
        self._load_symbols()
        self._load_relocs()

    def _cstr(self, off):
        end = self.data.index(b'\0', off)
        return self.data[off:end].decode()

    def _load_symbols(self):
        symtab = next(s for s in self.sections if s['type'] == 2)
        strtab = self.sections[symtab['link']]
        self.symbols = []
        for i in range(symtab['size'] // 24):
            name, info, other, shndx, value, size = struct.unpack_from(
                '<IBBHQQ', self.data, symtab['offset'] + i * 24)
            nm = self._cstr(strtab['offset'] + name)
            if (info & 0xf) == 3 and not nm:  # STT_SECTION
                nm = self.sections[shndx]['name']
            self.symbols.append(dict(name=nm, info=info, shndx=shndx,
                                     value=value, size=size))

    def _load_relocs(self):
        # relocs[target_section_name] = {offset: (type, symname, addend)}
        self.relocs = {}
        for s in self.sections:
            if s['type'] != 4:  # SHT_RELA
                continue
            tgt = self.sections[s['info']]['name']
            m = self.relocs.setdefault(tgt, {})
            for i in range(s['size'] // 24):
                off, info, addend = struct.unpack_from('<QQq', self.data, s['offset'] + i * 24)
                sym = self.symbols[info >> 32]
                m[off] = (info & 0xffffffff, sym['name'], addend)

    def section_bytes(self, name):
        s = self.by_name[name]
        return self.data[s['offset']:s['offset'] + s['size']]

    def symbol(self, name):
        return next(s for s in self.symbols if s['name'] == name)

    def object_bytes(self, name):
        sym = self.symbol(name)
        sec = self.sections[sym['shndx']]['name']
        raw = self.section_bytes(sec)
        return sec, sym['value'], raw[sym['value']:sym['value'] + sym['size']]

    def reloc_at(self, sec, off):
        return self.relocs.get(sec, {}).get(off)

    def cstring(self, sec, off):
        raw = self.section_bytes(sec)
        return raw[off:raw.index(b'\0', off)].decode('latin-1')
