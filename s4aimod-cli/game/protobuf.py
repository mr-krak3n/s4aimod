"""Reading and editing protobuf (proto2) messages with the game's own schemas.

The schemas come from Game/Bin/Python/generated.zip: each *_pb2.pyc carries its
serialized FileDescriptorProto as a constant. The pyc is read, never executed.
`Message` reads and `Editor` modifies; every failure due to damaged data is S4Error BAD_FORMAT.
"""

import math
import os
import struct
import zipfile
import zlib
from collections import Counter

from ..core.errors import S4Error
from ..res import scripts

MAX_DEPTH = 100
MAX_EXACT = (1 << 53) - 1
_M32, _M64 = 0xFFFFFFFF, 0xFFFFFFFFFFFFFFFF

# FieldDescriptorProto types
DOUBLE, FLOAT, INT64, UINT64, INT32, FIXED64, FIXED32, BOOL, STRING = range(1, 10)
MESSAGE, BYTES, UINT32, ENUM, SFIXED32, SFIXED64, SINT32, SINT64 = range(11, 19)
REPEATED = 3
# wire type of each type: 0 varint, 1 fixed 8, 2 length-delimited, 5 fixed 4
_WIRE = {t: w for w, ts in ((0, (INT64, UINT64, INT32, BOOL, UINT32, ENUM, SINT32, SINT64)),
                            (1, (DOUBLE, FIXED64, SFIXED64)), (2, (STRING, MESSAGE, BYTES)),
                            (5, (FLOAT, FIXED32, SFIXED32))) for t in ts}


def _bad(why, **details):
    return S4Error("BAD_FORMAT", f"protobuf: {why}", **details)


def _varint(data, pos, end):
    result = shift = 0
    while pos < end:
        b = data[pos]
        pos += 1
        result |= (b & 0x7F) << shift
        if b < 0x80:
            return result & _M64, pos
        shift += 7
        if shift > 63:
            raise _bad("varint demasiado largo", offset=pos)
    raise _bad("varint truncado", offset=pos)


def _scan(data, pos, end):
    """Yields (number, wire, value); a length-delimited value is (start, end), without copying."""
    while pos < end:
        key = data[pos]
        if key < 0x80:
            pos += 1
        else:
            key, pos = _varint(data, pos, end)
        num, wire = key >> 3, key & 7
        if not num:
            raise _bad("número de campo 0", offset=pos)
        if wire == 0:
            if pos < end and data[pos] < 0x80:
                value = data[pos]
                pos += 1
            else:
                value, pos = _varint(data, pos, end)
        elif wire == 2:
            if pos < end and data[pos] < 0x80:
                size = data[pos]
                pos += 1
            else:
                size, pos = _varint(data, pos, end)
            if size > end - pos:
                raise _bad("campo truncado", offset=pos, size=size)
            value = (pos, pos + size)
            pos += size
        elif wire in (1, 5):
            size = 8 if wire == 1 else 4
            if size > end - pos:
                raise _bad("valor fijo truncado", offset=pos)
            value = int.from_bytes(data[pos:pos + size], "little")
            pos += size
        else:
            raise _bad(f"tipo de cable {wire} no válido", offset=pos)
        yield num, wire, value


def _signed(v, bits):
    v &= (1 << bits) - 1
    return v - (1 << bits) if v >> (bits - 1) else v


_CONVERT = {
    DOUBLE: lambda v: struct.unpack("<d", v.to_bytes(8, "little"))[0],
    FLOAT: lambda v: struct.unpack("<f", v.to_bytes(4, "little"))[0],
    INT64: lambda v: _signed(v, 64), SFIXED64: lambda v: _signed(v, 64),
    INT32: lambda v: _signed(v, 32), ENUM: lambda v: _signed(v, 32), SFIXED32: lambda v: _signed(v, 32),
    UINT64: lambda v: v, FIXED64: lambda v: v, FIXED32: lambda v: v,
    UINT32: lambda v: v & _M32,
    BOOL: bool,
    SINT32: lambda v: ((v & _M32) >> 1) ^ -(v & 1),
    SINT64: lambda v: (v >> 1) ^ -(v & 1),
}


class _Field:
    __slots__ = ("name", "number", "type", "repeated", "ref", "wire")

    def __init__(self, name, number, kind, repeated, ref):
        self.name, self.number, self.type, self.repeated, self.ref = name, number, kind, repeated, ref
        self.wire = _WIRE.get(kind)


class _Definition:
    __slots__ = ("name", "fields", "by_name")

    def __init__(self, name, fields):
        self.name = name
        self.fields = {f.number: f for f in fields}
        self.by_name = {f.name: f for f in fields}


# ---------------------------------------------------------------- descriptors

def _parts(data, span):
    """{number: [values]} of a descriptor message."""
    out = {}
    for num, _, value in _scan(data, *span):
        out.setdefault(num, []).append(value)
    return out


def _text(data, parts, num, default=None):
    if num not in parts:
        if default is None:
            raise _bad("descriptor sin nombre")
        return default
    value = parts[num][-1]
    if not isinstance(value, tuple):
        raise _bad("descriptor mal formado")
    return data[value[0]:value[1]].decode("utf-8", "replace")


def _number(parts, num, default=None):
    value = parts[num][-1] if num in parts else default
    if not isinstance(value, int):
        raise _bad("descriptor mal formado")
    return value


def _spans(parts, num):
    spans = parts.get(num, ())
    if not all(isinstance(s, tuple) for s in spans):
        raise _bad("descriptor mal formado")
    return spans


def _field(data, f):
    return _Field(_text(data, f, 1), _number(f, 3), _number(f, 5), _number(f, 4, 1) == REPEATED,
                  _text(data, f, 6, "").lstrip("."))


class Schema:
    def __init__(self):
        self.messages = {}
        self.enums = {}

    @classmethod
    def from_zip(cls, path):
        if not os.path.isfile(path):
            raise S4Error("FILE_NOT_FOUND", f"No existe {path}", path=str(path))
        blobs, total = [], 0
        try:
            with zipfile.ZipFile(path) as z:
                for info in z.infolist():
                    if not info.filename.endswith("_pb2.pyc"):
                        continue
                    total += info.file_size
                    if info.file_size > scripts.MAX_MEMBER or total > scripts.MAX_TOTAL:
                        raise _bad("esquemas demasiado grandes", path=str(path))
                    blobs.extend(_blobs(scripts.load_pyc(z.read(info), info.filename)))
        except OSError as e:
            raise S4Error("IO", f"No se puede leer {path}: {e}", path=str(path)) from None
        except (zipfile.BadZipFile, zlib.error, EOFError, RuntimeError, NotImplementedError, ValueError) as e:
            raise _bad(f"zip no válido ({type(e).__name__})", path=str(path)) from None
        if not blobs:
            raise _bad("el zip no contiene esquemas", path=str(path))
        return cls.from_descriptors(blobs)

    @classmethod
    def from_descriptors(cls, blobs):
        schema, extensions = cls(), []
        for blob in blobs:
            data = bytes(blob)
            parts = _parts(data, (0, len(data)))
            package = _text(data, parts, 2, "")
            for span in _spans(parts, 4):
                schema._message(data, span, package, 0, extensions)
            for span in _spans(parts, 5):
                schema._enum(data, span, package)
        schema._extend(extensions)
        if not schema.messages:
            raise _bad("no hay esquemas")
        return schema

    def _message(self, data, span, prefix, depth, extensions):
        if depth > MAX_DEPTH:
            raise _bad("demasiado anidamiento")
        parts = _parts(data, span)
        name = _text(data, parts, 1)
        name = f"{prefix}.{name}" if prefix else name
        self.messages[name] = _Definition(name, [_field(data, _parts(data, s)) for s in _spans(parts, 2)])
        for s in _spans(parts, 6):               # `extend` declared inside the message
            f = _parts(data, s)
            extensions.append((_text(data, f, 2).lstrip("."), name, _field(data, f)))
        for s in _spans(parts, 3):
            self._message(data, s, name, depth + 1, extensions)
        for s in _spans(parts, 4):
            self._enum(data, s, name)

    def _extend(self, extensions):
        """Adds the extensions to their message. If several have the same name (all the game's `persistable_data`),
        each takes the short name of the message that declares it."""
        names = Counter((target, f.name) for target, _, f in extensions)
        for target, scope, f in extensions:
            definition = self.messages.get(target)
            if definition is None or f.number in definition.fields:
                continue
            if names[target, f.name] > 1 or f.name in definition.by_name:
                f.name = scope.rsplit(".", 1)[-1]
            definition.fields[f.number] = definition.by_name[f.name] = f

    def _enum(self, data, span, prefix):
        parts = _parts(data, span)
        name = _text(data, parts, 1)
        values = {}
        for s in _spans(parts, 2):
            v = _parts(data, s)
            values.setdefault(_signed(_number(v, 2, 0), 32), _text(data, v, 1))
        self.enums[f"{prefix}.{name}" if prefix else name] = values

    def decode(self, name, data):
        definition = self._definition(name)
        data = bytes(data)
        return Message(self, definition, data, 0, len(data), 0)

    def _definition(self, name):
        try:
            return self.messages[name]
        except KeyError:
            raise S4Error("UNSUPPORTED", f"El mensaje {name} no está en los esquemas", message_name=name) from None


def _blobs(code):
    """Serialized descriptors among the constants of a pyc (including nested code)."""
    found, pending, seen = [], [code], set()
    while pending:
        value = pending.pop()
        if isinstance(value, scripts.Code):
            if id(value) not in seen:
                seen.add(id(value))
                pending.extend(reversed(value.consts))
        elif isinstance(value, str) and value[:1] == "\n" and ".proto" in value[:200]:
            try:
                found.append(value.encode("latin-1"))
            except UnicodeEncodeError:
                pass
    return found


# ---------------------------------------------------------------- messages

class Message:
    """Lazy message: only walks its first level; submessages, when asked for."""

    def __init__(self, schema, definition, data, start, end, level):
        if level > MAX_DEPTH:
            raise _bad("demasiado anidamiento")
        self.name = definition.name
        self._schema, self._def, self._data, self._level = schema, definition, data, level
        self._values, self._cache = {}, {}
        unknown = set()
        known, values = definition.fields, self._values
        for num, wire, value in _scan(data, start, end):
            field = known.get(num)
            if field is None:
                unknown.add(num)
                continue
            if wire != field.wire:
                packed = wire == 2 and field.repeated and field.wire is not None
                if not packed:
                    raise _bad(f"{self.name}.{field.name}: tipo de cable {wire} inesperado")
                if value[0] == value[1]:
                    continue
            if num in values:
                values[num].append(value)
            else:
                values[num] = [value]
        self.unknown = len(unknown)

    def _field(self, name):
        try:
            return self._def.by_name[name]
        except KeyError:
            raise S4Error("UNSUPPORTED", f"{self.name} no tiene el campo {name}",
                          message_name=self.name, field=name) from None

    def has(self, field):
        return self._field(field).number in self._values

    def get(self, field, default=None):
        f = self._field(field)
        raw = self._values.get(f.number)
        if raw is None:
            return [] if f.repeated else default
        if f.type == MESSAGE:
            cached = self._cache.get(f.number)
            if cached is None:
                cached = self._cache[f.number] = (
                    [self._sub(f, v) for v in raw] if f.repeated else self._sub(f, raw[-1]))
            return list(cached) if f.repeated else cached
        if f.repeated:
            return self._list(f, raw)
        return self._scalar(f, raw[-1])

    def fields(self):
        return [self._def.fields[n].name for n in sorted(self._values)]

    def _sub(self, field, span):
        definition = self._schema._definition(field.ref)
        return Message(self._schema, definition, self._data, span[0], span[1], self._level + 1)

    def _scalar(self, field, value):
        kind = field.type
        if kind == STRING:
            return self._data[value[0]:value[1]].decode("utf-8", "replace")
        if kind == BYTES:
            return self._data[value[0]:value[1]]
        try:
            return _CONVERT[kind](value)
        except KeyError:
            raise S4Error("UNSUPPORTED", f"{self.name}.{field.name}: tipo {kind} no soportado") from None

    def _list(self, field, raw):
        if field.wire == 2 or field.wire is None:
            return [self._scalar(field, v) for v in raw]
        convert, data, wire, out = _CONVERT[field.type], self._data, field.wire, []
        for value in raw:
            if not isinstance(value, tuple):
                out.append(convert(value))
                continue
            pos, end = value
            if wire == 0:
                while pos < end:
                    v, pos = _varint(data, pos, end)
                    out.append(convert(v))
            else:
                size = 8 if wire == 1 else 4
                if (end - pos) % size:
                    raise _bad(f"{self.name}.{field.name}: lista empaquetada truncada")
                out.extend(convert(int.from_bytes(data[p:p + size], "little")) for p in range(pos, end, size))
        return out

    def to_dict(self, depth=None):
        out = {}
        for num in sorted(self._values):
            f = self._def.fields[num]
            raw = self._values[num]
            if f.type == MESSAGE:
                if depth is not None and depth <= 0:
                    out[f.name] = ({"message": f.ref, "count": len(raw)} if f.repeated
                                   else {"message": f.ref, "fields": len(self._sub(f, raw[-1])._values)})
                    continue
                below = None if depth is None else depth - 1
                # without going through the cache: a full dump does not retain all the submessages
                out[f.name] = ([self._sub(f, v).to_dict(below) for v in raw] if f.repeated
                               else self._sub(f, raw[-1]).to_dict(below))
            elif f.repeated:
                out[f.name] = [self._json(f, v) for v in self._list(f, raw)]
            else:
                out[f.name] = self._json(f, self._scalar(f, raw[-1]))
        return out

    def _json(self, field, value):
        kind = field.type
        if kind in (FIXED64, SFIXED64):
            return "0x%016X" % (value & _M64)
        if kind in (UINT64, INT64, SINT64):
            return value if abs(value) <= MAX_EXACT else "0x%016X" % (value & _M64)
        if kind == ENUM:
            return self._schema.enums.get(field.ref, {}).get(value, value)
        if kind == BYTES:
            return {"bytes": len(value), "head": value[:16].hex()}
        if kind in (FLOAT, DOUBLE):
            return float("%.6g" % value) if math.isfinite(value) else str(value)
        return value


# ---------------------------------------------------------------- writing

def _pack_varint(v):
    v &= _M64
    out = bytearray()
    while v > 0x7F:
        out.append(v & 0x7F | 0x80)
        v >>= 7
    out.append(v)
    return bytes(out)


class Editor:
    """Modifiable message. What is not changed comes out with its original bytes, including unknown fields."""

    _INTS = (INT64, UINT64, FIXED64, SFIXED64)

    def __init__(self, schema, name, data, _level=0):
        if _level > MAX_DEPTH:
            raise _bad("demasiado anidamiento")
        self._schema, self._def, self._level = schema, schema._definition(name), _level
        data, start = bytes(data), 0
        self._entries = []                  # [number, bytes of the whole field, value, Editor, wire type]
        for num, wire, value, end in _scan_ends(data):
            payload = data[value[0]:value[1]] if wire == 2 else value
            self._entries.append([num, data[start:end], payload, None, wire])
            start = end

    def _field(self, name):
        try:
            return self._def.by_name[name]
        except KeyError:
            raise S4Error("UNSUPPORTED", f"{self._def.name} no tiene el campo {name}",
                          message_name=self._def.name, field=name) from None

    def _child(self, field, entry):
        if entry[4] != 2:
            raise _bad(f"{self._def.name}.{field.name}: tipo de cable {entry[4]} inesperado")
        if entry[3] is None:
            entry[3] = Editor(self._schema, field.ref, entry[2], self._level + 1)
        return entry[3]

    def children(self, name):
        """Editors of a message-type field, one per occurrence."""
        f = self._field(name)
        if f.type != MESSAGE:
            raise S4Error("UNSUPPORTED", f"{self._def.name}.{name} no es un mensaje", field=name)
        return [self._child(f, e) for e in self._entries if e[0] == f.number]

    def set(self, name, value):
        """Sets the value of a simple field; if absent, adds it."""
        f = self._field(name)
        if f.repeated or f.type in (MESSAGE, SINT32, SINT64) or f.wire is None:
            raise S4Error("UNSUPPORTED", f"{self._def.name}.{name} no se puede escribir", field=name)
        if f.wire == 2:
            value = value.encode("utf-8") if isinstance(value, str) else bytes(value)
        elif f.type in (FLOAT, DOUBLE):
            value = int.from_bytes(struct.pack("<f" if f.type == FLOAT else "<d", value), "little")
        entry = [f.number, _pack(f.number, f.wire, value), value, None, f.wire]
        found = [i for i, e in enumerate(self._entries) if e[0] == f.number]
        if found:
            self._entries[found[0]] = entry
            for i in reversed(found[1:]):
                del self._entries[i]
        else:
            self._insert(entry)

    def _insert(self, entry):
        """After those with its number or lower ones."""
        at = max((i + 1 for i, e in enumerate(self._entries) if e[0] <= entry[0]), default=0)
        self._entries.insert(at, entry)

    def set_list(self, name, values):
        """Replaces a list of unsigned integers and writes it packed."""
        f = self._field(name)
        if not f.repeated or f.type not in (UINT64, UINT32, FIXED64):
            raise S4Error("UNSUPPORTED", f"{self._def.name}.{name} no se puede escribir", field=name)
        self._entries = [e for e in self._entries if e[0] != f.number]
        if values:
            body = b"".join(_pack_varint(v) if f.wire == 0 else v.to_bytes(8, "little") for v in values)
            self._insert([f.number, _pack(f.number, 2, body), body, None, 2])

    def add(self, name, data=b""):
        """Adds a message (empty, or that of `data`) to a repeated field and returns its editor."""
        f = self._field(name)
        if f.type != MESSAGE or not f.repeated:
            raise S4Error("UNSUPPORTED", f"{self._def.name}.{name} no es una lista de mensajes", field=name)
        data = bytes(data)
        entry = [f.number, _pack(f.number, 2, data), data, None, 2]
        self._insert(entry)
        return self._child(f, entry)

    def remove(self, child):
        """Removes a submessage obtained with `children` or `add`."""
        self._entries = [e for e in self._entries if e[3] is not child]

    def replace_ids(self, mapping):
        """Changes the 64-bit integers that are in `mapping`, at any depth. Returns how many."""
        count = 0
        for entry in self._entries:
            f = self._def.fields.get(entry[0])
            if f is None:
                continue
            if f.type == MESSAGE:
                count += self._child(f, entry).replace_ids(mapping)
            elif f.type in self._INTS:
                if entry[4] == 2:                               # packed list
                    values = _unpack_list(entry[2], f.wire)
                    hits = sum(v in mapping for v in values)
                    if hits:
                        entry[2] = b"".join(_pack_varint(v) if f.wire == 0 else v.to_bytes(8, "little")
                                            for v in (mapping.get(v, v) for v in values))
                else:
                    hits = int(entry[2] in mapping)
                    entry[2] = mapping.get(entry[2], entry[2])
                if hits:
                    entry[1] = _pack(entry[0], entry[4], entry[2])
                    count += hits
        return count

    def encode(self):
        out = []
        for num, raw, payload, child, _ in self._entries:
            if child is not None:
                body = child.encode()
                if body != payload:
                    raw = _pack(num, 2, body)
            out.append(raw)
        return b"".join(out)


def _pack(num, wire, value):
    key = _pack_varint(num << 3 | wire)
    if wire == 0:
        return key + _pack_varint(value)
    if wire == 2:
        return key + _pack_varint(len(value)) + value
    size = 8 if wire == 1 else 4
    return key + (value & ((1 << size * 8) - 1)).to_bytes(size, "little")


def _scan_ends(data):
    """Like `_scan`, with the end position of each field."""
    pos, end = 0, len(data)
    while pos < end:
        num, wire, value = next(_scan(data, pos, end))
        if wire == 2:
            pos = value[1]
        else:
            _, pos = _varint(data, pos, end)
            if wire == 0:
                _, pos = _varint(data, pos, end)
            else:
                pos += 8 if wire == 1 else 4
        yield num, wire, value, pos


def _unpack_list(data, wire):
    out, pos = [], 0
    if wire == 1 and len(data) % 8:
        raise _bad("lista empaquetada truncada")
    while pos < len(data):
        if wire == 0:
            v, pos = _varint(data, pos, len(data))
        else:
            v, pos = int.from_bytes(data[pos:pos + 8], "little"), pos + 8
        out.append(v)
    return out
