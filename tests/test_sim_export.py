"""`sim export`, the sims of a save game and `--outfit`, with synthetic data; of Blender, only what it receives."""

import os
import struct
import unittest
from unittest import mock

import save_fixtures as fx
import test_preview as tp
import test_sim
from s4aimod import blender
from s4aimod.commands import sim as command
from s4aimod.core import types
from s4aimod.core.dbpf import Key
from s4aimod.res import images
from s4aimod.sims import figure, paint, preview, sim
from test_geom import geom_bytes
from test_paint import dds, flat

F, P, NS = fx.field, fx.message, fx.NS
SIM, HOME = test_sim.SIM, test_sim.HOME
HAIR = Key(preview.GEOM, 0, 0x71)


def save_proto():
    """What is needed from a save game besides the Tray schemas."""
    return fx.proto_file("G.proto", NS, [
        P("HouseholdData", F("household_id", 2, fx.FIXED64), F("name", 3, fx.STRING)),
        P("SaveGameData", F("households", 5, fx.MESSAGE, fx.REP, NS + ".HouseholdData"),
          F("sims", 6, fx.MESSAGE, fx.REP, NS + ".SimData"))])


class Export(tp.Command):
    kinds = (preview.HEAD, 2)                       # head, over the skin, and hair with its texture

    def setUp(self):
        super().setUp()
        self.resources.update({
            Key(types.CASP, 0, 0x222): tp.casp_bytes(meshes=[HAIR], texture=0x98), HAIR: geom_bytes(),
            Key(types.LRLE, 0, 0x98): flat((0, 255, 0, 255)), Key(preview.REGIONS, 0, 0x98): tp.regions((0, 0, [HAIR]))})
        self.build()
        fx.write_generated(self.path("game", "Game", "Bin", "Python", "generated.zip"),
                           test_sim.descriptors() + [save_proto()])
        house = fx.f_bytes(5, fx.f_fixed64(2, HOME) + fx.f_bytes(3, "Vieja"))
        original = test_sim.outfit                                  # the same outfits as in the Tray
        with mock.patch.object(test_sim, "outfit", lambda category: original(category, self.kinds)):
            sims = [test_sim.person(i, n, fx.f_fixed64(4, HOME)) for i, n in ((SIM, "Ana"), (test_sim.WITCH, "Bea"))]
        os.makedirs(self.path("Sims", "saves"))
        self.save = fx.write_save(self.path("Sims", "saves", "Slot.save"),
                                  house + b"".join(fx.f_bytes(6, s) for s in sims))
        self.blender, self.fbx = self.write("blender.exe", b""), self.path("x.fbx")
        self.config(self.blender)

    def config(self, exe):
        self.write("cfg.json", {"game_folder": self.path("game"), "mods_folder": self.path("Sims", "Mods"),
                                "blender": exe})

    def export(self, *argv):
        """(output, document Blender receives, images)."""
        def write(exe, scene, images, path):
            self.assertEqual(exe, self.blender)
            with open(path, "wb") as f:
                f.write(b"FBX")
        with mock.patch.object(blender, "fbx", create=True, side_effect=write) as fbx:
            env, code = self.run_cli("sim", "export", *argv, "--out", self.fbx, "--db", self.db, "--force")
        self.assertEqual((code, env.get("warnings")), (0, []), env)
        _, scene, images, path = fbx.call_args[0]
        self.assertEqual(path, self.fbx)
        return env["data"], scene, images

    def test_export(self):
        before = self.read(self.save)
        data, scene, images = self.export(self.home, "--sim", tp.ANA)
        self.assertEqual(data, {
            "path": self.fbx, "sim": f"0x{SIM:016X}", "name": "Ana Ñu", "outfit": "daily", "meshes": 2,
            "vertices": 8, "triangles": 4, "bones": 2, "size": 3,
            "textures": [{"name": n, "width": 4, "height": 4} if n != "skin.png" else
                         {"name": n, "width": 1024, "height": 2048} for n in (m["image"] for m in scene["materials"])]})
        self.assertEqual(sorted(images), ["hair.png", "skin.png"])
        self.assertEqual(scene["name"], "Ana Ñu")
        self.assertEqual([(b["parent"], len(b["matrix"])) for b in scene["bones"]], [(-1, 12), (0, 12)])
        self.assertEqual(sorted(m["name"] for m in scene["meshes"]), ["Hair", "Head"])
        for mesh in scene["meshes"]:
            material = scene["materials"][mesh["material"]]
            self.assertEqual(material["image"], {"Head": "skin.png", "Hair": "hair.png"}[mesh["name"]])
            self.assertEqual([len(mesh[k]) for k in ("positions", "normals", "uv", "triangles", "weights")],
                             [12, 12, 8, 6, 4])
            for weights in mesh["weights"]:
                self.assertAlmostEqual(sum(w for _, w in weights), 1)
                self.assertTrue(all(0 <= bone < 2 for bone, _ in weights))
        data, again, _ = self.export("--save", "Slot", "--sim", tp.ANA)        # the same sim, from the save game
        self.assertEqual(again, scene)
        self.assertEqual(self.read(self.save), before)

    def test_maps(self):
        def dst(block):
            return images.dds_to_dst(dds(b"DXT5", 4, 4, block))
        lines = struct.pack("<HHI", 0x7E0, 0, 0)                    # green at maximum
        keys = [Key(types.DST, 0, 0xA1), Key(types.DST, 0, 0xA2)]
        self.resources.update({
            Key(types.CASP, 0, 0x222): tp.casp_bytes(meshes=[HAIR], texture=0x98, maps=keys),
            keys[0]: dst(bytes((132, 132)) + bytes(6) + lines), keys[1]: dst(bytes(8) + lines)})
        self.build()
        _, scene, found = self.export(self.home, "--sim", tp.ANA)
        hair, skin = (next(m for m in scene["materials"] if m["name"] == n) for n in ("hair", "skin"))
        self.assertEqual({k: hair.get(k) for k in preview.MAPS},
                         {"normal": "hair_normal.png", "specular": "hair_specular.png",
                          "roughness": "hair_roughness.png", "emission": None})
        self.assertLessEqual({hair[k] for k in preview.MAPS[:3]}, set(found))
        self.assertEqual(tp.pixels(found["hair_normal.png"])[0][0], (128, 255, 128))
        self.assertEqual(tp.pixels(found["hair_specular.png"])[0][0], (255,) * 3)
        self.assertEqual(tp.pixels(found["hair_roughness.png"])[0][0], (51,) * 3)   # 0.8 − 0.6
        self.assertIn("normal", skin)                               # the hair is also painted on the head
        del self.resources[keys[1]]
        self.build()
        with mock.patch.object(blender, "fbx", side_effect=lambda exe, scene, images, path: open(path, "wb").close()), \
                mock.patch.object(figure, "build", return_value=({"meshes": [], "bones": []}, {})):
            env, code = self.run_cli("sim", "export", self.home, "--sim", tp.ANA, "--out", self.fbx, "--db", self.db,
                                     "--force")
        self.assertEqual(code, 0, env)
        self.assertIn("0x00000000000000A2", env["warnings"][0])

    def test_mod_rig(self):
        """A mod can add bones: its skeleton takes precedence over the game's."""
        key = next(k for k in self.resources if k.type == preview.RIG)
        more = tp.rig((tp.ROOT, -1, tp.STILL), (tp.CHILD, 0, (0, 1, 0)), (0x33, 1, (0, 1, 0)))
        self.package(os.path.join("Sims", "Mods", "huesos.package"), {key: more})
        self.ok("index", "build", "--db", self.db, "--folder", "game=" + self.path("data"),
                "--folder", "mods=" + self.path("Sims", "Mods"))
        self.assertEqual(self.export(self.home, "--sim", tp.ANA)[0]["bones"], 3)

    def test_save(self):
        with mock.patch.object(sim, "read", wraps=sim.read) as read:
            doc = self.ok("sim", "get", "--save", self.save, "--sim", tp.ANA)
        self.assertEqual(read.call_count, 1)                                    # only the requested one
        self.assertEqual((doc["household"], doc["name"]), (f"0x{HOME:016X}", "Vieja"))
        self.assertEqual(doc["sims"], self.ok("sim", "get", self.home, "--sim", tp.ANA)["sims"])
        out = self.path("ana.json")
        self.assertEqual(self.ok("sim", "get", "--save", "Slot", "--sim", tp.ANA, "--out", out)["sims"],
                         [f"0x{SIM:016X}"])
        images = []
        for origin in ((self.home,), ("--save", "Slot")):
            data = self.ok("sim", "preview", *origin, "--sim", tp.ANA, "--out", self.out, "--force", "--size", "64",
                           "--db", self.db)
            self.assertEqual((data["name"], data["outfit"]), ("Ana Ñu", "daily"))
            images.append(self.read(self.out))
        self.assertEqual(*images)

    def test_origin(self):
        before = self.read(self.save)
        out = ("--out", self.out, "--db", self.db)
        for command_, extra in (("get", ()), ("preview", out), ("export", ("--out", self.fbx, "--db", self.db))):
            for origin in ((), (self.home, "--save", "Slot"), ("--save", "Slot")):
                sim_ = () if origin == ("--save", "Slot") else ("--sim", tp.ANA)
                self.err("USAGE", "sim", command_, *origin, *sim_, *extra)
        self.err("USAGE", "sim", "preview", "--save", "Slot", "--sim", tp.ANA, "--doc", "{}", *out)
        self.err("USAGE", "sim", "get", "--save", "Slot", "--sim", tp.ANA, "--out", self.save, "--force")
        self.err("USAGE", "sim", "preview", "--save", "Slot", "--sim", tp.ANA, "--out", self.save, "--force")
        self.err("ITEM_NOT_FOUND", "sim", "get", "--save", "Slot", "--sim", "0x5")
        self.err("FILE_NOT_FOUND", "sim", "get", "--save", "Nada", "--sim", tp.ANA)
        self.assertEqual(self.read(self.save), before)

    def test_outfit(self):
        args = ("sim", "preview", self.home, "--sim", tp.ANA, "--out", self.out, "--size", "64", "--db", self.db,
                "--force", "--outfit")
        self.assertEqual(self.ok(*args, "Bathing:1")["outfit"], "bathing")
        self.assertEqual(self.export(self.home, "--sim", tp.ANA, "--outfit", "bathing")[0]["outfit"], "bathing")
        for bad in ("nada", "daily:0", "daily:x", "daily:²", "daily:"):
            self.err("BAD_VALUE", *args, bad)
        for missing in ("formal", "daily:2"):
            env = self.err("ITEM_NOT_FOUND", *args, missing)
            self.assertIn("['daily', 'bathing']", str(env["error"]).replace('"', "'"))
        doc = {"outfits": [{"category": c, "n": i} for i, c in enumerate((0, 1, 0))]}
        for wanted, n, label in ((None, 0, "daily:1"), ((0, 2), 2, "daily:2"), ((1, 1), 1, "formal")):
            got, name = command._dress(doc, wanted)
            self.assertEqual((got["outfits"], name), ([doc["outfits"][n]], label))

    def test_bad_export(self):
        def bad(code, out=self.fbx, *extra):
            with mock.patch.object(blender, "fbx", create=True) as fbx:
                self.err(code, "sim", "export", self.home, "--sim", tp.ANA, "--out", out, "--db", self.db, *extra)
            fbx.assert_not_called()
        bad("BAD_VALUE", self.path("x.blend"))
        self.write("x.fbx", b"antes")
        bad("EXISTS")
        self.config(self.path("no.exe"))
        bad("TOOL_MISSING", self.fbx, "--force")
        self.assertEqual(self.read(self.fbx), b"antes")


for _name in dir(tp.Command):                       # of `tp.Command` only the index matters, not its tests
    if _name.startswith("test_") and _name not in vars(Export):
        setattr(Export, _name, None)


class Build(unittest.TestCase):
    def test_build(self):
        texture = paint.Texture.__new__(paint.Texture)
        texture.width = texture.height = 4
        mesh = preview.Mesh(geom_bytes())
        mesh.weights = [[(7, 0.5), (9, 0.25), (7, 0.25)], [(9, 0.2)], [(5, 1)], []]
        mesh.positions = [(0, 0, 0), (1, 0, 0), (0.9, 0, 0), (0.1, 0, 0)]
        near = [[[1, 1.0]], [[0, 0.75], [1, 0.25]]]             # no known bone: those of the nearest vertex
        plain = preview.Surface(mesh, mesh.positions, mesh.normals(mesh.positions), paint.plain((255, 0, 51)), True,
                                "Hair")
        still = (1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0)
        joints = [preview.Joint(7, "b__ROOT__", -1, still), preview.Joint(9, "", 0, still)]
        with mock.patch("s4aimod.sims.bake.used", return_value=set()) as used, \
                mock.patch("s4aimod.sims.bake.bake", return_value=([bytes(16)] * 4, True)):
            textured = plain._replace(name="Top", image=texture)
            filler = plain._replace(name="Tights", positions=mesh.positions[:3])
            scene, images = figure.build("x", preview.Figure([filler, plain, textured, textured], {}, joints))
        self.assertEqual(list(images), ["top.png"])                  # the two that share an image, one material
        self.assertEqual(len(used.call_args[0][1]), 2)
        self.assertEqual(scene["materials"], [
            {"name": "hair", "image": None, "alpha": False, "color": [1.0, 0.0, 0.2]},
            {"name": "top", "image": "top.png", "alpha": True, "color": [1.0, 1.0, 1.0]}])
        self.assertEqual([(m["name"], m["material"]) for m in scene["meshes"]],
                         [("Hair", 0), ("Top", 1), ("Top.001", 1)])
        self.assertEqual([b["name"] for b in scene["bones"]], ["b__ROOT__", "0x00000009"])
        self.assertEqual(scene["meshes"][0]["weights"], [[[0, 0.75], [1, 0.25]], [[1, 1.0]]] + near)

    def test_maps(self):
        class Image:
            width = height = 4

            def __init__(self, color):
                self.block = lambda x, y: [color] * 16
        mesh = preview.Mesh(geom_bytes())
        surface = preview.Surface(mesh, mesh.positions, mesh.normals(mesh.positions), None, False, "Hat",
                                  Image((9, 9, 9, 255)))
        for light, wanted in (((0, 0, 0, 255), None), ((0, 7, 0, 255), "hat_emission.png")):
            maps = {"normal": Image((128, 128, 255, 255)), "emission": Image(light)}
            scene, found = figure.build("x", preview.Figure([surface._replace(maps=maps)], {}, []))
            self.assertEqual(scene["materials"], [
                {"name": "hat", "image": "hat.png", "alpha": False, "color": [1.0, 1.0, 1.0],
                 "normal": "hat_normal.png", **({"emission": wanted} if wanted else {})}])
            self.assertEqual(set(found), {"hat.png", "hat_normal.png"} | ({wanted} if wanted else set()))


if __name__ == "__main__":
    unittest.main()
