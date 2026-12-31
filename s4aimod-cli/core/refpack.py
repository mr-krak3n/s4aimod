"""RefPack/QFS decompressor (old packages)."""

from .errors import S4Error


def decompress(data, expected=None):
    try:
        if data[1] != 0xFB:
            raise S4Error("BAD_FORMAT", "cabecera RefPack no reconocida", header=data[:2].hex())
        n = 4 if data[0] & 0x80 else 3
        size = int.from_bytes(data[2:2 + n], "big")
        if expected is not None and size != expected:
            raise S4Error("BAD_FORMAT", "tamaño RefPack incoherente con el índice",
                          header=size, index=expected)
        i, out = 2 + n, bytearray()
        while len(out) < size:
            b = data[i]
            copy = off = 0
            if b < 0x80:
                plain, copy = b & 3, ((b & 0x1C) >> 2) + 3
                off = ((b & 0x60) << 3) + data[i + 1] + 1
                i += 2
            elif b < 0xC0:
                b2 = data[i + 1]
                plain, copy = b2 >> 6, (b & 0x3F) + 4
                off = ((b2 & 0x3F) << 8) + data[i + 2] + 1
                i += 3
            elif b < 0xE0:
                plain, copy = b & 3, ((b & 0xC) << 6) + data[i + 3] + 5
                off = ((b & 0x10) << 12) + (data[i + 1] << 8) + data[i + 2] + 1
                i += 4
            else:
                plain = ((b & 0x1F) << 2) + 4 if b < 0xFC else b & 3
                i += 1
            if i + plain > len(data):
                raise IndexError
            out += data[i:i + plain]
            i += plain
            if copy:
                start = len(out) - off
                if start < 0:
                    raise IndexError
                for k in range(copy):
                    out.append(out[start + k])
            if b >= 0xFC:
                break
    except IndexError:
        raise S4Error("BAD_FORMAT", "flujo RefPack dañado") from None
    if len(out) != size:
        raise S4Error("BAD_FORMAT", "RefPack: tamaño final incorrecto", got=len(out), expected=size)
    return bytes(out)
