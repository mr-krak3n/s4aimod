"""DXT1/DXT5 compression for Pillow < 11.2, which lacks it (the one for Python 3.7 goes up to 9.5).

Reproduces byte for byte Pillow's src/libImaging/BcnEncode.c, including its
32-bit float arithmetic.

Origin: it is a Python translation of that file from Pillow 12.1.1
(https://github.com/python-pillow/Pillow), which is distributed under this license:

    The Python Imaging Library (PIL) is

        Copyright © 1997-2011 by Secret Labs AB
        Copyright © 1995-2011 by Fredrik Lundh and contributors

    Pillow is the friendly PIL fork. It is

        Copyright © 2010 by Jeffrey A. Clark and contributors

    Like PIL, Pillow is licensed under the open source MIT-CMU License:

    By obtaining, using, and/or copying this software and/or its associated
    documentation, you agree that you have read, understood, and will comply
    with the following terms and conditions:

    Permission to use, copy, modify and distribute this software and its
    documentation for any purpose and without fee is hereby granted,
    provided that the above copyright notice appears in all copies, and that
    both that copyright notice and this permission notice appear in supporting
    documentation, and that the name of Secret Labs AB or the author not be
    used in advertising or publicity pertaining to distribution of the software
    without specific, written prior permission.

    SECRET LABS AB AND THE AUTHOR DISCLAIMS ALL WARRANTIES WITH REGARD TO THIS
    SOFTWARE, INCLUDING ALL IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS.
    IN NO EVENT SHALL SECRET LABS AB OR THE AUTHOR BE LIABLE FOR ANY SPECIAL,
    INDIRECT OR CONSEQUENTIAL DAMAGES OR ANY DAMAGES WHATSOEVER RESULTING FROM
    LOSS OF USE, DATA OR PROFITS, WHETHER IN AN ACTION OF CONTRACT, NEGLIGENCE
    OR OTHER TORTIOUS ACTION, ARISING OUT OF OR IN CONNECTION WITH THE USE OR
    PERFORMANCE OF THIS SOFTWARE.
"""

import struct

_F = struct.Struct("f")


def _f32(x):
    return _F.unpack(_F.pack(x))[0]


def _rgb(c):
    r, g, b = (c & 0xF800) >> 8, (c & 0x7E0) >> 3, (c & 0x1F) << 3
    return r | r >> 5, g | g >> 6, b | b >> 5


def _index(pixel, low, high, punch):
    """2-bit index of a color between the two endpoints."""
    distance, total = 0.0, 0
    for v, a, b in zip(pixel, low, high):
        if a != b:
            distance = _f32(distance + _f32(abs(v - a) / abs(b - a)))
            total += 1
    if not total:
        return 0
    if punch:       # three colors and transparent
        distance = _f32(distance * (4 // total))
        return 0 if distance < 1 else 2 if distance < 3 else 1
    distance = _f32(distance * (6 // total))
    return 1 if distance < 1 else 3 if distance < 3 else 2 if distance < 5 else 0


def _color(block, separate_alpha, cache):
    low = high = None
    punch = False
    for r, g, b, a in block:
        if separate_alpha and not a:
            punch = True
            continue
        c = (r >> 3) << 11 | (g >> 2) << 5 | b >> 3
        if low is None or c < low:
            low = c
        if high is None or c > high:
            high = c
    low, high = low or 0, high or 0
    a, b = _rgb(low), _rgb(high)
    bits = 0
    for n, p in enumerate(block):
        if punch and not p[3]:
            i = 3
        else:
            key = (p[:3], low, high, punch)
            i = cache.get(key)
            if i is None:
                i = cache[key] = _index(p[:3], a, b, punch)
        bits |= i << (2 * n)
    return struct.pack("<HHI", low, high, bits) if punch else struct.pack("<HHI", high, low, bits)


def _alpha(values):
    low, high = min(values), max(values)
    span = high - low
    bits = 0
    for n, v in enumerate(values):
        if not v:
            i = 6
        elif v == 255:
            i = 7
        else:
            d = _f32(_f32(abs(v - low) / span) * 10) if span else 0
            i = 2 if d < 3 else 3 if d < 5 else 4 if d < 7 else 5
        bits |= i << (3 * n)
    return bytes((low, high)) + bits.to_bytes(6, "little")


def encode(rgba, width, height, fcc):
    """DXT1/DXT5 blocks of an RGBA image whose sides are multiples of 4."""
    out, cache, blocks = [], {}, {}
    stride = width * 4
    for y in range(0, height * stride, stride * 4):
        for x in range(y, y + stride, 16):
            raw = b"".join(rgba[o:o + 16] for o in range(x, x + stride * 4, stride))
            done = blocks.get(raw)
            if done is None:
                block = [tuple(raw[i:i + 4]) for i in range(0, 64, 4)]
                done = _color(block, fcc == "DXT1", cache)
                if fcc == "DXT5":
                    done = _alpha(raw[3::4]) + done
                blocks[raw] = done
            out.append(done)
    return b"".join(out)
