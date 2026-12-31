"""Textures of a sim to full image, to export it: only the 4×4 blocks the meshes use are computed."""

import itertools
import math

from . import paint

_MARGIN = 2                                         # extra blocks around, for filtering and thumbnails


def used(image, meshes):
    """{(bx, by)} of the blocks of `image` the triangles touch, with margin.

    `meshes`: [(uv, triangles)]. UVs outside 0..1 repeat, as in `at`.
    """
    width, height = image.width, image.height
    columns, lines = (width + 3) // 4, (height + 3) // 4
    full = (1 << columns) - 1
    rows = [0] * lines                              # one integer per row of blocks, with one bit per column

    def span(left, right):
        """Block columns between two x coordinates in pixels."""
        a = math.floor(left)
        n = math.floor(right) - a
        if n >= width:
            return full
        a %= width
        if a + n < width:
            return (2 << (a + n >> 2)) - (1 << (a >> 2))
        return full + 1 - (1 << (a >> 2)) | (2 << (a + n - width >> 2)) - 1

    for uv, triangles in meshes:
        points = [(u * width, v * height) for u, v in uv]
        for i, j, k in triangles:
            a, b, c = points[i], points[j], points[k]
            xs = a[0], b[0], c[0]
            top, bottom = min(a[1], b[1], c[1]), max(a[1], b[1], c[1])
            y = top
            while True:
                row = math.floor(y)
                inside = row % height
                end = row + min(4 - inside % 4, height - inside)    # where this row of blocks ends
                if y == top and bottom < end:       # whole in one row: the most common
                    rows[inside >> 2] |= span(min(xs), max(xs))
                    break
                cut = []
                for (px, py), (qx, qy) in ((a, b), (b, c), (c, a)):
                    low, high = max(y, min(py, qy)), min(end, max(py, qy))
                    if py == qy:
                        if low <= high:
                            cut += px, qx
                    elif low <= high:
                        slope = (qx - px) / (qy - py)
                        cut += px + (low - py) * slope, px + (high - py) * slope
                rows[inside >> 2] |= span(min(cut), max(cut))
                if bottom < end:
                    break
                y = end

    out = [0] * lines
    for y, mask in enumerate(rows):
        if mask:
            wide = 0
            for d in range(-_MARGIN, _MARGIN + 1):
                s = d % columns
                wide |= (mask << s | mask >> columns - s) & full
            for d in range(-_MARGIN, _MARGIN + 1):
                out[(y + d) % lines] |= wide
    return {(x, y) for y, mask in enumerate(out) for x, bit in enumerate(bin(mask)[:1:-1]) if bit == "1"}


def _visible(flat):
    """The RGBA pixels of `flat` that are not fully transparent."""
    return b"".join(flat[i:i + 4] for i in range(0, len(flat), 4) if flat[i + 3])


def _mean(pixels):
    """Average color of consecutive RGBA pixels; None if there are none."""
    n = len(pixels) // 4
    return bytes((sum(pixels[c::4]) + n // 2) // n for c in range(3)) if n else None


def bake(image, blocks):
    """(rows, alpha) of the whole `image` from its `blocks`: RGB rows or, if something is see-through, RGBA.

    What is not in `blocks` gets the average color, and what is transparent, that of its neighbor: this avoids dark edges.
    """
    columns, lines = (image.width + 3) // 4, (image.height + 3) // 4
    flats = {}
    for x, y in blocks:
        block = image.block(x, y)
        flats[x, y] = bytes(itertools.chain.from_iterable(block)) if block else bytes(64)
    seen, holes, alpha, solid = [], [], False, b"\xff" * 16
    for key, flat in flats.items():
        a = flat[3::4]
        if a == solid:
            seen.append(flat)
        else:
            alpha = True
            seen.append(_visible(flat))
            if 0 in a:
                holes.append(key)
    mean = _mean(b"".join(seen)) or bytes(paint.NEUTRAL)
    for x, y in holes:
        flat = bytearray(flats[x, y])
        near = (((x + i) % columns, (y + j) % lines) for i, j in
                ((0, 0), (-1, 0), (1, 0), (0, -1), (0, 1), (-1, -1), (1, -1), (-1, 1), (1, 1)))
        color = next(filter(None, (_mean(_visible(flats.get(k, b""))) for k in near)), mean)
        for i in range(0, 64, 4):
            if not flat[i + 3]:
                flat[i:i + 3] = color
        flats[x, y] = flat

    stride = 16 * columns
    canvas = bytearray(mean + (b"\0" if alpha else b"\xff")) * (16 * columns * lines)
    for (x, y), flat in flats.items():
        at = 4 * y * stride + 16 * x
        for i in range(0, 64, 16):
            canvas[at:at + 16] = flat[i:i + 16]
            at += stride
    rows = []
    for y in range(image.height):
        row = canvas[y * stride:y * stride + 4 * image.width]
        if not alpha:
            del row[3::4]
        rows.append(bytes(row))
    return rows, alpha
