"""Comments with names in the XML written by `tuning set/insert/replace/create/comment`."""

import os
import unittest

from helpers import BUFF, NS, TRAIT, Base, tuning_xml

from s4aimod.core import types
from s4aimod.core.dbpf import Key
from s4aimod.res import stbl

BUFF_KEY = Key(BUFF, 0, 1234567)
GAME_BUFF = Key(BUFF, 0, 88888)


def xml(body, name="mod:buff", s=1234567):
    return (f'<?xml version="1.0" encoding="utf-8"?>\n<I c="Buff" i="buff" m="buffs.buff" n="{name}" s="{s}">\n'
            f'{body}\n</I>').encode()


class CommentBase(Base):
    def setUp(self):
        super().setUp()
        self.db = self.path("index.sqlite")

    def index(self):
        os.makedirs(self.path("game"), exist_ok=True)
        self.package(os.path.join("game", "full.package"),
                     {GAME_BUFF: tuning_xml("buff_Juego", 88888),
                      Key(types.STBL, 0, NS): stbl.encode([(0xCAFE, 0, "Game text")])})
        self.ok("index", "build", "--folder", "game=" + self.path("game"), "--db", self.db)

    def mod(self, body='  <T n="weight">10</T>\n  <L n="items">\n    <T>1</T>\n  </L>'):
        return self.package("mod.package", {
            BUFF_KEY: xml(body),
            Key(TRAIT, 0, 55555): tuning_xml("yo:rasgo", 55555, "trait"),
            Key(types.STBL, 0, NS): stbl.encode([(0xBEEF, 0, "Hello")])})

    def edit(self, verb, pkg, *more):
        return self.ok("tuning", verb, pkg, str(BUFF_KEY), *more, "--in-place", "--db", self.db)

    def text(self, pkg, key=BUFF_KEY):
        return self.get(pkg, key).decode("utf-8")


class Edits(CommentBase):
    def test_set_insert_replace(self):
        self.index()
        pkg = self.mod()
        self.edit("set", pkg, "--path", "weight", "--value", "88888")
        self.assertIn('<T n="weight">88888<!--Buff: buff_Juego--></T>', self.text(pkg))
        self.edit("insert", pkg, "--path", "items", "--xml", "<T>55555</T><T>0x0000BEEF</T>")
        self.assertIn("<T>55555<!--Buff: yo:rasgo--></T>", self.text(pkg))
        self.assertIn("<T>0x0000BEEF<!--Hello--></T>", self.text(pkg))
        self.edit("replace", pkg, "--path", "items/0", "--xml", "<T>0x0000CAFE</T>")
        self.assertIn("<T>0x0000CAFE<!--Game text--></T>", self.text(pkg))

    def test_without_index_uses_own_names(self):
        pkg = self.mod()
        env, code = self.run_cli("tuning", "insert", pkg, str(BUFF_KEY), "--path", "items",
                                 "--xml", "<T>55555</T><T>88888</T>", "--in-place", "--db", self.db)
        self.assertEqual(code, 0, env)
        self.assertTrue(any("índice" in w for w in env["warnings"]), env)
        self.assertIn("<T>55555<!--Buff: yo:rasgo--></T>", self.text(pkg))
        self.assertIn("<T>88888</T>", self.text(pkg))

    def test_no_comments_and_delete(self):
        self.index()
        pkg = self.mod()
        self.edit("set", pkg, "--path", "weight", "--value", "88888", "--no-comments")
        self.assertNotIn("<!--", self.text(pkg))
        self.ok("tuning", "delete", pkg, str(BUFF_KEY), "--path", "items/0", "--in-place")
        self.assertNotIn("<!--", self.text(pkg))

    def test_unchanged_is_not_rewritten(self):
        self.index()
        for body in ('  <T n="weight">88888</T>', '  <T n="weight">424242<!--a mano--></T>',
                     '  <T n="weight">88888<!--Buff: buff_Juego--></T>'):
            pkg = self.mod(body)
            before = self.read(pkg)
            for more in (("set", "--value", "424242" if "424242" in body else "88888"),
                         ("replace", "--xml", body.strip())):
                out = self.edit(more[0], pkg, "--path", "weight", *more[1:])
                self.assertEqual((out["changes"], out["written"]), ([], False), (body, more))
                self.assertEqual(self.read(pkg), before)
        pkg = self.mod('  <T n="weight">88888<!--Buff: buff_Juego--></T>')
        out = self.edit("replace", pkg, "--path", "weight", "--xml", '<T n="weight">88888</T>')
        self.assertEqual(out["changes"], [])

    def test_attr_keeps_unknown_comment(self):
        self.index()
        pkg = self.mod('  <T n="weight">424242<!--a mano--></T>')
        self.edit("set", pkg, "--path", "weight", "--value", "424242", "--attr", "t=x")
        self.assertIn('<T n="weight" t="x">424242<!--a mano--></T>', self.text(pkg))

    def test_create(self):
        self.index()
        out = self.path("nuevo.package")
        self.ok("tuning", "create", "--type", "buff", "--name", "yo:nuevo", "--class", "Buff",
                "--module", "buffs.buff", "--instance", "d:999999",
                "--body", '<T n="a">88888</T><T n="b">999999</T>', "--out", out, "--db", self.db)
        text = self.text(out, Key(BUFF, 0, 999999))
        self.assertIn('<T n="a">88888<!--Buff: buff_Juego--></T>', text)
        self.assertIn('<T n="b">999999<!--Buff: yo:nuevo--></T>', text)


class CommentProject(CommentBase):
    def setUp(self):
        super().setUp()
        self.project = self.path("proyecto")
        self.write("proyecto/s4aimod.json", {"name": "mod", "creator": "Yo"})
        self.source = self.write("proyecto/tuning/a.xml", xml('  <T n="a">88888</T>\n  <T n="b">0x0000BEEF</T>'))
        self.write("proyecto/strings/s.json", {"locale": "en-US", "strings": [{"key": "0x0000BEEF", "text": "Hola"}]})

    def comment(self, *more):
        return self.ok("tuning", "comment", self.project, "--db", self.db, *more)

    def test_comment(self):
        self.index()
        before = self.read(self.source)
        changes = [{"action": "comment", "file": "tuning/a.xml"}]
        out = self.comment("--dry-run")
        self.assertEqual((out["changes"], out["written"], out["dry_run"]), (changes, False, True))
        self.assertEqual(self.read(self.source), before)
        out = self.comment()
        self.assertEqual((out["changes"], out["written"], out["path"]), (changes, True, self.project))
        self.assertIn(b"88888<!--Buff: buff_Juego-->", self.read(self.source))
        self.assertIn(b"0x0000BEEF<!--Hola-->", self.read(self.source))
        out = self.comment()
        self.assertEqual((out["changes"], out["written"]), ([], False))

    def test_bad_arguments(self):
        self.err("FILE_NOT_FOUND", "tuning", "comment", self.path("no"), "--db", self.db)
        self.err("BAD_VALUE", "tuning", "comment", self.project, "--db", self.db, "--locale", "xx")


if __name__ == "__main__":
    unittest.main()
