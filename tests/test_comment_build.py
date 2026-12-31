"""`project build` comments the mod sources; the index is always synthetic."""

import os
import unittest
from unittest import mock

from s4aimod.core.dbpf import Key

from helpers import BUFF, Base, tuning_xml


def source(name="yo:a", s=55, ref=""):
    return (f'<?xml version="1.0" encoding="utf-8"?>\n<I c="Buff" i="buff" m="buffs.buff" n="{name}" s="{s}">\n'
            f'  <T n="other">{ref}</T>\n  <T n="title">0x0000BEEF</T>\n</I>').encode()


class CommentBuild(Base):
    def setUp(self):
        super().setUp()
        self.db = self.path("index.sqlite")
        self.write("cfg.json", {"index_path": self.db})          # never the real index
        self.pr = self.path("pr")
        self.ok("project", "init", self.pr, "--name", "n", "--creator", "Yo")
        os.remove(self.path("pr", "scripts", "yo_n.py"))
        self.a = self.write("pr/tuning/a.xml", source(ref="1234567"))
        self.write("pr/strings/main.json", {"locale": "en-US", "strings": {"0xBEEF": "Hola"}})
        self.out = self.path("pr", "build", "Yo_n.package")

    def index(self):
        self.package("game/g.package", {Key(BUFF, 0, 1234567): tuning_xml()})
        self.ok("index", "build", "--folder", "game=" + self.path("game"), "--db", self.db)

    def comments(self, changes):
        return [c["file"] for c in changes if c["action"] == "comment"]

    def test_sources_and_package(self):
        self.index()
        res = self.path("pr", "resources", f"{BUFF:08X}_00000000_0000000000000038.xml")
        self.write(res, source("yo:b", 56, "1234567"))
        got = self.ok("project", "build", self.pr)
        self.assertEqual(self.comments(got["changes"]), ["tuning/a.xml", "resources/" + os.path.basename(res)])
        for path, inst in ((self.a, 55), (res, 56)):
            for data in (self.read(path), self.get(self.out, Key(BUFF, 0, inst))):
                self.assertIn(b"1234567<!--Buff: mod:buff--></T>", data)
                self.assertIn(b"0x0000BEEF<!--Hola--></T>", data)
        again = self.ok("project", "build", self.pr, "--force")
        self.assertEqual(self.comments(again["changes"]), [])

    def test_dry_run_and_no_comments(self):
        self.index()
        before = self.read(self.a)
        got = self.ok("project", "build", self.pr, "--dry-run")
        self.assertEqual(self.comments(got["changes"]), ["tuning/a.xml"])
        self.assertEqual(self.read(self.a), before)
        got = self.ok("project", "build", self.pr, "--no-comments")
        self.assertEqual(self.comments(got["changes"]), [])
        self.assertEqual(self.read(self.a), before)
        self.assertNotIn(b"<!--", self.get(self.out, Key(BUFF, 0, 55)))

    def test_without_index(self):
        env, code = self.run_cli("project", "build", self.pr)
        self.assertEqual((env["ok"], code), (True, 0), env)
        self.assertIn("there is no index", " ".join(env["warnings"]))
        self.assertIn(b"<!--Hola-->", self.read(self.a))        # the mod's own names
        self.assertIn(b'<T n="other">1234567</T>', self.read(self.a))

    def test_failed_build_leaves_sources(self):
        before = self.read(self.a)
        self.write(self.out, b"viejo")
        self.err("EXISTS", "project", "build", self.pr)
        bad = self.write("pr/resources/malo.bin", b"x")
        self.err("BAD_VALUE", "project", "build", self.pr, "--force")
        os.remove(bad)
        self.write("pr/scripts/mod.py", "X = 1\n")
        # without python37 configured, the tool would use the tests' interpreter if it is 3.7
        with mock.patch("s4aimod.config.is_python37", return_value=False):
            self.err("TOOL_MISSING", "project", "build", self.pr, "--force")
        self.assertEqual(self.read(self.a), before)


if __name__ == "__main__":
    unittest.main()
