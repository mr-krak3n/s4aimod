"""Name Map (0166038C): instance -> name."""

import struct

from ..core.binary import Reader


def decode(data):
    r = Reader(data, what="NameMap")
    r.u32()
    out = {}
    for _ in range(r.u32()):
        i, n = r.unpack("QI")
        out[f"{i:016X}"] = r.take(n).decode("utf-8", "replace")
    return out


def encode(names):
    out = [struct.pack("<II", 1, len(names))]
    for i, n in names.items():
        b = n.encode("utf-8")
        out.append(struct.pack("<QI", int(i, 16), len(b)) + b)
    return b"".join(out)
