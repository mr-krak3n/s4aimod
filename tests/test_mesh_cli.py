"""`mesh` commands, with fake codecs and Blender: only the CLI is tested here."""

import json
import os
import sys
import types as modules
import unittest
from unittest import mock

from helpers import Base

from s4aimod.commands.common import Ctx
from s4aimod.core.dbpf import Key
from s4aimod.res import meshdoc

MODL = Key(0x01661233, 0, 0x55)
LOD0 = Key(0x01D10F34, 0, 0x55)
LOD1 = Key(0x01D10F34, 1, 0x55)
GEOM = Key(0x015A1849, 0, 0x77)
OTHER = Key(0x00B2D882, 0, 0x77)


def triangle(x=0.0):
    return {"index": 0, "name": "g", "positions": [x, 0, 0, 1, 0, 0, 0, 1, 0], "normals": None, "uvs": [],
            "colors": [], "bones": [], "weights": None, "triangles": [0, 1, 2]}


def codec(kind):
    """The test resource is the x coordinate of the first vertex, as text."""
    m = modules.ModuleType("falso")
    m.info = lambda data, lod=None: {"groups": [{"index": 0}], "lod": lod}
    m.to_doc = lambda data, key, lod=None: meshdoc.new(kind, key, [triangle(float(data))], lod)

    def from_doc(data, doc, lod=None):
        x = float(doc["groups"][0]["positions"][0])
        if x == float(data):
            return data, []
        return str(x).encode(), [{"group": 0, "vertices": [3, 3], "triangles": [1, 1]}]
    m.from_doc = from_doc
    return m


class MeshCli(Base):
    def setUp(self):
        super().setUp()
        self.blender = modules.ModuleType("falso")
        self.blender.export = mock.Mock(side_effect=lambda exe, doc, path: self.write(path, b"BLENDER"))
        self.blender.import_ = mock.Mock(
            return_value=(meshdoc.new("object", str(LOD0), [triangle(5.0)]), ["objeto ignorado"]))
        for patcher in (mock.patch.dict(sys.modules, {"s4aimod.res.mlod": codec("object"),
                                                      "s4aimod.res.geom": codec("cas"),
                                                      "s4aimod.blender": self.blender}),
                        mock.patch.object(Ctx, "need", return_value="blender.exe")):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.pkg = self.package(resources={MODL: b"1.0", LOD0: b"2.0", GEOM: b"3.0", OTHER: b"dds"})

    def doc(self, kind="object", key=LOD0, x=9.0, lod=None):
        return self.write("m.json", meshdoc.new(kind, str(key), [triangle(x)], lod))

    def test_info_and_selectors(self):
        out = self.ok("mesh", "info", self.pkg, str(MODL), "--lod", "1")
        self.assertEqual((out["type"], out["size"], out["lod"]), ("model", 3, 1))
        # the instance alone does not confuse the GEOM with the image that shares it
        self.assertEqual(self.ok("mesh", "info", self.pkg, "77")["key"], str(GEOM))
        env = self.err("AMBIGUOUS", "mesh", "info", self.pkg, "55")
        self.assertEqual(len(env["error"]["details"]["candidates"]), 2)
        self.err("BAD_VALUE", "mesh", "info", self.pkg, str(OTHER))
        self.err("RESOURCE_NOT_FOUND", "mesh", "info", self.pkg, "99")
        self.err("RESOURCE_NOT_FOUND", "mesh", "info", self.pkg, str(LOD1))

    def test_export_json(self):
        out = self.path("o.json")
        self.assertTrue(self.ok("mesh", "export", self.pkg, str(GEOM), "--out", out)["written"])
        self.assertEqual(meshdoc.validate(json.loads(self.read(out)))["kind"], "cas")
        self.err("EXISTS", "mesh", "export", self.pkg, str(GEOM), "--out", out)
        self.ok("mesh", "export", self.pkg, str(GEOM), "--out", out, "--force")
        self.blender.export.assert_not_called()

    def test_export_blend(self):
        out = self.path("o.blend")
        self.assertTrue(self.ok("mesh", "export", self.pkg, str(LOD0), "--out", out, "--dry-run")["dry_run"])
        self.blender.export.assert_not_called()
        self.assertEqual(self.ok("mesh", "export", self.pkg, str(LOD0), "--out", out)["size"], 7)
        self.assertEqual(self.blender.export.call_args[0][0], "blender.exe")
        self.err("BAD_VALUE", "mesh", "export", self.pkg, str(LOD0), "--out", self.path("o.obj"))
        self.ok("config", "set", "game_folder", self.path("juego"))
        self.err("PROTECTED_PATH", "mesh", "export", self.pkg, str(LOD0), "--out", self.path("juego", "o.blend"))

    def test_import_json(self):
        out = self.ok("mesh", "import", self.doc(), "--package", self.pkg, "--in-place")
        self.assertEqual(out["changes"], [{"group": 0, "vertices": [3, 3], "triangles": [1, 1]}])
        self.assertEqual((out["written"], out["key"], self.get(self.pkg, LOD0)), (True, str(LOD0), b"9.0"))
        self.assertEqual(self.get(out["backup"], LOD0), b"2.0")

    def test_import_without_changes(self):
        before = self.read(self.pkg)
        out = self.ok("mesh", "import", self.doc(x=2.0), "--package", self.pkg, "--in-place")
        self.assertEqual((out["changes"], out["written"]), ([], False))
        self.assertEqual(self.read(self.pkg), before)

    def test_import_key_and_lod(self):
        new = self.path("new.package")
        out = self.ok("mesh", "import", self.doc(lod=2), "--package", self.pkg, "--out", new,
                      "--key", str(MODL), "--lod", "0")
        self.assertEqual((out["key"], out["lod"]), (str(MODL), 0))
        self.assertEqual((self.get(new, MODL), self.get(new, LOD0), self.get(self.pkg, MODL)),
                         (b"9.0", b"2.0", b"1.0"))
        out = self.ok("mesh", "import", self.doc(lod=2), "--package", self.pkg, "--in-place", "--dry-run")
        self.assertEqual(out["lod"], 2)
        self.assertEqual(self.get(self.pkg, LOD0), b"2.0")

    def test_import_blend(self):
        blend = self.write("m.blend", b"BLENDER")
        env, code = self.run_cli("mesh", "import", blend, "--package", self.pkg, "--in-place")
        self.assertEqual((code, env["warnings"]), (0, ["objeto ignorado"]), env)
        self.assertEqual(self.get(self.pkg, LOD0), b"5.0")
        self.assertEqual(self.read(blend), b"BLENDER")
        self.err("USAGE", "mesh", "import", blend, "--package", self.pkg, "--out", blend, "--force")
        self.err("FILE_NOT_FOUND", "mesh", "import", self.path("no.blend"), "--package", self.pkg, "--in-place")

    def test_import_errors(self):
        env = self.err("RESOURCE_NOT_FOUND", "mesh", "import", self.doc(key=LOD1), "--package", self.pkg,
                       "--in-place")
        self.assertIn(f"s4aimod-cli override {LOD1} --from", env["error"]["message"])
        self.err("BAD_VALUE", "mesh", "import", self.doc(kind="cas"), "--package", self.pkg, "--in-place")
        self.err("BAD_VALUE", "mesh", "import", self.doc(key=OTHER), "--package", self.pkg, "--in-place")
        self.err("BAD_VALUE", "mesh", "import", self.write("x.json", {"a": 1}), "--package", self.pkg,
                 "--in-place")
        self.err("USAGE", "mesh", "import", self.doc(), "--package", self.pkg)

    def project(self, resources=None):
        self.write("p/s4aimod.json", {"name": "n", "creator": "c"})
        for key, data in (resources or {MODL: b"1.0", LOD0: b"2.0", GEOM: b"3.0", OTHER: b"dds"}).items():
            self.write(f"p/resources/{str(key).replace(':', '_')}.bin", data)
        return self.path("p")

    def resource(self, key):
        return self.path("p", "resources", str(key).replace(":", "_") + ".bin")

    def test_project_info_and_export(self):
        folder = self.project()
        self.write("p/resources/notas.txt", b"x")
        out = self.ok("mesh", "info", folder, str(MODL))
        self.assertEqual((out["key"], out["size"]), (str(MODL), 3))
        self.assertEqual(self.ok("mesh", "info", folder, "77")["key"], str(GEOM))
        env = self.err("AMBIGUOUS", "mesh", "info", folder, "55")
        self.assertEqual(len(env["error"]["details"]["candidates"]), 2)
        self.err("BAD_VALUE", "mesh", "info", folder, str(OTHER))
        self.err("RESOURCE_NOT_FOUND", "mesh", "info", folder, str(LOD1))
        out = self.path("o.json")
        self.ok("mesh", "export", folder, str(GEOM), "--out", out)
        self.assertEqual(meshdoc.validate(json.loads(self.read(out)))["kind"], "cas")
        os.makedirs(self.path("vacia"))
        self.err("FILE_NOT_FOUND", "mesh", "info", self.path("vacia"), "55")
        self.write(f"p/resources/{str(GEOM).replace(':', '_')}.geom", b"3.0")
        self.err("EXISTS", "mesh", "info", folder, str(GEOM))

    def test_project_import(self):
        folder = self.project()
        out = self.ok("mesh", "import", self.doc(), "--package", folder, "--in-place")
        self.assertEqual((out["written"], out["key"], out["size"]), (True, str(LOD0), 3))
        self.assertEqual(out["path"], self.resource(LOD0))
        self.assertEqual(self.read(self.resource(LOD0)), b"9.0")
        self.assertEqual(os.path.dirname(out["backup"]), self.path("p", "build", "backup"))
        self.assertEqual(self.read(out["backup"]), b"2.0")
        again = self.ok("mesh", "import", self.doc(x=8.0), "--package", folder, "--in-place")
        self.assertNotEqual(again["backup"], out["backup"])
        self.assertEqual((self.read(out["backup"]), self.read(again["backup"])), (b"2.0", b"9.0"))
        self.assertEqual(len(os.listdir(self.path("p", "resources"))), 4)

    def test_project_import_without_writing(self):
        folder = self.project()
        out = self.ok("mesh", "import", self.doc(x=2.0), "--package", folder, "--in-place")
        self.assertEqual((out["changes"], out["written"]), ([], False))
        out = self.ok("mesh", "import", self.doc(), "--package", folder, "--in-place", "--dry-run")
        self.assertEqual((out["dry_run"], out["written"], len(out["changes"])), (True, False, 1))
        self.assertEqual(self.read(self.resource(LOD0)), b"2.0")
        self.assertFalse(os.path.exists(self.path("p", "build")))

    def test_project_import_errors(self):
        folder = self.project()
        self.err("USAGE", "mesh", "import", self.doc(), "--package", folder)
        self.err("USAGE", "mesh", "import", self.doc(), "--package", folder, "--out", self.path("n.package"))
        self.err("USAGE", "mesh", "import", self.doc(), "--package", folder, "--in-place", "--out",
                 self.path("n.package"))
        env = self.err("RESOURCE_NOT_FOUND", "mesh", "import", self.doc(key=LOD1), "--package", folder,
                       "--in-place")
        message = env["error"]["message"]
        self.assertIn("s4aimod-cli object clone", message)
        self.assertIn(f"s4aimod-cli override {LOD1} --out", message)
        self.assertNotIn("--in-place", message)
        self.ok("config", "set", "game_folder", folder)
        self.err("PROTECTED_PATH", "mesh", "import", self.doc(), "--package", folder, "--in-place")
        self.assertEqual(self.read(self.resource(LOD0)), b"2.0")


if __name__ == "__main__":
    unittest.main()
