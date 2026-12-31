"""Textures and skin of the preview, with synthetic data."""

import struct
import unittest

from s4aimod.core.errors import S4Error
from s4aimod.res import images
from s4aimod.sims import paint

RED, CLEAR = (255, 0, 0, 255), (0, 0, 0, 0)
RED_BLOCK = struct.pack("<HHI", 0xF800, 0, 0)       # color of a DXT block


def count(op, n, bits):
    """Command of an LRLE with its count: `bits` in the first byte and seven in each of the others."""
    shift = 7 - bits
    out, n = [op | (n & (1 << bits) - 1) << shift], n >> bits
    while n:
        out[-1] |= 0x80
        out.append(n & 0x7F)
        n >>= 7
    return bytes(out)


def lrle(width, height, body, version=bytes(4), palette=b""):
    return b"LRLE" + version + struct.pack("<2H2I", width, height, 1, 0) + palette + body


def flat(color, width=4, height=4):
    """Old single-color LRLE (r, g, b, a)."""
    r, g, b, a = color
    return lrle(width, height, count(2, width * height, 5) + bytes((b, g, r, a)))


def rle2(kind, width, height, runs, *streams):
    """`runs`: (operation, number of blocks); `streams`, the data in header order."""
    commands = b"".join(struct.pack("<H", n << 2 | op) for op, n in runs)
    at, heads = 16 + 4 * (1 + len(streams)), []
    for part in (commands,) + streams:
        heads.append(at)
        at += len(part)
    return (kind + b"RLE2" + struct.pack("<4H", width, height, 1, 0) + struct.pack(f"<{len(heads)}i", *heads)
            + commands + b"".join(streams))


def dds(fourcc, width, height, blocks):
    head = b"DDS " + struct.pack("<7I", 124, 0x1007, height, width, 0, 0, 1) + bytes(44)
    return head + struct.pack("<2I4s5I", 32, 4, fourcc, 0, 0, 0, 0, 0) + bytes(20) + blocks


class PaintTest(unittest.TestCase):
    def code(self, code, call, *args):
        with self.assertRaises(S4Error) as ctx:
            call(*args)
        self.assertEqual(ctx.exception.code, code)

    def test_old_lrle(self):
        planes = (count(1, 4, 6) + bytes((1, 2, 3, 4))                      # literal blue…
                  + count(2, 6, 5) + b"\x09"                                # …repeated green and half red…
                  + count(0, 2, 5) + count(2, 4, 5) + b"\xff")              # …red to zero and opacity
        data = lrle(4, 4, count(0, 4, 5) + count(1, 1, 5) + bytes((3, 2, 1, 9)) + count(2, 7, 5) + bytes((0, 0, 255, 255))
                    + bytes((4 << 2 | 3,)) + planes)
        width, height, px = images.lrle_to_rgba(data)
        px = [tuple(px[i:i + 4]) for i in range(0, 64, 4)]
        self.assertEqual((width, height, px[:4], px[4], px[5:12]), (4, 4, [CLEAR] * 4, (1, 2, 3, 9), [RED] * 7))
        self.assertEqual(px[12:], [(9, 9, 1, 255), (9, 9, 2, 255), (0, 9, 3, 255), (0, 9, 4, 255)])
        self.assertEqual(images.info(data)["format"], "LRLE V000")
        self.assertEqual(images.lrle_to_rgba(flat(RED, 64, 32))[2], bytes(RED) * 2048)          # two-byte count
        self.code("BAD_FORMAT", images.lrle_to_rgba, data[:-3])
        self.code("BAD_FORMAT", images.lrle_to_rgba, lrle(4, 4, count(2, 17, 5) + bytes(4)))
        self.code("BAD_FORMAT", images.lrle_to_rgba, lrle(4, 4, bytes((4 << 2 | 3,)) + count(2, 17, 5) + b"\1"))

    def test_lrle_with_palette(self):
        palette = struct.pack("<I", 2) + bytes((0, 0, 255, 255, 1, 2, 3, 4))
        body = count(2, 3, 4) + b"\0" + count(6, 1, 4) + bytes((9, 9, 9, 9)) + count(3, 1, 5) + bytes((3, 2, 1, 0))
        body += count(1, 2, 5) + b"\0\1" + count(4, 9, 4) + b"\1\0"
        px = images.lrle_to_rgba(lrle(4, 4, body, b"V002", palette))[2]
        px = [tuple(px[i:i + 4]) for i in range(0, 64, 4)]
        self.assertEqual(px, [RED] * 3 + [(9, 9, 9, 9), (1, 2, 3, 0), RED] + [(3, 2, 1, 4)] * 10)
        self.code("UNSUPPORTED", images.lrle_to_rgba, lrle(4, 4, body, b"V001", palette))

    def test_one_channel(self):
        data = rle2(b"L8  ", 8, 8, [(0, 1), (1, 2), (2, 1)], bytes(range(16)) + bytes([7] * 16))
        self.assertEqual(images.rle_runs(data), [(0, 1), (1, 2), (2, 1)])
        width, height, gray = images.l8_to_gray(data)
        self.assertEqual((width, height, gray[:16]), (8, 8, bytes(4) + bytes(range(4)) + bytes(4) + bytes(range(4, 8))))
        self.assertEqual(gray[32:40], bytes([7] * 4) + b"\xff" * 4)
        self.assertEqual(images.info(data)["format"], "RLE2 L8")
        texture = paint.Texture(data)
        self.assertEqual([texture.at((x + 0.5) / 8, (y + 0.5) / 8)[3] for x, y in ((0, 0), (5, 1), (0, 4), (7, 7))],
                         [0, 5, 7, 255])
        self.code("BAD_FORMAT", images.rle_runs, rle2(b"L8  ", 8, 8, [(0, 5)], b""))
        self.code("BAD_FORMAT", images.rle_runs, rle2(b"L8  ", 8, 8, [(3, 4)], b""))
        self.code("BAD_FORMAT", images.l8_to_gray, rle2(b"L8  ", 8, 8, [(1, 4)], bytes(16)))
        self.code("UNSUPPORTED", images.rle_runs, b"DXT5RLES" + bytes(40))

    def test_blocks_match_the_full_decoding(self):
        """Each block read on its own is the same as when expanding the whole RLE2."""
        ends, bits = bytes((200, 10)) + bytes((0, 90)), bytes(range(6)) + bytes(range(9, 3, -1))
        colors, table = struct.pack("<6H", 0xF800, 0x1F, 0x7E0, 0x1234, 0xFFFF, 0), struct.pack("<3I", 0x1B1B1B1B, 5, 0xE4)
        data = rle2(b"DXT5", 16, 4, [(0, 1), (1, 2), (2, 1)], colors, table, ends, bits)
        whole, loose = paint.Texture(images.rle_to_dds(data)), paint.Texture(data)
        self.assertEqual([loose.block(x, 0) for x in range(4)], [whole.block(x, 0) for x in range(4)])
        self.assertIsNone(loose.block(0, 0))
        self.assertTrue(all(p[3] == 255 for p in loose.block(3, 0)))

    def test_dds(self):
        solid = paint.Texture(dds(b"DXT5", 4, 4, b"\xff\xff" + bytes(6) + RED_BLOCK))
        self.assertEqual(solid.block(0, 0), [RED] * 16)
        holes = paint.Texture(dds(b"DXT1", 4, 4, struct.pack("<HHI", 0, 0xF800, 0b1101)))       # c0 ≤ c1: with holes
        self.assertEqual(holes.block(0, 0)[:3], [RED, CLEAR, (0, 0, 0, 255)])
        self.code("UNSUPPORTED", paint.Texture, dds(b"DXT3", 4, 4, bytes(16)))

    def test_tone_and_pelt(self):
        body = struct.pack("<IB", 12, 2) + struct.pack("<QQ3f", 77, 1, 1, 1, 1) + struct.pack("<QQ3f", 78, 1, 1, 1, 1)
        got = paint.tone(body + struct.pack("<I", 1) + struct.pack("<IQ", 0x2010, 5) + bytes(30))
        self.assertEqual((got.texture, got.overlays), (77, [(0x2010, 5)]))
        self.code("UNSUPPORTED", paint.tone, struct.pack("<IB", 11, 0) + bytes(20))
        self.code("BAD_FORMAT", paint.tone, struct.pack("<IB", 12, 0) + bytes(20))
        self.assertEqual(paint.pelt(struct.pack("<I", 8) + bytes(26) + struct.pack("<Q", 99)), 99)
        self.code("UNSUPPORTED", paint.pelt, struct.pack("<I", 7) + bytes(40))

    def skin(self, base=(200, 100, 50), coats=(), reliefs=(), layers=(), gray=127.5, shift=0):
        return paint.Skin(base, coats, reliefs, layers, 8, 8, (gray,) * 3, shift).at(0.1, 0.1)[:3]

    def test_skin(self):
        def texture(*color):
            return paint.Texture(flat(color))
        self.assertEqual(self.skin(), (200, 100, 50))                       # middle gray changes nothing
        self.assertEqual(self.skin(texture(10, 20, 30, 255)), (10, 20, 30))
        self.assertEqual(self.skin(coats=[(texture(0, 0, 0, 51), (0, 0, 0))]), (160, 80, 40))
        self.assertEqual(self.skin(layers=[(texture(0, 255, 51, 255), "multiply")]), (0, 100, 10))
        self.assertEqual(self.skin(layers=[(texture(0, 0, 0, 255), "over"), (texture(9, 9, 9, 0), "over")]), (0, 0, 0))
        self.assertEqual(self.skin(layers=[(texture(255, 255, 255, 255), "overlay")]), (255, 200, 100))

    def test_shift_changes_only_the_brightness(self):
        self.assertEqual(self.skin(shift=0.2), (251, 126, 63))
        self.assertEqual(self.skin(shift=-0.2), (149, 75, 37))
        self.assertEqual((self.skin(shift=1), self.skin((0, 0, 0), shift=-1)), ((255, 128, 64), (0, 0, 0)))

    def test_reliefs_shade_only_once(self):
        light = paint.Texture(flat((190, 190, 190, 255)))
        once = self.skin(reliefs=[light])
        self.assertEqual(once, (227, 149, 75))
        self.assertEqual(self.skin(reliefs=[light, light, light]), once)
        self.assertEqual(self.skin(gray=190), once)                         # the flat relief, without textures


class Plain:
    """Texture of one color per block."""

    def __init__(self, color, width=8, height=8):
        self.width, self.height, self.columns, self.lines, self._color = width, height, width // 4, height // 4, color

    def block(self, x, y):
        color = self._color(x, y) if callable(self._color) else self._color
        return color and [color] * 16

    def at(self, u, v):
        return self.block(int(u * self.width) >> 2, int(v * self.height) >> 2)[0]


class MapsTest(unittest.TestCase):
    def test_layers(self):
        def first(layers, x=0, **kwargs):
            return paint.Layers(paint.DULL, layers, 8, 8, **kwargs).block(x, 0)[0]
        shine, cloth = Plain((0, 200, 0, 0)), Plain((9, 9, 9, 255))
        self.assertEqual(first([]), paint.DULL)
        self.assertEqual(first([(shine, cloth)]), (0, 200, 0, 0))
        self.assertEqual(first([(shine, None)]), paint.DULL)                    # without color texture it is not seen
        self.assertEqual(first([(shine, Plain((9, 9, 9, 51)))]), (0, 40, 0, 0))
        self.assertEqual(first([(shine, cloth), (None, cloth)]), paint.DULL)    # the garment on top covers it
        half = Plain(lambda x, y: (9, 9, 9, 255) if x else None)
        self.assertEqual([first([(shine, cloth), (None, half)], x) for x in (0, 1)], [(0, 200, 0, 0), paint.DULL])
        small = Plain((0, 200, 0, 0), 4, 4)
        self.assertEqual(first([(small, True)]), (0, 200, 0, 0))                # it is stretched
        self.assertEqual(first([(shine, None)], light=True), (0, 200, 0, 0))    # light needs no coverage
        self.assertEqual(first([(shine, None), (shine, None)], light=True), (0, 255, 0, 0))
        self.assertEqual(first([(shine, None), (None, cloth)], light=True), paint.DULL)

    def test_placed(self):
        placed = paint.Placed(Plain((1, 2, 3, 4), 4, 4), (4, 4), 8, 8)
        self.assertEqual([[bool(placed.block(x, y)) for x in range(2)] for y in range(2)], [[False] * 2, [False, True]])
        self.assertEqual((placed.at(0.9, 0.9), placed.at(0.1, 0.9)), ((1, 2, 3, 4), None))
        self.assertEqual(paint.Layers(paint.FLAT, [(placed, True)], 8, 8).block(0, 1)[0], paint.FLAT)

    def test_looks(self):
        def look(convert, *color):
            return paint.Look(Plain(color), convert).block(0, 0)[0]
        self.assertEqual(look(paint.normal, *paint.FLAT), (128, 128, 255, 255))
        self.assertEqual(look(paint.normal, 0, 132, 0, 255), (255, 128, 128, 255))      # X in the alpha
        self.assertEqual(look(paint.normal, 0, 0, 0, 132), (128, 0, 128, 255))          # Y in the green
        self.assertEqual(look(paint.specular, *paint.DULL), (51, 51, 51, 255))
        self.assertEqual(look(paint.specular, 0, 0, 0, 255), (255, 255, 255, 255))
        self.assertEqual([look(paint.roughness, r, g, 0, 0)[0] for r, g in ((0, 0), (255, 255), (0, 255))],
                         [204, 204, 51])
        self.assertEqual(look(paint.glow, 1, 2, 3, 0), (1, 2, 3, 255))

    def test_zero_alpha_is_kept_in_maps(self):
        data = dds(b"DXT5", 4, 4, bytes(8) + struct.pack("<HHI", 0x7E0, 0, 0))
        self.assertIsNone(paint.Texture(data).block(0, 0))
        self.assertEqual(paint.Texture(data, whole=True).block(0, 0), [(0, 255, 0, 0)] * 16)


if __name__ == "__main__":
    unittest.main()
