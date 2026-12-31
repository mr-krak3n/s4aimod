"""`object clone` command on a synthetic index."""

import json
import os
import unittest
from unittest import mock

from helpers import Base, cobj_bytes, objd_bytes, simdata_doc, tuning_xml
from test_material import matd, ref_data

from s4aimod import objclone
from s4aimod.core import types
from s4aimod.core.dbpf import Key
from s4aimod.core.hashing import fnv32, high_bit64
from s4aimod.res import objects, simdata, stbl, tuning
from s4aimod.res.rcol import Rcol

GROUP = 0x80000000
CHAIR = Key(types.OBJD, 0x10, 0x100)
COBJ = Key(types.COBJ, 0x10, 0x100)
BIG = Key(types.OBJD, 0x10, 0x200)
TWIN1, TWIN2 = Key(types.OBJD, 0x10, 0x301), Key(types.OBJD, 0x10, 0x302)
MODL = Key(0x01661233, 0, 0x55)
MLOD = Key(0x01D10F34, 0x10000, 0x55)
LIGHT = Key(0x03B4C61D, 0, 0x55)
TCAM = Key(0x16CA6BC4, 0, 0x55)
TEX = Key(types.DST, 0, 0x77)
TID = 4000
OBJECT = types.TUNING_IDS["object"]
TUNE = Key(OBJECT, 0, TID)
SIM = Key(types.SIMDATA, types.simdata_group(OBJECT), TID)
SEED = "Yo:Mi silla"
N = high_bit64(SEED)


def objd(name, model=MODL):
    o = objects.Objd(objd_bytes())
    o.set("Name", name)
    o.set("Tuning", "object_Silla")
    o.set("TuningId", TID)
    o.set("Model", [str(model)])
    return o.encode()


def rcol(key, chunk, external=()):
    return Rcol(1, 0, [key], list(external), [chunk]).pack()


def res_name(folder, key):
    return f"{folder}/{str(key).replace(':', '_')}.{'dst' if folder == 'images' else types.ext(key.type)}"


class CloneBase(Base):
    def setUp(self):
        super().setUp()
        self.project = self.path("proyecto")
        self.write("proyecto/s4aimod.json", {"name": "mod", "creator": "Yo"})
        self.db = self.path("index.sqlite")
        self.base = {CHAIR: objd("silla"), COBJ: cobj_bytes(), BIG: objd("silla_grande"),
                     TWIN1: objd("gemela"), TWIN2: objd("gemela"),
                     MODL: rcol(MODL, b"MODL", [MLOD]), MLOD: rcol(MLOD, matd(ref_data(TEX))),
                     LIGHT: rcol(LIGHT, b"LITE"), TEX: b"textura", TUNE: tuning_xml("object_Silla", TID, "object"),
                     SIM: simdata.encode(simdata_doc("object_Silla"))}
        self.extra = {}                 # package name (under game/) -> resources

    def index(self, mods=None):
        for name, resources in [("full.package", self.base), *self.extra.items()]:
            os.makedirs(os.path.dirname(self.path("game", name)), exist_ok=True)
            self.package(os.path.join("game", name), resources)
        folders = ["--folder", "game=" + self.path("game")]
        if mods:
            os.makedirs(self.path("mods"))
            self.package(os.path.join("mods", "m.package"), mods)
            folders += ["--folder", "mods=" + self.path("mods")]
        self.ok("index", "build", *folders, "--db", self.db)

    def argv(self, sel, *more):
        return ["object", "clone", sel, "--project", self.project, "--name", "Mi silla", "--db", self.db, *more]

    def file(self, rel):
        return self.read(os.path.join(self.project, rel))

    def tree(self):
        return sorted(os.path.relpath(os.path.join(r, f), self.project).replace(os.sep, "/")
                      for r, _, names in os.walk(self.project) for f in names)


class CloneCli(CloneBase):
    """The cloning logic is replaced by a double."""

    def setUp(self):
        super().setUp()
        self.calls = []

        def fake(source, read, siblings, seed, price=None, tuning=None, textures=True):
            call = {"source": source, "seed": seed, "price": price, "tuning": tuning, "textures": textures,
                    "objd": read(source), "modl": read(MODL), "light": read(LIGHT), "missing": read(TCAM),
                    "siblings": siblings(0x55)}
            self.calls.append(call)
            new = Key(types.OBJD, GROUP, high_bit64(seed))
            return objclone.Clone(
                key=new, resources={new: call["objd"]},
                images={Key(types.DST, GROUP, 9): b"tex"} if textures else {}, name_key=fnv32(seed + ":name"),
                description_key=2,
                original={"name": "silla", "price": 10, "name_key": 0xAAA, "description_key": 0xBBB,
                          "tuning": "object_Silla", "tuning_id": TID},
                mapping={source: new}, warnings=["aviso del clon"])

        patcher = mock.patch.object(objclone, "clone", fake)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_selectors(self):
        self.index()
        for sel in ("silla", "100", "d:256", str(CHAIR)):
            self.ok(*self.argv(sel, "--dry-run"))
            self.assertEqual(self.calls[-1]["source"], CHAIR, sel)
        env = self.err("AMBIGUOUS", *self.argv("gemela"))
        self.assertEqual(sorted(c["key"] for c in env["error"]["details"]["candidates"]), [str(TWIN1), str(TWIN2)])
        for sel in ("sill", "999", str(Key(types.OBJD, 0x11, 0x100))):
            self.err("RESOURCE_NOT_FOUND", *self.argv(sel))
        self.err("BAD_VALUE", *self.argv(str(MODL)))

    def test_mods_only_object_not_found(self):
        mod = Key(types.OBJD, 0x10, 0x900)
        self.index(mods={mod: objd("de_mod")})
        self.err("RESOURCE_NOT_FOUND", *self.argv("de_mod"))
        self.err("RESOURCE_NOT_FOUND", *self.argv(str(mod)))

    def test_delta_empty_and_deleted(self):
        self.base[TCAM] = b""                           # empty everywhere: neither read nor listed
        self.extra["Delta/d.package"] = {MODL: b"delta", LIGHT: b""}
        self.index()
        self.ok(*self.argv("silla", "--dry-run"))
        call = self.calls[-1]
        self.assertEqual(call["modl"], b"delta")
        self.assertEqual(call["light"], self.base[LIGHT])      # the delta copy is empty: the next one
        self.assertIsNone(call["missing"])
        self.assertIn(LIGHT, call["siblings"])
        self.assertNotIn(TCAM, call["siblings"])

    def test_report_strings_and_options(self):
        self.index()
        env, code = self.run_cli(*self.argv("silla", "--price", "99"))
        self.assertEqual(code, 0, env)
        data = env["data"]
        self.assertEqual(env["warnings"], ["aviso del clon"])
        self.assertEqual((data["key"], data["written"]), (str(Key(types.OBJD, GROUP, N)), True))
        self.assertEqual((data["original"]["name_key"], data["original"]["tuning_id"]), ("0x00000AAA", str(TID)))
        self.assertEqual((self.calls[-1]["seed"], self.calls[-1]["price"], self.calls[-1]["tuning"]), (SEED, 99, None))
        self.assertEqual(self.tree(), sorted([
            "s4aimod.json", "strings/Mi_silla.json", res_name("images", Key(types.DST, GROUP, 9)),
            res_name("resources", Key(types.OBJD, GROUP, N))]))
        doc = json.loads(self.file("strings/Mi_silla.json").decode("utf-8"))
        self.assertEqual((doc["locale"], [s["text"] for s in doc["strings"]]), ("en-US", ["Mi silla", ""]))
        self.ok(*self.argv("silla", "--force", "--title", "Silla roja", "--description", "Cómoda",
                           "--locale", "es-ES", "--no-textures"))
        self.assertFalse(self.calls[-1]["textures"])
        doc = json.loads(self.file("strings/Mi_silla.json").decode("utf-8"))
        self.assertEqual((doc["locale"], [s["text"] for s in doc["strings"]]), ("es-ES", ["Silla roja", "Cómoda"]))

    def test_exists_force_and_dry_run(self):
        self.index()
        out = self.ok(*self.argv("silla", "--dry-run", "--own-tuning"))
        self.assertTrue(out["dry_run"])
        self.assertFalse(out["written"])
        self.assertEqual(self.tree(), ["s4aimod.json"])
        self.ok(*self.argv("silla"))
        before = self.tree()
        os.remove(os.path.join(self.project, before[0]))
        self.err("EXISTS", *self.argv("silla"))
        self.assertEqual(self.tree(), before[1:])     # nothing half done
        out = self.ok(*self.argv("silla", "--force", "--title", "Otra"))
        self.assertEqual({c["action"] for c in out["changes"]}, {"create", "replace"})
        self.assertEqual(self.tree(), before)
        self.assertIn(b"Otra", self.file("strings/Mi_silla.json"))

    def test_foreign_strings_are_kept(self):
        self.index()
        self.write("proyecto/strings/Mi_silla.json", b"mio")
        self.ok(*self.argv("silla", "--force"))
        self.assertEqual(self.file("strings/Mi_silla.json"), b"mio")
        self.assertEqual(sum(f.startswith("strings/") for f in self.tree()), 2)

    def test_own_texture_is_kept(self):
        self.index()
        png = "images/" + str(Key(types.DST, GROUP, 9)).replace(":", "_") + ".png"
        self.write("proyecto/" + png, b"png")
        self.err("EXISTS", *self.argv("silla"))
        self.ok(*self.argv("silla", "--force"))
        self.assertEqual([f for f in self.tree() if f.startswith("images/")], [png])

    def test_own_tuning(self):
        self.index()
        self.ok(*self.argv("silla", "--own-tuning"))
        self.assertEqual(self.calls[-1]["tuning"], (SEED, N))
        root = tuning.parse(self.file("tuning/Mi_silla.xml"))
        self.assertEqual((root.get("n"), root.get("s"), root.get("i")), (SEED, str(N), "object"))
        self.assertEqual(simdata.decode(self.file("tuning/Mi_silla.simdata"))["instances"][0]["name"], SEED)

    def test_own_tuning_without_simdata(self):
        del self.base[SIM]
        self.index()
        self.ok(*self.argv("silla", "--own-tuning"))
        self.assertIn("tuning/Mi_silla.xml", self.tree())
        self.assertNotIn("tuning/Mi_silla.simdata", self.tree())

    def test_bad_arguments(self):
        self.index()
        self.err("BAD_VALUE", *self.argv("silla", "--price", "-1"))
        self.err("BAD_VALUE", *self.argv("silla", "--name", "a\x01b"))
        self.err("BAD_VALUE", *self.argv("silla", "--locale", "xx"))
        self.err("FILE_NOT_FOUND", "object", "clone", "silla", "--project", self.path("no"), "--name", "x")
        self.assertEqual(self.calls, [])


class CloneEndToEnd(CloneBase):
    def test_similar_names_do_not_collide(self):
        self.index()
        for name in ("Mi silla", "Mi-silla", "日本", "中文", "x" * 252):
            self.ok(*self.argv("silla", "--own-tuning", "--name", name))
            self.ok(*self.argv("silla", "--own-tuning", "--name", name, "--force"))
        for folder, per_clone in (("strings/", 1), ("tuning/", 2)):
            self.assertEqual(sum(f.startswith(folder) for f in self.tree()), 5 * per_clone)
        self.ok("project", "build", self.project)

    def test_force_with_other_object_removes_leftovers(self):
        self.extra["b.package"] = {BIG: objd_bytes(), Key(types.COBJ, 0x10, 0x200): cobj_bytes()}
        self.index()
        self.ok(*self.argv(str(CHAIR), "--own-tuning"))
        before = self.tree()
        self.err("EXISTS", *self.argv(str(BIG)))
        out = self.ok(*self.argv(str(BIG), "--force", "--dry-run"))
        self.assertEqual(self.tree(), before)
        gone = [c["file"] for c in out["changes"] if c["action"] == "delete"]
        self.assertEqual(len(gone), 3)              # MODL, MLOD and light of the chair
        self.ok(*self.argv(str(BIG), "--force"))
        self.assertEqual(self.tree(), [f for f in before if f not in gone])

    def test_damaged_object(self):
        self.base[CHAIR] = self.base[CHAIR][:-3]
        self.index()
        self.err("BAD_FORMAT", *self.argv(str(CHAIR)))

    def test_clone_and_build(self):
        self.index()
        out = self.ok(*self.argv("silla", "--own-tuning", "--price", "77"))
        self.ok("project", "build", self.project)
        built = os.path.join(self.project, "build", "Yo_mod.package")
        new = {k: Key(k.type, g, N) for k, g in ((CHAIR, GROUP), (COBJ, GROUP), (MODL, 0), (MLOD, 0x10000),
                                                  (LIGHT, 0))}
        tex = Key(types.DST, GROUP, high_bit64(f"{SEED}:{TEX}"))
        keys = self.keys(built)
        tables = {k for k in keys if k.type == types.STBL}
        self.assertEqual(set(keys) - tables, {*new.values(), tex, Key(OBJECT, 0, N),
                                              Key(types.SIMDATA, SIM.group, N)})
        self.assertEqual(out["key"], str(new[CHAIR]))
        props = objects.Objd(self.get(built, new[CHAIR])).as_dict()
        self.assertEqual((props["Name"], props["Model"], props["SimoleonPrice"], props["Tuning"],
                          props["TuningId"] % (1 << 64)), ("Yo_Mi silla", [str(new[MODL])], 77, SEED, N))
        self.assertEqual(Rcol.parse(self.get(built, new[MODL])).external, [new[MLOD]])
        self.assertIn(tex.instance.to_bytes(8, "little"), self.get(built, new[MLOD]))
        self.assertEqual(self.get(built, tex), b"textura")
        rows = {k: text for k, _, text in stbl.decode(self.get(built, min(tables, key=lambda k: k.instance)))}
        self.assertEqual(rows, {fnv32(f"{SEED}:name"): "Mi silla", fnv32(f"{SEED}:description"): ""})


if __name__ == "__main__":
    unittest.main()
