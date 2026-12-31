"""Colors of a sim's preview: textures read in 4×4 blocks and skin composed in layers.

Only what ends up being seen is decompressed, and without Pillow. The order and blending of the layers are in
`.claude/skills/s4modder/sims.md`.
"""

import bisect
import collections
import functools
import math
import struct

from ..core.binary import Reader
from ..core.errors import S4Error
from ..res import images

NEUTRAL = (190, 190, 190)                           # missing texture; also, the flat relief in humans
ANIMAL = (140, 140, 140)                            # flat relief in animals
Tone = collections.namedtuple("Tone", "texture overlays")           # overlays: [(ages and sexes, texture)]


def tone(data):
    """Skin tone: base texture of the first state (untanned) and layers it adds to each age and sex."""
    r = Reader(data, what="tono de piel")
    version = r.u32()
    if version != 12:
        raise S4Error("UNSUPPORTED", "versión de tono de piel no soportada", version=version)
    states = [r.unpack("QQ3f") for _ in range(r.u8())]
    if not states:
        raise S4Error("BAD_FORMAT", "tono de piel sin texturas")
    return Tone(states[0][0], [r.unpack("IQ") for _ in range(r.u32())])


def pelt(data):
    """Texture (one channel) of a fur layer."""
    version, = struct.unpack_from("<I", data)
    if version != 8 or len(data) < 38:
        raise S4Error("UNSUPPORTED", "versión de capa de pelaje no soportada", version=version)
    return struct.unpack_from("<Q", data, 30)[0]


# ---------------------------------------------------------------- textures

def _color_table(c0, c1, four):
    a = (c0 >> 11) * 255 // 31, (c0 >> 5 & 63) * 255 // 63, (c0 & 31) * 255 // 31
    b = (c1 >> 11) * 255 // 31, (c1 >> 5 & 63) * 255 // 63, (c1 & 31) * 255 // 31
    if four:
        return (a, b, tuple((2 * x + y) // 3 for x, y in zip(a, b)), tuple((x + 2 * y) // 3 for x, y in zip(a, b)))
    return a, b, tuple((x + y) // 2 for x, y in zip(a, b)), (0, 0, 0)


def _dxt5(ends, alpha_bits, color, whole=False):
    """16 (r, g, b, a) of a block; None if transparent, except with `whole`."""
    a0, a1 = ends
    if a0 > a1:
        alphas = [a0, a1] + [((7 - k) * a0 + k * a1) // 7 for k in range(1, 7)]
    else:
        alphas = [a0, a1] + [((5 - k) * a0 + k * a1) // 5 for k in range(1, 5)] + [0, 255]
    c0, c1, bits = struct.unpack("<HHI", color)
    table, a = _color_table(c0, c1, True), int.from_bytes(alpha_bits, "little")
    out = [table[bits >> 2 * k & 3] + (alphas[a >> 3 * k & 7],) for k in range(16)]
    return out if whole or any(p[3] for p in out) else None


def _dxt1(block):
    c0, c1, bits = struct.unpack("<HHI", block)
    table = _color_table(c0, c1, c0 > c1)
    out = [table[bits >> 2 * k & 3] + (0 if c0 <= c1 and bits >> 2 * k & 3 == 3 else 255,) for k in range(16)]
    return out if any(p[3] for p in out) else None


class Texture:
    """A game image. `block(x, y)` gives the 16 (r, g, b, a) of a block, or None if it is transparent.

    In normal and shine maps the alpha is not transparency: with `whole`, blocks with alpha 0 are not skipped.
    """

    def __init__(self, data, whole=False):
        if data[:4] == b"LRLE":
            self.width, self.height, px = images.lrle_to_rgba(data)
            view = memoryview(px)
            self._read = lambda n: self._pixels(view, n)
        elif data[4:8] == b"RLE2":
            self.width, self.height = struct.unpack_from("<2H", data, 8)
            self._read = self._runs(data)
        else:
            dds = images.to_dds(data)
            self.height, self.width = struct.unpack_from("<2I", dds, 12)
            kind = dds[84:88]
            if kind == b"DXT1":
                self._read = lambda n: _dxt1(dds[128 + 8 * n:136 + 8 * n])
            elif kind == b"DXT5":
                self._read = lambda n: _dxt5(dds[128 + 16 * n:130 + 16 * n], dds[130 + 16 * n:136 + 16 * n],
                                             dds[136 + 16 * n:144 + 16 * n], whole)
            else:
                raise S4Error("UNSUPPORTED", "textura de un formato que la vista previa no lee", **images.info(data))
        self.columns, self.lines = (self.width + 3) // 4, (self.height + 3) // 4
        self.block = functools.lru_cache(None)(lambda x, y: self._read(y * self.columns + x))

    def _pixels(self, px, n):
        x, y = n % self.columns * 4, n // self.columns * 4
        out = []
        for row in range(y, y + 4):
            at = (min(row, self.height - 1) * self.width + x) * 4
            line = [tuple(px[at + i:at + i + 4]) for i in range(0, 4 * min(4, self.width - x), 4)]
            out += line + line[-1:] * (4 - len(line))
        return out if any(p[3] for p in out) else None

    @staticmethod
    def _runs(data):
        """Reader of the blocks of the first level of an RLE2, without expanding it."""
        starts, runs, total, literal, solid = [], [], 0, 0, 0
        for op, count in images.rle_runs(data):
            starts.append(total)
            runs.append((op, literal, solid))
            total += count
            if op == 1:
                literal += count
            elif op == 2:
                solid += count
        single = data[:4] == b"L8  "
        heads = struct.unpack_from("<2i" if single else "<5i", data, 16)

        def read(n):
            i = bisect.bisect_right(starts, n) - 1
            op, literal, solid = runs[i]
            if not op:
                return None
            if op == 1:
                literal += n - starts[i]
            else:
                solid += n - starts[i]
            if single:
                if op == 2:
                    return [(255, 255, 255, 255)] * 16
                p = heads[1] + 16 * literal
                return [(255, 255, 255, a) for a in data[p:p + 16]]
            _, p2, p3, p0, p1 = heads
            at = 4 * (literal + solid)
            color = data[p2 + at:p2 + at + 4] + data[p3 + at:p3 + at + 4]
            if op == 2:
                return _dxt5((255, 255), bytes(6), color)
            return _dxt5(data[p0 + 2 * literal:p0 + 2 * literal + 2], data[p1 + 6 * literal:p1 + 6 * literal + 6], color)
        return read

    def at(self, u, v):
        x, y = int(u % 1.0 * self.width), int(v % 1.0 * self.height)
        block = self.block(x >> 2, y >> 2)
        return block[(y & 3) * 4 + (x & 3)] if block else (0, 0, 0, 0)


def plain(color):
    """Single-color paint, for what has no texture."""
    color = color + (255,)
    return lambda u, v: color


# ---------------------------------------------------------------- skin

def _over(p, q, k):
    return tuple(a + (b - a) * k for a, b in zip(p, q))


def _multiply(p, q, k):
    return tuple(a * (1 - k + k * b / 255) for a, b in zip(p, q))


def _overlay(p, q, k):
    return tuple(a + ((2 * a * b / 255 if a < 127.5 else 255 - 2 * (255 - a) * (255 - b) / 255) - a) * k
                 for a, b in zip(p, q))


MODES = {"over": _over, "multiply": _multiply, "overlay": _overlay}


def _fit(texture, x, y, width, height):
    """The (x, y) block of a `width`×`height` image seen in `texture`, which may be of another size."""
    if (texture.width, texture.height) == (width, height):
        return texture.block(x, y)
    return [texture.at((4 * x + i + 0.5) / width, (4 * y + j + 0.5) / height) for j in range(4) for i in range(4)]


class Skin:
    """The texture shared by the head and what is painted on top.

    The layers go from bottom to top: `base`, `coats`, `reliefs` and `layers`. `base` is a color or a `Texture`;
    `coats`, [(texture, color)], where the texture only contributes its transparency; `reliefs`, gray textures that
    blend with each other, over the gray `flat`, and shade what is below in one go, and `layers`, [(texture, mode)].
    `shift` (from -1 to 1) lightens or darkens the base: it is added to its brightness (the largest of the three components).
    """

    def __init__(self, base, coats, reliefs, layers, width, height, flat=NEUTRAL, shift=0):
        self.width, self.height, self._flat, self._shift = width, height, flat, 255 * shift
        self._base = base if isinstance(base, Texture) else None
        self._color = NEUTRAL if self._base else tuple(base)
        self._coats, self._reliefs, self._layers = coats, reliefs, [(t, MODES[mode]) for t, mode in layers]
        self._blocks = {}

    def _texels(self, texture, x, y):
        """The (x, y) block of the skin seen in `texture`, which may be of another size."""
        return _fit(texture, x, y, self.width, self.height)

    def _mix(self, below, texture, mix, x, y):
        texels = self._texels(texture, x, y)
        return [mix(p, q, q[3] / 255) if q[3] else p for p, q in zip(below, texels)] if texels else below

    def _block(self, x, y):
        out = [self._color] * 16
        if self._base:
            out = [p[:3] for p in self._texels(self._base, x, y) or [self._color + (255,)] * 16]
        if self._shift:
            out = [tuple(c * min(255, max(0, max(p) + self._shift)) / (max(p) or 1) for c in p) for p in out]
        for texture, color in self._coats:
            texels = self._texels(texture, x, y)
            if texels:
                out = [_over(p, color, q[3] / 255) if q[3] else p for p, q in zip(out, texels)]
        relief = [self._flat] * 16
        for texture in self._reliefs:
            relief = self._mix(relief, texture, _over, x, y)
        out = [_overlay(p, q, 1) for p, q in zip(out, relief)]
        for texture, mix in self._layers:
            out = self._mix(out, texture, mix, x, y)
        return [tuple(int(c + 0.5) for c in p) + (255,) for p in out]

    def block(self, x, y):
        """The 16 (r, g, b, a) of block (x, y), already composed; it is remembered."""
        block = self._blocks.get((x, y))
        if block is None:
            block = self._blocks[x, y] = self._block(x, y)
        return block

    def at(self, u, v):
        x, y = int(u % 1.0 * self.width), int(v % 1.0 * self.height)
        return self.block(x >> 2, y >> 2)[(y & 3) * 4 + (x & 3)]


# ---------------------------------------------------------------- relief, shine and light

FLAT = (0, 132, 0, 132)                             # flat normal map: X in alpha, Y in green
DULL = (0, 0, 0, 0)                                 # no shine; also, no light
ROUGH, SHINE = 0.8, 0.2                             # roughness and shine of what has no map


class Placed:
    """A map that only occupies part of its texture: `texture` with its corner at `corner`, in `width`×`height`."""

    def __init__(self, texture, corner, width, height):
        self.width, self.height, self._texture, self._corner = width, height, texture, corner

    def block(self, x, y):
        x, y = x - self._corner[0] // 4, y - self._corner[1] // 4
        inside = 0 <= x < self._texture.columns and 0 <= y < self._texture.lines
        return self._texture.block(x, y) if inside else None

    def at(self, u, v):
        x, y = int(u % 1.0 * self.width), int(v % 1.0 * self.height)
        block = self.block(x >> 2, y >> 2)
        return block[(y & 3) * 4 + (x & 3)] if block else None


class Layers:
    """The map of a composed texture, with the value `neutral` where there is nothing.

    `layers`, from bottom to top: [(map or None, coverage)]. The coverage is the color texture of the part, which with its
    alpha hides what is below even if the part has no map; True if it covers everything and None if it covers nothing. With
    `light`, the map is light: it is added, also where the part does not cover.
    """

    def __init__(self, neutral, layers, width, height, light=False):
        self.width, self.height, self._layers, self._light = width, height, layers, light
        self._blank = [neutral] * 16
        self.block = functools.lru_cache(None)(self._block)

    def _block(self, x, y):
        out = self._blank
        for texture, cover in self._layers:
            texels = _fit(texture, x, y, self.width, self.height) if texture else None
            if texels is None and out is self._blank:
                continue
            texels = [q or n for q, n in zip(texels, self._blank)] if texels else self._blank
            if cover is True:
                shares = [1] * 16
            else:
                over = _fit(cover, x, y, self.width, self.height) if cover else None
                shares = [q[3] / 255 for q in over] if over else [0] * 16
            if self._light:
                out = [tuple(min(255, a * (1 - k) + b) for a, b in zip(p, q)) for p, q, k in zip(out, texels, shares)]
            elif any(shares):
                out = [_over(p, q, k) for p, q, k in zip(out, texels, shares)]
        return out


class Look:
    """An opaque image obtained from another pixel by pixel with `convert`: (r, g, b, a) → (r, g, b)."""

    def __init__(self, image, convert):
        self.width, self.height, self._image, self._convert = image.width, image.height, image, convert

    def block(self, x, y):
        return [tuple(int(c + 0.5) for c in self._convert(p)) + (255,) for p in self._image.block(x, y)]


def normal(p):
    """From the game's relief to the usual normal map (OpenGL, Y up)."""
    x, y = (min(1, max(-1, (c - 132) / 123)) for c in (p[3], p[1]))
    z = math.sqrt(max(0, 1 - x * x - y * y))
    size = math.sqrt(x * x + y * y + z * z) or 1
    return tuple(127.5 + 127.5 * c / size for c in (x, y, z))


def _strength(p):
    return max(p[1], p[3]) / 255


def specular(p):
    """Shine strength, in gray: the larger of the two the game stores (reflection and direct shine)."""
    return (255 * (SHINE + (1 - SHINE) * _strength(p)),) * 3


def roughness(p):
    """Approximate roughness, in gray: it goes down with shine strength and with reflection sharpness."""
    return (255 * (ROUGH - 0.6 * _strength(p) * (1 - p[0] / 255)),) * 3


def glow(p):
    return p[:3]
