"""RCOL container: several chunks with references among them (MODL, MLOD, GEOM)."""

import struct

from ..core.binary import Reader
from ..core.dbpf import Key
from ..core.errors import S4Error

PUBLIC, PRIVATE, EXTERNAL = 0, 1, 3


class Rcol:
    """`chunks` are the internal chunks (they can be changed or added); `keys`, their keys in the same order."""

    def __init__(self, public, unused, keys, external, chunks):
        self.public, self.unused = public, unused
        self.keys, self.external, self.chunks = keys, external, chunks

    @classmethod
    def parse(cls, data):
        r = Reader(data, what="RCOL")
        version, public, unused, n_ext, n_int = r.unpack("5I")
        if version != 3 or public > n_int or 16 * (n_ext + n_int) > len(data):
            raise S4Error("BAD_FORMAT", "no es un RCOL compatible", version=version, internal=n_int, external=n_ext)

        def key():
            instance, type_, group = r.unpack("QII")
            return Key(type_, group, instance)

        keys = [key() for _ in range(n_int)]
        external = [key() for _ in range(n_ext)]
        chunks = []
        for _ in range(n_int):
            offset, size = r.unpack("II")
            chunks.append(bytes(Reader(data, offset, "bloque RCOL").take(size)))
        return cls(public, unused, keys, external, chunks)

    def pack(self):
        out = [struct.pack("<5I", 3, self.public, self.unused, len(self.external), len(self.keys))]
        out += [struct.pack("<QII", k.instance, k.type, k.group) for k in self.keys + self.external]
        pos = 20 + 16 * (len(self.keys) + len(self.external)) + 8 * len(self.chunks)
        body = []
        for c in self.chunks:
            pad = -pos % 4
            body += [b"\0" * pad, c]
            pos += pad
            out.append(struct.pack("<II", pos, len(c)))
            pos += len(c)
        return b"".join(out + body)

    def tag(self, i):
        """Chunk tag ("MLOD", "VBUF"…); empty in those that lack it."""
        t = self.chunks[i][:4]
        return t.decode("ascii") if t.isalpha() else ""

    def resolve(self, ref):
        """Index in `chunks`, key if external, or None if null."""
        if ref == 0:
            return None
        kind, i = ref >> 28, (ref & 0x0FFFFFFF) - 1
        if kind == EXTERNAL and 0 <= i < len(self.external):
            return self.external[i]
        if kind in (PUBLIC, PRIVATE) and i >= 0:
            i += self.public if kind == PRIVATE else 0
            if i < (self.public if kind == PUBLIC else len(self.chunks)):
                return i
        raise S4Error("BAD_FORMAT", "referencia RCOL no válida", ref=f"0x{ref:08X}")

    def ref(self, i):
        """Reference to internal chunk `i` (inverse of `resolve`)."""
        return i + 1 if i < self.public else (PRIVATE << 28) | (i - self.public + 1)

    def add(self, key, chunk):
        """Adds a private chunk at the end and returns its index."""
        self.keys.append(key)
        self.chunks.append(chunk)
        return len(self.chunks) - 1
