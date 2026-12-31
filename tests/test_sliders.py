"""Slider catalog of the sim editor, with synthetic data."""

import os
import struct
import xml.etree.ElementTree as ET

import test_sim
from helpers import Base
from s4aimod.core import types
from s4aimod.core.dbpf import Key
from s4aimod.core.errors import S4Error
from s4aimod.core.hashing import fnv64
from s4aimod.res import combined
from s4aimod.res.rcol import Rcol
from s4aimod.sims import sliders

WOMAN, MAN, CHILD, HORSE = 0x2078, 0x1078, 0x3004, 0x3060
WIDE, NARROW, UP, DOWN, LOST = ("yfheadNose_Wide", "yfheadNose_Narrow", "yfheadNose_Up", "yfheadNose_Down",
                                "yfheadWaist_Wide")
SECRET = 0x1122334455667788                         # key whose name is not known


def spot(who, region, *entries, species=1, occult=0, level=0):
    head = struct.pack("<4I4B2QI", 15, who, species, occult, level, 0, 0, region, 0, 0, 0)
    keys = [[k if isinstance(k, int) else fnv64(k) for k in e] for e in entries]
    return head + bytes([len(entries)]) + b"".join(struct.pack("<BBff4Q", 7, 0, 1.0, 1.0, *k) for k in keys)


def smod(who, region):
    return Rcol(1, 0, [Key(sliders.MODIFIER, 0, 1)], [], [struct.pack("<5I", 144, who, region, 0, 0)]).pack()


def tuning(name, ages, rows, genders=(), occult="HUMAN", species=None):
    lists = "".join(f'<L n="{n}">' + "".join(f"<E>{v}</E>" for v in vs) + "</L>"
                    for n, vs in (("Ages", ages), ("Genders", genders)) if vs)
    mods = "".join('<U><T n="ModifierName">%s</T>%s</U>' % (
        n, "".join(f'<T n="{k}">{v}</T>' for k, v in values.items())) for n, values in rows.items())
    return ET.fromstring(f'<I c="Client_CASModifierTuning" i="casmodifiertuning" m="x" n="{name}" s="{fnv64(name)}">'
                         f'{lists}<L n="Modifiers"><U />{mods}</L><E n="OccultType">{occult}</E>'
                         + (f'<E n="Species">{species}</E>' if species else "") + "</I>")


SPOTS = [spot(WOMAN, 1, (NARROW, WIDE, UP, DOWN)), spot(WOMAN, 1, (SECRET, WIDE, 0, 0), level=1),
         spot(MAN, 1, (0, 0, UP, DOWN)), spot(HORSE, 0, ("ahheadeyes_large", 0, 0, 0), species=6),
         spot(0x3078, 9, ("yfhead_WerewolfEars_Big", 0, 0, 0), occult=32)]
TUNINGS = [tuning("T_YoungAdult", ["YOUNGADULT"], {WIDE: {"LimitDirectManip": 0.5, "Scale": 2}, NARROW: {}, UP: {}}),
           tuning("T_YoungAdultFemale", ["YOUNGADULT"], {WIDE: {"LimitDirectManip": 0.25}}, ["FEMALE"]),
           tuning("T_YoungAdult_Vampire", ["YOUNGADULT"], {WIDE: {"LimitDirectManip": 0.75}}, occult="VAMPIRE"),
           tuning("T_Teen_Fairy", ["TEEN"], {WIDE: {"LimitDirectManip": 0.9}}),
           tuning("T_Horse", ["ADULT"], {"ahheadeyes_large": {}}, species="HORSE"),
           tuning("T_Other", ["ELDER"], {DOWN: {}, LOST: {}, "yfhead_WerewolfEars_Big": {}})]
MODIFIERS = {fnv64(WIDE): smod(WOMAN, 1), fnv64(LOST): smod(0x3078, 21), fnv64("ahheadeyes_large"): smod(0x307C, 0),
             fnv64("yfheadFeet_Big"): smod(MAN, 27)}


class Catalogue(Base):
    def rows(self, age="young_adult", gender="female", species="human", occult="human", **kw):
        got = sliders.catalogue(SPOTS, TUNINGS, age, gender, species, occult, **kw)
        return {r["name"]: r for r in got}

    def test_opposites_and_limits(self):
        rows = self.rows()
        self.assertEqual(set(rows), {WIDE, NARROW, UP, DOWN, None})
        self.assertEqual(rows[WIDE], {
            "key": f"0x{fnv64(WIDE):016X}", "name": WIDE, "region": "nose", "section": "face", "level": "basic",
            "opposite": {"key": f"0x{fnv64(NARROW):016X}", "name": NARROW}, "limit": 0.25, "scale": 2.0})
        self.assertEqual(rows[UP]["opposite"]["name"], DOWN)
        self.assertEqual((rows[None]["key"], rows[None]["level"]), (f"0x{SECRET:016X}", "detail"))

    def test_who(self):
        self.assertEqual(set(self.rows(gender="male")), {UP, DOWN})
        self.assertEqual(self.rows(age="child"), {})
        self.assertEqual(set(self.rows("adult", species="horse")), {"ahheadeyes_large"})
        self.assertEqual(self.rows(occult="vampire")[WIDE]["limit"], 0.75)
        self.assertEqual(self.rows("teen", occult="fairy")[WIDE]["limit"], 0.9)
        self.assertNotIn("limit", self.rows("teen")[WIDE])
        self.assertIn("yfhead_WerewolfEars_Big", self.rows(occult="werewolf"))

    def test_not_in_editor(self):
        rows = self.rows(modifiers=MODIFIERS)
        self.assertEqual((rows[LOST]["level"], rows[LOST]["section"], rows[LOST]["region"]), (None, "body", "waist"))
        self.assertNotIn("ahheadeyes_large", rows)
        self.assertNotIn("yfheadFeet_Big", rows)
        self.assertIn("yfheadFeet_Big", self.rows(modifiers=MODIFIERS, worn={fnv64("yfheadFeet_Big")}))

    def test_damaged(self):
        good = SPOTS[0]
        for bad in (b"", good[:-1], good + b"\0", b"\x10" + good[1:]):
            with self.assertRaises(S4Error):
                sliders.hotspot(bad)
        with self.assertRaises(S4Error):
            sliders.modifier(Rcol(1, 0, [Key(sliders.MODIFIER, 0, 1)], [], [b"\x90\0"]).pack())


class Command(test_sim.SimHome):
    def setUp(self):
        super().setUp()
        root = ET.Element("combined")
        block = ET.SubElement(root, "R", n="casmodifiertuning")
        block.extend(TUNINGS)
        res = {Key(types.COMBINED_TUNING, 0, 1): combined.pack(root)}
        res.update({Key(sliders.HOTSPOT, 0, i): d for i, d in enumerate(SPOTS)})
        res.update({Key(sliders.MODIFIER, 0, k): d for k, d in MODIFIERS.items()})
        os.makedirs(self.path("data"))
        self.package("data/g.package", res)
        self.db = self.path("i.sqlite")
        self.ok("index", "build", "--db", self.db, "--folder", "game=" + self.path("data"))

    def run_sliders(self, *extra):
        return self.ok("sim", "sliders", "--db", self.db, *extra)

    def test_filters(self):
        got = self.run_sliders("--region", "nose", "--limit", "2")
        self.assertEqual((got["total"], len(got["items"]), got["next_offset"]), (5, 2, 2))
        self.assertEqual(got["for"], {"age": "young_adult", "gender": "female", "species": "human", "occult": "human"})
        # the one without a name is found by its opposite's
        self.assertEqual([r["name"] for r in self.run_sliders("--name", "WIDE")["items"]], [NARROW, WIDE, None])
        self.assertEqual(self.run_sliders("--species", "horse")["total"], 1)
        self.assertEqual(self.run_sliders("--region", "waist")["total"], 0)
        self.assertEqual(self.run_sliders("--region", "waist,nose", "--all")["total"], 6)

    def test_of_a_sim(self):
        self.err("AMBIGUOUS", "sim", "sliders", self.home, "--db", self.db)
        doc = {"id": f"0x{test_sim.SIM:X}", "face": {"modifiers": {WIDE: 0.2}},
               "body": {"modifiers": {"yfheadFeet_Big": 0.5}}}
        new = self.create(doc)
        ident = new["sims"][0]["id"] if "sims" in new else self.get(new["id"])[0]["id"]
        env, _ = self.run_cli("sim", "sliders", new["id"], "--sim", ident, "--used", "--db", self.db)
        self.assertEqual({r["name"]: r["amount"] for r in env["data"]["items"]}, {WIDE: 0.2, "yfheadFeet_Big": 0.5})
        self.assertIn("3 modificadores", env["warnings"][0])
        rows = self.run_sliders(new["id"], "--sim", ident, "--region", "nose")["items"]
        self.assertEqual({r["amount"] for r in rows}, {0.0, 0.2})

    def test_errors(self):
        self.err("BAD_VALUE", "sim", "sliders", "--region", "pie", "--db", self.db)
        self.err("USAGE", "sim", "sliders", "--used", "--db", self.db)
        self.err("USAGE", "sim", "sliders", self.home, "--sim", f"0x{test_sim.SIM:X}", "--age", "teen", "--db", self.db)
        self.err("FILE_NOT_FOUND", "sim", "sliders", "--db", self.path("no.sqlite"))
        empty = self.path("e.sqlite")
        os.makedirs(self.path("nada"))
        self.ok("index", "build", "--db", empty, "--folder", "game=" + self.path("nada"))
        self.err("ITEM_NOT_FOUND", "sim", "sliders", "--db", empty)
