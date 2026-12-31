"""Tests of blender.fbx. Those that use real Blender need S4AIMOD_TEST_BLENDER=blender.exe."""

import json
import math
import os
import struct
import subprocess
import unittest
import zlib
from unittest import mock

from s4aimod import blender
from s4aimod.core.errors import S4Error

try:
    from helpers import Base          # discover -s tests
except ImportError:
    from .helpers import Base         # unittest tests.test_blender_figure

BLENDER = os.environ.get("S4AIMOD_TEST_BLENDER")
RED, GREEN, BLUE, WHITE = (255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 255)
# 2×2, top to bottom
SKIN = [[RED, GREEN], [BLUE, WHITE]]
HAIR = [[RED + (255,), GREEN + (0,)], [BLUE + (128,), WHITE + (255,)]]


def png(rows):
    def part(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))
    head = struct.pack(">2I5B", len(rows[0]), len(rows), 8, 6 if len(rows[0][0]) == 4 else 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + part(b"IHDR", head)
            + part(b"IDAT", zlib.compress(b"".join(b"\0" + bytes(v for p in r for v in p) for r in rows)))
            + part(b"IEND", b""))


MAPS = {kind: [[(v, 255 - v, 128), (v + 1, 3, 200)], [(5, v + 2, 90), (128, 128, 255)]]
        for v, kind in enumerate(("normal", "specular", "roughness", "emission"), 20)}
IMAGES = {"skin.png": png(SKIN), "hair.png": png(HAIR), **{f"skin_{k}.png": png(v) for k, v in MAPS.items()}}


def bone(name, parent, at, axis=(1, 0, 0), scale=(1, 1, 1)):
    """Game bone at `at` whose X axis points towards `axis`."""
    def unit(v):
        size = math.sqrt(sum(a * a for a in v))
        return [a / size for a in v]

    def cross(a, b):
        return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]
    x = unit(axis)
    z = unit(cross(x, (0, 0, 1) if abs(x[2]) < 0.9 else (0, 1, 0)))
    y = cross(z, x)
    matrix = [v for r in range(3) for v in (x[r] * scale[0], y[r] * scale[1], z[r] * scale[2], at[r])]
    return {"name": name, "parent": parent, "matrix": matrix}


BONES = [bone("b__ROOT__", -1, (0, 0, 0), (0, 0, 1)),
         bone("b__Pelvis__", 0, (0, 1.0, 0), (0, 1, 0)),
         bone("b__Spine__", 1, (0, 1.2, 0), (0, 1, 0.1), (1.3, 0.8, 1.1)),
         bone("b__Head__", 2, (0, 1.5, 0.03), (0, 1, 0)),
         bone("b__L_UpperArm__", 2, (0.2, 1.4, 0), (1, -0.2, 0)),
         bone("b__L_Forearm__", 4, (0.45, 1.35, 0), (1, -0.2, 0)),
         bone("b__Zero__", 5, (0.45, 1.35, 0), (1, -0.2, 0)),
         bone("b__NoWeights__", 3, (0, 1.7, 0), (0, 0, 1))]


def mesh(name, material, positions, triangles, weights):
    n = len(positions)
    normals, uv = [], []
    for i, p in enumerate(positions):
        v = (p[0] + 0.3, 0.4, p[2] + 0.5)
        size = math.sqrt(sum(a * a for a in v))
        normals += [a / size for a in v]
        uv += [0.1 + 0.8 * i / n, 0.05 + 0.3 * i / n]
    return {"name": name, "material": material, "positions": [a for p in positions for a in p], "normals": normals,
            "uv": uv, "triangles": [i for t in triangles for i in t], "weights": weights}


def figure():
    # feet at 0, crown at 1.75, left arm towards +X and nose towards +Z (the game's front)
    body = [(-0.2, 0, -0.1), (0.2, 0, -0.1), (0.2, 1.45, -0.1), (-0.2, 1.45, -0.1), (0, 1.75, 0), (0, 1.6, 0.25)]
    arm = [(0.2, 1.45, 0), (0.45, 1.4, 0), (0.7, 1.35, 0), (0.2, 1.35, 0.03), (0.45, 1.3, 0.03), (0.7, 1.25, 0.03)]
    flat = [(-0.1, 1.7, 0.05), (0.1, 1.7, 0.05), (0.1, 1.5, 0.12), (-0.1, 1.5, 0.12)]
    return {"name": "Sim de prueba", "bones": BONES,
            "materials": [{"name": "Piel", "image": "skin.png", "alpha": False, "color": [1, 1, 1],
                           **{k: f"skin_{k}.png" for k in MAPS}},
                          {"name": "Pelo", "image": "hair.png", "alpha": True, "color": [1, 1, 1]},
                          {"name": "Liso", "image": None, "alpha": False, "color": [0.5, 0.25, 1.0]}],
            "meshes": [mesh("Body", 0, body, [(0, 1, 2), (0, 2, 3), (3, 2, 5), (3, 5, 4), (5, 2, 4)],
                            [[[2, 1.0]]] * 4 + [[[3, 1.0]]] * 2),
                       mesh("Top", 2, arm, [(0, 3, 4), (0, 4, 1), (1, 4, 5), (1, 5, 2)],
                            [[[4, 0.5], [2, 0.5]], [[4, 0.5], [5, 0.5]], [[5, 1.0]]] * 2),
                       mesh("Hair", 1, flat, [(0, 3, 2), (0, 2, 1)], [[[3, 0.75], [2, 0.25]]] * 4)]}


class Host(Base):
    """Without Blender: the process is simulated."""

    def run_as(self, code=0, fbx=True, error=None):
        def fake(argv, **kwargs):
            self.argv = argv
            if error:
                raise error
            with open(argv[-1], encoding="utf-8") as f:
                job = json.load(f)
            self.work = os.path.dirname(argv[-1])
            with open(job["input"], encoding="utf-8") as f:
                self.sent = json.load(f)
            self.images = {n: self.read(os.path.join(self.work, n)) for n in IMAGES}
            with open(job["result"], "w", encoding="utf-8") as f:
                f.write("{}")
            if fbx:
                with open(job["output"], "wb") as f:
                    f.write(b"FBX")
            return subprocess.CompletedProcess(argv, code, b"ruido de Blender")
        return mock.patch("subprocess.run", fake)

    def code(self, expected, path):
        with self.assertRaises(S4Error) as ctx:
            blender.fbx("b.exe", figure(), IMAGES, path)
        self.assertEqual(ctx.exception.code, expected, ctx.exception.message)

    def test_write(self):
        out = self.write("sub/a.fbx", "viejo")
        with self.run_as():
            blender.fbx("b.exe", figure(), IMAGES, out)
        self.assertEqual(self.read(out), b"FBX")
        self.assertEqual(os.listdir(os.path.dirname(out)), ["a.fbx"])
        self.assertEqual(self.sent, figure())
        self.assertEqual(self.images, IMAGES)
        self.assertFalse(os.path.exists(self.work))
        self.assertIn(blender.FIGURE_SCRIPT, self.argv)
        self.assertTrue(os.path.isfile(blender.FIGURE_SCRIPT))

    def test_errors(self):
        out = self.path("a.fbx")
        for expected, options in (("TOOL_MISSING", {"error": OSError("no está")}),
                                  ("TOOL_FAILED", {"error": subprocess.TimeoutExpired("b", 1)}),
                                  ("TOOL_FAILED", {"code": 1}), ("TOOL_FAILED", {"fbx": False})):
            with self.run_as(**options):
                self.code(expected, out)
        self.assertFalse(os.path.exists(out))
        with self.run_as(), mock.patch("os.replace", side_effect=OSError("ocupado")):
            self.code("IO", out)
        self.assertEqual([f for f in os.listdir(self.dir) if f != "cfg.json"], [])


# Runs in another Blender: reimports the FBX with the default options and reports what it sees.
READ = """
import bpy, json, math, sys
from mathutils import Matrix, Vector
source, result = sys.argv[-2:]
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.fbx(filepath=source)
objects = list(bpy.context.scene.objects)
armature = next(o for o in objects if o.type == "ARMATURE")
meshes = {o.name: o for o in objects if o.type == "MESH"}
world = armature.matrix_world


def positions():
    graph = bpy.context.evaluated_depsgraph_get()
    out = {}
    for name, o in meshes.items():
        evaluated = o.evaluated_get(graph)
        out[name] = [list(o.matrix_world @ v.co) for v in evaluated.to_mesh().vertices]
        evaluated.to_mesh_clear()
    return out


def material(m):
    shader = next(n for n in m.node_tree.nodes if n.type == "BSDF_PRINCIPLED")

    def linked(name):
        links = shader.inputs[name].links
        return links[0].from_node.image if links else None
    base, alpha = linked("Base Color"), linked("Alpha")
    out = {"color": list(shader.inputs["Base Color"].default_value)[:3], "alpha": bool(alpha),
           "metallic": shader.inputs["Metallic"].default_value, "image": None, "maps": {}}
    for kind, names in (("normal", ("Normal",)), ("specular", ("Specular IOR Level", "Specular")),
                        ("roughness", ("Roughness",)), ("emission", ("Emission Color", "Emission"))):
        links = next(shader.inputs[n] for n in names if n in shader.inputs).links
        node = links[0].from_node if links else None
        if node and node.type == "NORMAL_MAP":          # el importador lo pone siempre, con imagen o sin ella
            links = node.inputs["Color"].links
            node = links[0].from_node if links else None
        if node:
            out["maps"][kind] = [node.image.colorspace_settings.name, [round(v * 255) for v in node.image.pixels]]
    if base:
        pixels = list(base.pixels)   # de abajo arriba
        out["image"] = {"size": list(base.size), "pixels": [round(v * 255) for v in pixels],
                        # al reimportar, Blender carga la misma imagen dos veces
                        "same": alpha is None or list(alpha.pixels) == pixels}
    return out


info = {"objects": [[o.name, o.type, list(o.matrix_world.to_scale()),
                     [list(r) for r in o.matrix_world]] for o in objects],
        "bones": [[b.name, b.parent.name if b.parent else None, list(world @ b.head_local),
                   list((world.to_3x3() @ b.matrix_local.to_3x3()).col[1].normalized()), b.length]
                  for b in armature.data.bones],
        "positions": positions(), "meshes": {}}
for name, o in meshes.items():
    mesh = o.data
    if bpy.app.version >= (4, 1, 0):
        normals = [list(n.vector) for n in mesh.corner_normals]
    else:
        mesh.calc_normals_split()
        normals = [list(l.normal) for l in mesh.loops]
    rotation = o.matrix_world.to_3x3()
    info["meshes"][name] = {
        "parent": o.parent.name, "modifiers": [[m.type, m.object.name] for m in o.modifiers],
        "faces": [list(p.vertices) for p in mesh.polygons],
        "uv": [list(d.uv) for d in mesh.uv_layers[0].data],
        "normals": [list((rotation @ Vector(n)).normalized()) for n in normals],
        "weights": [{o.vertex_groups[g.group].name: g.weight for g in v.groups} for v in mesh.vertices],
        "material": material(mesh.materials[0])}
# girar el brazo 90° alrededor de un eje Y del mundo que pasa por su cabeza
pose = armature.pose.bones["b__L_UpperArm__"]
pivot = world @ pose.head
turn = Matrix.Translation(pivot) @ Matrix.Rotation(math.pi / 2, 4, "Y") @ Matrix.Translation(-pivot)
pose.matrix = world.inverted() @ turn @ world @ pose.matrix
bpy.context.view_layer.update()
info["pivot"], info["posed"] = list(pivot), positions()
with open(result, "w", encoding="utf-8") as f:
    json.dump(info, f)
"""


def to_blender(v):
    return (v[0], -v[2], v[1])


@unittest.skipUnless(BLENDER, "hace falta Blender: S4AIMOD_TEST_BLENDER=blender.exe")
class Real(Base):
    def assert_close(self, a, b, tolerance, what):
        self.assertEqual(len(a), len(b), what)
        self.assertLessEqual(max((abs(x - y) for x, y in zip(a, b)), default=0), tolerance, "%s: %s / %s" % (what, a, b))

    def test_fbx(self):
        doc = figure()
        out = self.path("salida", "sim.fbx")
        blender.fbx(BLENDER, doc, IMAGES, out)
        self.assertEqual(os.listdir(os.path.dirname(out)), ["sim.fbx"])
        data = self.read(out)
        for image in IMAGES.values():
            self.assertIn(image, data)                  # embedded
        self.assertNotIn(b"s4aimod_blender_", data)     # no temporary paths, which carry the user's name

        script, result = self.write("read.py", READ), self.path("info.json")
        p = subprocess.run([BLENDER, "--background", "--factory-startup", "--python-exit-code", "1",
                            "--python", script, "--", out, result], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.assertEqual(p.returncode, 0, p.stdout.decode("utf-8", "replace")[-3000:])
        with open(result, encoding="utf-8") as f:
            info = json.load(f)

        self.assertEqual(sorted((n, t) for n, t, _, _ in info["objects"]),
                         [("Body", "MESH"), ("Hair", "MESH"), ("Sim de prueba", "ARMATURE"), ("Top", "MESH")])
        for name, _, scale, matrix in info["objects"]:
            self.assert_close(scale, [1, 1, 1], 1e-5, "escala " + name)
            self.assert_close([v for r in matrix for v in r],
                              [float(r == c) for r in range(4) for c in range(4)], 1e-5, "transformación " + name)

        # measurements and orientation: Z up, facing −Y, the sim's left at +X
        points = [p for m in info["positions"].values() for p in m]
        low, high = [min(c) for c in zip(*points)], [max(c) for c in zip(*points)]
        self.assert_close(low, [-0.2, -0.25, 0], 1e-4, "mínimo")
        self.assert_close(high, [0.7, 0.1, 1.75], 1e-4, "máximo")
        for m in doc["meshes"]:
            expected = [v for i in range(0, len(m["positions"]), 3) for v in to_blender(m["positions"][i:i + 3])]
            self.assert_close([v for p in info["positions"][m["name"]] for v in p], expected, 1e-4, m["name"])

        # bones: all of them, with their hierarchy, position and axis
        self.assertEqual(len(info["bones"]), len(BONES))
        found = {b[0]: b for b in info["bones"]}
        for b in BONES:
            name, parent, head, axis, length = found[b["name"]]
            self.assertEqual(parent, BONES[b["parent"]]["name"] if b["parent"] >= 0 else None, name)
            m = b["matrix"]
            self.assert_close(head, to_blender((m[3], m[7], m[11])), 1e-4, name)
            x = to_blender((m[0], m[4], m[8]))
            size = math.sqrt(sum(a * a for a in x))
            self.assert_close(axis, [a / size for a in x], 1e-3, "eje " + name)
            self.assertGreater(length, 1e-3, name)

        for m in doc["meshes"]:
            got = info["meshes"][m["name"]]
            self.assertEqual(got["parent"], "Sim de prueba")
            self.assertEqual(got["modifiers"], [["ARMATURE", "Sim de prueba"]])
            tris = m["triangles"]
            self.assertEqual(got["faces"], [tris[i:i + 3] for i in range(0, len(tris), 3)])
            self.assert_close([v for uv in got["uv"] for v in uv],
                              [v for i in tris for v in (m["uv"][2 * i], 1 - m["uv"][2 * i + 1])], 1e-5, "uv")
            self.assert_close([v for n in got["normals"] for v in n],
                              [v for i in tris for v in to_blender(m["normals"][3 * i:3 * i + 3])], 2e-3, "normales")
            for v, pairs in enumerate(m["weights"]):
                expected = {BONES[b]["name"]: w for b, w in pairs}
                self.assertEqual(set(got["weights"][v]), set(expected), m["name"])
                for name, w in expected.items():
                    self.assertAlmostEqual(got["weights"][v][name], w, 5)

        # materials
        skin, hair, plain = (info["meshes"][n]["material"] for n in ("Body", "Hair", "Top"))
        self.assertEqual([m["metallic"] for m in (skin, hair, plain)], [0, 0, 0])
        self.assertEqual([m["alpha"] for m in (skin, hair, plain)], [False, True, False])
        self.assertTrue(hair["image"]["same"])
        self.assertIsNone(plain["image"])
        self.assert_close(plain["color"], [0.214, 0.0509, 1.0], 1e-3, "color (lineal)")
        self.assertEqual(skin["image"]["size"], [2, 2])
        self.assertEqual(skin["image"]["pixels"], [v for r in SKIN[::-1] for p in r for v in p + (255,)])
        self.assertEqual(hair["image"]["pixels"], [v for r in HAIR[::-1] for p in r for v in p])

        self.assertEqual((hair["maps"], plain["maps"]), ({}, {}))
        self.assertEqual({k: v[1] for k, v in skin["maps"].items()},
                         {k: [v for r in rows[::-1] for p in r for v in p + (255,)] for k, rows in MAPS.items()})
        self.assertEqual((skin["maps"]["normal"][0], skin["maps"]["emission"][0]), ("Non-Color", "sRGB"))

        # when rotating the bone, the mesh follows it according to the weights
        px, py, pz = info["pivot"]
        moving = {"b__L_UpperArm__", "b__L_Forearm__", "b__Zero__"}
        for m in doc["meshes"]:
            expected = []
            for (x, y, z), pairs in zip(info["positions"][m["name"]], m["weights"]):
                share = sum(w for b, w in pairs if BONES[b]["name"] in moving)
                turned = (px + (z - pz), y, pz - (x - px))      # 90° around Y
                expected += [a + share * (b - a) for a, b in zip((x, y, z), turned)]
            self.assert_close([v for p in info["posed"][m["name"]] for v in p], expected, 1e-4, "pose " + m["name"])
        self.assertGreater(abs(info["posed"]["Top"][2][2] - info["positions"]["Top"][2][2]), 0.4)


if __name__ == "__main__":
    unittest.main()
