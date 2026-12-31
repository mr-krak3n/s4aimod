"""SimData (DATA 0x100/0x101) <-> JSON.

JSON model:
  version, unused
  schemas:   [{name, hash, size, fields: [{name, type, offset, schema?, target?}]}]
             target: schema of the objects of an Object field that does not declare it (the normal case in the game)
  instances: [{name, schema, rows: [{field: value}]}]

Values: scalars as is; ResourceKey as "T:G:I"; LocalizationKey as
"0xXXXXXXXX"; integers of more than 53 bits as a decimal string; Object as a dict;
Vector as {"of": type, "schema"?: name, "items": [...]}; Variant as
{"tag": "0x…", "of": type, "schema"?: name, "value": …} (without value: of=null).
"""

import struct

from ..core.binary import cstring
from ..core.dbpf import Key
from ..core.errors import S4Error
from ..core.hashing import FNV32_EMPTY, fnv32

NULL = 0x80000000
#        name: (id, size, alignment, struct format)
TYPES = {
    "Boolean": (0, 1, 1, "?"), "Character": (1, 1, 1, "B"), "Int8": (2, 1, 1, "b"), "UInt8": (3, 1, 1, "B"),
    "Int16": (4, 2, 2, "h"), "UInt16": (5, 2, 2, "H"), "Int32": (6, 4, 4, "i"), "UInt32": (7, 4, 4, "I"),
    "Int64": (8, 8, 8, "q"), "UInt64": (9, 8, 8, "Q"), "Float": (10, 4, 4, "f"), "String": (11, 4, 4, None),
    "HashedString": (12, 8, 4, None), "Object": (13, 4, 4, None), "Vector": (14, 8, 4, None),
    "Float2": (15, 8, 4, "2f"), "Float3": (16, 12, 4, "3f"), "Float4": (17, 16, 4, "4f"),
    "TableSetReference": (18, 8, 8, "Q"), "ResourceKey": (19, 16, 8, None),
    "LocalizationKey": (20, 4, 4, None), "Variant": (21, 8, 4, None),
}
IDS = {v[0]: k for k, v in TYPES.items()}


def _bad(msg, **kw):
    return S4Error("BAD_FORMAT", "SimData: " + msg, **kw)


def _big(v):
    return str(v) if abs(v) > 1 << 53 else v


# ---------------------------------------------------------------- reading
def decode(data):
    try:
        return _Decoder(data).run()
    except struct.error:
        raise _bad("datos truncados") from None


class _Decoder:
    def __init__(self, d):
        self.d = d

    def u(self, o):
        return struct.unpack_from("<I", self.d, o)[0]

    def ptr(self, o):
        v = self.u(o)
        return None if v == NULL else o + (v - (1 << 32) if v >> 31 else v)

    def name(self, o):
        p = self.ptr(o)
        return None if p is None else cstring(self.d, p)

    def load(self):
        d = self.d
        if d[:4] != b"DATA":
            raise _bad("falta la firma DATA")
        ver = self.u(4)
        if ver not in (0x100, 0x101):
            raise S4Error("UNSUPPORTED", f"SimData versión 0x{ver:X}")
        tables, ntab, schemas, nsch = self.ptr(8), self.u(12), self.ptr(16), self.u(20)
        self.schemas, self.at = [], {}
        for i in range(nsch):
            o = schemas + 24 * i
            s = {"name": self.name(o), "hash": f"0x{self.u(o + 8):08X}", "size": self.u(o + 12), "fields": []}
            self.at[o] = s
            self.schemas.append((o, s))
        for o, s in self.schemas:
            fo = self.ptr(o + 16)
            for j in range(self.u(o + 20)):
                q = fo + 20 * j
                t = self.u(q + 8)
                if t not in IDS:
                    raise S4Error("UNSUPPORTED", f"SimData: tipo de dato {t}", schema=s["name"])
                f = {"name": self.name(q), "type": IDS[t], "offset": self.u(q + 12)}
                sp = self.ptr(q + 16)
                if sp is not None:
                    f["schema"] = self._schema(sp)["name"]
                s["fields"].append(f)
        self.byname = {s["name"]: s for _, s in self.schemas}
        # A game resource (the base combined tuning of EP01) points to its schemas as
        # if each header were followed by its fields, although the headers are contiguous.
        shifted, o = {}, schemas
        for _, s in self.schemas:
            shifted[o] = s
            o += 24 + 20 * len(s["fields"])
        self.tables = []
        for i in range(ntab):
            o = tables + 28 * i
            sp = self.ptr(o + 8)
            size = self.u(o + 16)
            if sp is not None and sp not in self.at and shifted.get(sp, {}).get("size") == size:
                schema = shifted[sp]
            else:
                schema = self._schema(sp) if sp is not None else None
            t = {"name": self.name(o), "schema": schema,
                 "type": IDS.get(self.u(o + 12)), "size": size, "at": self.ptr(o + 20),
                 "count": self.u(o + 24)}
            if t["count"] and (t["at"] is None or t["count"] > len(d) or t["at"] + t["size"] * t["count"] > len(d)):
                raise _bad("tabla fuera del recurso", table=i)
            self.tables.append(t)
        self.version = ver
        return self

    def run(self):
        ver = self.load().version
        out = {"version": ver}
        if ver == 0x101:
            out["unused"] = self.u(24)
        out["schemas"] = [s for _, s in self.schemas]
        out["instances"] = []
        for t in self.tables:
            if t["name"] is None:
                continue
            if t["schema"]:
                rows = [self.obj(t["schema"], t["at"] + i * t["size"], 0) for i in range(t["count"])]
                out["instances"].append({"name": t["name"], "schema": t["schema"]["name"], "rows": rows})
            else:
                rows = [self.value(t["type"], None, t["at"] + i * t["size"], 0) for i in range(t["count"])]
                out["instances"].append({"name": t["name"], "schema": None, "of": t["type"], "rows": rows})
        return out

    def _schema(self, o):
        if o not in self.at:
            raise _bad("puntero de esquema no válido", offset=o)
        return self.at[o]

    def table_at(self, p):
        for t in self.tables:
            if t["count"] and t["at"] <= p < t["at"] + t["size"] * t["count"]:
                return t
        raise _bad("puntero fuera de las tablas", offset=p)

    def obj(self, schema, o, depth):
        if depth > 64:
            raise _bad("anidamiento excesivo o cíclico")
        row = {}
        for f in schema["fields"]:
            at = o + f["offset"]
            row[f["name"]] = self.value(f["type"], f.get("schema"), at, depth)
            if f["type"] == "Object" and "schema" not in f and row[f["name"]] is not None:
                f.setdefault("target", self.table_at(self.ptr(at))["schema"]["name"])
        return row

    def target(self, p, depth):
        """(type, schema name, function index->value) of what is pointed to."""
        t = self.table_at(p)
        if t["schema"]:
            return "Object", t["schema"]["name"], lambda i: self.obj(t["schema"], p + i * t["size"], depth + 1)
        return t["type"], None, lambda i: self.value(t["type"], None, p + i * t["size"], depth + 1)

    def value(self, t, schema, o, depth):
        fmt = TYPES[t][3]
        if fmt:
            v = struct.unpack_from("<" + fmt, self.d, o)
            return _big(v[0]) if len(v) == 1 and isinstance(v[0], int) and not isinstance(v[0], bool) \
                else v[0] if len(v) == 1 else list(v)
        if t == "LocalizationKey":
            return f"0x{self.u(o):08X}"
        if t == "ResourceKey":
            inst, ty, gr = struct.unpack_from("<QII", self.d, o)
            return str(Key(ty, gr, inst))
        p = self.ptr(o)
        if t in ("String", "HashedString"):
            return None if p is None else cstring(self.d, p)
        if t == "Object":
            return None if p is None else self.obj(self.table_at(p)["schema"] or self.byname[schema], p, depth + 1)
        if t == "Vector":
            n = self.u(o + 4)
            if not n:
                return {"of": None, "items": []}
            if p is None:
                raise _bad("vector sin datos", offset=o)
            if n > len(self.d):
                raise _bad("vector con un número de elementos absurdo", count=n)
            of, sch, get = self.target(p, depth)
            r = {"of": of, "items": [get(i) for i in range(n)]}
        else:
            r = {"tag": f"0x{self.u(o + 4):08X}", "of": None}
            if p is not None:
                of, sch, get = self.target(p, depth)
                r.update(of=of, value=get(0))
            else:
                sch = None
        if sch:
            r["schema"] = sch
        return r


# --------------------------------------------------------------- writing
def _int(v, what):
    if isinstance(v, bool) or not isinstance(v, (int, str)):
        raise S4Error("BAD_VALUE", f"SimData: se esperaba un entero en {what}", got=repr(v))
    try:
        return v if isinstance(v, int) else int(v, 0)
    except ValueError:
        raise S4Error("BAD_VALUE", f"SimData: entero no válido en {what}: {v!r}") from None


def _align(n, a):
    return (n + a - 1) // a * a


def complete_schema(s):
    """Fills in offset/size when missing (new schemas)."""
    if all("offset" in f for f in s["fields"]) and "size" in s:
        return s
    pos = 0
    top = 1
    for f in s["fields"]:
        if f["type"] not in TYPES:
            raise S4Error("BAD_VALUE", f"tipo SimData desconocido: {f['type']}", valid=list(TYPES))
        _, size, al, _ = TYPES[f["type"]]
        pos = _align(pos, al)
        f["offset"] = pos
        pos += size
        top = max(top, al)
    s["size"] = _align(pos, top)
    return s


def encode(doc):
    try:
        return _Encoder(doc).run()
    except KeyError as e:
        raise S4Error("BAD_VALUE", f"SimData JSON: falta {e}") from None


class _Encoder:
    def __init__(self, doc):
        self.doc = doc
        self.schemas = {s["name"]: complete_schema(s) for s in doc["schemas"]}
        self.tables = []   # {name, schema, type, size, data}
        self.pool = {}     # (type, schema) -> anonymous table
        self.fix = []      # (table, pos, destination table, destination pos)
        self.chars = {}

    def table(self, name, schema, typ):
        if schema is not None and schema not in self.schemas:
            raise S4Error("BAD_VALUE", f"SimData: esquema no definido: {schema}")
        t = {"name": name, "schema": schema, "type": typ, "data": bytearray(),
             "size": self.schemas[schema]["size"] if schema is not None else TYPES[typ][1]}
        self.tables.append(t)
        return t

    def anon(self, typ, schema):
        k = (typ, schema)
        if k not in self.pool:
            self.pool[k] = self.table(None, schema, typ)
        return self.pool[k]

    def alloc(self, t, n):
        pos = len(t["data"])
        t["data"] += bytes(t["size"] * n)
        return pos

    def put(self, t, pos, fmt, *v):
        try:
            struct.pack_into("<" + fmt, t["data"], pos, *v)
        except (struct.error, TypeError, OverflowError) as e:
            raise S4Error("BAD_VALUE", f"SimData: valor fuera de rango: {v} ({e})") from None

    def text(self, s):
        t = self.anon("Character", None)
        if s not in self.chars:
            self.chars[s] = len(t["data"])
            t["data"] += s.encode("utf-8", "surrogateescape") + b"\0"
        return t, self.chars[s]

    def row(self, t, pos, schema, value, where):
        s = self.schemas[schema]
        if not isinstance(value, dict):
            raise S4Error("BAD_VALUE", f"SimData: se esperaba un objeto en {where}")
        extra = set(value) - {f["name"] for f in s["fields"]}
        if extra:
            raise S4Error("BAD_VALUE", f"SimData: campos desconocidos en {where}: {sorted(extra)}",
                          schema=schema, valid=[f["name"] for f in s["fields"]])
        for f in s["fields"]:
            w = f"{where}.{f['name']}"
            if f["name"] not in value:
                raise S4Error("BAD_VALUE", f"SimData: falta el campo {w}")
            self.value(t, pos + f["offset"], f["type"], f.get("schema") or f.get("target"), value[f["name"]], w)

    def many(self, of, schema, items, where):
        if of not in TYPES:
            raise S4Error("BAD_VALUE", f"SimData: 'of' no válido en {where}: {of!r}", valid=list(TYPES))
        t = self.anon(of, schema)
        at = self.alloc(t, len(items))
        for i, v in enumerate(items):
            w = f"{where}[{i}]"
            if schema is not None:
                self.row(t, at + i * t["size"], schema, v, w)
            else:
                self.value(t, at + i * t["size"], of, None, v, w)
        return t, at

    def value(self, t, pos, typ, schema, v, where):
        fmt = TYPES[typ][3]
        if typ == "Boolean":
            if not isinstance(v, bool):
                raise S4Error("BAD_VALUE", f"SimData: se esperaba true/false en {where}", got=repr(v))
            self.put(t, pos, "?", v)
        elif typ in ("Float", "Float2", "Float3", "Float4"):
            self.put(t, pos, fmt, *(v if isinstance(v, (list, tuple)) else [v]))
        elif fmt:
            self.put(t, pos, fmt, _int(v, where))
        elif typ == "LocalizationKey":
            self.put(t, pos, "I", _int(v, where))
        elif typ == "ResourceKey":
            k = Key.parse(v) if isinstance(v, str) else None
            if k is None:
                raise S4Error("BAD_VALUE", f"SimData: se esperaba 'T:G:I' en {where}", got=repr(v))
            self.put(t, pos, "QII", k.instance, k.type, k.group)
        else:
            self.put(t, pos, "I", NULL)
            if typ in ("String", "HashedString"):
                if v is not None:
                    if not isinstance(v, str):
                        raise S4Error("BAD_VALUE", f"SimData: se esperaba texto en {where}", got=repr(v))
                    self.fix.append((t, pos, *self.text(v)))
                if typ == "HashedString":
                    self.put(t, pos + 4, "I", FNV32_EMPTY if v is None else fnv32(v))
            elif typ == "Object":
                if v is not None:
                    if schema is None:
                        raise S4Error("BAD_VALUE", f"SimData: falta el esquema del objeto en {where} "
                                                   "('target' en su campo)")
                    self.fix.append((t, pos, *self.many("Object", schema, [v], where)))
            elif typ == "Vector":
                if isinstance(v, list):
                    raise S4Error("BAD_VALUE", f'SimData: {where} debe ser {{"of": tipo, "items": [...]}}')
                self.put(t, pos + 4, "I", len(v["items"]))
                if v["items"]:
                    self.fix.append((t, pos, *self.many(v["of"], v.get("schema"), v["items"], where)))
            else:
                self.put(t, pos + 4, "I", _int(v["tag"], where))
                if v["of"] is not None:
                    self.fix.append((t, pos, *self.many(v["of"], v.get("schema"), [v["value"]], where)))

    def run(self):
        doc = self.doc
        for inst in doc["instances"]:
            t = self.table(inst["name"], inst["schema"], "Object" if inst["schema"] is not None else inst["of"])
            at = self.alloc(t, len(inst["rows"]))
            for i, r in enumerate(inst["rows"]):
                w = inst["name"] + (f"[{i}]" if len(inst["rows"]) > 1 else "")
                if inst["schema"] is not None:
                    self.row(t, at + i * t["size"], inst["schema"], r, w)
                else:
                    self.value(t, at + i * t["size"], t["type"], None, r, w)
        # the character table goes last
        self.tables.sort(key=lambda t: t["name"] is None and t["type"] == "Character")
        ver = doc.get("version", 0x101)
        out = bytearray(b"DATA") + bytes(28)
        tab_at = len(out)
        out += bytes(28 * len(self.tables))
        for t in self.tables:
            out += bytes(-len(out) % 16)
            t["at"] = len(out)
            out += t["data"]
        out += bytes(-len(out) % 16)
        sch_at = len(out)
        order = list(self.schemas.values())
        pos_of = {s["name"]: sch_at + 24 * i for i, s in enumerate(order)}
        out += bytes(24 * len(order))
        fields_at = {}
        for s in order:
            fields_at[s["name"]] = len(out)
            out += bytes(20 * len(s["fields"]))
        names = {}
        wanted = sorted({f["name"] for s in order for f in s["fields"]}) + [s["name"] for s in order] \
            + [t["name"] for t in self.tables]
        for n in wanted:
            if n is not None and n not in names:
                names[n] = len(out)
                out += n.encode("utf-8", "surrogateescape") + b"\0"

        def u(o, v): struct.pack_into("<I", out, o, v)
        def ptr(o, target): u(o, NULL if target is None else (target - o) & 0xFFFFFFFF)

        def name(o, n):
            ptr(o, names.get(n))
            u(o + 4, FNV32_EMPTY if n is None else fnv32(n))

        u(4, ver)
        ptr(8, tab_at)
        u(12, len(self.tables))
        ptr(16, sch_at)
        u(20, len(order))
        u(24, doc.get("unused", 0))
        for i, t in enumerate(self.tables):
            o = tab_at + 28 * i
            name(o, t["name"])
            ptr(o + 8, pos_of[t["schema"]] if t["schema"] is not None else None)
            u(o + 12, TYPES[t["type"]][0])
            u(o + 16, t["size"])
            ptr(o + 20, t["at"])
            u(o + 24, len(t["data"]) // t["size"] if t["size"] else 0)
        for s in order:
            o = pos_of[s["name"]]
            name(o, s["name"])
            u(o + 8, _int(s["hash"], "hash de esquema"))
            u(o + 12, s["size"])
            ptr(o + 16, fields_at[s["name"]])
            u(o + 20, len(s["fields"]))
            for j, f in enumerate(s["fields"]):
                q = fields_at[s["name"]] + 20 * j
                name(q, f["name"])
                u(q + 8, TYPES[f["type"]][0])
                u(q + 12, f["offset"])
                ptr(q + 16, pos_of[f["schema"]] if f.get("schema") is not None else None)
        for t, pos, t2, pos2 in self.fix:
            ptr(t["at"] + pos, t2["at"] + pos2)
        return bytes(out)
