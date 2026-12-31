"""CLI `tuning clone`."""

import os
import unittest

from helpers import BUFF, Base, simdata_doc, tuning_xml
from s4aimod.core import types
from s4aimod.core.dbpf import Key, Package
from s4aimod.core.hashing import high_bit64
from s4aimod.game.index import Index
from s4aimod.res import simdata

SIM = types.simdata_group(BUFF)


class Clone(Base):
    def setUp(self):
        super().setUp()
        folder = self.path("game")
        os.makedirs(folder)
        p = Package()
        p.put(Key(BUFF, 0, 500), tuning_xml("mod:old", 500))
        p.put(Key(types.SIMDATA, SIM, 500), simdata.encode(simdata_doc("mod:old")))
        self.source = os.path.join(folder, "a.package")
        p.save(self.source)
        self.db, self.out = self.path("index.sqlite"), self.path("new.package")
        with Index(self.db) as ix:
            ix.build({"game": folder})

    def clone(self, *argv):
        return self.ok("tuning", "clone", *argv, "--db", self.db, "--no-comments")

    def check(self, res, inst, name):
        self.assertEqual((res["name"], res["s"], res["from"]["name"]), (name, str(inst), "mod:old"))
        with Package.open(self.out) as p:
            self.assertEqual({e.key for e in p.entries}, {Key(BUFF, 0, inst), Key(types.SIMDATA, SIM, inst)})
            xml = p.get(Key(BUFF, 0, inst))
            self.assertIn(f'n="{name}" s="{inst}"'.encode(), xml)
            self.assertIn(b'<T n="weight">10</T>', xml)
            doc = simdata.decode(p.get(Key(types.SIMDATA, SIM, inst)))
            self.assertEqual(doc["instances"][0]["name"], name)

    def test_from_index_by_name(self):
        res = self.clone("mod:old", "--name", "mod:new", "--out", self.out)
        self.check(res, high_bit64("mod:new"), "mod:new")
        with Package.open(self.source) as p:
            self.assertEqual(p.get(Key(BUFF, 0, 500)), tuning_xml("mod:old", 500))          # untouched

    def test_from_package(self):
        res = self.clone("d:500", "--from", self.source, "--name", "mod:other", "--instance", "d:600", "--out", self.out)
        self.check(res, 600, "mod:other")
        self.err("EXISTS", "tuning", "clone", "d:500", "--from", self.source, "--name", "mod:other", "--instance",
                 "d:600", "--package", self.out, "--in-place", "--db", self.db)

    def test_errors(self):
        base = ("tuning", "clone", "mod:old", "--db", self.db, "--out", self.out)
        self.err("USAGE", *base)
        self.err("BAD_VALUE", *base, "--name", "mod:new", "--instance", "d:500")
        self.err("ITEM_NOT_FOUND", "tuning", "clone", "nada", "--name", "x", "--db", self.db, "--out", self.out)
        self.assertFalse(os.path.exists(self.out))


if __name__ == "__main__":
    unittest.main()
