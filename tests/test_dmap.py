"""Deformation maps, with synthetic data."""

import struct
import unittest

from s4aimod.core.errors import S4Error
from s4aimod.sims import dmap

EMPTY, RAW, RLE = 2, 0, 1
BOTH, SKIRT, TIGHT = 0, 1, 2
STILL = (0.0, 0.0, 0.0)


def line(packing, layers=TIGHT, body=b""):
    if packing == EMPTY:
        return struct.pack("<HB", 3, EMPTY)
    return struct.pack("<HBB", 4 + len(body), packing, layers) + body


def runs(*pairs, jumps=0):
    """RLE row: (times, point)."""
    return bytes([jumps]) + bytes(4 * jumps) + b"".join(bytes([n]) + texel for n, texel in pairs)


def dmap_bytes(rows, version=7, layers=TIGHT, box=(0, 3, 0), ranges=((-1.0, 2.0),), size=3, normals=0):
    """`box`: columns from first to last and first row; `ranges`: (minimum, span) of each layer."""
    out = struct.pack("<4I", version, 8, 5, 0x2010) + (struct.pack("<I", 1) if version > 5 else b"")
    out += bytes([9, normals]) + (bytes([size, 0, 0]) if version > 7 else b"")
    out += struct.pack("<4IB", *box, box[2] + max(len(rows), 1) - 1, layers)
    if version > 5:
        out += b"".join(struct.pack("<2f", *r) for r in ranges)
    return out + struct.pack("<I", sum(map(len, rows))) + b"".join(rows)


A, B, QUIET = b"\xff\x00\x80", b"\x00\xff\xff", b"\x80\x80\x80"


class DmapTest(unittest.TestCase):
    def near(self, got, want):
        for a, b in zip(got, want):
            self.assertAlmostEqual(a, b, 5)

    def code(self, code, call, *args):
        with self.assertRaises(S4Error) as ctx:
            call(*args)
        self.assertEqual(ctx.exception.code, code, ctx.exception.message)

    def test_rows(self):
        for jumps in (0, 2):
            m = dmap.Map(dmap_bytes([line(EMPTY), line(RAW, body=A + B + QUIET + A),
                                     line(RLE, body=runs((1, B), (3, A), jumps=jumps))]))
            self.assertEqual((m.width, m.height, m.build, m.normals), (8, 5, 9, False))
            self.assertEqual(m.at(1 / 3, 0), STILL)                     # empty row
            self.near(m.at(0, 0.25), (-1, 1, -1 / 255))                 # the map is subtracted
            self.near(m.at(1 / 3, 0.25), (1, -1, -1))
            self.assertEqual(m.at(2 / 3, 0.25), STILL)                  # 128 is still, not 1/255
            self.near(m.at(1, 0.5), (-1, 1, -1 / 255))
            self.near(m.at(0, 0.5), (1, -1, -1))
            self.assertEqual(m.at(0, 1), STILL)                         # outside the box

    def test_mirror_and_box(self):
        m = dmap.Map(dmap_bytes([line(RAW, body=A + B)], box=(2, 3, 1)))
        self.near(m.at(2 / 3, 0.25), (-1, 1, -1 / 255))
        self.near(m.at(-2 / 3, 0.25), (1, 1, -1 / 255))
        self.assertEqual(m.at(1 / 3, 0.25), STILL)
        self.assertEqual(m.at(2 / 3, 0), STILL)

    def test_layers(self):
        both = dmap.Map(dmap_bytes([line(RAW, BOTH, (A + B) * 4)], layers=BOTH, ranges=((-1, 2), (-2, 4))))
        self.near(both.at(0, 0), (-1, 1, -1 / 255))
        self.near(both.at(0, 0, 1), (2, -2, -2))
        self.near(both.at(0, 0, 0.5), (0.5, -0.5, -1 - 0.5 / 255))
        tight = dmap.Map(dmap_bytes([line(RAW, TIGHT, A * 4)]))
        self.near(tight.at(0, 0, 0.25), (-0.75, 0.75, -0.75 / 255))
        self.assertEqual(tight.at(0, 0, 1), STILL)
        skirt = dmap.Map(dmap_bytes([line(RAW, SKIRT, A * 4)], layers=SKIRT))
        self.assertEqual(skirt.at(0, 0), STILL)
        self.near(skirt.at(0, 0, 1), (-1, 1, -1 / 255))

    def test_versions(self):
        row = line(RAW, body=A * 4)
        self.near(dmap.Map(dmap_bytes([row], 5)).at(0, 0), (-0.2, 0.2, 0.2 - 0.4 * 128 / 255))
        self.near(dmap.Map(dmap_bytes([row], 5, normals=1)).at(0, 0), (-0.75, 0.75, 0.75 - 1.5 * 128 / 255))
        self.near(dmap.Map(dmap_bytes([row], 9)).at(0, 0), (-1, 1, -1 / 255))
        wide, quiet = struct.pack("<I", 2047 | 0 << 11 | 1023 << 22), struct.pack("<I", 1024 | 1024 << 11 | 512 << 22)
        m = dmap.Map(dmap_bytes([line(RAW, body=wide * 2 + quiet * 2)], 9, size=4))
        self.near(m.at(0, 0), (-1, 1, -1))
        self.assertEqual(m.at(1, 0), STILL)

    def test_no_rows(self):
        self.assertEqual(dmap.Map(dmap_bytes([])).at(0, 0), STILL)

    def test_errors(self):
        good = dmap_bytes([line(RAW, body=A * 4)])
        self.code("BAD_FORMAT", dmap.Map, good[:30])
        self.code("BAD_FORMAT", dmap.Map, good + b"\0")
        self.code("BAD_FORMAT", dmap.Map, dmap_bytes([struct.pack("<HB", 0, 2)]))
        self.code("UNSUPPORTED", dmap.Map, dmap_bytes([], 6))
        self.code("UNSUPPORTED", dmap.Map, dmap_bytes([], 9, size=5))
        self.code("UNSUPPORTED", dmap.Map, dmap_bytes([], layers=3))
        self.code("BAD_FORMAT", dmap.Map(dmap_bytes([line(RAW, body=A * 3)])).at, 0, 0)
        self.code("BAD_FORMAT", dmap.Map(dmap_bytes([line(RLE, body=runs((9, A)))])).at, 0, 0)
        self.code("UNSUPPORTED", dmap.Map(dmap_bytes([line(3, body=A * 4)])).at, 0, 0)


if __name__ == "__main__":
    unittest.main()
