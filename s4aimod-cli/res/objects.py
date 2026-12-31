"""Object Definition (OBJD) and Object Catalog (COBJ)."""

import struct

from ..core.binary import Reader
from ..core.dbpf import Key
from ..core.errors import S4Error
from ..core.hashing import fnv32

_KARRAY = 0xA4744BF2
#  name: (type name or array constant, codec)
_PROPS = {
    "Name": ("string8", "string"), "Tuning": ("string8", "string"), "MaterialVariant": ("string8", "string"),
    "TuningId": ("int64", "q"), "IsBaby": ("bool", "?"),
    "ThumbnailGeometryState": ("uint32", "I"), "SimoleonPrice": ("uint32", "I"),
    "PositiveEnvironmentScore": ("float", "f"), "NegativeEnvironmentScore": ("float", "f"),
    "Icon": (_KARRAY, "keys"), "Model": (_KARRAY, "keys"), "Rig": (_KARRAY, "keys"),
    "Slot": (_KARRAY, "keys"), "Footprint": (_KARRAY, "keys"), "Components": (_KARRAY, "hashes"),
}
PROPS = {}
for _n, (_t, _c) in _PROPS.items():
    PROPS[fnv32(_n) ^ (_t if isinstance(_t, int) else fnv32(_t))] = (_n, _c)
IDS = {n: (i, c) for i, (n, c) in PROPS.items()}


def _dec(codec, b):
    if codec == "string":
        n, = struct.unpack_from("<I", b)
        return b[4:4 + n].decode("utf-8", "surrogateescape")
    if codec == "keys":
        n, = struct.unpack_from("<I", b)
        out = []
        for i in range(n // 4):
            hi, lo, ty, gr = struct.unpack_from("<4I", b, 4 + 16 * i)
            out.append(str(Key(ty, gr, hi << 32 | lo)))
        return out
    if codec == "hashes":
        n, = struct.unpack_from("<I", b)
        return [f"0x{x:08X}" for x in struct.unpack_from(f"<{n}I", b, 4)]
    return struct.unpack("<" + codec, b)[0]


def _enc(codec, v):
    if codec == "string":
        b = v.encode("utf-8", "surrogateescape")
        return struct.pack("<I", len(b)) + b
    if codec == "keys":
        ks = [Key.parse(k) for k in v]
        return struct.pack("<I", 4 * len(ks)) + b"".join(
            struct.pack("<4I", k.instance >> 32, k.instance & 0xFFFFFFFF, k.type, k.group) for k in ks)
    if codec == "hashes":
        ns = [int(x, 0) for x in v]
        return struct.pack(f"<I{len(ns)}I", len(ns), *ns)
    return struct.pack("<" + codec, v)


class Objd:
    """Properties in order: list of [id, bytes]."""

    def __init__(self, data):
        r = Reader(data, what="OBJD")
        self.version, off = r.unpack("HI")
        if self.version != 2:
            raise S4Error("UNSUPPORTED", f"OBJD versión {self.version}")
        t = Reader(data, off, what="OBJD")
        rows = [t.unpack("II") for _ in range(t.u16())]
        ends = sorted({o for _, o in rows} | {off})
        self.props = []
        for pid, o in rows:
            if not 6 <= o < off:
                raise S4Error("BAD_FORMAT", "OBJD: propiedad fuera del recurso", offset=o)
            self.props.append([pid, data[o:next(e for e in ends if e > o)]])

    def as_dict(self):
        o = {}
        for pid, b in self.props:
            name, codec = PROPS.get(pid, (f"0x{pid:08X}", None))
            o[name] = _dec(codec, b) if codec else {"hex": b.hex()}
        return o

    def set(self, name, value):
        if name not in IDS:
            raise S4Error("BAD_VALUE", f"propiedad desconocida: {name}", valid=sorted(IDS))
        pid, codec = IDS[name]
        try:
            b = _enc(codec, value)
        except (struct.error, ValueError, AttributeError, TypeError) as e:
            raise S4Error("BAD_VALUE", f"valor no válido para {name}: {value!r} ({e})") from None
        for p in self.props:
            if p[0] == pid:
                p[1] = b
                return
        self.props.append([pid, b])

    def set_text(self, name, text):
        codec = IDS.get(name, (0, "string"))[1]
        try:
            v = {"string": str, "keys": lambda t: [x for x in t.split(",") if x],
                 "hashes": lambda t: [x for x in t.split(",") if x], "f": float,
                 "?": lambda t: {"true": True, "false": False}[t.lower()]}.get(codec, lambda t: int(t, 0))(text)
        except (ValueError, KeyError):
            raise S4Error("BAD_VALUE", f"valor no válido para {name}: {text}") from None
        self.set(name, v)

    def encode(self):
        body, rows, pos = b"", [], 6
        for pid, b in self.props:
            rows.append(struct.pack("<II", pid, pos))
            body += b
            pos += len(b)
        return struct.pack("<HI", self.version, pos) + body + struct.pack("<H", len(rows)) + b"".join(rows)


COBJ_FIELDS = {"name_key": 8, "description_key": 12, "price": 16}


def cobj_read(data):
    r = Reader(data, what="COBJ")
    ver, common, name, desc, price = r.unpack("5I")
    thumb, dev = r.unpack("QI")
    styles = []
    for _ in range(r.u8()):
        i, t, g = r.unpack("QII")
        styles.append(str(Key(t, g, i)))
    o = {"version": ver, "common_version": common, "name_key": f"0x{name:08X}", "description_key": f"0x{desc:08X}",
         "price": price, "thumbnail_hash": f"{thumb:016X}", "dev_category_flags": f"0x{dev:08X}",
         "product_styles": styles}
    if common >= 10:
        o["pack_id"] = r.i16()
        r.take(10)
    elif r.u8():
        r.u8()
    n = r.u32()
    o["tags"] = [r.u32() if common >= 11 else r.u16() for _ in range(n)]
    n = r.u32()
    o["selling_points"] = [dict(zip(("commodity", "amount"), r.unpack("Hi"))) for _ in range(n)]
    u1, u2, sort, var = r.unpack("IIHQ")
    o.update(unlock_by=f"0x{u1:08X}", unlocked_by=f"0x{u2:08X}", swatch_sort_priority=sort,
             variant_thumbnail_hash=f"{var:016X}")
    return o


def cobj_set(data, field, value):
    if field not in COBJ_FIELDS:
        raise S4Error("BAD_VALUE", f"campo no editable: {field}", valid=list(COBJ_FIELDS))
    cobj_read(data)
    if not 0 <= value < 1 << 32:
        raise S4Error("BAD_VALUE", f"{field} fuera de rango: {value}")
    b = bytearray(data)
    struct.pack_into("<I", b, COBJ_FIELDS[field], value)
    return bytes(b)
