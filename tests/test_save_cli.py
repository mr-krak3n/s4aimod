"""CLI `save`: reading synthetic save games."""

import json
import os
import unittest

import save_fixtures as fx
from helpers import Base
from s4aimod.core import types
from s4aimod.core.dbpf import Key, Package
from s4aimod.game.index import Index
from s4aimod.game.savenames import add_names
from s4aimod.res import namemap

SIM_A, SIM_B = f"0x{fx.SIM_A:016X}", f"0x{fx.SIM_B:016X}"
HOUSE, HOOD = f"0x{fx.HOUSE:016X}", f"0x{fx.HOOD:016X}"
ZONE_A, ZONE_B = f"0x{fx.ZONE_A:016X}", f"0x{fx.ZONE_B:016X}"


class SaveCli(Base):
    def setUp(self):
        super().setUp()
        self.game, self.saves = self.path("game"), self.path("Sims", "saves")
        python = os.path.join(self.game, "Game", "Bin", "Python")
        os.makedirs(python)
        os.makedirs(self.saves)
        os.makedirs(self.path("Sims", "Mods"))
        self.zip = fx.write_generated(os.path.join(python, "generated.zip"))
        self.file = fx.write_save(os.path.join(self.saves, "Slot_00000001.save"))
        self.configure()

    def configure(self, **values):
        base = {"game_folder": self.game, "mods_folder": self.path("Sims", "Mods")}
        base.update(values)
        self.write("cfg.json", {k: v for k, v in base.items() if v is not None})

    def names(self, *argv, key="name"):
        return [r[key] for r in self.ok(*argv)["items"]]

    def test_list(self):
        old = fx.write_save(os.path.join(self.saves, "Slot_00000002.save"))
        os.utime(old, (1000, 1000))
        self.write("Sims/saves/Slot_00000001.save.ver0", b"x")
        self.write("Sims/saves/roto.save", b"no es una partida")
        os.utime(os.path.join(self.saves, "roto.save"), (2000, 2000))
        res = self.ok("save", "list")
        self.assertEqual([r["file"] for r in res["items"]], ["Slot_00000001.save", "roto.save", "Slot_00000002.save"])
        self.assertEqual(res["items"][2]["modified"], "1970-01-01T00:16:40Z")
        self.assertEqual(res["items"][0]["size"], os.path.getsize(self.file))
        page = self.ok("save", "list", "--limit", 1, "--offset", 1)
        self.assertEqual((page["total"], page["next_offset"], page["items"][0]["file"]), (3, 2, "roto.save"))
        self.configure(mods_folder=None, game_folder=None)
        self.assertEqual(self.ok("save", "list", "--folder", self.saves)["total"], 3)
        self.err("FILE_NOT_FOUND", "save", "list", "--folder", self.path("nada"))
        self.err("TOOL_MISSING", "save", "list")

    def test_save_argument(self):
        for value in (self.file, "Slot_00000001", "Slot_00000001.save"):
            self.assertEqual(self.ok("save", "info", value)["path"], self.file)
        self.err("FILE_NOT_FOUND", "save", "info", "Slot_99999999")
        self.err("FILE_NOT_FOUND", "save", "info", self.path("otra", "Slot_00000001.save"))
        self.err("BAD_FORMAT", "save", "info", self.write("roto.save", b"no es una partida"))
        self.configure(mods_folder=None)
        self.assertEqual(self.ok("save", "info", self.file)["slot_name"], "Mi partida")
        self.err("TOOL_MISSING", "save", "info", "Slot_00000001")

    def test_missing_schemas(self):
        self.configure(game_folder=None)
        self.err("TOOL_MISSING", "save", "info", self.file)
        self.configure()
        os.remove(self.zip)
        for argv in (("info",), ("sims",), ("objects",), ("get",)):
            extra = [ZONE_A] if argv[0] == "objects" else ["--sim", SIM_A] if argv[0] == "get" else []
            env = self.err("TOOL_MISSING", "save", argv[0], self.file, *extra)
            self.assertIn("generated.zip", env["error"]["message"])

    def test_info(self):
        res = self.ok("save", "info", "Slot_00000001")
        self.assertEqual(res["size"], os.path.getsize(self.file))
        self.assertEqual(res["active_household"], {"id": HOUSE, "name": "Ñandú"})
        self.assertEqual(res["counts"], {"neighborhoods": 1, "households": 1, "sims": 2, "zones": 2})

    def test_sims(self):
        self.assertEqual(self.names("save", "sims", self.file, key="id"), [SIM_A, SIM_B])
        self.assertEqual(self.names("save", "sims", self.file, "--name", "ana ñan", key="id"), [SIM_A])
        self.assertEqual(self.names("save", "sims", self.file, "--name", "zzz", key="id"), [])
        for wanted in (HOUSE, f"d:{fx.HOUSE}", "ñAND"):
            self.assertEqual(len(self.ok("save", "sims", self.file, "--household", wanted)["items"]), 2, wanted)
        for wanted in ("0x1", "otro"):
            self.assertEqual(self.ok("save", "sims", self.file, "--household", wanted)["total"], 0, wanted)
        self.err("BAD_VALUE", "save", "sims", self.file, "--household", "0xZZ")
        self.err("BAD_VALUE", "save", "sims", self.file, "--household", "d:abc")
        res = self.ok("save", "sims", self.file, "--limit", 1)
        self.assertEqual((res["total"], res["next_offset"], len(res["items"])), (2, 1, 1))
        res = self.ok("save", "sims", self.file, "--offset", 1, "--limit", 0)
        self.assertEqual(([r["id"] for r in res["items"]], res["next_offset"]), ([SIM_B], None))
        self.err("BAD_VALUE", "save", "sims", self.file, "--limit", -1)

    def test_households_zones_neighborhoods(self):
        self.assertEqual(self.names("save", "households", self.file), ["Ñandú"])
        self.assertEqual(self.names("save", "households", self.file, "--player"), ["Ñandú"])
        self.assertEqual(self.names("save", "households", self.file, "--name", "ñan"), ["Ñandú"])
        self.assertEqual(self.names("save", "households", self.file, "--name", "x"), [])
        self.assertEqual(self.names("save", "zones", self.file), ["Casa", "Parque"])
        self.assertEqual(self.names("save", "zones", self.file, "--name", "PAR"), ["Parque"])
        self.assertEqual(self.names("save", "zones", self.file, "--household", HOUSE), ["Casa"])
        self.assertEqual(self.names("save", "zones", self.file, "--household", "ñan"), ["Casa"])
        self.assertEqual(self.ok("save", "zones", self.file, "--limit", 1, "--offset", 1)["items"][0]["id"], ZONE_B)
        self.assertEqual(self.names("save", "neighborhoods", self.file), ["Willow Creek"])
        self.assertEqual(self.ok("save", "neighborhoods", self.file, "--offset", 1)["items"], [])

    def test_objects(self):
        for zone in (ZONE_A, f"{fx.ZONE_A:X}", f"d:{fx.ZONE_A}", "cASA"):
            res = self.ok("save", "objects", self.file, zone)
            self.assertEqual(res["zone"], {"id": ZONE_A, "name": "Casa"}, zone)
            self.assertEqual(res["total"], 3)
        self.assertEqual(self.ok("save", "objects", self.file, "Casa", "--limit", 1, "--offset", 2)["next_offset"],
                         None)
        self.assertEqual(self.ok("save", "objects", self.file, "Parque")["items"], [])
        self.err("ITEM_NOT_FOUND", "save", "objects", self.file, "Cas")
        self.err("ITEM_NOT_FOUND", "save", "objects", self.file, "0x123")
        self.err("BAD_VALUE", "save", "objects", self.file, "0xZZ")

    def index(self):
        """Names for the guid 1001 (an object) and 3003 (only a buff: not what a guid points to)."""
        p = Package()
        p.put(Key(types.OBJD, 0, 1001), b"x")
        p.put(Key(types.NAMEMAP, 0, 1), namemap.encode({f"{1001:016X}": "chair_Blue"}))
        p.put(Key(types.TUNING_IDS["buff"], 0, 3003), b'<I c="C" i="buff" m="m" n="buff_Other" s="3003" />')
        p.put(Key(types.TUNING_IDS["trait"], 0, 40), b'<I c="C" i="trait" m="m" n="trait_Neat" s="40" />')
        folder = self.path("indexed")
        os.makedirs(folder)
        p.save(os.path.join(folder, "a.package"))
        db = self.path("index.sqlite")
        with Index(db) as ix:
            ix.build({"game": folder})
        return db

    def test_names(self):
        self.err("FILE_NOT_FOUND", "save", "objects", self.file, "Casa", "--names", "--db", self.path("nada.sqlite"))
        db = self.index()
        items = self.ok("save", "objects", self.file, "Casa", "--names", "--db", db)["items"]
        guids = [o["guid"] for o in items]
        self.assertEqual([g["name"] for g in guids], ["chair_Blue", None, None])
        plain = [o["guid"] for o in self.ok("save", "objects", self.file, "Casa")["items"]]
        self.assertEqual([g["id"] for g in guids], plain)
        value = self.ok("save", "get", self.file, "--sim", SIM_A, "--names", "--db", db)["value"]
        self.assertEqual(value, self.ok("save", "get", self.file, "--sim", SIM_A)["value"])

    def test_add_names_paths(self):
        with Index(self.index()) as ix:
            named = {"id": 40, "name": "trait_Neat"}
            value = {"attributes": {"trait_tracker": {"trait_ids": [40, 41]}}, "money": 40, "sim_id": SIM_A}
            out = add_names(value, ix, "")
            self.assertEqual(out["attributes"]["trait_tracker"]["trait_ids"], [named, {"id": 41, "name": None}])
            self.assertEqual((out["money"], out["sim_id"]), (40, SIM_A))
            self.assertEqual(value["attributes"]["trait_tracker"]["trait_ids"], [40, 41])      # not modified
            self.assertEqual(add_names(40, ix, "attributes.trait_tracker.trait_ids"), named)
            self.assertEqual(add_names([40, 0], ix, "trait_ids"), [named, 0])
            self.assertEqual(add_names(40, ix, "money"), 40)

    def test_objects_ambiguous_and_hex_name(self):
        extra = fx.f_bytes(7, fx.f_fixed64(1, 5) + fx.f_bytes(2, "CASA"))
        extra += fx.f_bytes(7, fx.f_fixed64(1, 6) + fx.f_bytes(2, "Cafe"))
        other = fx.write_save(self.path("otra.save"), fx.save_game() + extra)
        env = self.err("AMBIGUOUS", "save", "objects", other, "casa")
        self.assertEqual([c["id"] for c in env["error"]["details"]["candidates"]], [ZONE_A, f"0x{5:016X}"])
        self.assertEqual(self.ok("save", "objects", other, "cafe")["zone"]["id"], f"0x{6:016X}")

    def test_get(self):
        for flag, ident in (("--sim", SIM_A), ("--household", HOUSE), ("--zone", ZONE_A), ("--neighborhood", HOOD)):
            res = self.ok("save", "get", self.file, flag, ident)
            self.assertEqual((res["kind"], res["id"]), (flag[2:], ident))
        self.assertEqual(self.ok("save", "get", self.file, "--sim", f"d:{fx.SIM_A}")["value"]["first_name"], "Ana")

        def value(path, *extra, flag="--household", ident=HOUSE):
            return self.ok("save", "get", self.file, flag, ident, "--path", path, *extra)["value"]

        self.assertEqual(value("name"), "Ñandú")
        self.assertEqual(value("home_zone"), ZONE_A)
        self.assertEqual(value("money"), 20000)
        self.assertEqual(value("is_player"), True)
        self.assertEqual(value("sims.ids"), [SIM_A, SIM_B])
        self.assertEqual(value("sims.ids.1"), SIM_B)
        self.assertEqual(value("gameplay_data.billable_household_value"), 321)
        self.assertEqual(value("sims")["ids"], [SIM_A, SIM_B])
        self.assertEqual(value("sim_creation_path", flag="--sim", ident=SIM_A), "SIMCREATION_INIT")
        self.assertEqual(value("spawn_point_ids.0", flag="--zone", ident=ZONE_A), f"0x{1:016X}")
        self.assertEqual(value("facial_attr", flag="--sim", ident=SIM_A), {"bytes": 3, "head": "000102"})

    def test_get_depth(self):
        def value(*extra):
            return self.ok("save", "get", self.file, "--household", HOUSE, *extra)["value"]

        self.assertEqual(value()["sims"]["ids"], [SIM_A, SIM_B])
        self.assertEqual(value("--depth", 0)["sims"], {"message": "EA.Sims4.IdList", "fields": 1})
        self.assertEqual(value("--path", "sims", "--depth", 0)["ids"], [SIM_A, SIM_B])
        self.err("BAD_VALUE", "save", "get", self.file, "--household", HOUSE, "--depth", -1)

    def test_get_errors(self):
        def get(error, *argv):
            self.err(error, "save", "get", self.file, *argv)

        get("USAGE")
        get("USAGE", "--sim", SIM_A, "--zone", ZONE_A)
        get("BAD_VALUE", "--sim", "0xZZ")
        get("BAD_VALUE", "--sim", "Ana")
        get("BAD_VALUE", "--sim", "0x1" + "0" * 16)
        get("ITEM_NOT_FOUND", "--sim", "0x1")
        for path in ("nada", "", "zone_name", "first_name.x", "first_name.0"):
            get("ITEM_NOT_FOUND", "--sim", SIM_A, "--path", path)
        for path in ("sims.ids.2", "sims.ids.-1", "sims.ids.x", "sims.nada"):
            get("ITEM_NOT_FOUND", "--household", HOUSE, "--path", path)

    def test_account_never_shown(self):
        ident, hexed = 0x0A00000000000002, "0x0A00000000000002"
        house = fx.f_fixed64(2, ident) + fx.f_bytes(3, "Persona") + fx.f_bytes(18, "secreto@example.com")
        other = fx.write_save(self.path("cuenta.save"), fx.save_game() + fx.f_bytes(5, house))
        outputs = [self.ok("save", "list"), self.ok("save", "list", "--folder", self.dir)]
        outputs += [self.ok("save", c, self.file) for c in ("info", "sims", "households", "zones", "neighborhoods")]
        outputs.append(self.ok("save", "objects", self.file, ZONE_A))
        for flag, value in (("--sim", SIM_A), ("--sim", SIM_B), ("--household", HOUSE), ("--zone", ZONE_A),
                            ("--neighborhood", HOOD)):
            outputs.append(self.ok("save", "get", self.file, flag, value, "--depth", 10))
        outputs.append(self.ok("save", "get", other, "--household", hexed))
        for path in ("name", "description"):
            res = self.ok("save", "get", other, "--household", hexed, "--path", path)
            self.assertEqual(res["value"], "(oculto)")
            outputs.append(res)
        house = fx.f_fixed64(2, ident) + fx.f_bytes(18, "ajustes: Persona; correo Secreto@example.com.")
        inside = fx.write_save(self.path("dentro.save"), fx.save_game() + fx.f_bytes(5, house))
        res = self.ok("save", "get", inside, "--household", hexed, "--path", "description")
        self.assertEqual(res["value"], "ajustes: (oculto); correo (oculto).")
        self.err("ITEM_NOT_FOUND", "save", "get", self.file, "--household", HOUSE, "--path", "account")
        text = json.dumps(outputs, ensure_ascii=False).lower()
        self.assertNotIn("secreto@", text)
        self.assertNotIn('"persona"', text)


if __name__ == "__main__":
    unittest.main()
