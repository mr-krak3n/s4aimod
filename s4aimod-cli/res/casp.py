"""CAS Part (CASP): full reading and patching of fixed-size fields.

Patching writes over the original bytes, so everything not touched
stays identical. Variable-size changes (name, tags, swatches) are
made by replacing the section and relocating the TGI list, which goes at the end.
"""

import struct

from ..core.binary import Reader
from ..core.dbpf import Key
from ..core.errors import S4Error

MAX_VERSION = 52
BODY_TYPES = """None,Hat,Hair,Head,Face,FullBody,UpperBody,LowerBody,Shoes,Accessories,Earrings,Glasses,
Necklace,Gloves,WristLeft,WristRight,LipRingLeft,LipRingRight,NoseRingLeft,NoseRingRight,BrowRingLeft,
BrowRingRight,IndexFingerLeft,IndexFingerRight,RingFingerLeft,RingFingerRight,MiddleFingerLeft,
MiddleFingerRight,FacialHair,Lipstick,Eyeshadow,Eyeliner,Blush,Facepaint,Eyebrows,Eyecolor,Socks,Eyelashes,
SkinDetailCreaseForehead,SkinDetailFreckles,SkinDetailDimpleLeft,SkinDetailDimpleRight,Tights,
SkinDetailMoleLipLeft,SkinDetailMoleLipRight,TattooArmLowerLeft,TattooArmUpperLeft,TattooArmLowerRight,
TattooArmUpperRight,TattooLegLeft,TattooLegRight,TattooTorsoBackLower,TattooTorsoBackUpper,
TattooTorsoFrontLower,TattooTorsoFrontUpper,SkinDetailMoleCheekLeft,SkinDetailMoleCheekRight,
SkinDetailCreaseMouth,SkinOverlay,FurBody,Ears,Tail,SkinDetailNoseColor,EyecolorSecondary,OccultBrow,
OccultEyeSocket,OccultEyeLid,OccultMouth,OccultLeftCheek,OccultRightCheek,OccultNeckScar,ForearmScar,Acne,
Fingernail,Toenail,HaircolorOverride,Bite,BodyFreckles,BodyHairArm,BodyHairLeg,BodyHairTorsoFront,
BodyHairTorsoBack,BodyScarArmLeft,BodyScarArmRight,BodyScarTorsoFront,BodyScarTorsoBack,BodyScarLegLeft,
BodyScarLegRight,AttachmentBack,SkinDetailAcnePuberty,ScarFace,BirthmarkFace,BirthmarkTorsoBack,
BirthmarkTorsoFront,BirthmarkArms,MoleFace,MoleChestUpper,MoleBackUpper,BirthmarkLegs,StretchMarksFront,
StretchMarksBack,Saddle,Bridle,Reins,Blanket,SkinDetailHoofColor,HairMane,HairTail,HairForelock,
HairFeathers,Horn,TailBase,BirthmarkOccult,TattooHead,Wings,HeadDeco,SkinSpecularity,
BaseLayer""".replace("\n", "").split(",")
PART_FLAGS = ["DefaultForBodyType", "DefaultThumbnailPart", "AllowForRandom", "ShowInUI", "ShowInSimInfoPanel",
              "ShowInCasDemo", "AllowForLiveRandom", "RestrictOppositeGender"]
AGE_GENDER = {"Baby": 1, "Toddler": 2, "Child": 4, "Teen": 8, "YoungAdult": 0x10, "Adult": 0x20,
              "Elder": 0x40, "Male": 0x1000, "Female": 0x2000}


def flags_to_names(v, table):
    names = [n for n, b in table.items() if v & b]
    rest = v & ~sum(table.values())
    return names + ([f"0x{rest:X}"] if rest else [])


def names_to_flags(names, table, what):
    low = {k.lower(): v for k, v in table.items()}
    v = 0
    for n in names:
        if n.lower() in low:
            v |= low[n.lower()]
        else:
            try:
                v |= int(n, 0)
            except ValueError:
                raise S4Error("BAD_VALUE", f"{what} desconocido: {n}", valid=list(table)) from None
    return v


_PF = {n: 1 << i for i, n in enumerate(PART_FLAGS)}


class Casp:
    """`f` holds the raw values and `at` the section (start, end, format) of each field."""

    def __init__(self, data):
        self.data = bytes(data)
        self.f, self.at = {}, {}
        self._read()

    def _read(self):
        r = Reader(self.data, what="CASP")
        f, at = self.f, self.at

        def g(name, fmt):
            s = r.pos
            v = r.unpack(fmt)
            f[name] = list(v) if isinstance(v, tuple) else v
            at[name] = (s, r.pos, fmt)
            return f[name]

        v = g("version", "I")
        if not 27 <= v <= MAX_VERSION:
            raise S4Error("UNSUPPORTED", f"CASP versión {v}", supported=f"27-{MAX_VERSION}")
        tgi = g("tgi_offset", "I") + 8
        if g("preset_count", "I"):
            raise S4Error("UNSUPPORTED", "CASP con presets incrustados")
        s = r.pos
        n = shift = 0
        while True:
            b = r.u8()
            n |= (b & 0x7F) << shift
            shift += 7
            if not b & 0x80:
                break
        f["name"] = r.take(n).decode("utf-16-be")
        at["name"] = (s, r.pos, None)
        g("sort_priority", "f"); g("secondary_sort_index", "H"); g("prototype_id", "I"); g("aural_material_hash", "I")
        g("part_flags", "B")
        if v >= 39: g("part_flags2", "B")
        if v >= 50: g("layer_id", "H")
        if v >= 51:
            n = g("exclude_count", "i")
            f["exclude_part_flags"] = [r.u64() for _ in range(n)]
        else:
            g("exclude_part_flags", "QQ" if v >= 41 else "Q")
        g("exclude_modifier_region", "Q" if v >= 36 else "I")
        s = r.pos
        n = r.u32()
        f["tags"] = [list(r.unpack("HI" if v >= 37 else "HH")) for _ in range(n)]
        at["tags"] = (s, r.pos, None)
        g("price", "I"); g("title_key", "I"); g("description_key", "I")
        if v >= 43: g("locked_description_key", "I")
        g("unique_texture_space", "B"); g("body_type", "i"); g("body_sub_type", "i"); g("age_gender", "I")
        if v >= 32: g("species", "I")
        if v >= 34:
            g("pack_id", "h"); g("pack_flags", "B"); r.take(9)
        elif r.u8():
            r.u8()
        s = r.pos
        f["swatches"] = [r.u32() for _ in range(r.u8())]
        at["swatches"] = (s, r.pos, None)
        g("buff_key", "B"); g("variant_thumbnail_key", "B")
        if v >= 28: g("voice_effect", "Q")
        if v >= 30: f["used_materials"] = [r.u32() for _ in range(r.u8())]
        if v >= 31: g("hide_for_occult", "I")
        if v >= 46: g("unknown46", "II")
        if v >= 38: g("opposite_gender_part", "Q")
        if v >= 39: g("fallback_part", "Q")
        if v >= 44: g("color_sliders", "11f")
        if v >= 46: f["linked_part_keys"] = [r.u8() for _ in range(r.u8())]
        g("naked_key", "B"); g("parent_key", "B"); g("sort_layer", "i")
        f["lods"] = []
        for _ in range(r.u8()):
            level, unk = r.unpack("BI")
            assets = [list(r.unpack("3i")) for _ in range(r.u8())]
            f["lods"].append({"level": level, "assets": assets, "keys": [r.u8() for _ in range(r.u8())]})
        f["slot_keys"] = [r.u8() for _ in range(r.u8())]
        g("diffuse_key", "B"); g("shadow_key", "B"); g("composition_method", "B"); g("region_map_key", "B")
        f["overrides"] = [list(r.unpack("Bf")) for _ in range(r.u8())]
        g("normal_map_key", "B"); g("specular_map_key", "B")
        if v >= 27: g("shared_uv", "I")
        if v >= 30: g("emission_key", "B")
        if v >= 42: g("blend_geometry_key", "B")
        if v >= 49: g("color_shift_mask_key", "B")
        if v >= 52: g("sheen_map_key", "B")
        if r.pos != tgi:
            raise S4Error("BAD_FORMAT", "CASP: la lectura no termina en la lista de TGI", at=r.pos, tgi=tgi)
        self.keys = []
        for _ in range(r.u8()):
            inst, gr, ty = r.unpack("QII")
            self.keys.append(Key(ty, gr, inst))

    def key(self, name):
        i = self.f.get(name)
        return str(self.keys[i]) if i is not None and i < len(self.keys) and self.keys[i].type else None

    def as_dict(self):
        f = self.f
        bt = f["body_type"]
        o = {
            "version": f["version"], "name": f["name"],
            "body_type": BODY_TYPES[bt] if 0 <= bt < len(BODY_TYPES) else bt, "body_sub_type": bt and f["body_sub_type"],
            "age_gender": flags_to_names(f["age_gender"], AGE_GENDER),
            "part_flags": flags_to_names(f["part_flags"], _PF),
            "price": f["price"], "sort_priority": f["sort_priority"], "sort_layer": f["sort_layer"],
            "secondary_sort_index": f["secondary_sort_index"], "prototype_id": f["prototype_id"],
            "title_key": f"0x{f['title_key']:08X}", "description_key": f"0x{f['description_key']:08X}",
            "swatches": [f"#{c:08X}" for c in f["swatches"]],
            "tags": [{"category": c, "value": v} for c, v in f["tags"]],
            "pack_id": f.get("pack_id"), "species": f.get("species"),
            "exclude_part_flags": f["exclude_part_flags"],
            "links": {n[:-4]: self.key(n) for n in f if n.endswith("_key") and n not in
                      ("title_key", "description_key", "locked_description_key") and self.key(n)},
            "lods": [{"level": x["level"], "meshes": [str(self.keys[k]) for k in x["keys"] if k < len(self.keys)]}
                     for x in f["lods"]],
            "keys": [str(k) for k in self.keys],
        }
        for n in ("opposite_gender_part", "fallback_part"):
            if f.get(n):
                o[n] = f"{f[n]:016X}"
        return o

    # ---- editing -----------------------------------------------------------
    def _splice(self, start, end, blob):
        d = self.data[:start] + blob + self.data[end:]
        delta = len(blob) - (end - start)
        d = d[:4] + struct.pack("<I", self.f["tgi_offset"] + delta) + d[8:]
        self.__init__(d)

    def set(self, name, value):
        if name == "name":
            b = value.encode("utf-16-be")
            n, ln = len(b), b""
            while True:
                ln += bytes([n & 0x7F | (0x80 if n > 0x7F else 0)])
                n >>= 7
                if not n:
                    break
            blob = ln + b
        elif name == "tags":
            fmt = "<HI" if self.f["version"] >= 37 else "<HH"
            blob = struct.pack("<I", len(value)) + b"".join(struct.pack(fmt, *t) for t in value)
        elif name == "swatches":
            if len(value) > 255:
                raise S4Error("BAD_VALUE", "máximo 255 colores")
            blob = bytes([len(value)]) + struct.pack(f"<{len(value)}I", *value)
        elif name in self.at:
            try:
                blob = struct.pack("<" + self.at[name][2], *(value if isinstance(value, list) else [value]))
            except struct.error as e:
                raise S4Error("BAD_VALUE", f"CASP {name}: valor no válido {value!r} ({e})") from None
        else:
            raise S4Error("ITEM_NOT_FOUND", f"este CASP (v{self.f['version']}) no tiene el campo {name}")
        self._splice(*self.at[name][:2], blob)

    def set_key(self, index, key):
        """Changes an entry of the TGI list."""
        if not 0 <= index < len(self.keys):
            raise S4Error("ITEM_NOT_FOUND", f"no hay clave {index}", count=len(self.keys))
        o = self.f["tgi_offset"] + 9 + 16 * index
        self.__init__(self.data[:o] + struct.pack("<QII", key.instance, key.group, key.type) + self.data[o + 16:])


def parse_field(name, text):
    """Converts the CLI text to the raw value of an editable field."""
    def split():
        return [x.strip() for x in text.split(",") if x.strip()]
    if name == "name":
        return text
    if name == "body_type":
        low = [b.lower() for b in BODY_TYPES]
        if text.lower() in low:
            return low.index(text.lower())
    if name == "age_gender":
        return names_to_flags(split(), AGE_GENDER, "edad/género")
    if name == "part_flags":
        return names_to_flags(split(), _PF, "marca")
    try:
        if name == "sort_priority":
            return float(text)
        if name == "swatches":
            out = []
            for c in split():
                h = c.lstrip("#")
                if len(h) not in (6, 8):
                    raise ValueError
                out.append(int(h, 16) | (0xFF000000 if len(h) == 6 else 0))
            return out
        if name == "tags":
            return [[int(p, 0) for p in t.split(":")] for t in split()]
        if name in EDITABLE:
            return int(text, 0)
    except ValueError:
        raise S4Error("BAD_VALUE", f"valor no válido para {name}: {text}") from None
    raise S4Error("BAD_VALUE", f"campo no editable: {name}", valid=EDITABLE)


EDITABLE = ["name", "price", "title_key", "description_key", "body_type", "body_sub_type", "age_gender",
            "part_flags", "sort_priority", "secondary_sort_index", "sort_layer", "prototype_id", "swatches",
            "tags", "species", "pack_id", "opposite_gender_part", "fallback_part"]
