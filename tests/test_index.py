import os
import tempfile
import unittest
import xml.etree.ElementTree as ET

from s4aimod.core import dbpf, types
from s4aimod.core.errors import S4Error
from s4aimod.game.index import COMBINED_TUNING, Index
from s4aimod.res import combined, namemap, stbl

BUFF, TRAIT = types.TUNING_IDS["buff"], types.TUNING_IDS["trait"]
HIGH = 0xF234567890ABCDEF


def xml(s, name, kind="buff", body=""):
    return (f'<?xml version="1.0" encoding="utf-8"?><I c="C" i="{kind}" m="mod.x" n="{name}" s="{s}">'
            f"{body}</I>").encode()


def key(t, i, g=0):
    return dbpf.Key(t, g, i)


class IndexTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        self.game, self.mods = os.path.join(self.root, "game"), os.path.join(self.root, "mods")
        os.makedirs(self.game)
        os.makedirs(self.mods)
        self.folders = {"game": self.game, "mods": self.mods}
        self.ix = Index(os.path.join(self.root, "db", "index.sqlite"))
        self.addCleanup(self.ix.close)

    def package(self, folder, name, resources):
        p = dbpf.Package()
        for k, data in resources:
            p.put(k, data)
        path = os.path.join(folder, name)
        p.save(path)
        return path

    def combined_resource(self, group=0x11):
        root = ET.fromstring('<combined><R n="buff"><I c="Buff" i="buff" m="buffs.buff" n="buff_Game" s="500">'
                             '<T n="v">7</T></I><I c="Buff" i="buff" m="buffs.buff" n="buff_Big" '
                             f's="{HIGH}"><T n="v">8</T></I></R></combined>')
        return key(COMBINED_TUNING, 1, group), combined.pack(root)

    def test_incremental_removal_and_broken(self):
        a = self.package(self.mods, "a.package", [(key(BUFF, 1), xml(1, "uno"))])
        b = self.package(self.mods, "b.package", [(key(BUFF, 2), xml(2, "dos"))])
        open(os.path.join(self.mods, "empty.package"), "wb").close()
        with open(os.path.join(self.mods, "junk.package"), "wb") as f:
            f.write(b"nada" * 100)
        r = self.ix.build(self.folders)
        self.assertEqual((r["scanned"], r["updated"], r["resources"], len(r["warnings"])), (4, 4, 2, 2))
        r = self.ix.build(self.folders)
        self.assertEqual((r["unchanged"], r["updated"], len(r["warnings"])), (4, 0, 2))
        self.package(self.mods, "a.package", [(key(BUFF, 1), xml(1, "uno")), (key(BUFF, 3), xml(3, "tres"))])
        os.unlink(b)
        r = self.ix.build(self.folders)
        self.assertEqual((r["updated"], r["removed"], r["resources"]), (1, 1, 2))
        self.assertEqual(self.ix.search(name="dos")["total"], 0)
        self.assertEqual(self.ix.search(name="TRES")["items"][0]["package"], a)
        self.assertEqual(self.ix.build(self.folders, force=True)["updated"], 3)
        r = self.ix.build({"game": self.game})       # another tag is not deleted
        self.assertEqual(r["removed"], 0)

    def test_missing_folder_and_foreign_database(self):
        with self.assertRaises(S4Error) as c:
            self.ix.build({"game": os.path.join(self.root, "no")})
        self.assertEqual(c.exception.code, "FILE_NOT_FOUND")
        junk = os.path.join(self.root, "junk.db")
        with open(junk, "wb") as f:
            f.write(b"x" * 4096)
        with self.assertRaises(S4Error) as c:
            Index(junk)
        self.assertEqual(c.exception.code, "BAD_FORMAT")

    def test_search_names_text_and_literals(self):
        text_key = key(types.STBL, 0x00AAAAAAAAAAAAAA)
        casp = (bytes(12) + bytes([8]) + "yfHa".encode("utf-16-be"))
        self.package(self.mods, "a.package", [
            (key(BUFF, 1), xml(1, "buff_100%")), (key(BUFF, 2), xml(2, "buff_1000")),
            (text_key, stbl.encode([(5, 0, "Árbol_%"), (6, 0, "otro")])),
            (key(types.CASP, 9), casp), (key(0x12345678, HIGH), b"x"),
            (key(types.NAMEMAP, 0), namemap.encode({f"{HIGH:016X}": "Recurso Alto"}))])
        self.ix.build(self.folders)
        self.assertEqual([i["name"] for i in self.ix.search(name="100%")["items"]], ["buff_100%"])
        self.assertEqual(self.ix.search(name="f_1")["total"], 2)
        self.assertEqual(self.ix.search(name="%")["total"], 1)
        hit, = self.ix.search(text="árbol_%")["items"]
        self.assertEqual((hit["string_key"], hit["locale"], hit["type"], hit["kind"]),
                         ("0x00000005", "en-US", "stbl", "stbl"))
        self.assertEqual(self.ix.search(text="_")["total"], 1)
        self.assertEqual(self.ix.search(name="yfha")["total"], 1)
        high, = self.ix.search(instance=HIGH)["items"]
        self.assertEqual((high["name"], high["instance"]), ("Recurso Alto", f"{HIGH:016X}"))
        page = self.ix.search(type=BUFF, limit=1, offset=1, source="mods")
        self.assertEqual((page["total"], page["items"][0]["s"], page["items"][0]["class"]), (2, "2", "C"))
        self.assertEqual(self.ix.search(source="game")["total"], 0)
        with self.assertRaises(S4Error):
            self.ix.search(limit=-1)

    def test_conflicts_and_where(self):
        same, diff = key(BUFF, HIGH), key(BUFF, 2)
        b = self.package(self.mods, "b.package", [(same, xml(HIGH, "s")), (diff, xml(2, "v1"))])
        a = self.package(self.mods, "a.package", [(same, xml(HIGH, "s")), (diff, xml(2, "v2"))])
        g = self.package(self.game, "g.package", [(same, xml(HIGH, "s"))])
        self.ix.build(self.folders)
        r = self.ix.conflicts()
        self.assertEqual(r["total"], 2)
        by_key = {i["key"]: i for i in r["items"]}
        self.assertTrue(by_key[str(same)]["identical"])
        self.assertFalse(by_key[str(diff)]["identical"])
        self.assertEqual(by_key[str(diff)]["packages"], [a, b])
        self.assertEqual(self.ix.conflicts(source="game")["total"], 0)
        self.assertEqual([w["package"] for w in self.ix.where(same)], [g, a, b])

    def test_tuning_from_both_sources(self):
        self.package(self.game, "g.package", [self.combined_resource()])
        mod = self.package(self.mods, "m.package", [(key(TRAIT, 600), xml(600, "trait_Mod", "trait"))])
        r = self.ix.build(self.folders)
        self.assertEqual((r["combined_tunings"], r["resources"], r["warnings"]), (2, 2, []))
        data, info = self.ix.tuning_xml("500")
        self.assertEqual(ET.fromstring(data).find("T").text, "7")
        self.assertEqual((info["type"], info["group"], info["name"], info["class"], info["origin"]),
                         ("buff", 0x11, "buff_Game", "Buff", "combined"))
        self.assertIn("assumption", info)
        data, info = self.ix.tuning_xml(str(HIGH), "buff")
        self.assertEqual((info["name"], info["instance"]), ("buff_Big", f"{HIGH:016X}"))
        self.assertTrue(self.ix.where(dbpf.Key.parse(info["key"]))[0]["combined"])
        data, info = self.ix.tuning_xml(600)
        self.assertEqual(data, xml(600, "trait_Mod", "trait"))
        self.assertEqual((info["origin"], info["package"], info["module"]), ("standalone", mod, "mod.x"))
        for args in (("999",), ("500", "trait")):
            with self.assertRaises(S4Error) as c:
                self.ix.tuning_xml(*args)
            self.assertEqual(c.exception.code, "ITEM_NOT_FOUND")

    def test_game_original_preferred_and_ambiguity(self):
        self.package(self.game, "g.package", [self.combined_resource()])
        self.package(self.mods, "m.package", [(key(BUFF, 500, 0x11), xml(500, "buff_Override")),
                                              (key(TRAIT, 500), xml(500, "trait_500", "trait"))])
        self.ix.build(self.folders)
        with self.assertRaises(S4Error) as c:
            self.ix.tuning_xml("500")
        self.assertEqual(c.exception.code, "AMBIGUOUS")
        self.assertEqual({x["type"] for x in c.exception.details["candidates"]}, {"buff", "trait"})
        for itype in ("buff", BUFF):
            info = self.ix.tuning_xml("500", itype)[1]
            self.assertEqual((info["source"], info["name"], len(info["other_locations"])), ("game", "buff_Game", 1))

    def test_items_describe_types_like_package_list(self):
        self.package(self.mods, "a.package", [(key(BUFF, 1), xml(1, "uno")), (key(0x12345678, 2), b"x"),
                                              (key(0x0BADF00D, 3), b"x")])
        self.package(self.game, "g.package", [(key(COMBINED_TUNING, 1), combined.pack(ET.fromstring(
            '<combined><R n="nuevo"><I i="nuevo" n="x" s="77"/></R></combined>')))])
        self.ix.build(self.folders)
        hit, = self.ix.search(type=BUFF)["items"]
        self.assertEqual((hit["type"], hit["kind"]), ("buff", "tuning"))
        self.assertNotIn("type_name", hit)
        unknown, = self.ix.search(instance=2)["items"]
        self.assertEqual((unknown["type"], unknown["kind"]), (None, "raw"))
        new, = self.ix.search(instance=77)["items"]
        self.assertEqual((new["type"], new["kind"]), ("nuevo", "tuning"))

    def test_text_combined_replaced_by_delta(self):
        body = '<combined><R n="buff"><I c="Buff" i="buff" m="m" n="{}" s="{}"><T n="v">1</T></I>{}</R></combined>'
        old = body.format("viejo", 500, '<I c="Buff" i="buff" m="m" n="retirado" s="501"/>').encode()
        self.package(self.game, "Full.package", [(key(COMBINED_TUNING, 1), old)])
        delta = self.package(self.game, "Delta.package", [
            (key(COMBINED_TUNING, 1), combined.pack(ET.fromstring(body.format("nuevo", 500, ""))))])
        r = self.ix.build(self.folders)
        self.assertEqual((r["combined_tunings"], r["warnings"]), (3, []))
        info = self.ix.tuning_xml(500)[1]
        self.assertEqual((info["name"], info.get("superseded_by")), ("nuevo", None))
        data, info = self.ix.tuning_xml(501)
        self.assertEqual((info["name"], info["superseded_by"]), ("retirado", delta))

    def test_version_1_retries_unread_combined(self):
        self.package(self.game, "g.package", [self.combined_resource()])
        self.package(self.game, "h.package", [(key(BUFF, 1), xml(1, "uno"))])
        self.ix.build(self.folders)
        self.ix.db.execute("UPDATE packages SET warnings=? WHERE path LIKE '%g.package'",
                           ('[{"message": "x", "type": "62E94D38", "count": 1}]',))
        self.ix.db.execute("PRAGMA user_version=1")
        self.ix.close()
        self.ix = Index(os.path.join(self.root, "db", "index.sqlite"))
        self.addCleanup(self.ix.close)
        r = self.ix.build(self.folders)
        self.assertEqual((r["updated"], r["unchanged"], r["warnings"]), (1, 1, []))
        self.assertEqual(self.ix.build(self.folders)["unchanged"], 2)

    def test_old_index_gets_names_on_open(self):
        self.package(self.game, "a.package", [(key(TRAIT, 5), xml(5, "mod:trait", "trait"))])
        ix = self.ix
        ix.build(self.folders)
        ix.db.execute("DROP INDEX resources_name")
        ix.close()
        with Index(ix.path) as again:
            self.assertEqual(again.named("mod:trait"), [(TRAIT, 5, "mod:trait")])
            self.assertEqual(again.search(name="MOD")["total"], 1)

    def test_unique_joins_copies(self):
        for n in ("a.package", "b.package"):
            self.package(self.game, n, [(key(TRAIT, 5), xml(5, "mod:trait", "trait"))])
        ix = self.ix
        ix.build(self.folders)
        self.assertEqual(ix.search(name="mod")["total"], 2)
        got = ix.search(name="mod", unique=True)
        self.assertEqual((got["total"], len(got["items"]), got["items"][0]["copies"]), (1, 1, 2))

    def test_bad_resources_are_warnings(self):
        self.package(self.game, "g.package", [(key(COMBINED_TUNING, 1), b"<no/>"), (key(types.STBL, 2), b"x"),
                                              (key(BUFF, 3), b"<roto")])
        r = self.ix.build(self.folders)
        self.assertEqual((r["resources"], len(r["warnings"])), (3, 3))


if __name__ == "__main__":
    unittest.main()
