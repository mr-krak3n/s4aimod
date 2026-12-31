"""Tests of s4aimod.blender. Those that use real Blender need S4AIMOD_TEST_BLENDER=blender.exe."""

import json
import math
import os
import random
import subprocess
import time
import unittest
from unittest import mock

from s4aimod import blender, config, detect
from s4aimod.core.errors import S4Error
from s4aimod.res import meshdoc

try:
    from helpers import Base, FakeSystem          # discover -s tests
except ImportError:
    from .helpers import Base, FakeSystem         # unittest tests.test_blender

BLENDER = os.environ.get("S4AIMOD_TEST_BLENDER")
BONES = ["0x0000BEEF", "0xCAFE0001", "0x00000002"]


def grid(index, w, h, seed=1, uvs=2, colors=2, weights=True, normals=True, shuffle=True):
    """Wavy grid of w x h vertices with the data spread at random."""
    r = random.Random(seed)
    order = list(range(w * h))
    if shuffle:
        r.shuffle(order)
    g = {"index": index, "name": "g%d" % index, "positions": [0.0] * (3 * w * h),
         "normals": [0.0] * (3 * w * h) if normals else None,
         "uvs": [[0.0] * (2 * w * h) for _ in range(uvs)], "colors": [[0.0] * (4 * w * h) for _ in range(colors)],
         "bones": list(BONES) if weights else [], "weights": [None] * (w * h) if weights else None,
         "triangles": []}
    for y in range(h):
        for x in range(w):
            i = order[y * w + x]
            g["positions"][3 * i:3 * i + 3] = [x / 16, math.sin(x / 3) * math.cos(y / 4) / 8, y / 16]
            if normals:
                n = [r.uniform(-0.3, 0.3), 1.0, r.uniform(-0.3, 0.3)]
                size = math.sqrt(sum(a * a for a in n))
                g["normals"][3 * i:3 * i + 3] = [a / size for a in n]
            for k, layer in enumerate(g["uvs"]):
                layer[2 * i:2 * i + 2] = [x / w + k, y / h - k]
            for layer in g["colors"]:
                layer[4 * i:4 * i + 4] = [r.randrange(256) / 255 for _ in range(4)]
            if weights:
                a = r.randrange(1, 255)
                g["weights"][i] = [[r.randrange(2), a / 255], [2, (255 - a) / 255]]
    for y in range(h - 1):
        for x in range(w - 1):
            a, b, c, d = (order[(y + j) * w + x + i] for j in (0, 1) for i in (0, 1))
            g["triangles"] += [a, c, b, b, c, d]
    return g


def vertex(g, copy=None, **changes):
    """Adds a vertex (copy of another, with changes) and returns its index."""
    n = len(g["positions"]) // 3

    def add(values, width, new):
        values += list(new) if new is not None else values[width * copy:width * copy + width]

    add(g["positions"], 3, changes.get("position"))
    if g["normals"] is not None:
        add(g["normals"], 3, changes.get("normal"))
    for layer in g["uvs"]:
        add(layer, 2, changes.get("uv"))
    for layer in g["colors"]:
        add(layer, 4, None)
    if g["weights"] is not None:
        g["weights"].append([list(p) for p in g["weights"][copy]])
    return n


def hard_group(index):
    """Everything odd at once."""
    g = grid(index, 8, 6, seed=index)
    t = g["triangles"]
    a, b, c = t[0:3]
    # seam: same point, another UV and another normal
    seam = vertex(g, a, uv=(0.9, 0.9), normal=(1.0, 0.0, 0.0))
    d = vertex(g, position=(-1.0, 0.0, 0.0), copy=b)
    t += [seam, d, c]
    # two faces: same vertices and opposite direction; and with vertices of their own
    t += [a, b, c, t[3], t[5], t[4]]
    back = [vertex(g, v, normal=(0.0, -1.0, 0.0)) for v in (t[6], t[8], t[7])]
    t += back
    # degenerate: repeated index, coincident points, all three equal; and repeated
    t += [a, a, b, a, seam, c, c, c, c]
    t += t[0:3] * 2
    # unused: a loose one and one equal to another that is used
    vertex(g, position=(3.0, 3.0, 3.0), copy=a, uv=(0.5, 0.25))
    vertex(g, b)
    return g


def small_doc(*groups):
    return meshdoc.new("object", "01D10F34:00000000:0000000000000001", list(groups), lod=0)


def full_doc():
    plain = grid(1, 5, 4, normals=False, weights=False, colors=0)
    bare = grid(2, 3, 3, uvs=0, colors=0, weights=False)
    bare["triangles"] = []
    empty = {"index": 5, "name": "vacío", "positions": [], "normals": [], "uvs": [[]], "colors": [],
             "bones": [], "weights": None, "triangles": []}
    return small_doc(hard_group(0), plain, bare, empty)


class Checks(Base):
    def assert_close(self, a, b, tolerance, what):
        self.assertEqual(len(a), len(b), what)
        worst = max((abs(x - y) for x, y in zip(a, b)), default=0)
        self.assertLessEqual(worst, tolerance, what)

    def assert_same(self, a, b):
        """Same groups, vertex by vertex and in the same order."""
        meshdoc.validate(b)
        self.assertEqual([g["index"] for g in a["groups"]], [g["index"] for g in b["groups"]])
        for x, y in zip(a["groups"], b["groups"]):
            what = "grupo %d" % x["index"]
            self.assertEqual(x["triangles"], y["triangles"], what)
            self.assert_close(x["positions"], y["positions"], 1e-5, what)
            self.assertEqual(x["normals"] is None, y["normals"] is None, what)
            if x["normals"] is not None:
                self.assert_close(x["normals"], y["normals"], 0.01, what + " normales")
            for field in ("uvs", "colors"):
                self.assertEqual(len(x[field]), len(y[field]), what)
                for i, (p, q) in enumerate(zip(x[field], y[field])):
                    self.assert_close(p, q, 1e-5, "%s %s[%d]" % (what, field, i))
            self.assertEqual(x["weights"] is None, y["weights"] is None, what)
            if x["weights"] is not None:
                for v, (p, q) in enumerate(zip(x["weights"], y["weights"])):
                    names = {x["bones"][i]: w for i, w in p}
                    found = {y["bones"][i]: w for i, w in q}
                    self.assertEqual(set(names), set(found), "%s peso %d" % (what, v))
                    self.assert_close([names[k] for k in sorted(names)], [found[k] for k in sorted(found)], 1e-5, what)
            self.assertTrue(meshdoc.same_geometry(x, y), what)


class Host(Base):
    """Without Blender: the process is simulated."""

    def run_as(self, answer=None, code=0, output=b"ruido de Blender", blend=True, error=None):
        def fake(argv, **kwargs):
            self.argv = argv
            if error:
                raise error
            with open(argv[-1], encoding="utf-8") as f:
                job = json.load(f)
            self.work = os.path.dirname(argv[-1])
            if answer is not None:
                with open(job["result"], "w", encoding="utf-8") as f:
                    json.dump(answer, f)
            if blend and job["mode"] == "export":
                with open(job["output"], "wb") as f:
                    f.write(b"BLENDER")
            return subprocess.CompletedProcess(argv, code, output)
        return mock.patch("subprocess.run", fake)

    def code(self, expected, fn, *args):
        with self.assertRaises(S4Error) as ctx:
            fn(*args)
        self.assertEqual(ctx.exception.code, expected, ctx.exception.message)
        return ctx.exception

    def test_export(self):
        out = self.write("sub/a.blend", "viejo")
        with self.run_as({}):
            blender.export("b.exe", small_doc(grid(0, 2, 2)), out)
        self.assertEqual(self.read(out), b"BLENDER")
        self.assertEqual(os.listdir(os.path.dirname(out)), ["a.blend"])
        self.assertFalse(os.path.exists(self.work))
        for flag in ("--background", "--factory-startup", "--disable-autoexec", "--python-exit-code"):
            self.assertIn(flag, self.argv)

    def test_errors(self):
        doc, out = small_doc(grid(0, 2, 2)), self.path("a.blend")
        blend = self.write("b.blend", "x")
        self.code("BAD_VALUE", blender.export, "b.exe", {"format": "otro"}, out)
        self.code("BAD_VALUE", blender.export, "b.exe", small_doc(dict(grid(0, 2, 2), triangles=[0, 1, 9])), out)
        self.code("FILE_NOT_FOUND", blender.import_, "b.exe", self.path("no.blend"))
        for expected, options in (("TOOL_MISSING", {"error": OSError("no está")}),
                                  ("TOOL_FAILED", {"error": subprocess.TimeoutExpired("b", 1)}),
                                  ("TOOL_FAILED", {"answer": {}, "code": 1}),
                                  ("TOOL_FAILED", {}),
                                  ("BAD_VALUE", {"answer": {"error": "escena mala"}})):
            with self.run_as(**options):
                self.code(expected, blender.export, "b.exe", doc, out)
                self.code(expected, blender.import_, "b.exe", blend)
        with self.run_as({}, blend=False):
            self.code("TOOL_FAILED", blender.export, "b.exe", doc, out)
        with self.run_as({"doc": {"format": "otro"}, "warnings": []}):
            self.code("BAD_VALUE", blender.import_, "b.exe", blend)
        self.assertFalse(os.path.exists(out))
        with self.run_as(code=1):
            e = self.code("TOOL_FAILED", blender.import_, "b.exe", blend)
        self.assertIn("ruido de Blender", e.details["output"])

    def test_find(self):
        program_files = self.path("pf")
        system = FakeSystem(self.path("home"), env={"ProgramFiles": program_files})
        self.assertIsNone(detect.blender_exe(system))
        for version in ("3.3", "4.2", "4.10", "raro"):
            self.write("pf/Blender Foundation/Blender %s/blender.exe" % version, "")
        best = detect.blender_exe(system)
        self.assertEqual(os.path.basename(os.path.dirname(best)), "Blender 4.10")
        with mock.patch("s4aimod.detect.System", lambda: system), mock.patch.dict(os.environ, {"PATH": ""}):
            self.assertEqual(config.tool({}, "blender"), best)
            self.assertEqual(config.tool({"blender": "otro.exe"}, "blender"), "otro.exe")
        exe = os.path.normpath(self.write("bin/blender" + (".exe" if os.name == "nt" else ""), ""))
        os.chmod(exe, 0o755)
        with mock.patch.dict(os.environ, {"PATH": self.path("bin")}):
            self.assertEqual(os.path.normpath(blender.find()), exe)
        self.assertIn("config set blender", config.tool_fix("blender"))


# Edits made «by hand» inside Blender; `objects` are the groups by index.
EDIT = """
import bpy, bmesh, math, sys
from mathutils import Vector
objects = {o["s4aimod_index"]: o for o in bpy.context.scene.objects if "s4aimod_index" in o}
%s
bpy.ops.wm.save_as_mainfile(filepath=sys.argv[-1])
"""

MOVE = """
for o in objects.values():
    for v in o.data.vertices:
        v.co = v.co + Vector((0.1 * math.sin(v.co.y * 2), 0.05, 0.1 * math.sin(v.co.x * 2) + 0.2))
    o.data.update()
"""


@unittest.skipUnless(BLENDER, "hace falta Blender: S4AIMOD_TEST_BLENDER=blender.exe")
class Real(Checks):
    def make(self, doc):
        out = self.path("m.blend")
        blender.export(BLENDER, doc, out)
        return out

    def edit(self, blend, code):
        script = self.write("edit.py", EDIT % code)
        out = self.path("edited.blend")
        p = subprocess.run([BLENDER, "--background", "--factory-startup", "--python-exit-code", "1", blend,
                            "--python", script, "--", out], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.assertEqual(p.returncode, 0, p.stdout.decode("utf-8", "replace")[-3000:])
        return blender.import_(BLENDER, out)

    def test_round_trip(self):
        doc = full_doc()
        out = self.make(doc)
        before = self.read(out)
        got, warnings = blender.import_(BLENDER, out)
        self.assertEqual(warnings, [])
        self.assert_same(doc, got)
        self.assertEqual([got[k] for k in ("kind", "key", "lod", "state")], [doc[k] for k in ("kind", "key", "lod", "state")])
        self.assertEqual(self.read(out), before)
        self.assertEqual([f for f in os.listdir(self.dir) if f.startswith("m.")], ["m.blend"])
        # the created mesh is valid and stays the same when re-exporting what was imported
        self.edit(out, "assert not any(o.data.validate() for o in objects.values())")
        self.assert_same(got, blender.import_(BLENDER, self.make(got))[0])

    def test_large(self):
        doc = small_doc(grid(0, 180, 170))
        start = time.time()
        got = blender.import_(BLENDER, self.make(doc))[0]
        self.assertLess(time.time() - start, 120)
        self.assert_same(doc, got)

    def test_move(self):
        doc = full_doc()
        got, warnings = self.edit(self.make(doc), MOVE)
        for g, h in zip(doc["groups"], got["groups"]):
            self.assertEqual(g["triangles"], h["triangles"], g["index"])
            self.assert_close(g["uvs"][0] if g["uvs"] else [], h["uvs"][0] if h["uvs"] else [], 1e-5, "uv")
            p, q = g["positions"], h["positions"]
            self.assertEqual(len(p), len(q), g["index"])
            for i in range(0, len(p), 3):
                x, y, z = p[i], p[i + 1], p[i + 2]
                bx, by = x, -z
                expected = (x + 0.1 * math.sin(by * 2), y + 0.1 * math.sin(bx * 2) + 0.2, z - 0.05)
                self.assert_close(expected, q[i:i + 3], 1e-5, "posición")

    def test_edit_mode_hidden_and_renamed(self):
        doc = full_doc()
        got, warnings = self.edit(self.make(doc), """
objects[0].name = "otro nombre"
objects[0].hide_set(True)
objects[1].hide_viewport = True
c = bpy.data.collections.new("fuera")
bpy.context.scene.collection.children.link(c)
c.objects.link(objects[2])
bpy.context.scene.collection.objects.unlink(objects[2])
bpy.context.view_layer.layer_collection.children["fuera"].exclude = True
bpy.context.view_layer.objects.active = objects[5]
bpy.ops.object.mode_set(mode="EDIT")
""")
        self.assertEqual(warnings, [])
        self.assert_same(doc, got)

    def test_transforms(self):
        doc = small_doc(grid(0, 6, 5))
        g = doc["groups"][0]
        got = self.edit(self.make(doc), """
o = objects[0]
o.location = (1, 2, 3)
o.scale = (-2, 1, 1)
o.rotation_euler = (0, 0, math.pi / 2)
""")[0]["groups"][0]
        # in Blender: scale (-2,1,1), rotate 90° around Z and move (1,2,3)
        for i in range(0, len(g["positions"]), 3):
            x, y, z = g["positions"][i:i + 3]
            self.assert_close((1 + z, y + 3, -(2 - 2 * x)), got["positions"][i:i + 3], 1e-5, "posición")
            nx, ny, nz = g["normals"][i:i + 3]
            size = math.sqrt(nx * nx / 4 + ny * ny + nz * nz)
            self.assert_close((nz / size, ny / size, nx / 2 / size), got["normals"][i:i + 3], 0.01, "normal")
        self.assertEqual(got["triangles"],
                         [v for i in range(0, len(g["triangles"]), 3) for v in
                          (g["triangles"][i], g["triangles"][i + 2], g["triangles"][i + 1])])

    def test_normals_follow_geometry(self):
        doc = small_doc(grid(0, 6, 5))
        g = doc["groups"][0]
        got = self.edit(self.make(doc), """
from mathutils import Matrix
objects[0].data.transform(Matrix.Rotation(math.pi / 2, 4, "X"))
""")[0]["groups"][0]
        self.assertEqual(got["triangles"], g["triangles"])
        # 90° around Blender X: game (x, y, z) -> (x, -z, y)
        expected = [a for i in range(0, len(g["normals"]), 3)
                    for a in (g["normals"][i], -g["normals"][i + 2], g["normals"][i + 1])]
        self.assert_close(expected, got["normals"], 0.02, "normales")

    def test_modifiers_and_shape_keys(self):
        doc = small_doc(grid(0, 4, 4), grid(1, 4, 4), grid(2, 3, 3))
        got = self.edit(self.make(doc), """
m = objects[0].modifiers.new("s", "SUBSURF")
m.levels = 1
objects[1].modifiers.new("m", "MIRROR").use_axis = (False, False, True)
o = objects[2]
o.shape_key_add(name="Basis")
key = o.shape_key_add(name="arriba")
for d in key.data:
    d.co.z += 1
key.value = 1.0
""")[0]["groups"]
        self.assertEqual(len(got[0]["triangles"]), 18 * 3 * 2 * 3)
        # vertices + edges + faces of the grid: no new seams must remain
        self.assertEqual(len(got[0]["positions"]) // 3, 16 + 33 + 18)
        self.assertEqual(len(got[1]["triangles"]), 2 * len(doc["groups"][1]["triangles"]))
        self.assertEqual(len(got[1]["positions"]) // 3, 2 * 16 - 4)    # the 4 of the plane are not duplicated
        self.assert_close(doc["groups"][2]["positions"][1::3],
                          [y - 1 for y in got[2]["positions"][1::3]], 1e-5, "clave de forma")
        self.assertEqual(got[2]["triangles"], doc["groups"][2]["triangles"])

    def test_topology(self):
        doc = small_doc(grid(0, 4, 4, shuffle=False), grid(1, 2, 2, shuffle=False))
        got, warnings = self.edit(self.make(doc), """
o = objects[0]
b = bmesh.new()
b.from_mesh(o.data)
b.faces.ensure_lookup_table()
bmesh.ops.delete(b, geom=[b.faces[0], b.faces[1]], context="FACES")
b.to_mesh(o.data)
b.free()
b = bmesh.new()
b.from_mesh(objects[1].data)
bmesh.ops.dissolve_faces(b, faces=list(b.faces))
assert [len(f.verts) for f in b.faces] == [4]
b.to_mesh(objects[1].data)
b.free()
five = [v.index for v in o.data.vertices if (v.co - Vector((1/16, -1/16, math.sin(1/3) * math.cos(1/4) / 8))).length < 1e-5]
assert len(five) == 1
o.vertex_groups.new(name="Mi grupo").add(five, 1.0, "REPLACE")
o.vertex_groups.new(name="0x1234").add(five, 0.5, "REPLACE")
bpy.ops.mesh.primitive_cube_add()
""")
        a, b = got["groups"]
        # the grid corner was only in the first deleted face
        self.assertEqual(len(a["positions"]) // 3, 15)
        self.assert_close(a["positions"], doc["groups"][0]["positions"][3:], 1e-5, "orden")
        self.assertEqual(len(a["triangles"]), 16 * 3)
        self.assertEqual(len(b["triangles"]), 6)
        self.assertEqual(len(b["positions"]) // 3, 4)
        self.assertEqual(a["bones"], BONES + ["0x00001234"])
        self.assertIn([3, 0.5], a["weights"][4])
        self.assertEqual(sorted("Mi grupo" in w or "Cube" in w for w in warnings), [True, True])

    def test_bad_scenes(self):
        out = self.make(small_doc(grid(0, 3, 3), grid(1, 3, 3)))
        for code, text in (("""
o = objects[0].copy()
o.data = o.data.copy()
bpy.context.scene.collection.objects.link(o)
""", "mismo grupo"), ('del bpy.context.scene["s4aimod_doc"]', "no se creó"),
                           ('del objects[0]["s4aimod_info"]', "perdido")):
            with self.assertRaises(S4Error) as ctx:
                self.edit(out, code)
            self.assertEqual(ctx.exception.code, "BAD_VALUE")
            self.assertIn(text, ctx.exception.message)
        got, warnings = self.edit(out, "bpy.data.objects.remove(objects[1])")
        self.assertEqual([g["index"] for g in got["groups"]], [0])
        self.assertIn("grupo 1", warnings[0])

    def test_not_a_blend(self):
        for data in (b"", b"esto no es nada", b"BLENDER-v303" + bytes(range(256))):
            with self.assertRaises(S4Error) as ctx:
                blender.import_(BLENDER, self.write("x.blend", data))
            self.assertIn(ctx.exception.code, ("BAD_VALUE", "TOOL_FAILED"))
            self.assertEqual(self.read(self.path("x.blend")), data)

    def test_bad_doc(self):
        g = grid(0, 3, 3)
        g["bones"][0] = "cadera"
        with self.assertRaises(S4Error) as ctx:
            self.make(small_doc(g))
        self.assertEqual(ctx.exception.code, "BAD_VALUE")
        self.assertFalse(os.path.exists(self.path("m.blend")))


if __name__ == "__main__":
    unittest.main()
