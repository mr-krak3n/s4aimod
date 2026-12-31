import os
import tempfile
import unittest

from s4aimod import comments
from s4aimod.core import dbpf, types
from s4aimod.core.hashing import high_bit64
from s4aimod.game.index import Index
from s4aimod.res import stbl, tuning

BUFF, TRAIT = types.TUNING_IDS["buff"], types.TUNING_IDS["trait"]
ES, FR = stbl.parse_locale("es-ES"), stbl.parse_locale("fr-FR")


def xml(body, s=1, name="mio", cls="C"):
    return (f'<?xml version="1.0" encoding="utf-8"?>\n<I c="{cls}" i="buff" m="m" n="{name}" s="{s}">\n'
            f"  {body}\n</I>").encode("utf-8")


def t(value, comment=None):
    return f'<T n="v">{value}{"" if comment is None else f"<!--{comment}-->"}</T>'


def own(tunings=(), texts=(), locale=0):
    names = comments.Names(locale)
    for s, name in tunings:
        names.add_tuning(xml("", s, name))
    names.add_strings(0, [(k, 0, v) for k, v in texts])
    return names


class AnnotateTest(unittest.TestCase):
    def check(self, data, names, ix=None):
        """Comments, and checks it is still XML and that repeating changes nothing."""
        new, report = comments.annotate(data, names, ix)
        tuning.parse(new)
        again, second = comments.annotate(new, names, ix)
        self.assertEqual((again, second["changed"]), (new, 0))
        return new, report

    def test_ids_keys_and_tgi(self):
        body = t(50000) + t("0x0000ABCD") + t(f"{BUFF:08X}:00000000:{50000:016X}") + t(9000)
        new, report = self.check(xml(body), own([(50000, "buff_A"), (9000, "no")], [(0xABCD, "Hola")]))
        self.assertEqual(report["changed"], 3)
        self.assertEqual(new.count(b"<!--C: buff_A-->"), 2)
        self.assertIn(b"0x0000ABCD<!--Hola-->", new)
        self.assertIn(b">9000</T>", new)

    def test_crlf_bom_and_whitespace(self):
        data = b"\xef\xbb\xbf" + xml('<T n="v">\n    50000\n  </T>').replace(b"\n", b"\r\n")
        new, _ = self.check(data, own([(50000, "a")]))
        self.assertTrue(new.startswith(b"\xef\xbb\xbf"))
        self.assertEqual(new.replace(b"<!--C: a-->", b""), data)
        self.assertNotIn(b"\n", new.replace(b"\r\n", b""))

    def test_commented_and_cdata_untouched(self):
        body = f"<!-- {t(50000)} -->\n<![CDATA[{t(50000)}]]>\n" + t(50000)
        new, report = self.check(xml(body), own([(50000, "a")]))
        self.assertEqual(report["changed"], 1)
        self.assertIn(f"<!-- {t(50000)} -->\n<![CDATA[{t(50000)}]]>".encode(), new)

    def test_dashes_newlines_and_control_characters(self):
        for text in ("a--b", "a----", "-", "-a-", "->", "uno\ndos\r\n\ttres", "a-\x01-b", "x\ud800-\ufffe-"):
            with self.subTest(text=text):
                new, report = self.check(xml(t("0x1")), own(texts=[(1, text)]))
                self.assertEqual(report["changed"], 1)
                self.assertNotIn(b"\n", new.split(b"<!--")[1].split(b"</T>")[0])

    def test_stale_replaced_unknown_kept(self):
        body = t(50000, "viejo") + t(60000, "a mano") + t("0x2", "mío") + t(0, "nada")
        new, report = self.check(xml(body), own([(50000, "nuevo"), (0, "cero")]))
        self.assertEqual(report["changed"], 1)
        self.assertNotIn(b"viejo", new)
        for kept in (t(60000, "a mano"), t("0x2", "mío"), t(0, "nada")):
            self.assertIn(kept.encode(), new)

    def test_nothing_to_do_returns_same_bytes(self):
        for data in (xml(t("MALE") + t(12.5) + t(9999) + t("9" * 30)), b"\xff\xfe<T>50000</T>"):
            new, report = comments.annotate(data, own())
            self.assertIs(new, data)
            self.assertEqual(report["changed"], 0)


class IndexedTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folders = {label: os.path.join(tmp.name, label) for label in ("game", "mods")}
        for folder in folders.values():
            os.makedirs(folder)

        def package(label, name, resources):
            p = dbpf.Package()
            for k, data in resources:
                p.put(k, data)
            p.save(os.path.join(folders[label], name))

        def res(s, name, kind=BUFF, cls="C"):
            return dbpf.Key(kind, 0, s), xml("", s, name, cls)

        def table(locale, rows):
            return (dbpf.Key(types.STBL, 0, stbl.with_locale(7, locale)),
                    stbl.encode([(k, 0, v) for k, v in rows]))

        package("game", "g.package", [
            res(50000, "buff_Game"), res(50001, "buff_Same"),
            table(0, [(1, "Hello"), (2, "Only English")]), table(ES, [(1, "Hola")])])
        package("mods", "a.package", [res(50000, "buff_Override"), res(60000, "uno"), res(70000, "igual")])
        package("mods", "b.package", [res(60000, "dos"), res(70000, "igual"), res(50001, "trait_Mod", TRAIT)])
        self.ix = Index(os.path.join(tmp.name, "index.sqlite"))
        self.addCleanup(self.ix.close)
        self.ix.build(folders)

    def test_described(self):
        out, ambiguous = self.ix.described([50000, 50001, 60000, 70000, 1])
        self.assertEqual(ambiguous, {60000})
        self.assertEqual(out, {50000: ("C", "buff_Game"), 50001: ("C", "buff_Same"), 70000: ("C", "igual")})

    def test_annotate_with_index(self):
        body = t(50000) + t(60000, "a mano") + t("0x1")
        new, report = comments.annotate(xml(body), own(locale=ES), self.ix)
        self.assertEqual(report, {"changed": 2, "ambiguous": [60000]})
        self.assertIn(b"<!--C: buff_Game-->", new)
        self.assertIn(t(60000, "a mano").encode(), new)
        self.assertIn(b"<!--Hola-->", new)
        tuning.parse(new)

    def test_own_names_over_index(self):
        body = t(50000) + t(60000) + t("0x1")
        new, report = comments.annotate(xml(body), own([(50000, "propio"), (60000, "tres")], [(1, "Mío")]), self.ix)
        self.assertEqual(report["ambiguous"], [])
        for note in ("C: propio", "C: tres", "Mío"):
            self.assertIn(f"<!--{note}-->".encode(), new)


class NamesTest(unittest.TestCase):
    def test_locale_preference(self):
        for order in ((FR, 0, ES), (ES, 0, FR), (0, ES, FR)):
            names = comments.Names(ES)
            for locale in order:
                names.add_strings(locale, [(1, 0, stbl.LOCALES[locale])])
            names.add_strings(FR, [(2, 0, "solo")])
            self.assertEqual(names.texts, {1: "es-ES", 2: "solo"})
        names = comments.Names(ES)
        names.add_strings(FR, [(1, 0, "fr")])
        names.add_strings(0, [(1, 0, "en")])
        self.assertEqual(names.texts, {1: "en"})

    def test_add_project(self):
        with tempfile.TemporaryDirectory() as folder:
            def write(path, data):
                path = os.path.join(folder, path)
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "wb") as f:
                    f.write(data)

            write("tuning/a.xml", xml("", 50000, "con_s"))
            write("tuning/b.xml", b'<I c="C" i="buff" m="m" n="sin_s"/>')
            write("tuning/roto.xml", b"<I")
            write("strings/x.json", '{"locale": "es-ES", "strings": {"0x1": "Hola"}}'.encode())
            write("strings/y.json", b'{"strings": [{"key": 1, "text": "Hello"}, {"name": "0x2", "text": "Two"}]}')
            write("strings/roto.json", b"[1]")
            write(f"resources/{types.STBL:08X}!00000000!{stbl.with_locale(9, ES):016X}.stbl",
                  stbl.encode([(3, 0, "Tres")]))
            write(f"resources/{BUFF:08X}!00000000!{60000:016X}.xml", xml("", 1, "suelto"))
            write("resources/leeme.txt", b"nada")
            names = comments.Names(ES).add_project(folder)
        self.assertEqual(names.tunings, {50000: ("C", "con_s"), high_bit64("sin_s"): ("C", "sin_s"),
                                         60000: ("C", "suelto")})
        self.assertEqual(names.texts, {1: "Hola", 2: "Two", 3: "Tres"})


if __name__ == "__main__":
    unittest.main()
