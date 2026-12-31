"""Options of a tuning class (from its source) and `tuning explain`."""

import os
import unittest
import xml.etree.ElementTree as ET

from helpers import Base
from s4aimod.core import types
from s4aimod.core.dbpf import Key, Package
from s4aimod.game.index import COMBINED_TUNING, Index
from s4aimod.res import combined, tunables

SOURCES = {
    "buffs.buff": '''
from sims4.tuning.tunable import Tunable, TunableList
from .base import Base
import mixins.other


class Buff(Base, mixins.other.Mixin, metaclass=Meta, manager=get()):
    REMOVE_INSTANCE_TUNABLES = ('gone',)
    INSTANCE_TUNABLES = {'weight': Tunable(description="""
        How much
        it weighs.
        """, tunable_type=int, default=-1, tuning_group=GroupNames.UI),
                         'items': TunableList(tunable=Tunable(tunable_type=int, default=0))}
''',
    "buffs.base": '''
class Base:
    INSTANCE_TUNABLES = {'weight': Tunable(description='of the base'), 'gone': Tunable(), 'title': TunableText()}
''',
    "mixins.other": "from mixins.gone import Lost\n\n\nclass Mixin(Lost, object):\n    pass\n",
}


class ClassOptions(unittest.TestCase):
    def test_options(self):
        got = tunables.class_options(SOURCES.get, "buffs.buff", "Buff")
        self.assertEqual([o["name"] for o in got["options"]], ["weight", "items", "title"])
        weight = got["options"][0]
        self.assertEqual((weight["kind"], weight["declared_in"], weight["description"]),
                         ("Tunable", "buffs.buff.Buff", "How much it weighs."))
        self.assertEqual(weight["declaration"], "Tunable(tunable_type=int, default=-1)")
        self.assertEqual(got["options"][1]["declaration"],
                         "TunableList(tunable=Tunable(tunable_type=int, default=0))")
        self.assertEqual(got["bases"], ["buffs.base.Base", "mixins.other.Mixin"])
        self.assertEqual(got["missing"], ["mixins.gone.Lost"])

    def test_nothing_to_read(self):
        got = tunables.class_options(lambda m: None, "buffs.buff", "Buff")
        self.assertEqual((got["options"], got["missing"]), ([], ["buffs.buff.Buff"]))
        got = tunables.class_options(lambda m: "def (", "buffs.buff", "Buff")
        self.assertEqual(got["missing"], ["buffs.buff.Buff"])


class Explain(Base):
    def setUp(self):
        super().setUp()
        root = ET.fromstring(
            '<combined><R n="buff">'
            '<I c="Buff" i="buff" m="buffs.buff" n="buff_A" s="500"><T n="weight">1</T></I>'
            '<I c="Buff" i="buff" m="buffs.buff" n="buff_B" s="501"><T n="weight">2</T><V n="mode" t="off" /></I>'
            '<I c="Buff" i="buff" m="buffs.buff" n="buff_C" s="502"><T n="weight">1</T></I>'
            '<I c="Other" i="buff" m="buffs.other" n="buff_D" s="503"><T n="alien">9</T></I></R></combined>')
        folder = self.path("indexed")
        os.makedirs(folder)
        p = Package()
        p.put(Key(COMBINED_TUNING, 0x11, 1), combined.pack(root))
        p.save(os.path.join(folder, "a.package"))
        self.db = self.path("index.sqlite")
        with Index(self.db) as ix:
            ix.build({"game": folder})

    def test_tunings_of_a_class(self):
        with Index(self.db) as ix:
            buff = types.TUNING_IDS["buff"]
            self.assertEqual(len(ix.tunings(buff)), 4)
            self.assertEqual([r.get("n") for r in ix.tunings(buff, cls="Buff")], ["buff_A", "buff_B", "buff_C"])
            self.assertEqual([r.get("n") for r in ix.tunings(buff, cls="Buff", limit=2)], ["buff_A", "buff_B"])

    def test_explain_without_scripts(self):
        env = self.run_cli("tuning", "explain", "buff_A", "--db", self.db, "--json")[0]
        self.assertTrue(env["ok"], env)
        self.assertEqual(len(env["warnings"]), 1)
        data = env["data"]
        self.assertEqual((data["class"], data["sampled"]), ("buffs.buff.Buff", 2))
        self.assertEqual([(o["name"], o["used"], o["value"]) for o in data["options"]],
                         [("weight", 2, "1"), ("mode", 1, None)])
        self.assertEqual(data["options"][0]["examples"], [{"from": "buff_B", "value": "2"}])
        self.assertEqual(data["options"][1]["examples"], [{"from": "buff_B", "value": "t=off"}])
        one = self.ok("tuning", "explain", "buff_A", "--option", "weight", "--db", self.db, "--json")
        self.assertEqual([x["from"] for x in one["options"][0]["examples"]], ["buff_B", "buff_C"])
        self.err("ITEM_NOT_FOUND", "tuning", "explain", "buff_A", "--option", "alien", "--db", self.db)
        self.err("BAD_VALUE", "tuning", "explain", "buff_A", "--sample", 0, "--db", self.db)


if __name__ == "__main__":
    unittest.main()
