"""Tray households (the game library): reading and copying.

A household is several files `0xGROUP!0xID.ext`: `.householdbinary` (the data), `.trayitem` (the card), two `.hhi`
(household thumbnails) and one `.sgi` per sim, this one with the sim's ID. All IDs carry the date inside.
"""

import os
import re
import struct
import time

from ..core.errors import S4Error
from .protobuf import Editor

HOUSEHOLD, METADATA = "EA.Sims4.Network.FamilyData", "EA.Sims4.Network.TrayMetadata"
IMAGE_KEY = bytes.fromhex("4125e6cd47bab21a")
IMAGE_HEAD = 24
_TAIL = b"\x01\0\0\0\0"
_NAME = re.compile(r"0x([0-9a-f]{8})!0x([0-9a-f]{16})\.(\w+)", re.IGNORECASE)
_YEAR1 = 62135596800                # seconds from year 1 to 1970: item_timestamp counts from year 1
_ID_EPOCH = 63536414906             # item_timestamp minus the date carried by the ID (32 bits, from bit 16)


def _bad(path, why):
    return S4Error("BAD_FORMAT", f"{os.path.basename(path)}: {why}", path=path)


def _read(path):
    try:
        with open(path, "rb") as f:
            return f.read()
    except OSError as e:
        raise S4Error("IO", f"No se puede leer {path}: {e}", path=path) from None


def _body(path, version, tail=None):
    """Message of a file `<II` (version, size) + protobuf + fixed trailer."""
    data = _read(path)
    if len(data) < 8:
        raise _bad(path, "demasiado corto")
    found, size = struct.unpack_from("<II", data)
    if found != version or 8 + size > len(data) or tail is not None and data[8 + size:] != tail:
        raise _bad(path, "estructura no reconocida")
    return data[8:8 + size]


def files(folder):
    """{ID: {extension: [(group, file name)]}}"""
    out = {}
    for name in sorted(os.listdir(folder)):
        m = _NAME.fullmatch(name)
        if m:
            out.setdefault(int(m[2], 16), {}).setdefault(m[3].lower(), []).append((int(m[1], 16), name))
    return out


def image(data):
    """JPEG of a `.hhi`, `.sgi` or `.bpi`: 24 header bytes and the rest XORed."""
    if len(data) < IMAGE_HEAD or struct.unpack_from("<I", data)[0] != len(data) - IMAGE_HEAD:
        raise S4Error("BAD_FORMAT", "miniatura no reconocida")
    out = bytes(b ^ IMAGE_KEY[i % 8] for i, b in enumerate(data[IMAGE_HEAD:]))
    if out[:3] != b"\xff\xd8\xff":
        raise S4Error("BAD_FORMAT", "la miniatura no contiene un JPEG")
    return out


class Household:
    def __init__(self, folder, ident, schema, found=None):
        self.folder, self.id, self.schema = folder, ident, schema
        self._found = files(folder) if found is None else found
        self.files = self._found.get(ident, {})
        if not self.files:
            raise S4Error("ITEM_NOT_FOUND", f"no está en la Tray: 0x{ident:016X}", id=f"0x{ident:016X}")
        for ext in ("householdbinary", "trayitem"):
            if len(self.files.get(ext, ())) != 1:
                raise S4Error("UNSUPPORTED", f"0x{ident:016X} no es un hogar completo: falta su .{ext}", missing=ext)
        self._data = _body(self._path("householdbinary"), 1, _TAIL)
        self._meta = _body(self._path("trayitem"), 0, b"")
        self.family = schema.decode(HOUSEHOLD, self._data).get("family_account")
        if self.family is None:
            raise _bad(self._path("householdbinary"), "sin hogar dentro")

    def _path(self, ext):
        return os.path.join(self.folder, self.files[ext][0][1])

    def summary(self):
        return {"id": f"0x{self.id:016X}", "name": self.family.get("familyname"),
                "sims": [{"id": f"0x{s.get('sim_id'):016X}", "first_name": s.get("first_name"),
                          "last_name": s.get("last_name")} for s in self.family.get("sim")]}

    def edited(self, edit):
        """The household as it would be after `edit`, without copying it or changing its IDs."""
        data, meta = Editor(self.schema, HOUSEHOLD, self._data), Editor(self.schema, METADATA, self._meta)
        edit(data, meta)
        return self.schema.decode(HOUSEHOLD, data.encode()).get("family_account")

    def copy(self, name, now=None, edit=None):
        """Copy with another name and other IDs: (new ID, {file name: bytes}, changed IDs). Writes nothing.
        `edit(household, card)` receives both editors, still with the original IDs, to change something else."""
        now = int(time.time() if now is None else now) + _YEAR1
        ids = [self.id] + [s.get("sim_id") for s in self.family.get("sim")]
        if None in ids or len(set(ids)) != len(ids):
            raise _bad(self._path("householdbinary"), "ID de sims ausentes o repetidos")
        mapping = self._new_ids(ids, now)
        new = mapping[self.id]

        data = Editor(self.schema, HOUSEHOLD, self._data)
        data.children("family_account")[0].set("familyname", name)
        meta = Editor(self.schema, METADATA, self._meta)
        meta.set("name", name)
        meta.set("item_timestamp", now)
        if edit:
            edit(data, meta)
        changed = data.replace_ids(mapping) + meta.replace_ids(mapping)
        body, card = data.encode(), meta.encode()

        out = {}
        for group, file in self.files.get("hhi", ()):
            out[f"0x{group:08x}!0x{new:016x}.hhi"] = _read(os.path.join(self.folder, file))
        for sim in ids[1:]:
            for group, file in self._found.get(sim, {}).get("sgi", ()):
                out[f"0x{group:08x}!0x{mapping[sim]:016x}.sgi"] = _read(os.path.join(self.folder, file))
        out[f"0x00000000!0x{new:016x}.householdbinary"] = struct.pack("<II", 1, len(body)) + body + _TAIL
        # the card goes last: without it the game should not see a half-written household
        out[f"0x{self.files['trayitem'][0][0]:08x}!0x{new:016x}.trayitem"] = struct.pack("<II", 0, len(card)) + card
        return new, out, changed

    def _new_ids(self, ids, now):
        """Same 16 high bits, new date and consecutive numbers, without repeating any in the folder."""
        stamp = now - _ID_EPOCH
        while True:
            base = (stamp & 0xFFFFFFFF) << 16
            out = {old: old & 0xFFFF << 48 | base | n for n, old in enumerate(ids, 1)}
            if not any(v in self._found for v in out.values()):
                return out
            stamp += 1
