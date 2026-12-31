"""Tray sims as JSON and creation of new sims, with synthetic data."""

import json
import os
import struct

import save_fixtures as fx
from helpers import Base
from s4aimod.core.hashing import fnv64
from s4aimod.game import tray
from s4aimod.game.protobuf import Schema
from s4aimod.sims import sim

F, P, NS, NET = fx.field, fx.message, fx.NS, "EA.Sims4.Network"
FLOAT, BYTES = 2, 12
HOME, SIM, WITCH = 0x00C610D33B7A0011, 0x02C610D33B7A0012, 0x02C610D33B7A0013
PHYSIQUE = "0.100,0.000,0.570,"


def descriptors():
    blob = P("BlobSimFacialCustomizationData", F("sculpts", 1, fx.UINT64, fx.REP),
             F("face_modifiers", 2, fx.MESSAGE, fx.REP, NS + ".Modifier"),
             F("body_modifiers", 3, fx.MESSAGE, fx.REP, NS + ".Modifier"))
    return [
        fx.proto_file("S.proto", NS, [
            P("Modifier", F("key", 1, fx.UINT64), F("amount", 2, FLOAT)), blob,
            P("IdList", F("ids", 1, fx.FIXED64, fx.REP)), P("BodyTypesList", F("body_types", 1, fx.UINT32, fx.REP)),
            P("ColorShiftList", F("color_shift", 1, fx.UINT64, fx.REP)),
            P("ObjectIdsList", F("object_id", 1, fx.UINT64, fx.REP)),
            P("LayerIdsList", F("layer_id", 1, fx.UINT32, fx.REP)),
            P("OutfitData", F("category", 2, fx.UINT32), F("parts", 5, fx.MESSAGE, ref=NS + ".IdList"),
              F("body_types_list", 7, fx.MESSAGE, ref=NS + ".BodyTypesList"),
              F("part_shifts", 12, fx.MESSAGE, ref=NS + ".ColorShiftList"),
              F("object_ids", 14, fx.MESSAGE, ref=NS + ".ObjectIdsList"),
              F("layer_ids", 15, fx.MESSAGE, ref=NS + ".LayerIdsList")),
            P("OutfitList", F("outfits", 1, fx.MESSAGE, fx.REP, NS + ".OutfitData")),
            P("GeneticData", F("sculpts_and_mods_attr", 1, BYTES), F("physique", 2, fx.STRING),
              F("voice_pitch", 3, FLOAT), F("voice_actor", 4, fx.UINT32)),
            P("Occult", F("occult_types", 1, fx.UINT32)),
            P("Tracker", F("occult_sim_infos", 3, fx.MESSAGE, fx.REP, NS + ".Occult")),
            P("Attributes", F("occult_tracker", 1, fx.MESSAGE, ref=NS + ".Tracker")),
            P("PeltLayer", F("layer_id", 1, fx.UINT64), F("color", 2, fx.UINT32)),
            P("PeltLayers", F("layers", 1, fx.MESSAGE, fx.REP, NS + ".PeltLayer")),
            P("SimData", F("sim_id", 1, fx.FIXED64), F("first_name", 5, fx.STRING), F("last_name", 6, fx.STRING),
              F("gender", 7, fx.UINT32), F("age", 8, fx.UINT32), F("voice_pitch", 9, FLOAT),
              F("skin_tone", 10, fx.UINT64), F("voice_actor", 11, fx.UINT32), F("physique", 12, fx.STRING),
              F("facial_attr", 18, BYTES), F("outfits", 21, fx.MESSAGE, ref=NS + ".OutfitList"),
              F("genetic_data", 28, fx.MESSAGE, ref=NS + ".GeneticData"),
              F("attributes", 30, fx.MESSAGE, ref=NS + ".Attributes"), F("first_name_key", 55, fx.UINT32),
              F("last_name_key", 56, fx.UINT32), F("extended_species", 60, fx.UINT32),
              F("pelt_layers", 61, fx.MESSAGE, ref=NS + ".PeltLayers"),
              F("skin_tone_val_shift", 67, FLOAT), F("household_id", 4, fx.FIXED64))]),
        fx.proto_file("N.proto", NET, [
            P("AccountFamilyData", F("familyid", 2, fx.UINT64), F("familyname", 3, fx.STRING),
              F("sim", 6, fx.MESSAGE, fx.REP, NS + ".SimData")),
            P("FamilyData", F("family_account", 1, fx.MESSAGE, ref=NET + ".AccountFamilyData")),
            P("SimCard", F("first_name", 3, fx.STRING), F("last_name", 4, fx.STRING), F("id", 5, fx.UINT64)),
            P("HomeCard", F("sim_data", 2, fx.MESSAGE, fx.REP, NET + ".SimCard")),
            P("Specific", F("hh_metadata", 2, fx.MESSAGE, ref=NET + ".HomeCard")),
            P("TrayMetadata", F("id", 1, fx.UINT64), F("name", 4, fx.STRING), F("item_timestamp", 11, fx.UINT64),
              F("metadata", 10, fx.MESSAGE, ref=NET + ".Specific"))])]


def real(num, value):
    return fx.varint(num << 3 | 5) + struct.pack("<f", value)


def face(first):
    mods = b"".join(fx.f_bytes(2, fx.f_int(1, k) + real(2, v)) for k, v in ((10, first), (11, 0.25)))
    return fx.f_bytes(1, fx.varint(501) + fx.varint(502)) + mods + fx.f_bytes(3, fx.f_int(1, 20) + real(2, 1.0))


def outfit(category, kinds=(2, 6)):
    return (fx.f_int(2, category) + fx.f_bytes(5, fx.f_bytes(1, struct.pack("<2Q", 0x111, 0x222)))
            + fx.f_bytes(7, fx.f_bytes(1, b"".join(map(fx.varint, kinds))))
            + fx.f_bytes(12, fx.f_bytes(1, fx.varint(sim.NO_SHIFT) * 2)))


def person(ident, name, extra=b""):
    genes = fx.f_bytes(1, face(0.75)) + fx.f_bytes(2, PHYSIQUE) + real(3, 0.5)
    return (fx.f_fixed64(1, ident) + fx.f_bytes(5, name) + fx.f_bytes(6, "Ñu") + fx.f_int(7, 8192) + fx.f_int(8, 16)
            + real(9, 0.5) + fx.f_int(10, 0x77D6) + fx.f_bytes(12, PHYSIQUE) + fx.f_bytes(18, face(0.5))
            + fx.f_bytes(21, fx.f_bytes(1, outfit(0)) + fx.f_bytes(1, outfit(5))) + fx.f_bytes(28, genes) + extra
            + fx.f_int(55, 99) + fx.f_int(60, 1))


PELT = fx.f_bytes(61, fx.f_bytes(1, fx.f_int(1, 0x77) + fx.f_int(2, 0xFF102030)))


class SimHome(Base):
    def setUp(self):
        super().setUp()
        python = self.path("game", "Game", "Bin", "Python")
        os.makedirs(python)
        os.makedirs(self.path("Sims", "Mods"))
        fx.write_generated(os.path.join(python, "generated.zip"), descriptors())
        self.schema = Schema.from_descriptors(descriptors())
        self.write("cfg.json", {"game_folder": self.path("game"), "mods_folder": self.path("Sims", "Mods")})
        witch = person(WITCH, "Bea", fx.f_bytes(30, fx.f_bytes(1, fx.f_bytes(3, fx.f_int(1, 1)))) + PELT)
        body = fx.f_bytes(1, fx.f_int(2, HOME) + fx.f_bytes(3, "Vieja") + fx.f_bytes(6, person(SIM, "Ana"))
                          + fx.f_bytes(6, witch))
        cards = b"".join(fx.f_bytes(2, fx.f_bytes(3, n) + fx.f_bytes(4, "Ñu") + fx.f_int(5, i))
                         for n, i in (("Ana", SIM), ("Bea", WITCH)))
        meta = (fx.f_int(1, HOME) + fx.f_bytes(4, "Vieja") + fx.f_bytes(10, fx.f_bytes(2, cards)) + fx.f_int(11, 5))
        self.write(f"Sims/Tray/0x00000000!0x{HOME:016x}.householdbinary",
                   struct.pack("<II", 1, len(body)) + body + b"\1\0\0\0\0")
        self.write(f"Sims/Tray/0x00000001!0x{HOME:016x}.trayitem", struct.pack("<II", 0, len(meta)) + meta)
        self.home = f"0x{HOME:X}"

    def get(self, home=None):
        return self.ok("sim", "get", home or self.home)["sims"]

    def create(self, doc, *extra):
        return self.ok("sim", "create", self.home, "--name", "Nueva", "--doc", json.dumps(doc), *extra)

    def raw(self, ident):
        return tray.Household(self.path("Sims", "Tray"), int(ident, 16), self.schema)


class SimCli(SimHome):
    def test_get(self):
        ana = self.get()[0]
        self.assertEqual((ana["first_name"], ana["age"], ana["gender"], ana["species"]),
                         ("Ana", "young_adult", "female", "human"))
        self.assertEqual(ana["physique"], [0.1, 0.0, 0.57])
        self.assertEqual(ana["face"], {"sculpts": [f"0x{501:016X}", f"0x{502:016X}"],
                                       "modifiers": {f"0x{10:016X}": 0.5, f"0x{11:016X}": 0.25}})
        self.assertEqual(ana["outfits"][1], {"index": 1, "category": 5, "parts": [
            {"id": f"0x{0x111:016X}", "body_type": 2}, {"id": f"0x{0x222:016X}", "body_type": 6}]})
        self.assertEqual(len(self.ok("sim", "get", self.home, "--sim", f"0x{WITCH:X}")["sims"]), 1)
        self.err("ITEM_NOT_FOUND", "sim", "get", self.home, "--sim", "0x5")
        out = self.path("ana.json")
        self.ok("sim", "get", self.home, "--out", out)
        self.err("EXISTS", "sim", "get", self.home, "--out", out)
        res = self.ok("sim", "create", self.home, "--name", "Igual", "--doc", "@" + out)
        self.assertEqual(list(res["changes"].values()), [[], []])
        strip = [{k: v for k, v in s.items() if k != "id"} for s in self.get(res["id"])]
        self.assertEqual(strip, [{k: v for k, v in s.items() if k != "id"} for s in self.get()])

    def test_create(self):
        before = self.get()
        doc = {"id": f"0x{SIM:X}", "first_name": "Eva", "skin_tone": "0x99", "skin_tone_shift": 0.2,
               "voice": {"actor": 7, "pitch": -0.5}, "physique": [1, 0, 0.57],
               "face": {"sculpts": ["0x1F6", "0x300"], "modifiers": {"0xA": 0.9, "0xB": None, "ymheadBrows_Up": 0.4}},
               "body": {"modifiers": {"0x14": 0}},
               "outfits": [{"index": 1, "parts": [{"id": "0x333", "body_type": 2, "color_shift": 5}]}]}
        self.assertFalse(self.create(doc, "--dry-run")["written"])
        res = self.create(doc)
        eva, bea = self.get(res["id"])
        brow = f"0x{fnv64('ymheadBrows_Up'):016X}"
        self.assertEqual((eva["first_name"], eva["last_name"], bea["first_name"]), ("Eva", "Ñu", "Bea"))
        self.assertEqual((eva["skin_tone"], eva["skin_tone_shift"]), (f"0x{0x99:016X}", 0.2))
        self.assertEqual((eva["voice"], eva["physique"]), ({"actor": 7, "pitch": -0.5}, [1.0, 0.0, 0.57]))
        self.assertEqual(eva["face"], {"sculpts": [f"0x{502:016X}", f"0x{0x300:016X}"],
                                       "modifiers": {f"0x{10:016X}": 0.9, brow: 0.4}})
        self.assertEqual(eva["body"]["modifiers"], {f"0x{20:016X}": 0.0})
        self.assertEqual(eva["outfits"][0], before[0]["outfits"][0])
        self.assertEqual(eva["outfits"][1]["parts"],
                         [{"id": f"0x{0x333:016X}", "body_type": 2, "color_shift": f"0x{5:016X}"}])
        self.assertEqual(self.get(), before)
        home = self.raw(res["id"])
        raw = home.family.get("sim")[0]
        self.assertEqual(raw.get("first_name_key"), 0)
        # genetics inherits the changes; the voice too, because it matched
        genes = raw.get("genetic_data")
        blob = self.schema.decode(sim.BLOB, genes.get("sculpts_and_mods_attr"))
        self.assertEqual([m.get("key") for m in blob.get("face_modifiers")], [10, fnv64("ymheadBrows_Up")])
        self.assertEqual((genes.get("physique"), genes.get("voice_pitch")), ("1.000,0.000,0.570,", -0.5))
        self.assertEqual([s["first_name"] for s in home.summary()["sims"]], ["Eva", "Bea"])
        name = f"0x00000001!{res['id'].lower()}.trayitem"
        with open(self.path("Sims", "Tray", name), "rb") as f:
            card = self.schema.decode(tray.METADATA, f.read()[8:])
        self.assertEqual([r.get("first_name") for r in card.get("metadata").get("hh_metadata").get("sim_data")],
                         ["Eva", "Bea"])

    def test_pelt(self):
        ana, bea = self.get()
        self.assertNotIn("pelt", ana)
        self.assertEqual(bea["pelt"], [{"id": f"0x{0x77:016X}", "color": "#FF102030"}])
        doc = {"id": f"0x{WITCH:X}", "first_name": "Bruja", "pelt": bea["pelt"]}
        self.assertEqual(self.get(self.create(doc)["id"])[1]["pelt"], bea["pelt"])
        self.err("BAD_VALUE", "sim", "create", self.home, "--name", "x", "--doc", json.dumps({**doc, "pelt": []}))

    def test_occult_forms(self):
        ident = f"0x{WITCH:X}"
        res = self.create({"id": ident, "first_name": "Bruja", "voice": {"pitch": 0}})
        self.assertEqual(self.get(res["id"])[1]["first_name"], "Bruja")
        self.err("UNSUPPORTED", "sim", "create", self.home, "--name", "x",
                 "--doc", json.dumps({"id": ident, "physique": [1, 1, 1]}))

    def test_bad_documents(self):
        ok = {"id": f"0x{SIM:X}"}
        part = {"id": "0x1", "body_type": 2}
        for bad in ({}, {**ok, "nada": 1}, {**ok, "age": "elder"}, {**ok, "first_name": 3}, {**ok, "physique": [1]},
                    {**ok, "physique": [2, 0, 0]}, {**ok, "skin_tone": -1}, {**ok, "face": []},
                    {**ok, "face": {"modifiers": {"0xA": 1.5}}}, {**ok, "face": {"modifiers": {"0xA": True}}},
                    {**ok, "face": {"modifiers": {"0xA": 1, "0x0A": 1}}}, {**ok, "face": {"sculpts": ["0x1", 1]}},
                    {**ok, "outfits": [{"index": 9}]}, {**ok, "outfits": [{"parts": []}]},
                    {**ok, "outfits": [{"index": 0, "parts": [part, part]}]},
                    {**ok, "outfits": [{"index": 0, "parts": [{"id": "0x1"}]}]}, {"sims": [ok, ok]}, {"sims": 3}):
            with self.subTest(bad=bad):
                self.err("BAD_VALUE", "sim", "create", self.home, "--name", "x", "--doc", json.dumps(bad))
        self.err("ITEM_NOT_FOUND", "sim", "create", self.home, "--name", "x", "--doc", '{"id": "0x5"}')
        self.assertEqual(len(os.listdir(self.path("Sims", "Tray"))), 2)
