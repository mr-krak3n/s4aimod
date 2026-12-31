import io
import json
import os
import sys
import unittest
from unittest import mock

from helpers import BUFF, NS, TRAIT, Base, casp_bytes, cobj_bytes, objd_bytes, simdata_doc, tuning_xml

from s4aimod import cli, config
from s4aimod.core import types
from s4aimod.core.dbpf import Key, Package
from s4aimod.res import images, simdata, stbl, tuning

BK = Key(BUFF, 0, 1234567)
SK = Key(types.STBL, 0, NS)
BUFF_SEL, STBL_SEL = str(BK), str(SK)


class Envelope(Base):
    def test_usage_errors_are_json(self):
        for argv in (["nada"], ["package"], ["package", "info"], ["hash", "a", "--zzz"]):
            env, code = self.run_cli(*argv)
            self.assertEqual((env["error"]["code"], code), ("USAGE", 2), argv)

    def test_stdout_is_one_utf8_document(self):
        raw = io.BytesIO()
        fake = io.TextIOWrapper(raw, encoding="ascii")
        with mock.patch.object(sys, "stdout", fake), mock.patch.dict(os.environ, {"S4AIMOD_CONFIG": self.cfg}):
            code = cli.main(["hash", "ñ€"])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(raw.getvalue().decode("utf-8"))["data"]["text"], "ñ€")

    def test_global_flags_both_sides(self):
        self.ok("--config", self.cfg, "types")
        self.ok("types", "buff", "--pretty")

    def test_internal_error(self):
        with mock.patch("s4aimod.commands.meta.types.table", side_effect=RuntimeError("boom")):
            env, code = self.run_cli("types")
        self.assertEqual((env["error"]["code"], code), ("INTERNAL", 1))

    def test_meta_commands(self):
        self.assertIn("commands", self.ok("capabilities"))
        self.assertEqual(len(self.ok("schema", "stbl", "set")["commands"]), 1)
        self.assertGreater(len(self.ok("schema")["commands"]), 40)
        self.assertEqual(self.ok("types", "--limit", "3")["next_offset"], 3)

    def test_batch(self):
        jobs = self.write("jobs.json", [["hash", "a"], ["nada"], ["hash", "b"]])
        env = self.err("USAGE", "batch", jobs)
        self.assertEqual((env["data"]["run"], env["data"]["failed"]), (2, 1))
        env = self.err("USAGE", "batch", jobs, "--keep-going")
        self.assertEqual(env["data"]["run"], 3)
        self.err("USAGE", "batch", self.write("n.json", [["batch", jobs]]))

    def test_config(self):
        self.ok("config", "set", "creator_name", "Yo")
        self.assertEqual(self.ok("config", "get", "creator_name")["value"], "Yo")
        self.ok("config", "unset", "creator_name")
        self.err("BAD_VALUE", "config", "set", "nope", "1")


class PackageCommands(Base):
    def test_info_list_get(self):
        p = self.package()
        self.assertEqual(self.ok("package", "info", p)["resources"], 2)
        got = self.ok("package", "list", p, "--name", "mod:")
        self.assertEqual([i["key"] for i in got["items"]], [BUFF_SEL])
        self.assertEqual(self.ok("package", "list", p, "--type", "stbl")["total"], 1)
        self.assertIn("<I ", self.ok("package", "get", p, BUFF_SEL)["data"]["xml"])
        self.assertEqual(self.ok("package", "get", p, "d:1234567")["key"], BUFF_SEL)
        self.assertEqual(self.ok("package", "get", p, f"stbl:0:{NS:X}")["data"]["total"], 2)

    def test_selectors(self):
        p = self.package(resources={Key(BUFF, 0, 5): tuning_xml(s=5), Key(TRAIT, 0, 5): tuning_xml(s=5)})
        env = self.err("AMBIGUOUS", "package", "get", p, "5")
        self.assertEqual(len(env["error"]["details"]["candidates"]), 2)
        self.ok("package", "get", p, "trait:0:5")
        self.err("RESOURCE_NOT_FOUND", "package", "get", p, "6")

    def test_writes(self):
        p = self.package()
        f = self.write("x.bin", b"datos")
        before = self.read(p)
        self.err("USAGE", "package", "put", "1:0:1", f, "--package", p)
        r = self.ok("package", "put", "1:0:1", f, "--package", p, "--in-place", "--dry-run")
        self.assertTrue(r["dry_run"])
        self.assertEqual(self.read(p), before)
        r = self.ok("package", "put", "1:0:1", f, "--package", p, "--in-place")
        self.assertEqual(self.read(r["backup"]), before)
        r2 = self.ok("package", "remove", p, "1:0:1", "--in-place")
        self.assertNotEqual(r2["backup"], r["backup"])
        self.assertEqual(self.read(r["backup"]), before)
        out = self.path("o.package")
        self.ok("package", "put", "1:0:1", f, "--out", out)
        self.err("EXISTS", "package", "put", "1:0:1", f, "--out", out)
        self.ok("package", "put", "1:0:2", f, "--out", out, "--force")

    def test_dry_run_creates_nothing(self):
        p = self.package()
        for argv in (["package", "unpack", p, "--out", self.path("u")],
                     ["package", "extract", p, "--all", "--out", self.path("e")],
                     ["stbl", "create", "--name", "n", "--out", self.path("n.package")],
                     ["project", "init", self.path("pr"), "--name", "n"]):
            self.ok(*argv, "--dry-run")
        self.assertEqual(os.listdir(self.dir), ["a.package"])

    def test_protected_path(self):
        p = self.package("game/base.package")
        self.ok("config", "set", "game_folder", self.path("game"))
        before = self.read(p)
        self.err("PROTECTED_PATH", "package", "put", "1:0:1", p, "--package", p, "--in-place")
        self.err("PROTECTED_PATH", "package", "unpack", p, "--out", self.path("game", "x"))
        self.err("PROTECTED_PATH", "stbl", "create", "--name", "n", "--out",
                  self.path("other", "..", "GAME", "n.package") if os.name == "nt" else self.path("game", "n.package"))
        self.assertEqual(self.read(p), before)
        self.assertEqual(os.listdir(self.path("game")), ["base.package"])

    def test_extract_merge_diff(self):
        a = self.package()
        b = self.package("b.package", {BK: tuning_xml(value="99")})
        got = self.ok("package", "extract", a, "--all", "--decoded", "--out", self.path("e"))
        self.assertEqual(sorted(c["file"].split(".", 1)[1] for c in got["changes"]), ["stbl.json", "xml"])
        self.err("EXISTS", "package", "extract", a, "--all", "--out", self.path("e"), "--decoded")
        d = self.ok("package", "diff", a, b)
        self.assertEqual((d["changed"], d["removed"]), (1, 1))
        self.err("EXISTS", "package", "merge", a, b, "--out", self.path("m.package"))
        self.ok("package", "merge", a, b, "--out", self.path("m.package"), "--on-conflict", "last")
        self.assertIn(b">99<", self.get(self.path("m.package"), BK))

    def test_extract_single_file(self):
        p = self.package()
        data = self.get(p, Key(BUFF, 0, 1234567))
        out = self.path("x.simdata")
        self.assertFalse(self.ok("package", "extract", p, "d:1234567", "--out", out, "--dry-run")["written"])
        self.assertFalse(os.path.exists(out))
        self.assertTrue(self.ok("package", "extract", p, "d:1234567", "--out", out)["written"])
        self.assertEqual(self.read(out), data)
        self.write("x.simdata", b"otro")
        self.err("EXISTS", "package", "extract", p, "d:1234567", "--out", out)
        self.assertEqual(self.read(out), b"otro")
        self.ok("package", "extract", p, "d:1234567", "--out", out, "--force")
        self.assertEqual(self.read(out), data)
        os.makedirs(self.path("dir.d"))
        for argv, folder in ((["d:1234567"], "plain"), (["d:1234567"], "dir.d"), (["--all"], "all.x"),
                             (["--type", "buff"], "f.x"), (["d:1234567", "--type", "buff"], "sf.x")):
            self.ok("package", "extract", p, *argv, "--out", self.path(folder))
            self.assertTrue(os.listdir(self.path(folder)), folder)

    def test_validate(self):
        p = self.package(resources={Key(BUFF, 0, 9): tuning_xml(), Key(types.SIMDATA, 1, 9): simdata.encode(simdata_doc()),
                                    Key(types.STBL, 0, 1): b"nope"})
        got = self.ok("package", "validate", p)
        self.assertFalse(got["valid"])
        codes = {i["code"] for i in got["issues"]}
        self.assertEqual({"tuning_id_mismatch", "simdata_group", "malformed", "string_missing"} - codes, set())

    def test_unpack_build_roundtrip(self):
        p = self.package()
        self.ok("package", "unpack", p, "--out", self.path("u"))
        self.ok("package", "build", self.path("u"), "--out", self.path("r.package"))
        self.assertEqual(self.ok("package", "diff", p, self.path("r.package"))["identical"], True)

    def test_build_traversal(self):
        p = self.package()
        self.ok("package", "unpack", p, "--out", self.path("u"))
        self.write("secret", b"s")
        m = json.loads(self.read(self.path("u", "manifest.json")))
        for bad in ("../secret", self.path("secret"), "..\\secret"):
            m["resources"][0]["file"] = bad
            self.write("u/manifest.json", m)
            self.err("BAD_FORMAT", "package", "build", self.path("u"), "--out", self.path("r.package"))
        self.assertFalse(os.path.exists(self.path("r.package")))

    def test_corrupt_input(self):
        self.err("BAD_FORMAT", "package", "info", self.write("z.package", b""))
        self.err("FILE_NOT_FOUND", "package", "info", self.path("no.package"))


class StblCommands(Base):
    def test_flow(self):
        p = self.package()
        self.assertEqual(self.ok("stbl", "list", p)["items"][0]["count"], 2)
        self.ok("stbl", "set", p, "--key", "0xBEEF", "--text", "Hola", "--in-place")
        self.assertEqual(self.ok("stbl", "get", p, "--key", "0xBEEF")["items"][0]["text"], "Hola")
        self.ok("stbl", "remove", p, "--key", "0x1", "--in-place")
        self.assertEqual(self.ok("stbl", "get", p)["total"], 1)
        self.ok("stbl", "locales", p, "--fill", "--in-place")
        self.assertEqual(self.ok("stbl", "list", p)["total"], len(stbl.LOCALES))
        self.err("AMBIGUOUS", "stbl", "set", p, "--key", "0xBEEF", "--text", "x", "--in-place")
        self.ok("stbl", "set", p, "--all-locales", "--key", "0xBEEF", "--text", "x", "--in-place")

    def test_key_is_strict_hex(self):
        p = self.package()
        self.assertEqual(self.ok("stbl", "get", p, "--key", "beef")["items"][0]["text"], "Hello")
        before = self.read(p)
        for bad in ("saludo", "d:1", "0x", "1_0", "100000000", "-1"):
            self.err("BAD_VALUE", "stbl", "get", p, f"--key={bad}")
            self.err("BAD_VALUE", "stbl", "set", p, f"--key={bad}", "--text", "x", "--in-place")
            self.err("BAD_VALUE", "stbl", "remove", p, f"--key={bad}", "--in-place")
        self.assertEqual(self.read(p), before)

    def test_create_export_import(self):
        out = self.path("s.package")
        self.ok("stbl", "create", "--name", "mio", "--locale", "es-ES", "--strings", '{"saludo": "hola"}',
                "--out", out)
        js = self.path("t.json")
        self.ok("stbl", "export", out, "--out", js)
        doc = json.loads(self.read(js))
        self.assertEqual(doc["locale"], "es-ES")
        self.ok("stbl", "import", "@" + js, "--out", self.path("s2.package"))
        self.assertEqual(self.ok("stbl", "get", self.path("s2.package"))["items"][0]["text"], "hola")


class TuningAndSimdata(Base):
    def test_edit(self):
        p = self.package()
        self.assertEqual(self.ok("tuning", "get", p, BUFF_SEL, "--path", "weight")["tree"]["value"], "10")
        self.ok("tuning", "set", p, BUFF_SEL, "--path", "weight", "--value", "3", "--in-place")
        self.ok("tuning", "insert", p, BUFF_SEL, "--path", "items", "--xml", "<T>5</T>", "--in-place")
        self.ok("tuning", "replace", p, BUFF_SEL, "--path", "items/0", "--xml", "<T>6</T>", "--in-place")
        self.ok("tuning", "delete", p, BUFF_SEL, "--path", "title", "--in-place")
        root = tuning.parse(self.get(p, BK))
        self.assertEqual([tuning.value(e) for e in tuning.find(root, "items")], ["6", "5"])
        self.err("ITEM_NOT_FOUND", "tuning", "set", p, BUFF_SEL, "--path", "nada", "--value", "1", "--in-place")
        self.assertEqual(self.ok("tuning", "find", p, "--text", "mod:buff")["total"], 1)
        self.ok("tuning", "refs", p, BUFF_SEL)

    def test_create_clone(self):
        sim = self.write("s.json", simdata_doc())
        out = self.path("t.package")
        got = self.ok("tuning", "create", "--type", "trait", "--name", "yo:rasgo", "--class", "Trait",
                      "--module", "traits.traits", "--body", '<T n="a">1</T>', "--with-simdata", sim, "--out", out)
        inst = int(got["s"])
        group = types.simdata_group(TRAIT)
        self.assertEqual(set(self.keys(out)), {Key(TRAIT, 0, inst), Key(types.SIMDATA, group, inst)})
        self.assertTrue(self.ok("package", "validate", out)["valid"])
        sel = str(Key(types.SIMDATA, group, inst))
        self.ok("simdata", "set", out, sel, "--path", "weight", "--value", "8", "--in-place")
        self.assertEqual(self.ok("simdata", "get", out, sel, "--path", "weight")["value"], 8)
        self.ok("simdata", "clone", out, sel, "--new-name", "yo:otro", "--in-place")
        self.assertEqual(self.ok("package", "list", out, "--type", "simdata")["total"], 2)
        js = self.path("e.json")
        self.ok("simdata", "export", out, sel, "--out", js)
        self.ok("simdata", "import", "@" + js, "--key", sel, "--out", self.path("i.package"))
        self.assertEqual(self.get(out, Key.parse(sel)), self.get(self.path("i.package"), Key.parse(sel)))


class CasObjectImage(Base):
    def test_casp_object(self):
        ck = Key(types.CASP, 0, 3)
        od, co = Key(types.OBJD, 0, 4), Key(types.COBJ, 0, 4)
        p = self.package(resources={ck: casp_bytes(), od: objd_bytes(), co: cobj_bytes()})
        self.ok("casp", "set", p, str(ck), "--set", "price=7", "--in-place")
        self.assertEqual(self.ok("casp", "get", p, str(ck))["casp"]["price"], 7)
        self.ok("casp", "set-key", p, str(ck), "--index", "0", "--key", "dst_image:0:5", "--in-place")
        self.assertEqual(len(self.ok("object", "get", p, "4")["parts"]), 2)
        self.ok("object", "set", p, "4", "--set", "price=9", "--in-place")
        self.ok("object", "set", p, "4", "--set", "SimoleonPrice=11", "--in-place")
        parts = {x["part"]: x["data"] for x in self.ok("object", "get", p, "4")["parts"]}
        self.assertEqual((parts["cobj"]["price"], parts["objd"]["SimoleonPrice"]), (9, 11))

    def test_image(self):
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("sin Pillow")
        png = self.path("i.png")
        Image.new("RGBA", (8, 8), (255, 0, 0, 255)).save(png)
        out = self.path("i.package")
        self.ok("image", "import", png, "--key", "dst_image:0:1", "--out", out)
        self.assertEqual(self.ok("image", "info", out, "1")["width"], 8)
        self.ok("image", "export", out, "1", "--out", self.path("o.png"))
        with Image.open(self.path("o.png")) as im:
            self.assertEqual(im.size, (8, 8))
        self.assertTrue(images.info(self.get(out, Key(types.DST, 0, 1))))


def audio_of(path):
    with Package.open(path) as p:
        return [p.data(e) for e in p.entries]


class AudioScriptIndex(Base):
    def test_audio_needs_tool(self):
        from test_audio import mp3
        src, pkg = self.write("a.mp3", mp3()), self.path("a.package")
        sel = self.ok("audio", "import", src, "--type", "vocals", "--name", "n", "--out", pkg)["key"]
        with mock.patch.dict(os.environ, {"PATH": ""}):       # only WAV needs ffmpeg
            env = self.err("TOOL_MISSING", "audio", "export", pkg, sel, "--out", self.path("o.wav"))
            self.assertEqual(env["error"]["details"]["config_key"], "ffmpeg")
            self.ok("audio", "export", pkg, sel, "--out", self.path("n.mp3"), "--dry-run")
            self.assertFalse(os.path.exists(self.path("n.mp3")))
            self.ok("audio", "export", pkg, sel, "--out", self.path("o.mp3"))
        again = self.path("b.package")
        self.ok("audio", "import", self.path("o.mp3"), "--type", "vocals", "--name", "n", "--out", again)
        self.assertEqual(audio_of(again), audio_of(pkg))

    def test_audio_effects_pair(self):
        from s4aimod.res import audio
        from test_audio import mp3 as sound
        mp3 = self.write("a.mp3", sound())
        sns = audio.to_snr(mp3, single_block=False)
        args = ("audio", "import", mp3, "--type", "effects")
        with mock.patch.object(audio, "to_snr", return_value=sns):
            pkg = self.path("fx.package")
            got = self.ok(*args, "--instance", "5", "--group", "001407EC", "--out", pkg)
            keys = [Key(t, 0x1407EC, 5) for t in (0x01EEF63A, 0x01A527DB)]
            self.assertEqual([got["key"], got["header_key"]], [str(k) for k in keys])
            self.assertEqual([self.get(pkg, k) for k in keys], [sns, audio.header(sns)])

            out, head = self.path("01EEF63A_001407EC_05.sns"), self.path("01A527DB_001407EC_05.snr")
            self.ok(*args, "--out", out, "--dry-run")
            self.assertFalse(os.path.exists(out) or os.path.exists(head))
            self.write("01A527DB_001407EC_05.snr", b"ajeno")
            self.err("EXISTS", *args, "--out", out)
            self.assertFalse(os.path.exists(out))
            self.ok(*args, "--out", out, "--force")
            self.assertEqual([self.read(out), self.read(head)], [sns, audio.header(sns)])

            with mock.patch.object(audio, "length", side_effect=[audio.info(sns)["samples"], None]):
                for warnings in (0, 1):
                    env, _ = self.run_cli(*args, "--loop", "--out", out, "--force")
                    self.assertEqual((env["ok"], len(env["warnings"])), (True, warnings))
                    self.assertEqual(self.read(head), audio.header(sns, loop=True))
            self.err("USAGE", "audio", "import", mp3, "--type", "vocals", "--loop", "--name", "n", "--out", pkg)

    def test_script_new_and_info(self):
        py = self.path("m.py")
        self.ok("script", "new", "Mi Mod", "--creator", "Yo", "--out", py)
        self.assertIn(b"inject_to", self.read(py))
        self.err("BAD_FORMAT", "script", "info", self.write("x.ts4script", b"no zip"))
        # under 3.7 without configuration the interpreter itself would be used (see test_compat)
        other = mock.Mock(version_info=(3, 11, 0))
        with mock.patch.object(config, "sys", other):
            self.err("TOOL_MISSING", "script", "compile", self.dir, "--out", self.path("o.ts4script"))

    def text(self, *argv):
        """What is written to stdout."""
        raw = io.BytesIO()
        with mock.patch.object(sys, "stdout", io.TextIOWrapper(raw, encoding="ascii")) as out, \
                mock.patch.dict(os.environ, {"S4AIMOD_CONFIG": self.cfg}):
            self.assertEqual(cli.main([str(a) for a in argv]), 0)
            out.flush()
        return raw.getvalue().decode("utf-8")

    def test_index_and_override(self):
        game = self.path("game")
        os.makedirs(game)
        self.package("game/base.package")
        db = self.path("ix.sqlite")
        self.err("FILE_NOT_FOUND", "index", "search", "--db", db)
        self.assertEqual(self.ok("index", "build", "--folder", "game=" + game, "--db", db)["resources"], 2)
        self.assertEqual(self.ok("index", "search", "--type", "buff", "--db", db)["total"], 1)
        self.assertEqual(self.ok("index", "search", "--limit", "0", "--db", db)["total"], 2)
        got = self.ok("index", "search", "mod:", "buff:mod:buff", "nada", "--db", db)["queries"]
        self.assertEqual([q["total"] for q in got], [1, 1, 0])
        self.assertEqual(self.text("index", "search", "mod:", "--db", db),
                         "# mod:: 1\nbuff:0:12D687 1234567 mod:buff Buff\n")
        self.assertEqual(json.loads(self.text("index", "search", "mod:", "--full", "--db", db))["data"]
                         ["queries"][0]["items"][0]["package"], os.path.join(game, "base.package"))
        self.err("USAGE", "index", "search", "a", "--name", "b", "--db", db)
        for sel in ("mod:buff", "buff:mod:buff", "MOD:BUF", "1234567", "d:1234567", BUFF_SEL):
            (i,) = self.ok("tuning", "show", sel, "--db", db)["items"]
            self.assertEqual(i["key"], BUFF_SEL, sel)
        self.assertEqual(self.text("tuning", "show", "mod:buff", "nada", "--db", db),
                         "# aviso: no hay ningún tuning que se llame: nada\n## buff:0:12D687 mod:buff\n"
                         "I mod:buff c=Buff i=buff m=buffs.buff s=1234567\n T weight: 10\n"
                         " T title: 0x0000BEEF  # 'Hello'\n L items\n  T: 77777  # otro\n")
        (i,) = self.ok("tuning", "show", "mod:buff", "--path", "items", "--xml", "--limit", "1", "--db", db)["items"]
        self.assertEqual((i["text"], i["more_lines"]), ('<L n="items">', 2))
        self.err("ITEM_NOT_FOUND", "tuning", "show", "nada", "--db", db)
        self.ok("index", "conflicts", "--db", db)
        self.assertTrue(self.ok("index", "where", BUFF_SEL, "--db", db)["items"])
        for n, sel in enumerate((BUFF_SEL, "d:1234567", "buff:0:12d687", STBL_SEL)):
            out = self.path(f"o{n}.package")
            self.ok("override", sel, "--db", db, "--out", out)
            self.assertEqual(len(self.keys(out)), 1, sel)

    def test_override_exact_group_0(self):
        # group 0 accepts any, but if that exact key exists it takes precedence
        lods = [Key(0x01D10F34, g, 5) for g in (1, 0)]
        out = self.path("o.package")
        game = self.package("g.package", {lods[0]: b"a", lods[1]: b"b"})
        self.ok("override", str(lods[1]), "--from", game, "--out", out)
        self.assertEqual(set(self.keys(out)), {lods[1]})
        self.err("AMBIGUOUS", "override", "5", "--from", game, "--out", self.path("p.package"))

    def test_override_from_combined(self):
        import xml.etree.ElementTree as ET
        from s4aimod.res import combined
        root = ET.Element("combined")
        i = ET.SubElement(ET.SubElement(root, "R", {"n": "buff"}), "I",
                          {"c": "Buff", "i": "buff", "m": "buffs.buff", "n": "b", "s": "42"})
        ET.SubElement(i, "T", {"n": "weight"}).text = "3"
        sk = Key(types.SIMDATA, types.simdata_group(BUFF), 42)
        game = self.package("g.package", {Key(types.COMBINED_TUNING, 0, 1): combined.pack(root),
                                          sk: simdata.encode(simdata_doc())})
        out = self.path("o.package")
        got = self.ok("override", "buff:0:2A", "--from", game, "--out", out)
        self.assertEqual(got["origin"], "combined")
        self.assertEqual(set(self.keys(out)), {Key(BUFF, 0, 42), sk})
        self.err("RESOURCE_NOT_FOUND", "override", "43", "--from", game, "--out", self.path("p.package"))


class Project(Base):
    def test_resources_folder(self):
        pr = self.path("pr")
        self.ok("project", "init", pr, "--name", "n", "--creator", "Yo")
        self.assertTrue(os.path.isdir(self.path("pr", "resources")))
        os.remove(self.path("pr", "scripts", "yo_n.py"))
        a, b = Key(0x015A1849, 0, 1), Key(BUFF, 0, 2)
        self.write("pr/resources/015A1849_00000000_0000000000000001.geom", b"geo")
        self.write("pr/resources/sub/buff_0_2.xml", b"<raw/>")
        out = self.path("o.package")
        self.assertEqual(self.ok("project", "build", pr, "--out", out)["resources"], 2)
        self.assertEqual((self.get(out, a), self.get(out, b)), (b"geo", b"<raw/>"))
        dup = self.write("pr/tuning/b.xml", tuning_xml(name="yo:b", s=2))
        self.err("EXISTS", "project", "build", pr, "--force")
        os.remove(dup)
        bad = self.write("pr/resources/malo.bin", b"x")
        env = self.err("BAD_VALUE", "project", "build", pr, "--force")
        self.assertEqual(env["error"]["details"]["file"], os.path.normpath(bad))

    def test_string_files_without_name_share_a_table(self):
        pr = self.path("pr")
        self.ok("project", "init", pr, "--name", "n", "--creator", "Yo")
        os.remove(self.path("pr", "scripts", "yo_n.py"))
        self.write("pr/strings/en-US.json", {"locale": "en-US", "strings": {"0x1": "Hi"}})
        self.write("pr/strings/es-ES.json", {"locale": "es-ES", "strings": {"0x1": "Hola"}})
        self.write("pr/strings/otro.json", {"locale": "es-ES", "strings": {"0x2": "Silla"}})
        out = self.path("o.package")
        self.assertEqual(self.ok("project", "build", pr, "--out", out)["resources"], len(stbl.LOCALES))
        with Package.open(out) as p:
            got = {stbl.locale(e.key.instance): {k: t for k, _, t in stbl.decode(p.data(e))} for e in p.entries}
        self.assertEqual(got["es-ES"], {1: "Hola", 2: "Silla"})
        self.assertEqual(got["en-US"], {1: "Hi", 2: "Silla"})       # what is missing is filled in
        self.assertEqual(got["fr-FR"], got["en-US"])
        self.write("pr/strings/mal.json", {"locale": "es-ES", "strings": {"0x1": "Adiós"}})
        self.err("EXISTS", "project", "build", pr, "--out", out, "--force")

    def test_validate_warns_of_a_key_in_two_tables(self):
        def table(inst, text):
            return Key(types.STBL, 0, stbl.with_locale(inst, 0x13)), stbl.encode([(1, 0, text)])
        path = self.package("d.package", dict([table(1, "Hola"), table(2, "Hi")]))
        codes = [i["code"] for i in self.ok("package", "validate", path)["issues"]]
        self.assertEqual(codes, ["duplicate_string_tables"])
        same = self.package("s.package", dict([table(1, "Hola"), table(2, "Hola")]))
        self.assertEqual(self.ok("package", "validate", same)["issues"], [])

    def test_build_install(self):
        pr = self.path("pr")
        self.ok("project", "init", pr, "--name", "Mi Mod", "--creator", "Yo")
        self.write("pr/tuning/b.xml", tuning_xml(name="yo:b", s=55, value="1"))
        self.write("pr/tuning/b.simdata.json", simdata_doc())
        self.write("pr/strings/main.json", {"locale": "en-US", "strings": {"0xBEEF": "Hi"}})
        os.remove(self.path("pr", "scripts", "yo_mi_mod.py"))
        got = self.ok("project", "build", pr)
        self.assertEqual(got["resources"], 2 + len(stbl.LOCALES))
        self.err("EXISTS", "project", "build", pr)
        self.ok("project", "build", pr, "--force")
        mods = self.path("Mods")
        os.makedirs(mods)
        self.ok("config", "set", "mods_folder", mods)
        self.ok("project", "install", pr, "--dry-run")
        self.assertEqual(os.listdir(mods), [])
        self.ok("project", "install", pr)
        self.assertEqual(os.listdir(os.path.join(mods, "Yo_Mi_Mod")), ["Yo_Mi_Mod.package"])
        self.err("EXISTS", "project", "install", pr)

    def test_deploy_and_notes(self):
        pr = self.path("pr")
        self.ok("project", "init", pr, "--name", "n", "--creator", "Yo")
        self.assertIn(b"## Research notes", self.read(self.path("pr", "README.md")))
        self.write("pr/README.md", "mis notas")
        self.ok("project", "init", pr, "--name", "n", "--creator", "Yo", "--force")
        self.assertEqual(self.read(self.path("pr", "README.md")), b"mis notas")
        os.remove(self.path("pr", "scripts", "yo_n.py"))
        self.write("pr/tuning/b.xml", tuning_xml(name="yo:b", s=55, value="1"))
        self.ok("config", "set", "mods_folder", self.path("nada"))
        self.err("TOOL_MISSING", "project", "deploy", pr)
        self.assertFalse(os.path.exists(self.path("pr", "build")))
        mods = self.path("Mods")
        os.makedirs(mods)
        self.ok("config", "set", "mods_folder", mods)
        dest = self.path("Mods", "Yo_n", "Yo_n.package")
        dry = self.ok("project", "deploy", pr, "--dry-run")
        self.assertEqual(dry["changes"][-1]["to"], dest)
        self.assertEqual(os.listdir(mods), [])
        self.ok("project", "deploy", pr)
        first = self.read(dest)
        self.write("pr/tuning/b.xml", tuning_xml(name="yo:b", s=55, value="2"))
        got = self.ok("project", "deploy", pr)          # again, without --force
        self.assertEqual(got["path"], os.path.dirname(dest))
        self.assertNotEqual(self.read(dest), first)

    def test_removed_scripts_leave_nothing_stale(self):
        pr = self.path("pr")
        self.ok("project", "init", pr, "--name", "n", "--creator", "Yo")
        self.write("pr/tuning/b.xml", tuning_xml(name="yo:b", s=55))
        # leftovers of a previous build with scripts
        old = os.path.normpath(self.write("pr/build/Yo_n.ts4script", b"viejo"))
        copied = os.path.normpath(self.write("Mods/Yo_n/Yo_n.ts4script", b"viejo"))
        os.remove(self.path("pr", "scripts", "yo_n.py"))
        self.ok("config", "set", "mods_folder", self.path("Mods"))
        env, _ = self.run_cli("project", "build", pr)
        self.assertTrue(env["ok"], env)
        self.assertIn(old, " ".join(env["warnings"]))
        env, _ = self.run_cli("project", "install", pr, "--force")
        self.assertEqual([c["to"] for c in env["data"]["changes"]], [self.path("Mods", "Yo_n", "Yo_n.package")])
        self.assertIn(copied, " ".join(env["warnings"]))
        self.assertEqual(self.read(copied), b"viejo")       # nothing is deleted in Mods
        got = self.ok("project", "build", pr, "--force", "--dry-run")
        self.assertIn({"action": "remove", "path": old}, got["changes"])
        self.assertTrue(os.path.isfile(old))
        self.ok("project", "build", pr, "--force")
        self.assertFalse(os.path.exists(old))


if __name__ == "__main__":
    unittest.main()
