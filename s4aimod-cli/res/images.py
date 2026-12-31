"""Images: DST/DDS, RLE2/RLES, LRLE and JPEG thumbnails.

Everything is taken to DDS (DXT blocks) or RGBA; PNG needs Pillow.
"""

import io
import struct

from ..core import types
from ..core.binary import Reader
from ..core.errors import S4Error
from . import dxt

SWIZZLE = {b"DST1": b"DXT1", b"DST3": b"DXT3", b"DST5": b"DXT5"}


def _pillow():
    try:
        from PIL import Image
    except ImportError:
        raise S4Error("TOOL_MISSING", "esta operación necesita Pillow", install="pip install pillow") from None
    return Image


def _cols(data, sizes):
    """Splits `data` (consecutive streams) according to per-block sizes."""
    n = len(data) // sum(sizes)
    out, pos = [], 0
    for s in sizes:
        out.append(data[pos:pos + s * n])
        pos += s * n
    return n, out


def _weave(n, streams, sizes):
    row = sum(sizes)
    out = bytearray(n * row)
    base = 0
    for st, s in zip(streams, sizes):
        for k in range(s):
            out[base + k::row] = st[k::s]
        base += s
    return bytes(out)


def _unweave(data, sizes):
    row, base, out = sum(sizes), 0, []
    for s in sizes:
        st = bytearray(len(data) // row * s)
        for k in range(s):
            st[k::s] = data[base + k::row]
        out.append(bytes(st))
        base += s
    return out


def dst_to_dds(d):
    """Shuffled DST -> normal DDS. An already normal DDS comes back unchanged."""
    fcc = d[84:88]
    if fcc not in SWIZZLE:
        return d
    body = d[128:]
    if fcc == b"DST1":
        n, st = _cols(body, (4, 4))
        px = _weave(n, st, (4, 4))
    elif fcc == b"DST5":
        n, (a, c, ai, ci) = _cols(body, (2, 4, 6, 4))
        px = _weave(n, (a, ai, c, ci), (2, 6, 4, 4))
    else:
        raise S4Error("UNSUPPORTED", "DST3 no está soportado")
    return d[:84] + SWIZZLE[fcc] + d[88:128] + px


def dds_to_dst(d):
    fcc = d[84:88]
    if fcc == b"DXT1":
        return d[:84] + b"DST1" + d[88:128] + b"".join(_unweave(d[128:], (4, 4)))
    if fcc == b"DXT5":
        a, ai, c, ci = _unweave(d[128:], (2, 6, 4, 4))
        return d[:84] + b"DST5" + d[88:128] + a + c + ai + ci
    if fcc in SWIZZLE:
        return d
    raise S4Error("UNSUPPORTED", f"DDS {fcc!r}: solo DXT1 y DXT5 se convierten a DST")


def dds_header(fcc, w, h, mips):
    linear = max(1, (w + 3) // 4) * max(1, (h + 3) // 4) * (8 if fcc == b"DXT1" else 16)
    return struct.pack("<4s7I44x2I4s5I5I", b"DDS ", 124, 0xA1007, h, w, linear, 1, mips, 32, 4, fcc,
                       0, 0, 0, 0, 0, 0x401008 if mips > 1 else 0x1000, 0, 0, 0, 0)


_CLEAR = {b"RLE2": bytes.fromhex("0005000000000000ffffffff00000000"),
          b"RLES": bytes.fromhex("0005000000000000") + bytes(8)}


def _rle_header(d):
    r = Reader(d, what="RLE")
    r.take(4)
    magic = r.take(4)
    if magic not in _CLEAR:
        raise S4Error("UNSUPPORTED", f"RLE con firma {magic!r}")
    w, h, mips, _ = r.unpack("4H")
    k = 6 if magic == b"RLES" else 5
    return magic, w, h, mips, [r.unpack(f"{k}i") for _ in range(mips)]


def rle_runs(d):
    """(operation, no. of blocks) of the sections of the largest level of an RLE2: 0 transparent, 1 with all
    their data, 2 opaque. Works for DXT5 and for L8 (one channel; there 2 is white)."""
    size = {b"DXT5": 20, b"L8  ": 8}.get(d[:4])
    if size is None or d[4:8] != b"RLE2" or len(d) < 16 + size:
        raise S4Error("UNSUPPORTED", f"RLE {d[:8]!r}: solo RLE2 de DXT5 o L8")
    w, h, mips, _ = struct.unpack_from("<4H", d, 8)
    start = pos = struct.unpack_from("<i", d, 16)[0]
    want = (w + 3) // 4 * ((h + 3) // 4)
    out, n = [], 0
    while n < want:
        if not start <= pos <= len(d) - 2:
            raise S4Error("BAD_FORMAT", "RLE: truncado", at=pos)
        op, = struct.unpack_from("<H", d, pos)
        if op & 3 == 3 or not op >> 2:
            raise S4Error("BAD_FORMAT", "RLE: comando desconocido", op=op)
        out.append((op & 3, op >> 2))
        n += op >> 2
        pos += 2
    if n != want:
        raise S4Error("BAD_FORMAT", "RLE: número de bloques incorrecto", got=n, want=want)
    return out


def l8_to_gray(d):
    """(width, height, one byte per pixel) of a single-channel RLE2: the fur layers."""
    w, h = struct.unpack_from("<2H", d, 8)
    pos, out = struct.unpack_from("<i", d, 20)[0], []
    for op, count in rle_runs(d):
        if op == 1:
            out.append(d[pos:pos + 16 * count])
            pos += 16 * count
        else:
            out.append((b"\xff" if op else b"\0") * (16 * count))
    px, wide = b"".join(out), (w + 3) // 4
    if len(px) != 16 * wide * ((h + 3) // 4):
        raise S4Error("BAD_FORMAT", "RLE: truncado")
    out = []
    for y in range(h):
        first = 16 * wide * (y // 4) + y % 4 * 4
        out.append(b"".join(px[p:p + 4] for p in range(first, first + 16 * wide, 16))[:w])
    return w, h, b"".join(out)


def rle_to_dds(d):
    if d[:4] != b"DXT5":
        raise S4Error("UNSUPPORTED", f"RLE {d[:4]!r}: solo DXT5")
    magic, w, h, mips, heads = _rle_header(d)
    out = [dds_header(b"DXT5", w, h, mips)]
    for i, hd in enumerate(heads):
        cmd, p2, p3, p0, p1 = hd[:5]
        end = heads[i + 1][0] if i + 1 < mips else heads[0][1]
        n = 0
        while cmd < end:
            op, = struct.unpack_from("<H", d, cmd)
            cmd += 2
            cnt, op = op >> 2, op & 3
            n += cnt
            if op == 0:
                out.append(_CLEAR[magic] * cnt)
            elif op == 1 or (op == 2 and magic == b"RLES"):
                for _ in range(cnt):
                    out.append(d[p0:p0 + 2] + d[p1:p1 + 6] + d[p2:p2 + 4] + d[p3:p3 + 4])
                    p0 += 2; p1 += 6; p2 += 4; p3 += 4
            elif op == 2:
                for _ in range(cnt):
                    out.append(b"\x00\x05\xff\xff\xff\xff\xff\xff" + d[p2:p2 + 4] + d[p3:p3 + 4])
                    p2 += 4; p3 += 4
            else:
                raise S4Error("BAD_FORMAT", "RLE: comando desconocido", op=op)
        want = max(1, (max(1, w >> i) + 3) // 4) * max(1, (max(1, h >> i) + 3) // 4)
        if n != want:
            raise S4Error("BAD_FORMAT", "RLE: número de bloques incorrecto", mip=i, got=n, want=want)
    return b"".join(out)


def dds_to_rle2(d):
    if d[84:88] != b"DXT5":
        raise S4Error("UNSUPPORTED", "RLE2 necesita un DDS DXT5")
    h, w = struct.unpack_from("<II", d, 12)
    mips = max(1, struct.unpack_from("<I", d, 28)[0])
    pos = 128
    cmds, streams, marks = bytearray(), [bytearray() for _ in range(4)], []
    for i in range(mips):
        marks.append((len(cmds), *map(len, streams)))
        n = max(1, (max(1, w >> i) + 3) // 4) * max(1, (max(1, h >> i) + 3) // 4)
        last = run = None

        def flush():
            if run:
                cmds.extend(struct.pack("<H", run << 2 | last))
        for _ in range(n):
            b = d[pos:pos + 16]
            if len(b) != 16:
                raise S4Error("BAD_FORMAT", "DDS truncado")
            pos += 16
            alpha = _alphas(b)
            op = 0 if not any(alpha) else 2 if min(alpha) == 255 else 1
            if op != last or run == 0x3FFF:
                flush()
                last, run = op, 0
            run += 1
            if op == 1:
                streams[0] += b[:2]
                streams[1] += b[2:8]
            if op:
                streams[2] += b[8:12]
                streams[3] += b[12:16]
        flush()
    base = 16 + 20 * mips
    s0, s1, s2, s3 = streams
    # order on disk: commands, color endpoints, color indices, alpha endpoints, alpha indices
    o2 = base + len(cmds)
    o3 = o2 + len(s2)
    o0 = o3 + len(s3)
    o1 = o0 + len(s0)
    head = b"DXT5RLE2" + struct.pack("<4H", w, h, mips, 0)
    for c, m0, m1, m2, m3 in marks:
        head += struct.pack("<5i", base + c, o2 + m2, o3 + m3, o0 + m0, o1 + m1)
    return bytes(head + cmds + s2 + s3 + s0 + s1)


def dds_to_rles(d, cover=None):
    """DDS DXT5 -> RLES (shine). `cover`: coverage per mip (one byte per pixel, rows of width multiple of 4);
    without it, an all-zero block stays uncovered and the rest, fully covered."""
    if d[84:88] != b"DXT5":
        raise S4Error("UNSUPPORTED", "RLES necesita un DDS DXT5")
    h, w = struct.unpack_from("<II", d, 12)
    mips = max(1, struct.unpack_from("<I", d, 28)[0])
    pos = 128
    cmds, streams, marks = bytearray(), [bytearray() for _ in range(5)], []
    for i in range(mips):
        marks.append((len(cmds), *map(len, streams)))
        bw, bh = (max(1, w >> i) + 3) // 4, (max(1, h >> i) + 3) // 4
        last, run = None, 0
        for n in range(bw * bh):
            b = d[pos:pos + 16]
            if len(b) != 16:
                raise S4Error("BAD_FORMAT", "DDS truncado")
            pos += 16
            if cover:
                x, y = n % bw * 4, n // bw * 4
                mask = b"".join(cover[i][(y + r) * bw * 4 + x:(y + r) * bw * 4 + x + 4] for r in range(4))
                op = 0 if not any(mask) else 2 if min(mask) == 255 else 1
            else:
                op = 2 if any(_alphas(b)) or b[8:12] != bytes(4) else 0
            if op != last or run == 0x3FFF:
                if run:
                    cmds += struct.pack("<H", run << 2 | last)
                last, run = op, 0
            run += 1
            if op:
                for st, part in zip(streams, (b[8:12], b[12:16], b[:2], b[2:8])):
                    st += part
            if op == 1:
                streams[4] += mask
        cmds += struct.pack("<H", run << 2 | last)
    # order on disk: commands, color endpoints and indices, alpha endpoints and indices, mask
    base = 16 + 24 * mips + len(cmds)
    at = [base + sum(map(len, streams[:k])) for k in range(5)]
    head = b"DXT5RLES" + struct.pack("<4H", w, h, mips, 0)
    for c, *m in marks:
        head += struct.pack("<6i", 16 + 24 * mips + c, *(a + x for a, x in zip(at, m)))
    return bytes(head + cmds + b"".join(streams))


def _rles_cover(d, mips):
    """Coverage of each mip of an image: covers what is not transparent black."""
    Image = _pillow()
    im = Image.open(io.BytesIO(d)).convert("RGBA")
    full = Image.frombytes("L", im.size, bytes(255 if any(p) else 0 for p in zip(*[iter(im.tobytes())] * 4)))
    out = []
    for i in range(mips):
        lw, lh = max(1, im.width >> i), max(1, im.height >> i)
        lv = full.resize((lw, lh), Image.BOX) if i else full
        size = (lw + 3) // 4 * 4, (lh + 3) // 4 * 4
        out.append((lv if lv.size == size else lv.resize(size, Image.NEAREST)).tobytes())
    return out


def _alphas(b):
    """Alpha values a DXT5 block actually uses."""
    a0, a1 = b[0], b[1]
    if a0 > a1:
        t = [a0, a1] + [((7 - k) * a0 + k * a1) // 7 for k in range(1, 7)]
    else:
        t = [a0, a1] + [((5 - k) * a0 + k * a1) // 5 for k in range(1, 5)] + [0, 255]
    bits = int.from_bytes(b[2:8], "little")
    return {t[bits >> 3 * k & 7] for k in range(16)}


def _varint(d, p, first, shift):
    """(value, next position) of an integer whose first byte contributes `shift` bits; the rest, 7."""
    v = (first & 0x7F) >> (7 - shift)
    while first & 0x80:
        first = d[p]
        p += 1
        v |= (first & 0x7F) << shift
        shift += 7
    return v, p


def _lrle_v2(d, p, total, pal):
    """Pixel runs of an LRLE V002: [(how many, bytes)]."""
    count = 0
    while count < total:
        b = d[p]
        p += 1
        if b & 1:
            k, p = _varint(d, p, b, 5)
            if b & 2:
                yield k, d[p:p + 4 * k]
                p += 4 * k
            else:
                px = []
                for _ in range(min(k, total - count + 1)):
                    c, p = _varint(d, p + 1, d[p], 7)
                    px.append(pal[c])
                yield k, b"".join(px)
        else:
            (k, p), m = _varint(d, p, b, 4), b & 7
            if m == 6:
                c = d[p:p + 4]
                p += 4
            elif m == 2:
                c = pal[d[p]]
                p += 1
            elif m == 4:
                c = pal[d[p] | d[p + 1] << 8]
                p += 2
            else:
                raise S4Error("BAD_FORMAT", "LRLE: instrucción desconocida", byte=b)
            yield k, c * min(k, total - count)
        count += k


def _lrle_v0(d, p, total):
    """Pixel runs of an old LRLE (version 0): [(how many, bytes)]."""
    count = 0
    while count < total:
        b = d[p]
        p += 1
        k, m = b >> 2, b & 3
        if m in (0, 2):                             # only single-color runs exceed 63 pixels
            k, p = _varint(d, p, b, 5)
        if m == 0:
            px = bytes(4 * min(k, total - count))
        elif m == 1:
            px = d[p:p + 4 * k]
            p += 4 * k
        elif m == 2:
            px = d[p:p + 4] * min(k, total - count)
            p += 4
        else:                                       # the four channels, one after another and compressed
            flat = bytearray()
            while len(flat) < 4 * k:
                c = d[p]
                n, p = _varint(d, p + 1, c, 6 if c & 1 else 5)
                if not n or n > 4 * k - len(flat):
                    raise S4Error("BAD_FORMAT", "LRLE: tramo de canales incorrecto")
                if c & 1:
                    flat += d[p:p + n]
                    p += n
                elif c & 2:
                    flat += d[p:p + 1] * n
                    p += 1
                else:
                    flat += bytes(n)
            px = bytearray(4 * k)
            for i in range(4):
                px[i::4] = flat[i * k:(i + 1) * k]
        yield k, bytes(px)
        count += k


def lrle_to_rgba(d):
    """First mip of an LRLE (V002 or the old one, version 0) -> (width, height, RGBA bytes)."""
    r = Reader(d, what="LRLE")
    if r.take(4) != b"LRLE":
        raise S4Error("BAD_FORMAT", "no es una LRLE")
    ver = r.take(4)
    if ver not in (b"V002", bytes(4)):
        raise S4Error("UNSUPPORTED", f"LRLE {ver!r}")
    w, h = r.unpack("HH")
    if w > 8192 or h > 8192:
        raise S4Error("BAD_FORMAT", "LRLE: dimensiones absurdas", width=w, height=h)
    mips = r.u32()
    offs = [r.u32() for _ in range(mips)]
    pal = [r.take(4) for _ in range(r.u32())] if ver == b"V002" else None
    total = ((w + 3) // 4) * ((h + 3) // 4) * 16
    start, px, count = r.pos + offs[0], [], 0
    try:
        for k, run in _lrle_v0(d, start, total) if pal is None else _lrle_v2(d, start, total, pal):
            if not k:
                raise S4Error("BAD_FORMAT", "LRLE: tramo vacío")
            count += k
            if count > total:
                raise S4Error("BAD_FORMAT", "LRLE: sobran píxeles", got=count, want=total)
            px.append(run)
    except IndexError:
        raise S4Error("BAD_FORMAT", "LRLE truncada") from None
    flat = b"".join(px)
    if len(flat) != total * 4:
        raise S4Error("BAD_FORMAT", "LRLE: número de píxeles incorrecto", got=len(flat) // 4, want=total)
    # 4x4 blocks -> rows, BGRA -> RGBA
    bw = (w + 3) // 4
    out = bytearray(w * h * 4)
    for y in range(h):
        first = (y // 4 * bw * 16 + y % 4 * 4) * 4
        row = b"".join(flat[o:o + 16] for o in range(first, first + bw * 64, 64))[:w * 4]
        out[y * w * 4:(y + 1) * w * 4] = row
    out[0::4], out[2::4] = out[2::4], out[0::4]
    return w, h, bytes(out)


def _jpeg_alpha(d):
    """Thumbnails carry the alpha channel as a PNG after an ALFA marker."""
    i = d.find(b"ALFA", 0, 4096)
    if i < 0:
        return None
    n, = struct.unpack_from(">I", d, i + 4)
    return d[i + 8:i + 8 + n]


def info(d):
    if d[:4] == b"DDS ":
        h, w = struct.unpack_from("<II", d, 12)
        return {"format": d[84:88].decode("latin1").strip("\0") or "RGB", "width": w, "height": h,
                "mips": struct.unpack_from("<I", d, 28)[0] or 1}
    if d[4:8] in _CLEAR:
        m, w, h, n, _ = _rle_header(d)
        return {"format": m.decode() + (" L8" if d[:4] == b"L8  " else ""), "width": w, "height": h, "mips": n}
    if d[:4] == b"LRLE":
        w, h, n = struct.unpack_from("<HHI", d, 8)
        return {"format": "LRLE " + (d[4:8].decode("latin1") if d[4] else "V000"), "width": w, "height": h, "mips": n}
    if d[:8] == b"\x89PNG\r\n\x1a\n":
        w, h = struct.unpack_from(">II", d, 16)
        return {"format": "PNG", "width": w, "height": h, "mips": 1}
    if d[:2] == b"\xff\xd8":
        o = {"format": "JPEG", "mips": 1, "alpha": _jpeg_alpha(d) is not None}
        p = 2
        while p + 9 < len(d) and d[p] == 0xFF:
            if d[p + 1] in (0xC0, 0xC1, 0xC2):
                o["height"], o["width"] = struct.unpack_from(">HH", d, p + 5)
                break
            p += 2 + struct.unpack_from(">H", d, p + 2)[0]
        return o
    return {"format": "unknown", "magic": d[:8].hex()}


def to_dds(d):
    if d[:4] == b"DDS ":
        return dst_to_dds(d)
    if d[4:8] in _CLEAR:
        return rle_to_dds(d)
    raise S4Error("UNSUPPORTED", "esta imagen no se puede exportar a DDS; usa png", **info(d))


def to_png(d):
    Image = _pillow()
    try:
        if d[:4] == b"LRLE":
            w, h, px = lrle_to_rgba(d)
            im = Image.frombytes("RGBA", (w, h), px)
        elif d[:8] == b"L8  RLE2":
            w, h, px = l8_to_gray(d)
            im = Image.frombytes("L", (w, h), px)
        elif d[:4] == b"DDS " or d[4:8] in _CLEAR:
            im = Image.open(io.BytesIO(to_dds(d))).convert("RGBA")
        elif d[:2] == b"\xff\xd8":
            im = Image.open(io.BytesIO(d)).convert("RGB")
            a = _jpeg_alpha(d)
            if a:
                im.putalpha(Image.open(io.BytesIO(a)).convert("L"))
        else:
            im = Image.open(io.BytesIO(d))
        b = io.BytesIO()
        im.save(b, "PNG")
        return b.getvalue()
    except (OSError, NotImplementedError, ValueError) as e:
        raise S4Error("BAD_FORMAT", f"no se puede decodificar la imagen: {e}", **info(d)) from None


def _compress(im, fcc):
    """DXT blocks of an RGBA image with sides that are multiples of 4."""
    import PIL
    if tuple(int(x) for x in PIL.__version__.split(".")[:2]) < (11, 2):    # without DXT: it would save uncompressed
        return dxt.encode(im.tobytes(), im.width, im.height, fcc)
    b = io.BytesIO()
    im.save(b, "DDS", pixel_format=fcc)
    return b.getvalue()[128:]


def image_to_dds(d, fcc, mips=True):
    """PNG/JPEG/… -> DDS DXT1/DXT5 with mip chain."""
    Image = _pillow()
    try:
        im = Image.open(io.BytesIO(d)).convert("RGBA")
    except OSError as e:
        raise S4Error("BAD_FORMAT", f"no se puede leer la imagen de entrada: {e}") from None
    w, h = im.size
    if w % 4 or h % 4:
        raise S4Error("BAD_VALUE", "ancho y alto deben ser múltiplos de 4", width=w, height=h)
    levels, blocks = 0, []
    while True:
        lw, lh = max(1, w >> levels), max(1, h >> levels)
        lv = im.resize((lw, lh), Image.LANCZOS) if levels else im
        pw, ph = (lw + 3) // 4 * 4, (lh + 3) // 4 * 4
        if (pw, ph) != (lw, lh):
            lv = lv.resize((pw, ph), Image.NEAREST)
        blocks.append(_compress(lv, fcc))
        levels += 1
        if not mips or (lw == 1 and lh == 1):
            break
    return dds_header(fcc.encode(), w, h, levels) + b"".join(blocks)


def import_as(d, tid, fcc="DXT5", mips=True):
    """Converts a PNG/DDS to the format that resource type `tid` stores."""
    if tid in (types.RLE2, types.RLES):
        fcc = "DXT5"
    if tid in (types.DST, types.RLE2, 0xB6C8B6A0):
        dds = dst_to_dds(d) if d[:4] == b"DDS " else image_to_dds(d, fcc, mips)
        return dds_to_dst(dds) if tid == types.DST else dds_to_rle2(dds) if tid == types.RLE2 else dds
    if tid == types.RLES:
        if d[:4] == b"DDS ":
            return dds_to_rles(dst_to_dds(d))
        dds = image_to_dds(d, fcc, mips)
        return dds_to_rles(dds, _rles_cover(d, struct.unpack_from("<I", dds, 28)[0]))
    if tid == 0x2F7D0004:
        return d if d[:4] == b"\x89PNG" else to_png(d)
    raise S4Error("UNSUPPORTED", f"no se puede importar una imagen como {types.name(tid) or f'{tid:08X}'}",
                  supported=["dst_image", "rle2_image", "rles_image", "dds_image", "png_image"])
