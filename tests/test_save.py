import json
import unittest

from s4aimod.core.dbpf import Key, Package
from s4aimod.core.errors import S4Error
from s4aimod.game import protobuf, save

import save_fixtures as fx
from helpers import Base

SECRETS = ("secreto@example.com", "persona")


def hexid(v):
    return f"0x{v:016X}"


ZONE_A = {"id": hexid(fx.ZONE_A), "name": "Casa"}
HOUSE = {"id": hexid(fx.HOUSE), "name": "Ñandú"}


class SaveTests(Base):
    def setUp(self):
        super().setUp()
        self.schema = protobuf.Schema.from_descriptors(fx.descriptors())

    def open(self, main=None, schema=None, name="s.save"):
        s = save.Save.open(fx.write_save(self.path(name), main), schema or self.schema)
        self.addCleanup(s.close)
        return s

    def assert_error(self, code, fn, *args):
        with self.assertRaises(S4Error) as c:
            fn(*args)
        self.assertEqual(c.exception.code, code, c.exception.message)

    def test_summary(self):
        self.assertEqual(self.open().summary(), {
            "slot_name": "Mi partida", "slot_id": hexid(7), "timestamp": 1000, "client_version": "1.2.3",
            "guid": 123, "active_household": HOUSE, "last_zone": ZONE_A,
            "counts": {"neighborhoods": 1, "households": 1, "sims": 2, "zones": 2}})

    def test_summary_empty_save(self):
        r = self.open(fx.f_int(1, 5)).summary()
        self.assertEqual((r["slot_name"], r["client_version"], r["active_household"], r["last_zone"]),
                         (None, None, None, None))
        self.assertEqual(r["counts"], {"neighborhoods": 0, "households": 0, "sims": 0, "zones": 0})

    def test_sims(self):
        self.assertEqual(self.open().sims(), [
            {"id": hexid(fx.SIM_A), "first_name": "Ana", "last_name": "Ñandú", "first_name_key": None,
             "last_name_key": None, "household": HOUSE, "zone": ZONE_A, "gender": "female", "age": "youngadult",
             "species": "human"},
            {"id": hexid(fx.SIM_B), "first_name": None, "last_name": None, "first_name_key": "0x0000BEEF",
             "last_name_key": None, "household": HOUSE, "zone": None, "gender": "male", "age": "infant",
             "species": "smalldog"}])

    def test_unknown_values_and_missing_names(self):
        sim = fx.f_fixed64(1, 5) + fx.f_fixed64(2, 0x99) + fx.f_fixed64(4, 0x88) + fx.f_int(7, 3) + fx.f_int(8, 1024)
        s = self.open(fx.f_bytes(6, sim))
        row = s.sims()[0]
        self.assertEqual(row["household"], {"id": hexid(0x88), "name": None})
        self.assertEqual(row["zone"], {"id": hexid(0x99), "name": None})
        self.assertEqual((row["gender"], row["age"], row["species"]), (3, 1024, None))

    def test_households(self):
        self.assertEqual(self.open().households(), [
            {"id": hexid(fx.HOUSE), "name": "Ñandú", "money": 20000, "home_zone": ZONE_A, "sims": 2,
             "is_player": True, "hidden": False}])

    def test_zones(self):
        hood = {"id": hexid(fx.HOOD), "name": "Willow Creek"}
        self.assertEqual(self.open().zones(), [
            {"id": hexid(fx.ZONE_A), "name": "Casa", "household": HOUSE, "neighborhood": hood, "world_id": 11,
             "lot_id": 22, "bedrooms": 3, "bathrooms": 2, "has_objects": True},
            {"id": hexid(fx.ZONE_B), "name": "Parque", "household": None, "neighborhood": hood, "world_id": None,
             "lot_id": None, "bedrooms": None, "bathrooms": None, "has_objects": False}])

    def test_neighborhoods(self):
        self.assertEqual(self.open().neighborhoods(), [
            {"id": hexid(fx.HOOD), "name": "Willow Creek", "region_id": hexid(5), "zones": 2}])

    def test_objects(self):
        rows = self.open().objects(fx.ZONE_A)
        self.assertEqual(rows[0], {
            "id": hexid(0x11), "guid": hexid(1001), "type": None, "cost": 50, "level": -1,
            "position": {"x": 1.5, "y": 0.0, "z": 2.5}, "parent_id": None, "owner_id": None, "inside": None})
        self.assertEqual([(r["id"], r["inside"]) for r in rows],
                         [(hexid(0x11), None), (hexid(0x22), None), (hexid(0x33), hexid(0x22))])
        self.assertIsNone(rows[1]["position"])

    def test_nested_inventory_order(self):
        def obj(ident, *inside):
            inv = fx.f_bytes(31, b"".join(fx.f_bytes(1, o) for o in inside)) if inside else b""
            return fx.f_fixed64(1, ident) + inv

        tree = [obj(1, obj(2, obj(3)), obj(4)), obj(5)]
        zone = fx.f_bytes(3, b"".join(fx.f_bytes(1, o) for o in tree)) + fx.f_bytes(3, fx.f_bytes(1, obj(6)))
        p = Package()
        p.put(Key(fx.SAVE_TYPE, 0, 1), fx.save_game())
        p.put(Key(fx.ZONE_TYPE, 0, fx.ZONE_A), zone)
        p.save(self.path("n.save"))
        with save.Save.open(self.path("n.save"), self.schema) as s:
            rows = s.objects(fx.ZONE_A)
        self.assertEqual([(int(r["id"], 16), r["inside"] and int(r["inside"], 16)) for r in rows],
                         [(1, None), (2, 1), (3, 2), (4, 1), (5, None), (6, None)])

    def test_zone_without_objects_and_unknown_ids(self):
        s = self.open()
        self.assertEqual(s.objects(fx.ZONE_B), [])
        self.assert_error("ITEM_NOT_FOUND", s.objects, 0x1234)
        for kind in save.KINDS:
            self.assert_error("ITEM_NOT_FOUND", s.message, kind, 0x1234)

    def test_message(self):
        s = self.open()
        self.assertEqual(s.message("sim", fx.SIM_A).get("first_name"), "Ana")
        self.assertEqual(s.message("household", fx.HOUSE).get("money"), 20000)
        self.assertEqual(s.message("zone", fx.ZONE_B).get("name"), "Parque")
        self.assertEqual(s.message("neighborhood", fx.HOOD).get("name"), "Willow Creek")
        self.assert_error("USAGE", s.message, "account", 99)

    def test_account_never_leaves(self):
        s = self.open()
        out = [s.summary(), s.sims(), s.households(), s.zones(), s.neighborhoods(), s.objects(fx.ZONE_A)]
        out += [s.message(k, i).to_dict() for k, i in (("sim", fx.SIM_A), ("household", fx.HOUSE),
                                                        ("zone", fx.ZONE_A), ("neighborhood", fx.HOOD))]
        text = json.dumps(out, ensure_ascii=False)
        for secret in SECRETS:
            self.assertNotIn(secret, text)
        # root is the message as is: whoever uses it (the CLI, to hide repeated values) does see the account
        self.assertEqual(s.root.get("account").get("persona_name"), "persona")

    def test_account_pairs_of_a_neighborhood(self):
        """Each game neighborhood stores the households with the name of their owner's account."""
        common, main = fx.descriptors()
        extra = fx.proto_file("Pair.proto", fx.NS, [
            fx.message("Pair", fx.field("nucleus_id", 1, fx.FIXED64), fx.field("persona_name", 2, fx.STRING)),
            fx.message("NeighborhoodData", fx.field("neighborhood_id", 1, fx.FIXED64),
                       fx.field("households", 7, fx.MESSAGE, fx.REP, fx.NS + ".Pair"))])
        schema = protobuf.Schema.from_descriptors([common, main, extra])
        hood = fx.f_fixed64(1, fx.HOOD) + fx.f_bytes(7, fx.f_fixed64(1, 9) + fx.f_bytes(2, "persona"))
        m = self.open(fx.f_bytes(4, hood), schema).message("neighborhood", fx.HOOD)
        self.assertNotIn("persona", json.dumps(m.to_dict()))
        self.assertIsNone(m.get("households")[0].get("persona_name"))

    def test_creator_name_is_the_account_name(self):
        common, main = fx.descriptors()
        extra = fx.proto_file("Creator.proto", fx.NS, [
            fx.message("HouseholdData", fx.field("household_id", 2, fx.FIXED64),
                       fx.field("creator_name", 21, fx.STRING))])
        house = fx.f_fixed64(2, fx.HOUSE) + fx.f_bytes(21, "persona")
        s = self.open(fx.f_bytes(5, house), protobuf.Schema.from_descriptors([common, main, extra]))
        self.assertEqual(s.message("household", fx.HOUSE).to_dict(), {"household_id": hexid(fx.HOUSE)})

    def test_schema_missing_fields(self):
        """Another game version: what is not in the schemas comes out as None."""
        p = fx.NS + "."
        old = fx.proto_file("Old.proto", fx.NS, [
            fx.message("SimData", fx.field("sim_id", 1, fx.FIXED64), fx.field("first_name", 5, fx.STRING)),
            fx.message("HouseholdData", fx.field("household_id", 2, fx.FIXED64)),
            fx.message("ZoneData", fx.field("zone_id", 1, fx.FIXED64)),
            fx.message("ObjectData", fx.field("object_id", 1, fx.FIXED64)),
            fx.message("ObjectList", fx.field("objects", 1, fx.MESSAGE, fx.REP, p + "ObjectData")),
            fx.message("ZoneObjectData", fx.field("objects", 3, fx.MESSAGE, fx.REP, p + "ObjectList")),
            fx.message("SaveGameData", fx.field("households", 5, fx.MESSAGE, fx.REP, p + "HouseholdData"),
                       fx.field("sims", 6, fx.MESSAGE, fx.REP, p + "SimData"),
                       fx.field("zones", 7, fx.MESSAGE, fx.REP, p + "ZoneData"))])
        s = self.open(schema=protobuf.Schema.from_descriptors([old]))
        r = s.summary()
        self.assertEqual((r["slot_name"], r["guid"], r["active_household"]), (None, None, None))
        self.assertEqual(r["counts"], {"neighborhoods": 0, "households": 1, "sims": 2, "zones": 2})
        sim = s.sims()[0]
        self.assertEqual((sim["first_name"], sim["household"], sim["age"]), ("Ana", None, None))
        house = s.households()[0]
        self.assertEqual((house["name"], house["money"], house["sims"], house["is_player"]), (None, None, 0, None))
        self.assertEqual((s.zones()[0]["name"], s.zones()[0]["has_objects"]), (None, True))
        self.assertEqual(s.neighborhoods(), [])
        obj = s.objects(fx.ZONE_A)[0]
        self.assertEqual((obj["id"], obj["guid"], obj["position"]), (hexid(0x11), None, None))

    def test_no_main_resource(self):
        p = Package()
        p.put(Key(fx.ZONE_TYPE, 0, fx.ZONE_A), fx.zone_objects())
        p.save(self.path("x.save"))
        self.assert_error("BAD_FORMAT", save.Save.open, self.path("x.save"), self.schema)

    def test_corrupt(self):
        self.assert_error("BAD_FORMAT", save.Save.open, self.write("a.save", b"no es un paquete" * 10), self.schema)
        self.assert_error("BAD_FORMAT", save.Save.open, fx.write_save(self.path("b.save"), b"\x0a\xff"), self.schema)
        self.assert_error("FILE_NOT_FOUND", save.Save.open, self.path("no.save"), self.schema)
        s = self.open(fx.f_bytes(6, b"\x0a\xff"))     # damage inside a sim: appears when reading it
        self.assert_error("BAD_FORMAT", s.sims)


if __name__ == "__main__":
    unittest.main()
