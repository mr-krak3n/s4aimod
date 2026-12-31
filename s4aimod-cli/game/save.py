"""Saved games (.save), read only: summary, sims, households, lots, neighborhoods and objects.

A .save is a DBPF with one SaveGameData resource and one ZoneObjectData per lot (instance = zone_id).
"""

import math

from ..core.dbpf import Package
from ..core.errors import S4Error
from . import protobuf

SAVE_TYPE, ZONE_TYPE = 0x0000000D, 0x00000006
NS = "EA.Sims4.Persistence."
# class -> (SaveGameData field, field that identifies each element)
KINDS = {"sim": ("sims", "sim_id"), "household": ("households", "household_id"), "zone": ("zones", "zone_id"),
         "neighborhood": ("neighborhoods", "neighborhood_id")}
GENDERS = {4096: "male", 8192: "female"}
AGES = {1: "baby", 2: "toddler", 4: "child", 8: "teen", 16: "youngadult", 32: "adult", 64: "elder", 128: "infant"}
SPECIES = {1: "human", 2: "dog", 3: "cat", 4: "smalldog", 5: "fox", 6: "horse"}
# they never leave the saved game: account email and name (AccountData, HouseholdAccountPair of each neighborhood and
# `creator_name`, where the game repeats the account name in what the player has created)
HIDDEN = ("email", "persona_name", "creator_name")


class _Private(protobuf.Message):
    """Message without the account data, neither in it nor in its submessages: as if it were not written."""

    def __init__(self, *args):
        super().__init__(*args)
        for name in HIDDEN:
            field = self._def.by_name.get(name)
            if field:
                self._values.pop(field.number, None)

    def _sub(self, field, span):
        return _Private(self._schema, self._schema._definition(field.ref), self._data, span[0], span[1],
                        self._level + 1)


def _get(msg, field, default=None):
    """Like Message.get, but a field that is not in the schemas (another game version) gives `default`."""
    try:
        return msg.get(field, default)
    except S4Error as e:
        if e.code != "UNSUPPORTED":
            raise
        return default


def _flag(msg, field):
    """proto2 bool: absent is False; None only if the schemas do not have the field."""
    try:
        return bool(msg.get(field, False))
    except S4Error as e:
        if e.code != "UNSUPPORTED":
            raise
        return None


def _hex(v):
    return f"0x{v:016X}" if v else None


def _key(v):
    return f"0x{v:08X}" if v else None


def _enum(names, v):
    return None if v is None else names.get(v, v)


def _float(v):
    """Like to_dict: 6 significant digits and non-finite values as text (JSON does not allow them)."""
    return float(f"{v:.6g}") if math.isfinite(v) else str(v)


def _position(msg):
    p = _get(msg, "position")
    return None if p is None else {axis: _float(_get(p, axis, 0.0)) for axis in "xyz"}


class Save:
    def __init__(self, package, schema, root, public):
        self._package, self._schema, self._root, self._public = package, schema, root, public
        self._lists, self._indexes, self._names = {}, {}, {}
        self._zone_data = {e.key.instance: e for e in package.entries
                           if e.key.type == ZONE_TYPE and not e.deleted}

    @classmethod
    def open(cls, path, schema):
        package = Package.open(path)
        try:
            entry = next((e for e in package.entries if e.key.type == SAVE_TYPE and not e.deleted), None)
            if entry is None:
                raise S4Error("BAD_FORMAT", "no es una partida: falta el recurso SaveGameData", path=str(path))
            data = package.data(entry)
            root = schema.decode(NS + "SaveGameData", data)
            public = _Private(schema, schema._definition(root.name), data, 0, len(data), 0)
            return cls(package, schema, root, public)
        except BaseException:
            package.close()
            raise

    def close(self):
        self._package.close()

    def __enter__(self): return self
    def __exit__(self, *a): self.close()

    @property
    def root(self):
        """SaveGameData as is, with the account data: not shown; the rows and message() come out without it."""
        return self._root

    # ---- indices -----------------------------------------------------------
    def _all(self, kind):
        if kind not in self._lists:
            self._lists[kind] = _get(self._public, KINDS[kind][0]) or []
        return self._lists[kind]

    def _index(self, kind):
        """id -> message; with repeated ids the first wins."""
        if kind not in self._indexes:
            out = self._indexes[kind] = {}
            for m in self._all(kind):
                out.setdefault(_get(m, KINDS[kind][1]), m)
            out.pop(None, None)
        return self._indexes[kind]

    def _ref(self, kind, ident):
        """{id, name}; None if there is no id, name None if the element is not in the saved game."""
        if not ident:
            return None
        if ident not in self._names:
            m = self._index(kind).get(ident)
            self._names[ident] = None if m is None else _get(m, "name") or None
        return {"id": _hex(ident), "name": self._names[ident]}

    # ---- views -------------------------------------------------------------
    def summary(self):
        slot, account = _get(self._public, "save_slot"), _get(self._public, "account")

        def of(msg, field):
            return None if msg is None else _get(msg, field)

        return {"slot_name": of(slot, "slot_name"), "slot_id": _hex(of(slot, "slot_id")),
                "timestamp": of(slot, "timestamp"), "client_version": of(account, "client_version"),
                "guid": _get(self._public, "guid"),
                "active_household": self._ref("household", of(slot, "active_household_id")),
                "last_zone": self._ref("zone", of(slot, "last_zone")),
                "counts": {plural: len(self._all(kind)) for kind, plural in
                           (("neighborhood", "neighborhoods"), ("household", "households"), ("sim", "sims"),
                            ("zone", "zones"))}}

    def sims(self):
        return [{"id": _hex(_get(m, "sim_id")),
                 "first_name": _get(m, "first_name") or None, "last_name": _get(m, "last_name") or None,
                 "first_name_key": _key(_get(m, "first_name_key")), "last_name_key": _key(_get(m, "last_name_key")),
                 "household": self._ref("household", _get(m, "household_id")),
                 "zone": self._ref("zone", _get(m, "zone_id")),
                 "gender": _enum(GENDERS, _get(m, "gender")), "age": _enum(AGES, _get(m, "age")),
                 "species": _enum(SPECIES, _get(m, "extended_species"))} for m in self._all("sim")]

    def households(self):
        members = {}
        for m in self._all("sim"):
            h = _get(m, "household_id")
            members[h] = members.get(h, 0) + 1
        return [{"id": _hex(_get(m, "household_id")), "name": _get(m, "name") or None, "money": _get(m, "money"),
                 "home_zone": self._ref("zone", _get(m, "home_zone")),
                 "sims": members.get(_get(m, "household_id"), 0),
                 "is_player": _flag(m, "is_player"), "hidden": _flag(m, "hidden")} for m in self._all("household")]

    def zones(self):
        return [{"id": _hex(_get(m, "zone_id")), "name": _get(m, "name") or None,
                 "household": self._ref("household", _get(m, "household_id")),
                 "neighborhood": self._ref("neighborhood", _get(m, "neighborhood_id")),
                 "world_id": _get(m, "world_id"), "lot_id": _get(m, "lot_id"),
                 "bedrooms": _get(m, "bedroom_count"), "bathrooms": _get(m, "bathroom_count"),
                 "has_objects": _get(m, "zone_id") in self._zone_data} for m in self._all("zone")]

    def neighborhoods(self):
        zones = {}
        for m in self._all("zone"):
            n = _get(m, "neighborhood_id")
            zones[n] = zones.get(n, 0) + 1
        return [{"id": _hex(_get(m, "neighborhood_id")), "name": _get(m, "name") or None,
                 "region_id": _hex(_get(m, "region_id")), "zones": zones.get(_get(m, "neighborhood_id"), 0)}
                for m in self._all("neighborhood")]

    def message(self, kind, ident):
        if kind not in KINDS:
            raise S4Error("USAGE", f"clase de elemento desconocida: {kind}", expected=list(KINDS))
        m = self._index(kind).get(ident)
        if m is None:
            raise S4Error("ITEM_NOT_FOUND", f"no está en la partida: {kind} {_hex(ident)}", kind=kind,
                          id=_hex(ident))
        return m

    def objects(self, zone_id):
        self.message("zone", zone_id)
        entry = self._zone_data.get(zone_id)
        if entry is None:
            return []
        data = self._schema.decode(NS + "ZoneObjectData", self._package.data(entry))
        # preorder traversal with an explicit stack: (pending objects, container id)
        stack = [(iter([o for lst in _get(data, "objects") or [] for o in _get(lst, "objects") or []]), None)]
        out = []
        while stack:
            pending, inside = stack[-1]
            o = next(pending, None)
            if o is None:
                stack.pop()
                continue
            ident = _hex(_get(o, "object_id"))
            out.append({"id": ident, "guid": _hex(_get(o, "guid")), "type": _get(o, "type"), "cost": _get(o, "cost"),
                        "level": _get(o, "level"), "position": _position(o),
                        "parent_id": _hex(_get(o, "parent_id")), "owner_id": _hex(_get(o, "owner_id")),
                        "inside": inside})
            inventory = _get(o, "unique_inventory")
            if inventory is not None:
                stack.append((iter(_get(inventory, "objects") or []), ident))
        return out
