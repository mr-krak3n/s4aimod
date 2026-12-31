"""Clone a catalog object as a new object, with its own keys (pure logic: no disk or index)."""

import struct

from .core import types
from .core.dbpf import Key
from .core.errors import S4Error
from .core.hashing import fnv32, high_bit64
from .res import material, mlod, objects
from .res.rcol import Rcol

GROUP = 0x80000000
MODL, MLOD = 0x01661233, 0x01D10F34
# resources the game looks up by the MODL instance
COMPANIONS = {0x03B4C61D, 0x16CA6BC4, 0xB0118C15, 0x033B2B66, 0x81CA1A10, 0x6F40796A, 0x07576A17, 0x76BCF80C,
              0x78C8BCE4, 0x1709627D, 0x656322B7}
CUTOUTS = 0x81CA1A10  # MTBL: not RCOL, but it cites the model
MATERIALS = {MODL, MLOD, 0x02019972, 0x01D0E75D}  # RCOLs that can carry MATD
# RCOLs whose internal keys must be changed; the rest (rig included) is copied as is
RCOLS = MATERIALS | {0x03B4C61D, 0x16CA6BC4, 0xB0118C15, 0x033B2B66, 0xD382BF57, 0xD3044521}


class Clone:
    """Result of `clone`: resources of the new object and data of the original."""

    def __init__(self, **fields):
        self.__dict__.update(fields)


def _not_found(message, key):
    return S4Error("RESOURCE_NOT_FOUND", message, key=str(key))


def _fixed_groups(data):
    """Mesh groups of a MODL or MLOD that do not allow changing the topology."""
    found, lods = set(), [None]
    for lod in lods:
        try:
            summary = mlod.info(data, lod)
        except S4Error:
            continue
        found.update(g["index"] for g in summary["groups"] if g["editable"] != "full")
        if lod is None:
            lods += sorted({e["lod"] for e in summary.get("lods", []) if e["embedded"]})
    return sorted(found)


def _relink(blob, old_instance, new_instance):
    """Changes the model instance in an MTBL: it can be in the first two fields of each record."""
    out = bytearray(blob)
    if blob[:4] == b"MTBL":
        for record in range(12, len(blob) - 55, 56):
            for pos in (record, record + 8):
                if struct.unpack_from("<Q", blob, pos)[0] == old_instance:
                    struct.pack_into("<Q", out, pos, new_instance)
    return bytes(out)


def clone(source, read, siblings, seed, price=None, tuning=None, textures=True):
    """`source`: OBJD key; `read(key)` gives its bytes or None; `siblings(instance)`, the game keys
    with that instance; `tuning`: (name, unsigned id) or None to cite the original's."""
    data = read(source)
    if not data:
        raise _not_found("no existe el objeto", source)
    cobj_key = Key(types.COBJ, source.group, source.instance)
    cobj = read(cobj_key)
    if not cobj:
        raise _not_found("el objeto no tiene entrada de catálogo (COBJ)", cobj_key)
    objd = objects.Objd(data)
    old = objd.as_dict()
    catalog = objects.cobj_read(cobj)

    refs = {n: [Key.parse(k) for k in old.get(n, [])] for n in ("Model", "Rig", "Slot", "Footprint")}
    models = sorted({k for k in refs["Model"] if k.instance})
    if len(models) > 1:
        raise S4Error("UNSUPPORTED", "el objeto tiene varios modelos", models=[str(k) for k in models])

    new_instance = high_bit64(seed)
    mapping = {source: Key(types.OBJD, GROUP, new_instance), cobj_key: Key(types.COBJ, GROUP, new_instance)}
    blobs, missing, warnings = {}, set(), []

    def copy(key, group):
        if not key.instance or key in mapping or key in missing:
            return
        blob = read(key)
        if not blob:
            missing.add(key)
            warnings.append(f"no se encuentra {key}: se sigue citando el original")
            return
        new = Key(key.type, group, new_instance)
        if new in mapping.values():  # two parts of the same type and group
            new = Key(key.type, group, high_bit64(f"{seed}:{key}"))
        mapping[key], blobs[key] = new, blob

    model = models[0] if models else None
    if model is None:
        warnings.append("el objeto no tiene modelo")
    else:
        copy(model, model.group)
        if model not in blobs:
            raise _not_found("el modelo del objeto no existe en el juego", model)
    for name in ("Rig", "Slot", "Footprint"):
        for key in refs[name]:
            copy(key, GROUP if name == "Footprint" else key.group)
    if model is not None:
        for key in sorted(siblings(model.instance)):
            if key.type in COMPANIONS:
                copy(key, key.group)
        # external ones with the model instance (MLOD…), also those of what is being copied
        pending = list(blobs)
        for key in pending:
            if key.type not in RCOLS:
                continue
            try:
                external = Rcol.parse(blobs[key]).external
            except S4Error:
                continue  # it will fail when rewriting it
            for ref in external:
                if ref.instance == model.instance:
                    before = len(blobs)
                    copy(ref, ref.group)
                    if len(blobs) > before:
                        pending.append(ref)

    images = {}
    if textures:
        variant = old.get("MaterialVariant")
        variant = fnv32(variant) if variant else None
        for key, blob in list(blobs.items()):
            if key.type not in MATERIALS:
                continue
            for tex in material.textures(blob, variant):
                if tex in mapping or tex in missing:
                    continue
                image = read(tex)
                if not image:
                    missing.add(tex)
                    warnings.append(f"no se encuentra la textura {tex}: se sigue citando la original")
                    continue
                mapping[tex] = Key(tex.type, GROUP, high_bit64(f"{seed}:{tex}"))
                images[mapping[tex]] = image

    # what is not copied is left as is, even if it shares the instance with the model
    keys = dict(mapping)
    keys.update((k, k) for k in missing)
    resources = {}
    for key, blob in blobs.items():
        new = mapping[key]
        if key.type in RCOLS:
            instances = {model.instance: new_instance} if model is not None else {}
            instances[key.instance] = new.instance
            # if it fails there is no clone: copying it unchanged would leave the original keys
            blob = material.retarget(blob, keys, instances)
        elif key.type == CUTOUTS and model is not None:
            blob = _relink(blob, model.instance, new_instance)
        resources[new] = blob
        if key.type in (MODL, MLOD):
            groups = _fixed_groups(blobs[key])
            if groups:
                warnings.append(f"los grupos {groups} de {key} no admiten cambios de topología")

    name_key, description_key = fnv32(f"{seed}:name"), fnv32(f"{seed}:description")
    objd.set("Name", seed.replace(":", "_"))
    for name, listed in refs.items():
        if listed:
            objd.set(name, [str(mapping.get(k, k)) for k in listed])
    if price is not None:
        objd.set("SimoleonPrice", price)
        cobj = objects.cobj_set(cobj, "price", price)
    if tuning is not None:
        tuning_name, tuning_id = tuning
        objd.set("Tuning", tuning_name)
        objd.set("TuningId", tuning_id - (1 << 64) if tuning_id >= 1 << 63 else tuning_id)
    cobj = objects.cobj_set(cobj, "name_key", name_key)
    cobj = objects.cobj_set(cobj, "description_key", description_key)
    if int(catalog["unlock_by"], 16):
        warnings.append(f"el objeto se desbloquea con {catalog['unlock_by']} (unlock_by): el clon puede no salir "
                        "en el catálogo hasta desbloquearlo")
    resources[mapping[source]] = objd.encode()
    resources[mapping[cobj_key]] = cobj

    tuning_id = old.get("TuningId")
    original = {"name": old.get("Name"), "price": old.get("SimoleonPrice", catalog["price"]),
                "name_key": int(catalog["name_key"], 16), "description_key": int(catalog["description_key"], 16),
                "tuning": old.get("Tuning"), "tuning_id": None if tuning_id is None else tuning_id & (1 << 64) - 1}
    return Clone(key=mapping[source], resources=resources, images=images, name_key=name_key,
                 description_key=description_key, original=original, mapping=mapping, warnings=warnings)
