import json
import os
import unittest
from unittest import mock

from helpers import NS, Base

from s4aimod import translator
from s4aimod.core import types
from s4aimod.core.dbpf import Key, Package
from s4aimod.core.errors import S4Error
from s4aimod.res import stbl

EN = Key(types.STBL, 0, NS)
ES = Key(types.STBL, 0, stbl.with_locale(NS, 0x13))


def fake(text, source, target):
    return f"{target}:{text}"


class Translator(unittest.TestCase):
    def test_tokens_survive(self):
        with mock.patch.object(translator, "fetch", fake):
            self.assertEqual(translator.translate("{0.SimFirstName} is <b>here</b>\n", "auto", "es"),
                             "es:{0.SimFirstName} is <b>here</b>\n")
            self.assertEqual(translator.translate("{0.String} §5", "auto", "es"), "{0.String} §5")

    def test_broken_marks_are_translated_in_pieces(self):
        with mock.patch.object(translator, "fetch", lambda t, s, d: "roto" if "⟦" in t else fake(t, s, d)):
            self.assertEqual(translator.translate("Hi {0.SimName}, bye", "auto", "es"),
                             "es:Hi {0.SimName}es:, bye")

    def test_languages(self):
        self.assertEqual(translator.locale_code("spanish"), 0x13)
        self.assertEqual(translator.google_code(translator.locale_code("zh")), "zh-CN")
        self.assertEqual(translator.google_code(translator.locale_code("pt-BR")), "pt")


class TranslateCommand(Base):
    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(translator, "fetch", side_effect=fake)
        self.fetch = patcher.start()
        self.addCleanup(patcher.stop)
        # the es-ES table has 1 already translated and 2 copied from English
        self.mod = self.package(resources={EN: stbl.encode([(1, 0, "Hello"), (2, 0, "Bye")]),
                                           ES: stbl.encode([(1, 0, "Hola"), (2, 0, "Bye")])})

    def texts(self, path, key=ES):
        with Package.open(path) as p:
            return [t for _, _, t in stbl.decode(p.data(p.find(key)))]

    def test_rebuild(self):
        out = self.path("es.package")
        self.ok("stbl", "translate", self.mod, "--to", "es", "--out", out)
        self.assertEqual(self.texts(out), ["es:Hello", "es:Bye"])
        self.assertEqual(self.texts(out, EN), ["Hello", "Bye"])
        self.err("EXISTS", "stbl", "translate", self.mod, "--to", "es", "--out", out)

    def test_delta(self):
        out = self.path("es.package")
        got = self.ok("stbl", "translate", self.mod, "--to", "spanish", "--delta", "--out", out)
        self.assertEqual(self.texts(out), ["Hola", "es:Bye"])
        self.assertEqual((got["changes"][0]["translated"], got["changes"][0]["skipped"]), (1, 1))

    def test_external_resumes(self):
        out = self.path("es.json")
        argv = ("stbl", "translate", self.mod, "--to", "es", "--external", "--delta", "--out", out)
        self.ok(*argv)
        self.ok(*argv)
        self.assertEqual(self.fetch.call_count, 1)
        with open(out, encoding="utf-8") as f:
            self.assertEqual([r["text"] for r in json.load(f)["tables"][0]["strings"]], ["Hola", "es:Bye"])
        back = self.path("back.package")
        self.ok("stbl", "import", "@" + out, "--package", self.mod, "--out", back)
        self.assertEqual(self.texts(back), ["Hola", "es:Bye"])

    def test_external_package_only_has_translations(self):
        out = self.path("fr.package")
        self.ok("stbl", "translate", self.mod, "--to", "fr", "--external", "--out", out)
        with Package.open(out) as p:
            self.assertEqual([stbl.locale(e.key.instance) for e in p.entries], ["fr-FR"])

    def test_dry_run_sends_nothing(self):
        out = self.path("es.package")
        self.ok("stbl", "translate", self.mod, "--to", "es", "--out", out, "--dry-run")
        self.assertEqual((self.fetch.call_count, os.path.exists(out)), (0, False))

    def test_failures(self):
        out = self.path("es.package")
        argv = ("stbl", "translate", self.mod, "--to", "es", "--out", out)
        self.fetch.side_effect = S4Error("TOOL_FAILED", "sin red")
        self.err("TOOL_FAILED", *argv)
        self.assertFalse(os.path.exists(out))

        def half(text, source, target):
            if text == "Bye":
                raise S4Error("TOOL_FAILED", "sin red")
            return fake(text, source, target)
        self.fetch.side_effect = half
        self.ok(*argv)
        self.assertEqual(self.texts(out), ["es:Hello", "Bye"])


if __name__ == "__main__":
    unittest.main()
