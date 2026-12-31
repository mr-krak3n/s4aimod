"""Deformation maps (DMAP): how much each vertex of a sim moves according to its second UV layer.

The format is in `.claude/skills/s4modder/sims.md`.
"""

import struct

from ..core.errors import S4Error

DMAP = 0xDB43E069
BUILDS = ("Heavy", "Fit", "Lean", "Bony", "Pregnant")       # body build, in the order of `physique`
_BOTH, _SKIRT, _TIGHT = 0, 1, 2                             # layers of a row: both, only skirt or only body
_STILL = (0.0, 0.0, 0.0)


def _three(texel):
    """A 3-byte point, each from 0 to 1; None if it is still."""
    return None if texel == b"\x80\x80\x80" else tuple(v / 255 for v in texel)


def _four(texel):
    """A 4-byte point: 11, 11 and 10 bits."""
    n, = struct.unpack("<I", texel)
    x, y, z = n & 2047, n >> 11 & 2047, n >> 22
    return None if (x, y, z) == (1024, 1024, 512) else (x / 2047, y / 2047, z / 1023)


class Map:
    """`at(u, v, skirt)` gives the displacement in meters. Rows are decompressed when used."""

    def __init__(self, data):
        try:
            self._parse(data)
        except (struct.error, IndexError):
            raise S4Error("BAD_FORMAT", "mapa de deformación cortado")

    def _parse(self, data):
        version, self.width, self.height, _ = struct.unpack_from("<4I", data)
        if version not in (5, 7, 9):
            raise S4Error("UNSUPPORTED", "versión de mapa de deformación no soportada", version=version)
        p = 20 if version > 5 else 16
        self.build, self.normals = data[p], bool(data[p + 1])
        p += 2
        self._size = 3
        if version > 7:
            self._size = data[p]
            p += 3
        if self._size not in (3, 4):
            raise S4Error("UNSUPPORTED", "mapa de deformación con puntos de otro tamaño", bytes=self._size)
        self._left, right, self._top, bottom = struct.unpack_from("<4I", data, p)
        layers, p = data[p + 16], p + 17
        if layers not in (_BOTH, _SKIRT, _TIGHT):
            raise S4Error("UNSUPPORTED", "capas de mapa de deformación desconocidas", layers=layers)
        self._ranges = {_TIGHT: (-0.75, 1.5) if self.normals else (-0.2, 0.4)}
        self._ranges[_SKIRT] = self._ranges[_TIGHT]
        if version > 5:
            for layer in {_BOTH: (_TIGHT, _SKIRT)}.get(layers, (layers,)):
                self._ranges[layer] = struct.unpack_from("<2f", data, p)
                p += 8
        size, = struct.unpack_from("<I", data, p)
        p += 4
        self._columns, self._rows, self._data, self._cache = right - self._left + 1, [], data, {}
        if size:
            for _ in range(bottom - self._top + 1):
                self._rows.append(p)
                length, = struct.unpack_from("<H", data, p)
                p += length
                if length < 3:
                    raise S4Error("BAD_FORMAT", "mapa de deformación con una fila vacía")
        if p != len(data):
            raise S4Error("BAD_FORMAT", "el mapa de deformación no acaba donde debe", end=p, size=len(data))

    def _row(self, n):
        """(layers, [bytes of each point]) of a row; None if it moves nothing."""
        p = self._rows[n]
        length, packing = struct.unpack_from("<HB", self._data, p)
        end = p + length
        if packing == 2:
            return None
        layers = self._data[p + 3]
        if packing > 2 or layers > 2:
            raise S4Error("UNSUPPORTED", "fila de mapa de deformación desconocida", packing=packing, layers=layers)
        p, size, out = p + 4, self._size * (2 if layers == _BOTH else 1), []
        if packing == 0:
            out = [self._data[q:q + size] for q in range(p, end, size)]
        else:
            p += 1 + 4 * self._data[p]                      # shortcuts to jump to the middle of the row
            while p < end:
                out += [self._data[p + 1:p + 1 + size]] * self._data[p]
                p += 1 + size
        if len(out) != self._columns or p > end:
            raise S4Error("BAD_FORMAT", "fila de mapa de deformación de otro ancho", row=n)
        return layers, out

    def at(self, u, v, skirt=0.0):
        """`u` goes from -1 to 1 (the sign is the side of the body) and `v`, from 0 to 1; `skirt`, how much it follows the skirt."""
        x = int(abs(u) * (self.width // 2 - 1) + 0.5) - self._left
        y = int(v * (self.height - 1) + 0.5) - self._top
        if not (0 <= x < self._columns and 0 <= y < len(self._rows)):
            return _STILL
        if y not in self._cache:
            self._cache[y] = self._row(y)
        row = self._cache[y]
        if not row:
            return _STILL
        layers, texel = row[0], row[1][x]
        out = [0.0, 0.0, 0.0]
        for layer, weight, here in ((_TIGHT, 1 - skirt, texel[:self._size]), (_SKIRT, skirt, texel[-self._size:])):
            if weight and layers in (_BOTH, layer):
                point = (_three if self._size == 3 else _four)(here)
                if point:
                    low, wide = self._ranges[layer]
                    out = [a - weight * (low + wide * b) for a, b in zip(out, point)]      # the map is subtracted
        return (-out[0] if u < 0 else out[0]), out[1], out[2]
