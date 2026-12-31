"""The sliders of the game's sim editor: what can be changed, its opposite and its limits.

They come from three places of the game: the editor's drag points (`cas_hotspot`), which pair each
slider with its opposite; the `casmodifiertuning` tuning, with names and limits; and, for what the editor
does not offer, the `sim_modifier`s themselves.
"""

import re
import struct

from ..core.errors import S4Error
from ..core.hashing import fnv64
from ..res.rcol import Rcol
from .sim import AGES, GENDERS, SPECIES

HOTSPOT, MODIFIER, TUNING = 0x8B18FF6E, 0xC5F6763E, 0xF3ABFF3C
REGIONS = {0: "eyes", 1: "nose", 2: "mouth", 3: "cheeks", 4: "chin", 5: "jaw", 6: "forehead", 8: "brows", 9: "ears",
           10: "head", 12: "face", 14: "chest", 15: "upper_chest", 16: "neck", 17: "shoulders", 18: "upper_arm",
           19: "lower_arm", 20: "hands", 21: "waist", 22: "hips", 23: "belly", 24: "butt", 25: "thighs",
           26: "lower_leg", 27: "feet", 28: "body", 29: "upper_body", 30: "lower_body", 31: "tail", 33: "forelegs",
           34: "hindlegs"}
LEVELS = {0: "basic", 1: "detail", 2: "whole"}
OCCULTS = ("human", "alien", "vampire", "mermaid", "witch", "werewolf", "fairy")
WEREWOLF = 32                                       # the only shape with its own drag points
_FACE = 13                                          # up to this region, the sim stores it in `face`; after it, in `body`
_LIMITS = (("limit", "LimitDirectManip"), ("random_limit", "LimitRandomize"), ("scale", "Scale"),
           ("offset", "Offset"), ("min", "MinValue"))
_HEAD = re.compile(r"[a-z]{2}head(_werewolf)?(?=.)", re.I)
# Names the tuning does not mention; each one is checked with the key (FNV64) of a real modifier.
_EXTRA = ("Butt_Big", "Butt_Small", "Chest_In", "Chest_Out", "Feet_Big", "Feet_Long", "Feet_Short", "Feet_Small",
          "Head_Narrow", "Nose_TipWide", "Modifier_Brows_ApexIn", "Modifier_Brows_Close", "Modifier_Cheeks_Angled",
          "Modifier_Cheeks_Flat", "Modifier_Chin_Round", "Modifier_Chin_TaperIn", "Modifier_Chin_TaperOut",
          "Modifier_Eyes_EyeballsUp", "Modifier_Head_SkullFlat", "Modifier_Head_TaperIn", "Modifier_Head_TaperOut",
          "Modifier_Nose_BrowBridgeDown")
_ANIMALS = {"ad": "dog", "ac": "cat", "al": "small_dog", "ax": "fox", "ah": "horse", "ch": "horse"}
_PREFIXES = ("yfhead", "ymhead", "cuhead", "puhead", "iuhead", "yfhead_Werewolf", "ymhead_Werewolf")


def _region(n):
    return REGIONS.get(n, f"region_{n}")


def hotspot(data):
    """(ages and sexes, species, shape, level, region, [(key, opposite)]) of a drag point."""
    try:
        version, who, species, occult, level, _, _, region = struct.unpack_from("<4I4B", data)
        count = data[40]
        if version != 15 or len(data) != 41 + 42 * count:
            raise ValueError(f"versión {version}, {len(data)} bytes")
        pairs = []
        for i in range(count):                      # view, mirror?, two factors; left, right, up, down
            left, right, up, down = struct.unpack_from("<4Q", data, 51 + 42 * i)
            pairs += [(left, right), (right, left), (up, down), (down, up)]
    except (struct.error, IndexError, ValueError) as e:
        raise S4Error("BAD_FORMAT", f"punto de arrastre no compatible: {e}") from None
    return who, species, occult, level, region, [p for p in pairs if p[0]]


def modifier(data):
    """(ages and sexes, region) of a `sim_modifier`."""
    try:
        version, who, region = struct.unpack_from("<3I", Rcol.parse(data).chunks[0])
    except (struct.error, IndexError) as e:
        raise S4Error("BAD_FORMAT", f"sim_modifier dañado: {e}") from None
    if version != 144:
        raise S4Error("BAD_FORMAT", f"sim_modifier de versión {version}")
    return who, region


def names(tunings):
    """{key: name} of the tuning names and their variants for other ages."""
    found, tails = {}, set(_EXTRA)
    for root in tunings:
        for e in root.iter("T"):
            if (e.get("n") or "").endswith("ModifierName") and (e.text or "").strip():
                found.setdefault(fnv64(e.text), e.text)
                head = _HEAD.match(e.text)
                if head:
                    tails.add(e.text[head.end():])
    for tail in sorted(tails):
        for prefix in _PREFIXES:
            found.setdefault(fnv64(prefix + tail), prefix + tail)
    return found


def _values(root, name):
    return {(e.text or "").strip().lower() for e in root.findall(f"L[@n='{name}']/E")}


def _occult(root):
    """The shape of a tuning. Those of teen and elder fairies say HUMAN: the name takes precedence."""
    last = (root.get("n") or "").rpartition("_")[2].lower()
    last = "witch" if last == "spellcaster" else last
    return last if last in OCCULTS else (root.findtext("E[@n='OccultType']") or "human").strip().lower()


def limits(tunings, age, gender, species, occult):
    """{key: {limit, scale…}} for a sim type; single-sex tuning takes precedence over that of both."""
    chosen = []
    for root in tunings:
        genders = _values(root, "Genders")
        if (root.get("c") == "Client_CASModifierTuning" and age.replace("_", "") in _values(root, "Ages")
                and (not genders or gender in genders) and _occult(root) == occult
                and (root.findtext("E[@n='Species']") or "human").strip().lower() == species.replace("_", "")):
            chosen.append((len(genders) == 1, root))
    out = {}
    for _, root in sorted(chosen, key=lambda c: c[0]):
        for row in root.findall("L[@n='Modifiers']/U"):
            name = row.findtext("T[@n='ModifierName']")
            if not name:
                continue
            values = out.setdefault(fnv64(name), {})
            for field, tag in _LIMITS:
                text = row.findtext(f"T[@n='{tag}']")
                if text:
                    values[field] = float(text)
    return out


def catalogue(hotspots, tunings, age, gender, species, occult="human", modifiers=None, worn=()):
    """Sliders for a sim type. With `modifiers` ({key: bytes}), also those the editor does not offer;
    those in `worn` (the ones a sim is wearing) appear even if they are for another age, sex or species."""
    ages = {v: k for k, v in AGES.items()}
    genders = {v: k for k, v in GENDERS.items()}
    kinds = {v: k for k, v in SPECIES.items()}
    flags = ages[age] | genders[gender]
    label, bounds, rows = names(tunings), limits(tunings, age, gender, species, occult), {}

    def row(key, region, level):
        return {"key": f"0x{key:016X}", "name": label.get(key), "region": _region(region),
                "section": "face" if region < _FACE else "body", "level": level, "opposite": None,
                **bounds.get(key, {})}
    spots = []
    for data in hotspots:
        who, kind, form, level, region, pairs = hotspot(data)
        if who & flags == flags and kind == kinds[species] and form in ((0, WEREWOLF) if occult == "werewolf" else (0,)):
            spots.append((level, region, pairs))
    for level, region, pairs in sorted(spots):
        for key, other in pairs:
            r = rows.setdefault(key, row(key, region, LEVELS.get(level, level)))
            if r["opposite"] is None and other not in (0, key):
                r["opposite"] = {"key": f"0x{other:016X}", "name": label.get(other)}
    for key, data in (modifiers or {}).items():
        # The modifier does not say the species: it comes from the name; without a name it is unknown and taken as human.
        if key not in rows:
            who, region = modifier(data)
            native = _ANIMALS.get((label.get(key) or "")[:2].lower(), "human")
            if key in worn or who & flags == flags and native == species:
                rows[key] = row(key, region, None)
    order = {n: i for i, n in enumerate(REGIONS.values())}
    levels = [*LEVELS.values(), None]
    return sorted(rows.values(), key=lambda r: (order.get(r["region"], 99), levels.index(r["level"]),
                                                (r["name"] or "~").lower(), r["key"]))
