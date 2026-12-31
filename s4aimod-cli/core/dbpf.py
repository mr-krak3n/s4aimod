"""DBPF 2.x packages: lazy reading and faithful writing.

Untouched resources are copied byte for byte (without recompressing) and the original
header is kept. Writing is atomic: a temporary file in the same folder and
`os.replace`.
"""

import os
import re
import struct
import tempfile
import zlib
from collections import namedtuple

from . import refpack, types
from .errors import S4Error

NONE, ZLIB, REFPACK, REFPACK_ALT, DELETED = 0, 0x5A42, 0xFFFF, 0xFFFE, 0xFFE0
COMP_NAMES = {NONE: "none", ZLIB: "zlib", REFPACK: "refpack", REFPACK_ALT: "refpack", DELETED: "deleted"}
HEADER = 96
MAX_RESOURCE = 1 << 29


def _inflate(b, e):
    """zlib with the output limited to the size in the index (avoids decompression bombs)."""
    try:
        z = zlib.decompressobj()
        d = z.decompress(b, e.memsize + 1)
        if not z.eof and len(d) <= e.memsize:
            raise zlib.error("flujo incompleto")
    except zlib.error as ex:
        raise S4Error("BAD_FORMAT", f"recurso {e.key}: zlib dañado ({ex})", key=str(e.key)) from None
    return d


class Key(namedtuple("Key", "type group instance")):
    __slots__ = ()

    def __str__(self):
        return f"{self.type:08X}:{self.group:08X}:{self.instance:016X}"

    @classmethod
    def parse(cls, text):
        # the last two fields are group and instance: the type name may contain "_"
        m = re.fullmatch(r"(.+)[:!_\-.]([0-9A-Fa-fx]+)[:!_\-.]([0-9A-Fa-fx]+)", text.strip())
        parts = m.groups() if m else ()
        if len(parts) != 3:
            raise S4Error("BAD_VALUE", f"clave TGI no válida: {text}", expected="TIPO:GRUPO:INSTANCIA")
        try:
            k = cls(types.parse(parts[0]), int(parts[1], 16), int(parts[2], 16))
        except ValueError:
            raise S4Error("BAD_VALUE", f"clave TGI no válida: {text}") from None
        if k.group >> 32 or k.instance >> 64:
            raise S4Error("BAD_VALUE", f"clave TGI fuera de rango: {text}")
        return k


class Entry:
    __slots__ = ("key", "offset", "size", "memsize", "comp", "committed", "extended", "_new")

    def __init__(self, key, offset=0, size=0, memsize=0, comp=NONE, committed=1, extended=True, new=None):
        self.key, self.offset, self.size, self.memsize = key, offset, size, memsize
        self.comp, self.committed, self.extended, self._new = comp, committed, extended, new

    @property
    def deleted(self):
        return self.comp == DELETED


def _new_entry(key, data):
    packed, comp = zlib.compress(data, 9), ZLIB
    if len(packed) >= len(data):
        packed, comp = data, NONE
    return Entry(key, size=len(packed), memsize=len(data), comp=comp, new=packed)


class Package:
    def __init__(self, path=None):
        self.path = path
        self.entries = []
        self._f = None
        self.header = struct.pack("<4sII", b"DBPF", 2, 1) + bytes(HEADER - 12)
        self.trailing_flags = 0

    # ---- reading -----------------------------------------------------------
    @classmethod
    def open(cls, path):
        if not os.path.isfile(path):
            raise S4Error("FILE_NOT_FOUND", f"no existe el paquete: {path}", path=str(path))
        p = cls(path)
        p._f = open(path, "rb")
        try:
            p._read_index()
        except BaseException:
            p.close()
            raise
        return p

    def _read_index(self):
        f, size = self._f, os.path.getsize(self.path)
        h = f.read(HEADER)
        if len(h) < HEADER or h[:4] != b"DBPF":
            raise S4Error("BAD_FORMAT", "no es un paquete DBPF", path=str(self.path), size=size)
        major, minor = struct.unpack_from("<II", h, 4)
        if major != 2:
            raise S4Error("UNSUPPORTED", f"DBPF {major}.{minor} no es de Los Sims 4", path=str(self.path))
        count, low, isize = struct.unpack_from("<III", h, 36)
        off = struct.unpack_from("<Q", h, 64)[0] or low
        self.header = h
        if not count:
            return
        if off + isize > size:
            raise S4Error("BAD_FORMAT", "índice fuera del fichero (paquete truncado)",
                          path=str(self.path), index_offset=off, index_size=isize, size=size)
        f.seek(off)
        idx = f.read(isize)
        try:
            flags, = struct.unpack_from("<I", idx, 0)
            if flags & ~0xF:
                raise S4Error("UNSUPPORTED", "marcas de índice desconocidas", flags=flags)
            pos, const = 4, [None] * 4
            for b in range(4):
                if flags >> b & 1:
                    const[b], = struct.unpack_from("<I", idx, pos)
                    pos += 4
            for _ in range(count):
                v = list(const)
                for b in range(4):
                    if v[b] is None:
                        v[b], = struct.unpack_from("<I", idx, pos)
                        pos += 4
                o, s, m = struct.unpack_from("<III", idx, pos)
                pos += 12
                extended = bool(s >> 31)
                s &= 0x7FFFFFFF
                comp, com = (NONE if s == m else REFPACK), 1
                if extended:
                    comp, com = struct.unpack_from("<HH", idx, pos)
                    pos += 4
                self.entries.append(Entry(Key(v[0], v[1], v[2] << 32 | v[3]), o, s, m, comp, com, extended))
        except struct.error:
            raise S4Error("BAD_FORMAT", "índice truncado", path=str(self.path)) from None

    def raw(self, e):
        """Stored bytes, without decompressing."""
        if e._new is not None:
            return e._new
        self._f.seek(e.offset)
        b = self._f.read(e.size)
        if len(b) != e.size:
            raise S4Error("BAD_FORMAT", f"recurso {e.key} fuera del fichero", key=str(e.key))
        return b

    def data(self, e):
        b = self.raw(e)
        if e.comp == NONE:
            return b
        if e.memsize > MAX_RESOURCE:
            raise S4Error("BAD_FORMAT", f"recurso {e.key}: tamaño declarado absurdo", key=str(e.key), index=e.memsize)
        if e.comp in (ZLIB, REFPACK, REFPACK_ALT):
            if e.comp != ZLIB and b[:1] != b"\x78":
                return refpack.decompress(b, e.memsize)
            d = _inflate(b, e)
            if len(d) != e.memsize:
                raise S4Error("BAD_FORMAT", f"recurso {e.key}: tamaño distinto al del índice",
                              key=str(e.key), got=len(d), index=e.memsize)
            return d
        if e.comp == DELETED:
            raise S4Error("RESOURCE_NOT_FOUND", f"{e.key} está marcado como borrado", key=str(e.key))
        raise S4Error("UNSUPPORTED", f"compresión desconocida 0x{e.comp:04X}", key=str(e.key))

    # ---- editing -----------------------------------------------------------
    def find(self, key):
        return next((e for e in self.entries if e.key == key and not e.deleted), None)

    def get(self, key):
        e = self.find(key)
        if e is None:
            raise S4Error("RESOURCE_NOT_FOUND", f"no está en el paquete: {key}", key=str(key))
        return self.data(e)

    def put(self, key, data):
        """Adds or replaces. Returns 'added', 'replaced' or 'unchanged'."""
        old = self.find(key)
        if old and self.data(old) == data:
            return "unchanged"
        new = _new_entry(key, data)
        same = [i for i, e in enumerate(self.entries) if e.key == key]
        if same:
            self.entries[same[0]] = new
            for i in reversed(same[1:]):
                del self.entries[i]
        else:
            self.entries.append(new)
        return "replaced" if old else "added"

    def add(self, key, data):
        """Adds without searching for the key: only if it is already known not to be in the package."""
        self.entries.append(_new_entry(key, data))

    def remove(self, key):
        n = len(self.entries)
        self.entries = [e for e in self.entries if e.key != key]
        return n != len(self.entries)

    # ---- writing -----------------------------------------------------------
    def save(self, path):
        folder = os.path.dirname(os.path.abspath(path))
        os.makedirs(folder, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".s4aimod-", suffix=".tmp", dir=folder)
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(self.header)
                idx = [struct.pack("<I", 0)]
                for e in self.entries:
                    raw = self.raw(e)
                    off = f.tell()
                    if off + len(raw) > 0xFFFFFFFF:
                        raise S4Error("UNSUPPORTED", "el paquete superaría los 4 GiB")
                    f.write(raw)
                    ext = e.extended or e.comp != NONE
                    idx.append(struct.pack("<IIIIIII", e.key.type, e.key.group, e.key.instance >> 32,
                                           e.key.instance & 0xFFFFFFFF, off, len(raw) | (ext << 31), e.memsize))
                    if ext:
                        idx.append(struct.pack("<HH", e.comp, e.committed))
                index, off = b"".join(idx), f.tell()
                f.write(index)
                h = bytearray(self.header)
                struct.pack_into("<III", h, 36, len(self.entries), 0, len(index))
                struct.pack_into("<I", h, 60, 3)
                struct.pack_into("<Q", h, 64, off)
                f.seek(0)
                f.write(h)
            self.close()
            os.replace(tmp, path)
        except BaseException:
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise

    def close(self):
        if self._f:
            self._f.close()
            self._f = None

    def __enter__(self): return self
    def __exit__(self, *a): self.close()
