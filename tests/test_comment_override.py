"""Comments in the XML written by `override` and `object clone --own-tuning`."""

import os
import unittest
from unittest import mock

from helpers import BUFF, Base
from test_clone_cli import OBJECT, SEED, SIM, TID, TUNE, CloneBase, N

from s4aimod import comments
from s4aimod.core import types
from s4aimod.core.dbpf import Key
from s4aimod.core.hashing import fnv32
from s4aimod.res import stbl

BK = Key(BUFF, 0, 1234567)
OTHER = Key(BUFF, 0, 7654321)
TABLE = Key(types.STBL, 0, 0x55)


def xml(name, s, *values, itype="buff"):
    body = "".join(f'<T n="v{i}">{v}</T>' for i, v in enumerate(values))
    return f'<I c="Buff" i="{itype}" m="buffs.buff" n="{name}" s="{s}">{body}</I>'.encode()


class NoIndex(Base):
    """Without this the user's index would be used."""

    def setUp(self):
        super().setUp()
        self.write("cfg.json", {"index_path": self.path("no.sqlite")})


class Override(NoIndex):
    def setUp(self):
        super().setUp()
        self.data = xml("mod:buff", BK.instance, "7654321", "0x0000BEEF")
        self.source = self.package("g.package", {
            BK: self.data, OTHER: xml("otro:buff", OTHER.instance), TABLE: stbl.encode([(0xBEEF, 0, "Hello")])})

    def override(self, name, *more, sel=str(BK)):
        out = self.path(name)
        env, code = self.run_cli("override", sel, "--from", self.source, "--out", out, *more)
        self.assertEqual(code, 0, env)
        return self.get(out, Key.parse(sel)), env.get("warnings", [])

    def test_names_of_source_package(self):
        data, warnings = self.override("o.package")
        self.assertIn(b"7654321<!--Buff: otro:buff--></T>", data)
        self.assertIn(b"0x0000BEEF<!--Hello--></T>", data)
        self.assertIn("índice", " ".join(warnings))

    def test_no_comments_and_other_types(self):
        self.assertEqual(self.override("o.package", "--no-comments"), (self.data, []))
        data, _ = self.override("s.package", sel=str(TABLE))
        self.assertEqual(data, self.get(self.source, TABLE))

    def test_names_of_destination_mod_and_index(self):
        mine = self.package("mine.package", {Key(BUFF, 0, 88888): xml("mio:buff", 88888)})
        game = self.path("game")
        os.makedirs(game)
        self.package("game/base.package", {BK: xml("mod:buff", BK.instance, "88888", "99999"),
                                           Key(BUFF, 0, 99999): xml("juego:buff", 99999)})
        db = self.path("ix.sqlite")
        self.ok("index", "build", "--folder", "game=" + game, "--db", db)
        self.ok("override", str(BK), "--db", db, "--package", mine, "--in-place")
        data = self.get(mine, BK)
        self.assertIn(b"88888<!--Buff: mio:buff--></T>", data)
        self.assertIn(b"99999<!--Buff: juego:buff--></T>", data)

    def test_failure_does_not_stop_the_copy(self):
        with mock.patch.object(comments, "annotate", side_effect=RuntimeError("boom")):
            data, warnings = self.override("o.package")
        self.assertEqual(data, self.data)
        self.assertIn("boom", " ".join(warnings))


class Clone(CloneBase):
    def setUp(self):
        super().setUp()
        self.write("cfg.json", {"index_path": self.path("no.sqlite")})
        self.name_key = f"0x{fnv32(SEED + ':name'):08X}"
        self.base[TUNE] = xml("object_Silla", TID, "88888", "99999", self.name_key, itype="object")
        self.base[Key(BUFF, 0, 99999)] = xml("juego:buff", 99999)
        del self.base[SIM]
        self.write("proyecto/tuning/mio.xml", xml("mio:buff", 88888))
        self.write("proyecto/strings/otro.json",
                   {"locale": "en-US", "strings": [{"key": self.name_key, "text": "viejo"}]})
        self.index()

    def test_own_tuning_is_commented(self):
        self.ok(*self.argv("silla", "--own-tuning", "--title", "Silla roja"))
        data = self.file("tuning/Mi_silla.xml")
        for note in (b"88888<!--Buff: mio:buff-->", b"99999<!--Buff: juego:buff-->",
                     self.name_key.encode() + b"<!--Silla roja-->"):
            self.assertIn(note, data)
        os.remove(os.path.join(self.project, "strings", "otro.json"))      # same key, different text: build stops
        self.ok("project", "build", self.project)
        built = os.path.join(self.project, "build", "Yo_mod.package")
        self.assertIn(b"<!--Silla roja-->", self.get(built, Key(OBJECT, 0, N)))

    def test_no_comments(self):
        self.ok(*self.argv("silla", "--own-tuning", "--no-comments"))
        self.assertNotIn(b"<!--", self.file("tuning/Mi_silla.xml"))

    def test_failure_does_not_stop_the_clone(self):
        with mock.patch.object(comments, "annotate", side_effect=RuntimeError("boom")):
            self.ok(*self.argv("silla", "--own-tuning"))
        self.assertNotIn(b"<!--", self.file("tuning/Mi_silla.xml"))


if __name__ == "__main__":
    unittest.main()
