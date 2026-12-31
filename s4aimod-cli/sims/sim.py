"""A sim's appearance as a JSON document, and the changes of a document on a Tray household.

The document is a patch: what does not appear does not change. In `modifiers`, `null` removes the key; the lists
(`sculpts`, `physique`, `parts`) are replaced whole.
"""

import math
import re

from ..core.errors import S4Error
from ..core.hashing import fnv64
from ..game.protobuf import Editor

BLOB = "EA.Sims4.Persistence.BlobSimFacialCustomizationData"
AGES = {1: "baby", 2: "toddler", 4: "child", 8: "teen", 16: "young_adult", 32: "adult", 64: "elder", 128: "infant"}
GENDERS = {4096: "male", 8192: "female"}
SPECIES = {1: "human", 2: "dog", 3: "cat", 4: "small_dog", 5: "fox", 6: "horse"}
NO_SHIFT = 0x4000000000000000
_FIXED = ("id", "age", "gender", "species", "pelt")          # informative: cannot be changed
_KEYS = _FIXED + ("first_name", "last_name", "skin_tone", "skin_tone_shift", "voice", "physique", "face", "body", "outfits")
_PARTS = (("id", "parts", "ids", None), ("body_type", "body_types_list", "body_types", None),
          ("color_shift", "part_shifts", "color_shift", NO_SHIFT), ("object_id", "object_ids", "object_id", 0),
          ("layer_id", "layer_ids", "layer_id", 0))


def _bad(where, why):
    return S4Error("BAD_VALUE", f"{where}: {why}", field=where)


def _hex(v):
    return f"0x{v:016X}"


def _float(v):
    return float("%.6g" % v)


def _same(a, b):
    return a is not None and b is not None and _float(a) == _float(b)


# ---------------------------------------------------------------- reading

def _outfit_parts(outfit):
    """[{id, body_type, …}]; None if the lists do not match in length."""
    columns = {}
    for name, field, inner, _ in _PARTS:
        values = outfit.get(field).get(inner) if outfit.has(field) else []
        if values or name in ("id", "body_type"):
            columns[name] = values
    if len({len(v) for v in columns.values()}) > 1:
        return None
    return [dict(zip(columns, row)) for row in zip(*columns.values())]


def _part_json(part):
    out = {"id": _hex(part["id"]), "body_type": part["body_type"]}
    if part.get("color_shift", NO_SHIFT) != NO_SHIFT:
        out["color_shift"] = _hex(part["color_shift"])
    if part.get("object_id"):
        out["object_id"] = _hex(part["object_id"])
    if part.get("layer_id"):
        out["layer_id"] = part["layer_id"]
    return out


def _physique(text):
    try:
        return [float(x) for x in (text or "").split(",") if x.strip()]
    except ValueError:
        return []


def read(sim, schema):
    """Document of a `SimData`."""
    blob = schema.decode(BLOB, sim.get("facial_attr") or b"")
    outfits = []
    for i, o in enumerate(sim.get("outfits").get("outfits") if sim.has("outfits") else []):
        parts = _outfit_parts(o)
        outfits.append({"index": i, "category": o.get("category", 0),
                        "parts": None if parts is None else [_part_json(p) for p in parts]})

    def modifiers(field):
        return {_hex(m.get("key", 0)): _float(m.get("amount", 0.0)) for m in blob.get(field)}
    return {
        "id": _hex(sim.get("sim_id")),
        "first_name": sim.get("first_name", ""), "last_name": sim.get("last_name", ""),
        "age": AGES.get(sim.get("age"), sim.get("age")), "gender": GENDERS.get(sim.get("gender"), sim.get("gender")),
        "species": SPECIES.get(sim.get("extended_species"), sim.get("extended_species")),
        "skin_tone": _hex(sim.get("skin_tone", 0)), "skin_tone_shift": _float(sim.get("skin_tone_val_shift", 0.0)),
        "voice": {"actor": sim.get("voice_actor", 0), "pitch": _float(sim.get("voice_pitch", 0.0))},
        "physique": _physique(sim.get("physique")),
        "face": {"sculpts": [_hex(k) for k in blob.get("sculpts")], "modifiers": modifiers("face_modifiers")},
        "body": {"modifiers": modifiers("body_modifiers")},
        "outfits": outfits,
        **({"pelt": [{"id": _hex(p.get("layer_id", 0)), "color": f"#{p.get('color', 0):08X}"}
                     for p in sim.get("pelt_layers").get("layers")]} if sim.has("pelt_layers") else {})}


# ---------------------------------------------------------------- validation

def _number(value, where, low=None, high=None):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise _bad(where, "must be a number")
    if low is not None and not low <= value <= high:
        raise _bad(where, f"must be between {low} and {high}")
    return float(value)


def _integer(value, where, bits=64):
    if isinstance(value, str) and re.fullmatch(r"0x[0-9a-fA-F]{1,16}", value):
        value = int(value, 16)
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value < 1 << bits:
        raise _bad(where, "must be an integer or a 0x… string")
    return value


def _key(value, where):
    """Resource key, or name of a slider (`ymheadBrows_Up`): its key is the FNV64."""
    if isinstance(value, str) and re.fullmatch(r"[A-Za-z_]\w*", value):
        return fnv64(value)
    return _integer(value, where)


def _object(value, where, keys):
    if not isinstance(value, dict):
        raise _bad(where, "must be an object")
    extra = [k for k in value if k not in keys]
    if extra:
        raise _bad(f"{where}.{extra[0]}", "unknown field")
    return value


def _list(value, where):
    if not isinstance(value, list):
        raise _bad(where, "must be a list")
    return value


# ---------------------------------------------------------------- writing

class _Sim:
    """A sim being edited: its original message, its editor and what gets changed."""

    def __init__(self, message, editor, schema):
        self.old, self.new, self.schema, self.changes = message, editor, schema, []

    def genetic(self):
        found = self.new.children("genetic_data")
        return found[-1] if found else None

    def scalar(self, field, value, label, genetic=False):
        old = self.old.get(field, type(value)())             # absent is equivalent to 0 or empty
        if _same(old, value) if isinstance(value, float) else old == value:
            return
        self.new.set(field, value)
        self.changes.append(label)
        # genetics is what children inherit: it follows the sim if it still matched it
        if genetic and self.genetic() is not None and self.old.get("genetic_data").get(field, type(value)()) == old:
            self.genetic().set(field, value)

    def look(self, sculpts, modifiers):
        """Changes face and body in the sim and, with the same differences, in its genetics."""
        blob = self.schema.decode(BLOB, self.old.get("facial_attr") or b"")
        before = blob.get("sculpts")
        gone = [] if sculpts is None else [k for k in before if k not in sculpts]
        added = [] if sculpts is None else [k for k in sculpts if k not in before]
        edits = {}
        for field, wanted in modifiers.items():
            old = {m.get("key"): m.get("amount", 0.0) for m in blob.get(field)}
            edits[field] = {k: v for k, v in wanted.items()
                            if (k in old if v is None else not _same(old.get(k), v))}
        if gone or added:
            self.changes.append("face.sculpts")
        self.changes += [("face" if f == "face_modifiers" else "body") + ".modifiers." + _hex(k)
                         for f, e in edits.items() for k in e]
        if not (gone or added or any(edits.values())):
            return
        self._blob(self.new, "facial_attr", self.old, gone, added, edits)
        if self.genetic() is not None and self.old.get("genetic_data").get("sculpts_and_mods_attr"):
            self._blob(self.genetic(), "sculpts_and_mods_attr", self.old.get("genetic_data"), gone, added, edits)

    def _blob(self, owner, field, message, gone, added, edits):
        data = message.get(field) or b""
        blob = Editor(self.schema, BLOB, data)
        if gone or added:
            keep = [k for k in self.schema.decode(BLOB, data).get("sculpts") if k not in gone]
            blob.set_list("sculpts", keep + [k for k in added if k not in keep])
        for name, wanted in edits.items():
            rows = {}
            for m, child in zip(self.schema.decode(BLOB, data).get(name), blob.children(name)):
                rows.setdefault(m.get("key"), child)
            for key, amount in wanted.items():
                if amount is None:
                    if key in rows:
                        blob.remove(rows[key])
                    continue
                if key not in rows:
                    rows[key] = blob.add(name)
                    rows[key].set("key", key)
                rows[key].set("amount", amount)
        owner.set(field, blob.encode())

    def outfit(self, index, category, parts, where):
        message = self.old.get("outfits").get("outfits") if self.old.has("outfits") else []
        if not 0 <= index < len(message):
            raise _bad(where + ".index", f"the sim has {len(message)} outfits (0 to {len(message) - 1})")
        if category is not None and category != message[index].get("category", 0):
            raise _bad(where + ".category", "cannot be changed")
        if parts is None:
            return
        old = _outfit_parts(message[index])
        if old is None:
            raise S4Error("UNSUPPORTED", f"{where}: the part lists do not match up", field=where)
        full = {name: [p.get(name, default) for p in parts] for name, _, _, default in _PARTS}
        if full == {name: [p.get(name, default) for p in old] for name, _, _, default in _PARTS}:
            return
        editor = self.new.children("outfits")[-1].children("outfits")[index]
        for name, field, inner, default in _PARTS:
            holder = editor.children(field)
            if holder:
                present = message[index].get(field).get(inner)
                if present or any(v != default for v in full[name]):
                    holder[-1].set_list(inner, full[name])
            elif any(v != default for v in full[name]):
                raise S4Error("UNSUPPORTED", f"{where}: the original outfit does not wear {name}", field=where)
        self.changes.append(f"outfits.{index}")


def _parts(value, where):
    out = []
    for i, p in enumerate(_list(value, where)):
        at = f"{where}.{i}"
        _object(p, at, [c[0] for c in _PARTS])
        for need in ("id", "body_type"):
            if need not in p:
                raise _bad(f"{at}.{need}", "missing")
        out.append({k: _integer(v, f"{at}.{k}", 32 if k in ("body_type", "layer_id") else 64) for k, v in p.items()})
    types = [p["body_type"] for p in out]
    if len(set(types)) != len(types):
        raise _bad(where, "there are two parts with the same body_type")
    return out


def _apply(sim, doc, where):
    current = read(sim.old, sim.schema)
    for k in _FIXED:
        if k in doc and doc[k] != current.get(k):
            raise _bad(f"{where}.{k}", "cannot be changed")
    for field in ("first_name", "last_name"):
        if field in doc:
            if not isinstance(doc[field], str):
                raise _bad(f"{where}.{field}", "must be a string")
            if doc[field] != current[field]:
                sim.scalar(field, doc[field], field)
                if sim.old.get(field + "_key"):
                    sim.new.set(field + "_key", 0)          # otherwise, the game would show the translated name
    if "skin_tone" in doc:
        sim.scalar("skin_tone", _integer(doc["skin_tone"], f"{where}.skin_tone"), "skin_tone")
    if "skin_tone_shift" in doc:
        sim.scalar("skin_tone_val_shift", _number(doc["skin_tone_shift"], f"{where}.skin_tone_shift", -1, 1),
                   "skin_tone_shift")
    if "voice" in doc:
        voice = _object(doc["voice"], f"{where}.voice", ("actor", "pitch"))
        if "actor" in voice:
            sim.scalar("voice_actor", _integer(voice["actor"], f"{where}.voice.actor", 32), "voice.actor", True)
        if "pitch" in voice:
            sim.scalar("voice_pitch", _number(voice["pitch"], f"{where}.voice.pitch", -2, 2), "voice.pitch", True)
    if "physique" in doc:
        at = f"{where}.physique"
        values = [_number(v, at, 0, 1) for v in _list(doc["physique"], at)]
        if len(values) != len(current["physique"]):
            raise _bad(at, f"must have {len(current['physique'])} numbers")
        if values != current["physique"]:
            sim.scalar("physique", "".join("%.3f," % v for v in values), "physique", True)
    face = _object(doc.get("face", {}), f"{where}.face", ("sculpts", "modifiers"))
    body = _object(doc.get("body", {}), f"{where}.body", ("modifiers",))
    sculpts = None
    if "sculpts" in face:
        sculpts = [_key(k, f"{where}.face.sculpts") for k in _list(face["sculpts"], f"{where}.face.sculpts")]
        if len(set(sculpts)) != len(sculpts):
            raise _bad(f"{where}.face.sculpts", "there are repeated keys")
    wanted = {}
    for field, part, label in (("face_modifiers", face, "face"), ("body_modifiers", body, "body")):
        at, rows = f"{where}.{label}.modifiers", {}
        values = part.get("modifiers", {})
        if not isinstance(values, dict):
            raise _bad(at, "must be an object")
        for k, v in values.items():
            key = _key(k, f"{at}.{k}")
            if key in rows:
                raise _bad(f"{at}.{k}", "repeated key")
            rows[key] = None if v is None else _number(v, f"{at}.{k}", 0, 1)
        wanted[field] = rows
    sim.look(sculpts, wanted)
    seen = set()
    for i, o in enumerate(_list(doc.get("outfits", []), f"{where}.outfits")):
        at = f"{where}.outfits.{i}"
        _object(o, at, ("index", "category", "parts"))
        index = _integer(o.get("index"), f"{at}.index", 32)
        if index in seen:
            raise _bad(f"{at}.index", "repetido")
        seen.add(index)
        parts = o.get("parts")
        sim.outfit(index, o.get("category"), None if parts is None else _parts(parts, f"{at}.parts"), at)
    if any(not c.startswith(("voice.", "first_name", "last_name")) for c in sim.changes):
        attributes = sim.old.get("attributes") if sim.old.has("attributes") else None
        tracker = attributes.get("occult_tracker") if attributes is not None else None
        if tracker is not None and tracker.get("occult_sim_infos"):
            raise S4Error("UNSUPPORTED", f"{where}: the sim has several (occult) forms; only its name and voice "
                                         "can be changed", field=where)


def editor(family, schema, docs):
    """(function for `Household.copy(edit=…)`, {sim ID: changes}). `docs`: documents with `id`, or one without it if
    the household has a single sim."""
    sims = family.get("sim")
    by_id = {s.get("sim_id"): i for i, s in enumerate(sims)}
    changes, wanted = {}, {}
    for n, doc in enumerate(_list(docs, "sims")):
        where = f"sims.{n}"
        _object(doc, where, _KEYS)
        if "id" in doc:
            ident = _integer(doc["id"], where + ".id")
        elif len(sims) == 1:
            ident = sims[0].get("sim_id")
        else:
            raise _bad(where + ".id", "missing, and the household has several sims")
        if ident not in by_id:
            raise S4Error("ITEM_NOT_FOUND", f"the household does not have that sim: {_hex(ident)}", id=_hex(ident))
        if ident in wanted:
            raise _bad(where + ".id", "repetido")
        wanted[ident] = (doc if "id" not in doc else {**doc, "id": _hex(ident)}), where

    def edit(home, card):
        rows = home.children("family_account")[0].children("sim")
        for ident, (doc, where) in wanted.items():
            sim = _Sim(sims[by_id[ident]], rows[by_id[ident]], schema)
            _apply(sim, doc, where)
            changes[_hex(ident)] = sim.changes
            names = {k: doc[k] for k in ("first_name", "last_name") if k in sim.changes}
            if names:
                _rename(card, schema, ident, names)
    return edit, changes


def _rename(card, schema, ident, names):
    """The name is repeated in the household card."""
    for data in card.children("metadata"):
        for home in data.children("hh_metadata"):
            for row in home.children("sim_data"):
                probe = schema.decode(row._def.name, row.encode())
                if probe.get("id") == ident:
                    for field, value in names.items():
                        row.set(field, value)
