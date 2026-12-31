"""Protobuf editing and copy of Tray households, with synthetic data."""

import os
import struct

import save_fixtures as fx
from helpers import Base
from s4aimod.core.errors import S4Error
from s4aimod.game import tray
from s4aimod.game.protobuf import Editor, Schema

F, P, NET = fx.field, fx.message, "EA.Sims4.Network"
HOME, SIM_A, SIM_B, OTHER = 0x00C610D33B7A0011, 0x02C610D33B7A0012, 0x02C610D33B7A0013, 0x0BAD000000000001
NOW = 1_780_000_000


def descriptors():
    sim = P("SimData", F("sim_id", 1, fx.FIXED64), F("first_name", 5, fx.STRING), F("last_name", 6, fx.STRING),
            F("significant_other", 15, fx.FIXED64), F("friends", 16, fx.FIXED64, fx.REP),
            F("known", 17, fx.UINT64, fx.REP))
    return [
        fx.proto_file("S.proto", fx.NS, [sim]),
        fx.proto_file("N.proto", NET, [
            P("AccountFamilyData", F("familyid", 2, fx.UINT64), F("familyname", 3, fx.STRING),
              F("money", 4, fx.UINT64), F("sim", 6, fx.MESSAGE, fx.REP, fx.NS + ".SimData")),
            P("FamilyData", F("family_account", 1, fx.MESSAGE, ref=NET + ".AccountFamilyData"),
              F("lastplayed_simid", 3, fx.UINT64)),
            P("TrayMetadata", F("id", 1, fx.UINT64), F("name", 4, fx.STRING), F("creator_name", 7, fx.STRING),
              F("item_timestamp", 11, fx.UINT64), F("ids", 12, fx.UINT64, fx.REP))])]


def family():
    a = (fx.f_fixed64(1, SIM_A) + fx.f_bytes(5, "Ana") + fx.f_bytes(6, "Ñu") + fx.f_fixed64(15, SIM_B)
         + fx.f_bytes(16, struct.pack("<2Q", SIM_B, OTHER)) + fx.f_bytes(17, fx.varint(SIM_B) + fx.varint(5))
         + fx.f_bytes(900, b"desconocido"))
    b = fx.f_fixed64(1, SIM_B) + fx.f_bytes(5, "Bea") + fx.f_fixed64(16, SIM_A)
    home = fx.f_int(2, HOME) + fx.f_bytes(3, "Vieja") + fx.f_int(4, 20000) + fx.f_bytes(6, a) + fx.f_bytes(6, b)
    return fx.f_bytes(1, home) + fx.f_int(3, SIM_A)


def card():
    return fx.f_int(1, HOME) + fx.f_bytes(4, "Vieja") + fx.f_bytes(7, "persona") + fx.f_int(11, 5) + fx.f_int(12, SIM_A)


def picture(jpeg=b"\xff\xd8\xff\xe0 imagen \xff\xd9"):
    return struct.pack("<I", len(jpeg)) + bytes(20) + bytes(b ^ tray.IMAGE_KEY[i % 8] for i, b in enumerate(jpeg))


class EditorTest(Base):
    def setUp(self):
        super().setUp()
        self.schema = Schema.from_descriptors(descriptors())

    def edit(self):
        return Editor(self.schema, tray.HOUSEHOLD, family())

    def test_unchanged_is_byte_exact(self):
        e = self.edit()
        self.assertEqual(e.encode(), family())
        self.assertEqual(e.replace_ids({123456789: 1}), 0)      # goes through everything without changing anything
        self.assertEqual(e.encode(), family())

    def test_set(self):
        e = self.edit()
        home = e.children("family_account")[0]
        home.set("familyname", "Un nombre más largo " * 10)
        home.children("sim")[1].set("last_name", "Añadido")
        home.set("money", 3)
        out = self.schema.decode(tray.HOUSEHOLD, e.encode()).get("family_account")
        self.assertEqual(out.get("familyname"), "Un nombre más largo " * 10)
        self.assertEqual((out.get("money"), out.get("sim")[1].get("last_name")), (3, "Añadido"))
        self.assertIn(b"desconocido", e.encode())
        for name in ("sim", "nada"):
            with self.assertRaises(S4Error) as c:
                home.set(name, 1)
            self.assertEqual(c.exception.code, "UNSUPPORTED")

    def test_replace_ids_reaches_packed_lists(self):
        e = self.edit()
        self.assertEqual(e.replace_ids({SIM_B: 77}), 4)
        sims = self.schema.decode(tray.HOUSEHOLD, e.encode()).get("family_account").get("sim")
        self.assertEqual((sims[0].get("friends"), sims[0].get("known")), ([77, OTHER], [77, 5]))
        self.assertEqual((sims[0].get("significant_other"), sims[1].get("sim_id")), (77, 77))

    def test_add_a_copy_of_a_message(self):
        e = self.edit()
        home = e.children("family_account")[0]
        first, second = home.children("sim")
        copy = home.add("sim", first.encode())
        home.remove(second)
        copy.set("first_name", "Eva")
        sims = self.schema.decode(tray.HOUSEHOLD, e.encode()).get("family_account").get("sim")
        self.assertEqual([s.get("first_name") for s in sims], ["Ana", "Eva"])
        self.assertIn(b"desconocido", copy.encode())


class TrayCli(Base):
    def setUp(self):
        super().setUp()
        python = self.path("game", "Game", "Bin", "Python")
        os.makedirs(python)
        os.makedirs(self.path("Sims", "Mods"))
        fx.write_generated(os.path.join(python, "generated.zip"), descriptors())
        self.folder = self.path("Sims", "Tray")
        self.write("cfg.json", {"game_folder": self.path("game"), "mods_folder": self.path("Sims", "Mods")})
        body, meta = family(), card()
        for name, data in {
                f"0x00000000!0x{HOME:016x}.householdbinary": struct.pack("<II", 1, len(body)) + body + b"\1\0\0\0\0",
                f"0x00000001!0x{HOME:016x}.trayitem": struct.pack("<II", 0, len(meta)) + meta,
                f"0xf3dc7a02!0x{HOME:016x}.hhi": picture(), f"0xf3dc7a03!0x{HOME:016x}.hhi": picture(),
                f"0x00000013!0x{SIM_A:016x}.sgi": picture(), "0x00000002!0x0000000000000009.trayitem": b"solar"}.items():
            self.write("Sims/Tray/" + name, data)
        self.before = self.snapshot()

    def snapshot(self):
        out = {}
        for n in os.listdir(self.folder):
            with open(os.path.join(self.folder, n), "rb") as f:
                out[n] = f.read()
        return out

    def test_list(self):
        res = self.ok("tray", "list")
        self.assertEqual([(r["name"], [s["first_name"] for s in r["sims"]]) for r in res["items"]],
                         [("Vieja", ["Ana", "Bea"])])
        self.assertEqual(self.ok("tray", "list", "--name", "bea")["total"], 1)
        self.assertEqual(self.ok("tray", "list", "--name", "zzz")["total"], 0)

    def test_copy(self):
        dry = self.ok("tray", "copy", f"0x{HOME:X}", "--name", "Nueva", "--dry-run")
        self.assertFalse(dry["written"])
        self.assertEqual(self.snapshot(), self.before)
        res = self.ok("tray", "copy", f"0x{HOME:X}", "--name", "Nueva")
        after = self.snapshot()
        self.assertEqual({k: after[k] for k in self.before}, self.before)
        new = {k: v for k, v in after.items() if k not in self.before}
        self.assertEqual(sorted(new), sorted(f["file"] for f in res["files"]))
        self.assertEqual(sorted(n.rsplit(".", 1)[1] for n in new), ["hhi", "hhi", "householdbinary", "sgi", "trayitem"])
        for ident in (HOME, SIM_A, SIM_B):
            for data in new.values():
                self.assertNotIn(struct.pack("<Q", ident), data)
                self.assertNotIn(fx.varint(ident), data)
        rows = {r["name"]: r for r in self.ok("tray", "list")["items"]}
        self.assertEqual(rows["Nueva"]["id"], res["id"])
        self.assertIn(f"0x00000013!{rows['Nueva']['sims'][0]['id'].lower()}.sgi", new)
        # two copies in a row do not share an ID even if they fall in the same second
        self.assertNotEqual(self.ok("tray", "copy", f"0x{HOME:X}", "--name", "Otra")["id"], res["id"])

    def test_new_ids(self):
        schema = Schema.from_descriptors(descriptors())
        new, out, _ = tray.Household(self.folder, HOME, schema).copy("N", now=NOW)
        stamp = NOW + 62135596800
        self.assertEqual((new >> 48, new >> 16 & 0xFFFFFFFF), (0x00C6, stamp - 63536414906))
        meta = schema.decode(tray.METADATA, list(out.values())[-1][8:])
        self.assertEqual((meta.get("item_timestamp"), meta.get("id"), meta.get("name")), (stamp, new, "N"))
        self.assertEqual(meta.get("ids"), [new + 1 | 0x02C6 << 48])

    def test_errors(self):
        self.err("ITEM_NOT_FOUND", "tray", "copy", "0x5", "--name", "x")
        self.err("UNSUPPORTED", "tray", "copy", "0x9", "--name", "x")
        self.err("BAD_VALUE", "tray", "copy", f"0x{HOME:X}", "--name", " ")
        self.err("FILE_NOT_FOUND", "tray", "list", "--folder", self.path("nada"))
        self.write(f"Sims/Tray/0x00000000!0x{HOME:016x}.householdbinary", b"roto")
        self.err("BAD_FORMAT", "tray", "copy", f"0x{HOME:X}", "--name", "x")
        self.assertEqual(self.ok("tray", "list")["total"], 0)

    def test_image(self):
        self.assertEqual(tray.image(picture()), b"\xff\xd8\xff\xe0 imagen \xff\xd9")
        for bad in (b"", picture()[:-1], bytes(24)):
            with self.assertRaises(S4Error):
                tray.image(bad)
