"""Preview of a sim, with synthetic data."""

import json
import os
import struct
import unittest
import xml.etree.ElementTree as ET
import zlib
from unittest import mock

import test_sim
from helpers import casp_bytes
from s4aimod.core import types
from s4aimod.core.dbpf import Key
from s4aimod.core.errors import S4Error
from s4aimod.core.hashing import fnv64
from s4aimod.game import index
from s4aimod.res import combined
from s4aimod.res.rcol import Rcol
from s4aimod.sims import dmap, paint, preview, sliders
from test_dmap import RAW, dmap_bytes, line
from test_geom import geom_bytes
from test_paint import dds, flat

ROOT, CHILD = 0x11, 0x22                            # the bones used by the vertices of `geom_bytes`
STILL = (0, 0, 0)
EMPTY = (preview.BACKGROUND,) * 3
ANA = f"0x{test_sim.SIM:X}"
HEAD = Key(preview.GEOM, 0, 0x70)


def rig(*bones, version=3, label=b"hues"):
    out = struct.pack("<3I", version, 1, len(bones))
    for name, parent, position in bones:
        out += struct.pack("<10f", *position, 0, 0, 0, 1, 1, 1, 1) + struct.pack("<I", len(label)) + label
        out += struct.pack("<iiII", 0, parent, name, 0)
    return out + bytes(136)


def bond(*bones):
    body = struct.pack("<2I", 1, len(bones))
    for name, move, scale, turn in bones:
        body += struct.pack("<I10f", name, *move, *scale, *turn)
    return Rcol(1, 0, [Key(preview.BOND, 0, 1)], [], [body]).pack()


def bgeo(lods, entries, vectors):
    """`lods`: (base ID, entries, vectors); `entries`: (skip, position?)."""
    body = struct.pack("<4s4I", b"BGEO", 0x600, len(lods), len(entries), len(vectors))
    body += b"".join(struct.pack("<3I", *lod) for lod in lods)
    body += b"".join(struct.pack("<h", jump * 4 + moved) for jump, moved in entries)
    body += b"".join(struct.pack("<3H", *(round(x * 8000) + 0x8000 for x in v)) for v in vectors)
    return Rcol(1, 0, [Key(preview.BGEO, 0, 1)], [], [body]).pack()


def itg(type_, instance):
    return struct.pack("<QII", instance, type_, 0)


def feature(shape=None, pose=0, maps=0, sculpt=False):
    """A `sim_modifier` or a sculpt."""
    body = struct.pack("<5I", 176 if sculpt else 144, 0x2078, 1, 0, 0x30000001 if shape else 0)
    if sculpt:
        body += itg(1, 7) * 3 + b"\x01" + itg(2, maps) + itg(2, 0) + itg(preview.BOND, pose)
    else:
        body += itg(preview.BOND, pose) + itg(2, maps) + itg(2, 0) + struct.pack("<I", 0)
    external = [Key(preview.BGEO, 0, shape)] if shape else []
    return Rcol(1, 0, [Key(preview.MODIFIER, 0, 1)], external, [body]).pack()


def regions(*entries):
    """`entries`: (region, layer, meshes)."""
    body = struct.pack("<2I", 1, len(entries))
    for region, layer, keys in entries:
        body += struct.pack("<IfBI", region, layer, 0, len(keys)) + b"".join(itg(k.type, k.instance) for k in keys)
    return Rcol(1, 0, [Key(preview.REGIONS, 0, 1)], [], [body]).pack()


def tone(texture, *overlays):
    return (struct.pack("<IB", 12, 1) + struct.pack("<QQ3f", texture, 0, 1, 1, 1) + struct.pack("<I", len(overlays))
            + b"".join(struct.pack("<IQ", *o) for o in overlays) + bytes(40))


def pixels(data):
    """Rows of RGB pixels of a PNG of the kind `preview.png` writes."""
    pos, parts = 8, {}
    while pos < len(data):
        size, tag = struct.unpack_from(">I4s", data, pos)
        parts[tag] = data[pos + 8:pos + 8 + size]
        assert struct.unpack_from(">I", data, pos + 8 + size)[0] == zlib.crc32(tag + parts[tag])
        pos += 12 + size
    width, height = struct.unpack_from(">2I", parts[b"IHDR"])
    raw = zlib.decompress(parts[b"IDAT"])
    line = 3 * width + 1
    assert len(raw) == height * line
    return [[tuple(raw[y * line + x:y * line + x + 3]) for x in range(1, line, 3)] for y in range(height)]


class Formats(unittest.TestCase):
    def code(self, code, call, *args):
        with self.assertRaises(S4Error) as ctx:
            call(*args)
        self.assertEqual(ctx.exception.code, code)

    def near(self, got, want):
        self.assertEqual(len(got), len(want))
        for a, b in zip(got, want):
            self.assertAlmostEqual(a, b, 5)

    def test_rig(self):
        bones = preview.rig(rig((ROOT, -1, STILL), (CHILD, 0, (1, 2, 3))))
        self.assertEqual([(b.name, b.parent, b.position) for b in bones], [(ROOT, -1, STILL), (CHILD, 0, (1, 2, 3))])
        self.assertEqual([b.label for b in bones], ["hues", "hues"])
        self.assertEqual(preview.rig(rig((ROOT, -1, STILL), label="b__Niño".encode()))[0].label, "b__Niño")
        self.code("UNSUPPORTED", preview.rig, rig(version=4))
        self.code("BAD_FORMAT", preview.rig, rig((ROOT, 0, STILL)))
        self.assertEqual([preview.rig_name(*w) for w in (("elder", "human"), ("child", "human"), ("adult", "small_dog"),
                                                         ("child", "small_dog"))], ["auRig", "cuRig", "alRig", "cdRig"])

    def test_bgeo_index_continues_but_is_relative_to_its_lod(self):
        vectors = [(1, 1, 1), (0.5, 0, 0), (0, -0.25, 1), (0.25, 0, 0)]
        got = preview.bgeo(bgeo([(900, 2, 2), (50, 2, 2)], [(1, 1), (0, 0), (-1, 1), (1, 1)], vectors))
        self.assertEqual(got, {900: (0.5, 0, 0), 50: (0, -0.25, 1), 51: (0.25, 0, 0)})
        for lods, entries in (([(900, 1, 1)], [(3, 1)]), ([(900, 2, 1)], [(0, 1)]), ([(900, 1, 0)], [(0, 1)]),
                              ([(900, 1, 0), (50, 1, 1)], [(0, 1), (0, 0)])):       # the vector belongs to another level
            self.code("BAD_FORMAT", preview.bgeo, bgeo(lods, entries, [(0, 0, 0)]))

    def test_blend(self):
        shape, pose = Key(preview.BGEO, 0, 5), Key(preview.BOND, 0, 6)
        for sculpt in (False, True):
            relief = 7 if sculpt else 0
            self.assertEqual(preview.blend(feature(5, 6, 8, sculpt), sculpt), (shape, pose, Key(2, 0, 8), 1, relief))
            self.assertEqual(preview.blend(feature(sculpt=sculpt), sculpt), (None, None, None, 1, relief))
        self.code("UNSUPPORTED", preview.blend, feature(5), True)

    def test_bones(self):
        bones = preview.rig(rig((ROOT, -1, STILL), (CHILD, 0, (1, 0, 0))))

        def moved(weight, *pose):
            """Where the point (2, 0, 0) attached to the child bone goes."""
            skin = preview._skin(bones, [(weight, preview.bond(bond(*pose)))])[0]
            m = skin.get(CHILD, (1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0))
            return [2 * m[r] + m[r + 3] for r in (0, 4, 8)]
        quarter = (0, 0, 0.5 ** 0.5, 0.5 ** 0.5 - 1)
        self.near(moved(0.5, (CHILD, (0, 1, 0), STILL, (0,) * 4)), (2, 0.5, 0))
        self.near(moved(0.5, (CHILD, STILL, (1, 0, 0), (0,) * 4)), (2.5, 0, 0))
        self.near(moved(1, (ROOT, STILL, (1, 0, 0), (0,) * 4)), (4, 0, 0))              # the scale is inherited
        self.near(moved(1, (ROOT, STILL, STILL, quarter)), (0, 2, 0))
        self.near(moved(0.5, (ROOT, STILL, STILL, quarter)), (2 ** 0.5, 2 ** 0.5, 0))
        self.assertEqual(preview._skin(bones, [])[0], {})

    def test_joints(self):
        bones = preview.rig(rig((ROOT, -1, STILL), (CHILD, 0, (1, 0, 0))))
        rest = preview._skin(bones, [])[1]
        self.assertEqual([(j.name, j.label, j.parent) for j in rest], [(ROOT, "hues", -1), (CHILD, "hues", 0)])
        self.near(rest[1].matrix, (1, 0, 0, 1, 0, 1, 0, 0, 0, 0, 1, 0))
        pose = preview.bond(bond((ROOT, (0, 3, 0), (1, 0, 0), (0,) * 4)))          # only the parent
        skin, joints = preview._skin(bones, [(1, pose)])
        self.near(joints[0].matrix, (2, 0, 0, 0, 0, 1, 0, 3, 0, 0, 1, 0))
        self.near(joints[1].matrix, (2, 0, 0, 2, 0, 1, 0, 3, 0, 0, 1, 0))          # the child inherits it
        self.near(preview._mul(joints[1].matrix, preview._inverse(rest[1].matrix)), skin[CHILD])

    def test_deform(self):
        mesh = preview.Mesh(geom_bytes())
        self.assertEqual((mesh.ids, mesh.triangles), ([900, 901, 902, 903], [(0, 1, 2), (0, 2, 3)]))
        up = (1, 0, 0, 0, 0, 1, 0, 10, 0, 0, 1, 0)
        got = mesh.deform([(0.5, {901: (0, 0, 2)})], mesh.moves([]), {CHILD: up})
        self.near(got[0], (0, 10 * 55 / 255, 0))                # only the weight of that bone
        self.near(got[1], (1, 10 * 55 / 255, 1))
        self.assertEqual(set(mesh.normals(mesh.positions)), {(0.0, 0.0, 1.0)})

    def test_deformation_maps(self):
        mesh = preview.Mesh(geom_bytes())
        self.assertEqual((mesh.places[0], mesh.skirt), ((-0.25, 0.5), [0.0] * 4))
        texels = [bytes((n, 128, 128)) for n in (0, 0, 255, 0)]
        # row 1, that of vertices 2 and 3 (column 2); row 2, that of vertices 0 (column 1) and 1 (column 3)
        m = dmap.Map(dmap_bytes([line(RAW, body=b"".join(texels)), line(RAW, body=b"".join(texels))], box=(0, 3, 1)))
        moves = mesh.moves([(0.5, m)])
        self.near([x for x, _, _ in moves], (-0.5, -0.5, -0.5, -0.5))       # those with u < 0 go the other way round
        still = [(0, 0, 0)] * 4
        self.assertEqual(preview._join([mesh, mesh], [moves, still]), [[tuple(v / 2 for v in w) for w in moves]] * 2)
        ((_, got, _),), joints = preview.deform([mesh], [], [(0.5, None, m, None), (0, None, m, None)])
        self.near(got[1], (0.5, moves[1][1], moves[1][2]))
        self.assertEqual(joints, [])
        mesh.places = None                                                  # without a second UV layer it does not move
        self.assertEqual(set(mesh.moves([(1, m)])), {STILL})

    def test_build_maps(self):
        def names(*who):
            return [preview.build_maps(*who)[i] for i in (0, 2)]
        self.assertEqual(names("teen", "female", "human"), [fnv64("yfbody_Heavy_Shape"), fnv64("yfbody_Lean_Shape")])
        self.assertEqual(names("elder", "male", "human")[0], fnv64("embody_Heavy_Shape"))
        self.assertEqual(names("child", "male", "human")[0], fnv64("cubody_Heavy_Shape"))
        self.assertEqual(names("adult", "male", "cat")[1], 0x934DA30434709AEC)      # its name is not known

    def test_regions(self):
        a, b, c = (Key(preview.GEOM, 0, i) for i in (1, 2, 3))
        self.assertEqual(preview.regions(regions((9, 2.5, [a, b]), (0, 0, [c]))), [(9, 2.5, {a, b}), (0, 0, {c})])

        def shown(*parts):
            return sorted(mesh for _, mesh in preview.visible(parts))
        hair, hat = {a: "corto", b: "largo"}, {c: "gorro"}
        table = [(9, 1, {a}), (10, 1, {a}), (9, 3, {b})]
        self.assertEqual(shown((hair, table)), ["corto", "largo"])                  # a part does not cover itself
        self.assertEqual(shown((hair, table), (hat, [(9, 2, {c})])), ["corto", "largo"])
        self.assertEqual(shown((hair, table), (hat, [(9, 5, {c})])), ["gorro"])
        self.assertEqual(shown((hair, table), (hat, [(10, 5, {c})])), ["gorro", "largo"])
        self.assertEqual(shown((hair, table), (hat, [(0, 5, {c})])), ["corto", "gorro", "largo"])   # region 0: always
        self.assertEqual(shown((hair, None), (hat, None)), ["corto", "gorro", "largo"])

    def square(self, z=0, color=(100, 50, 200), alpha=255, clear=False):
        """The square of `geom_bytes`; with `clear`, only its left half is visible."""
        mesh = preview.Mesh(geom_bytes())
        positions = [(x, y, z) for x, y, _ in mesh.positions]
        return preview.Surface(mesh, positions, mesh.normals(positions),
                               lambda u, v: color + (0 if clear and u > 0.5 else alpha,), clear)

    def test_transparent_surfaces(self):
        def middle(*surfaces):
            row = pixels(preview.render([surfaces], 64, (0,))[0])[32]
            return row[24], row[40]
        skin, hair = middle(self.square()), middle(self.square(color=(0, 200, 0)))
        self.assertEqual(skin[0], skin[1])
        self.assertGreater(skin[0][2], skin[0][0])
        near = self.square(0.01, (0, 200, 0), clear=True)
        self.assertEqual(middle(near, self.square()), (hair[0], skin[1]))
        self.assertEqual(middle(self.square(-0.01, (0, 200, 0), clear=True), self.square()), skin)      # behind
        half = middle(self.square(0.01, (0, 200, 0), 128, True), self.square())[0]
        self.assertTrue(skin[0][1] < half[1] < hair[0][1], half)

    def test_map_places(self):
        """Normal maps that only bring a piece of their color texture."""
        hat, body = preview.casp.BODY_TYPES.index("Hat"), preview.casp.BODY_TYPES.index("FullBody")

        def corner(size, kind, animal=False, color=None):
            color = color or ((2048, 1024) if animal else (1024, 2048))
            texture, color = (mock.Mock(spec=("width", "height"), width=w, height=h) for w, h in (size, color))
            got = preview._frame(texture, color, kind, animal)
            return None if got is texture else (got._corner, (got.width, got.height))
        human, pet = (1024, 2048), (2048, 1024)
        self.assertIsNone(corner((1024, 2048), body))
        self.assertIsNone(corner((512, 512), body, color=(512, 512)))
        self.assertEqual(corner((1024, 1024), body), ((0, 1024), human))
        self.assertEqual(corner((1024, 1024), hat), ((0, 0), human))
        self.assertEqual(corner((1024, 512), body), ((0, 1536), human))
        self.assertEqual(corner((512, 256), hat), ((512, 256), human))
        self.assertEqual(corner((512, 1024), body, True), ((1536, 0), pet))
        self.assertEqual(corner((2048, 2048), body), ((0, 2048), (2048, 4096)))         # high-resolution mods

    def test_maps_by_piece(self):
        """The shine of a garment disappears under the one worn on top, and the light adds up."""
        kinds = {n: preview.casp.BODY_TYPES.index(n) for n in ("UpperBody", "FullBody", "Hat")}
        green = dds(b"DXT5", 4, 4, bytes((255, 255)) + bytes(6) + struct.pack("<HHI", 0x7E0, 0, 0))
        data = {Key(types.DST, 0, i): green for i in (1, 2)}

        def part(layer, **links):
            return {"sort_layer": layer, "composition_method": 0,
                    "links": {k: str(Key(types.DST, 0, i)) for k, i in links.items()}}

        def maps(**parts):
            loader = preview.Loader(lambda type_, ids: {k: v for k, v in data.items()
                                                        if k.type == type_ and k.instance in ids})
            parts = {kinds[k]: p for k, p in parts.items()}
            return loader._maps({"species": "human"}, parts, set(parts) - preview.WORN, {"looks": []})

        def first(image):
            return image.block(0, 0)[0][:3]
        shiny = part(1, diffuse=1, specular_map=2)
        got = maps(UpperBody=shiny, Hat=part(0, diffuse=1, emission=2))
        self.assertEqual({k: sorted(v) for k, v in got.items()},
                         {None: ["roughness", "specular"], kinds["UpperBody"]: [], kinds["Hat"]: ["emission"]})
        self.assertEqual((first(got[None]["specular"]), got[None]["specular"].width), ((255,) * 3, 512))
        self.assertEqual(first(got[kinds["Hat"]]["emission"]), (0, 255, 0))
        got = maps(UpperBody=shiny, FullBody=part(2, diffuse=1))
        self.assertEqual(first(got[None]["specular"]), (51,) * 3)

    def test_png(self):
        data = preview.png([bytes((1, 2, 3, 4, 5, 6, 7, 0))] * 3, True)
        self.assertEqual(struct.unpack_from(">2I2B", data, 16), (2, 3, 8, 6))
        size = struct.unpack_from(">I", data, 33)[0]
        self.assertEqual(data[37:41], b"IDAT")
        self.assertEqual(zlib.decompress(data[41:41 + size]), b"\0\1\2\3\4\5\6\7\0" * 3)
        self.assertEqual(struct.unpack_from(">2I2B", preview.png([bytes(6)]), 16), (2, 1, 8, 2))

    def test_render(self):
        surfaces = [self.square()]
        image, *size = preview.render([surfaces, surfaces], 64, (0, 180))
        rows = pixels(image)
        self.assertEqual((size, len(rows), len(rows[0])), ([128, 128], 128, 128))
        self.assertEqual(rows[:64], rows[64:])
        lit = [sum(v != EMPTY for row in rows[:64] for v in row[x:x + 64]) for x in (0, 64)]
        self.assertGreater(lit[0], 1500)                        # the square, seen from the front…
        self.assertEqual(lit[1], 0)                             # …and from behind, which is not drawn
        self.code("BAD_FORMAT", preview.render, [[]], 64, (0,))

    def test_render_fits_the_figure(self):
        tall = self.square()
        tall = tall._replace(positions=[(x / 4, y, z) for x, y, z in tall.positions])
        image, width, height = preview.render([[tall]], 64, (0,), False)
        rows = pixels(image)
        self.assertEqual((len(rows[0]), len(rows)), (width, height))
        self.assertEqual(height, 64)
        self.assertTrue(16 <= width < 24, width)
        self.assertGreater(sum(row[width // 2] != EMPTY for row in rows), 56)
        self.assertTrue(all(row[0] == row[-1] == EMPTY for row in rows))


class Command(test_sim.SimHome):
    kinds = (preview.HEAD, 6)

    def setUp(self):
        original = test_sim.outfit
        with mock.patch.object(test_sim, "outfit", lambda category: original(category, self.kinds)):
            super().setUp()
        root = ET.Element("combined")
        ET.SubElement(root, "R", n="casmodifiertuning").append(ET.fromstring(
            f'<I c="Client_CASModifierTuning" i="casmodifiertuning" m="x" n="T_YoungAdult" s="{fnv64("T_YoungAdult")}">'
            '<L n="Ages"><E>YOUNGADULT</E></L><L n="Modifiers"><U><T n="ModifierName">yfheadNose_Wide</T>'
            '<T n="Scale">0</T></U></L><E n="OccultType">HUMAN</E></I>'))
        self.resources = {
            Key(types.COMBINED_TUNING, 0, 1): combined.pack(root),
            Key(types.CASP, 0, 0x111): casp_bytes(meshes=[HEAD]), HEAD: geom_bytes(),
            Key(types.LRLE, 0, 0x99): flat((0, 0, 0, 0)), Key(preview.REGIONS, 0, 0x99): regions((0, 0, [HEAD])),
            Key(preview.TONE, 0, 0x77D6): tone(0x50, (0x2010, 0x51), (0x1010, 0x52)),
            Key(types.LRLE, 0, 0x50): flat((200, 100, 50, 255)), Key(types.LRLE, 0, 0x51): flat((0, 0, 0, 0)),
            Key(types.LRLE, 0, 7): flat((128, 128, 128, 255)),
            Key(preview.RIG, 0, fnv64("auRig")): rig((ROOT, -1, STILL), (CHILD, 0, (0, 1, 0))),
            Key(preview.SCULPT, 0, 501): feature(sculpt=True), Key(preview.SCULPT, 0, 502): feature(1, sculpt=True),
            Key(preview.MODIFIER, 0, 10): feature(1, 2), Key(preview.MODIFIER, 0, 11): feature(),
            Key(preview.MODIFIER, 0, 20): feature(),
            Key(preview.MODIFIER, 0, 12): feature(maps=3), Key(preview.MODIFIER, 0, 13): feature(99),
            Key(preview.MODIFIER, 0, fnv64("yfheadNose_Wide")): feature(1, 2),
            Key(preview.BGEO, 0, 1): bgeo([(900, 1, 1)], [(0, 1)], [(-1, 0, 0)]),
            Key(preview.BOND, 0, 2): bond((CHILD, (0, 1, 0), STILL, (0,) * 4))}
        self.db, self.out = self.path("i.sqlite"), self.path("x.png")
        self.build()

    def build(self):
        os.makedirs(self.path("data"), exist_ok=True)
        self.package("data/g.package", self.resources)
        self.ok("index", "build", "--db", self.db, "--folder", "game=" + self.path("data"))

    def argv(self, *extra):
        return ("sim", "preview", self.home, "--out", self.out, "--size", "64", "--db", self.db) + extra

    def draw(self, modifiers, *extra):
        """(warning or None, first row of heads, second)."""
        doc = json.dumps({"id": ANA, "face": {"modifiers": modifiers}})
        env, code = self.run_cli(*self.argv("--doc", doc, "--force", *extra))
        self.assertEqual(code, 0, env)
        self.assertEqual((env["data"]["rows"], env["data"]["width"], env["data"]["height"]), (["before", "after"], 192, 128))
        rows = pixels(self.read(self.out))
        return env["warnings"], rows[:64], rows[64:]

    def figure(self, body=False):
        doc = self.get()[0]
        with index.Index(self.db) as ix:
            loader = preview.Loader(lambda type_, ids: ix.read_all(type_, "game", ids))
            return loader.figure(doc, {}, body)

    def test_figure(self):
        fig = self.figure()
        self.assertEqual([(s.name, s.clear) for s in fig.surfaces], [("Head", False)])
        skin, = fig.surfaces
        self.assertIsInstance(skin.image, paint.Skin)
        self.assertEqual(skin.paint, skin.image.at)
        self.assertEqual([(j.name, j.label, j.parent) for j in fig.joints], [(ROOT, "hues", -1), (CHILD, "hues", 0)])
        self.assertEqual(set(fig.notes), {"missing", "maps", "looks"})

    def test_current(self):
        before = self.get()
        env, _ = self.run_cli(*self.argv("--sim", ANA))
        self.assertEqual(env["data"], {
            "path": self.out, "sim": f"0x{test_sim.SIM:016X}", "name": "Ana Ñu", "outfit": "daily", "view": "head",
            "rows": ["current"],
            "width": 192, "height": 64, "columns": ["front", "three_quarter", "profile"]})
        self.assertFalse(env.get("warnings"))
        self.assertEqual((len(pixels(self.read(self.out))), self.get()), (64, before))
        self.err("EXISTS", *self.argv("--sim", ANA))

    def test_changes(self):
        warnings, before, after = self.draw({"0xA": 1})
        self.assertFalse(warnings)
        self.assertNotEqual(before, after)
        warnings, before, after = self.draw({"0xA": 0.5})
        self.assertIn("changes nothing", warnings[0])
        self.assertEqual(before, after)
        warnings, before, after = self.draw({"yfheadNose_Wide": 1})     # the tuning cancels it with `Scale` 0
        self.assertFalse(warnings)
        self.assertEqual(before, after)

    def test_what_is_not_shown(self):
        warnings = self.draw({"0xC": 1, "0xD": 1, "0xE": 1})[0]
        self.assertEqual(len(warnings), 2)
        self.assertIn("2 traits", warnings[0])
        self.assertIn(f"0x{14:016X}", warnings[0])
        self.assertIn(f"1 deformation maps are missing or cannot be read: 0x{3:016X}", warnings[1])

    def test_maps(self):
        self.resources[Key(dmap.DMAP, 0, 3)] = self.shrink()
        self.build()
        warnings, before, after = self.draw({"0xC": 1})
        self.assertFalse(warnings)
        self.assertNotEqual(before, after)

    def shrink(self):
        """Map that lowers all the points."""
        return dmap_bytes([line(RAW, body=b"\x80\xff\x80" * 4)] * 5)

    def test_body(self):
        shirt = Key(preview.GEOM, 0, 0x71)
        self.resources.update({
            Key(types.CASP, 0, 0x222): casp_bytes(meshes=[shirt], texture=0x98), shirt: geom_bytes(),
            Key(types.LRLE, 0, 0x98): flat((0, 255, 0, 255)), Key(preview.REGIONS, 0, 0x98): regions((0, 0, [shirt]))})
        self.build()
        drawn = []

        def draw(*extra):
            env, code = self.run_cli(*self.argv("--sim", ANA, "--force", *extra))
            self.assertEqual((code, env.get("warnings")), (0, []), env)
            drawn.append(pixels(self.read(self.out)))
            return env["data"], drawn[-1]
        data, rows = draw("--view", "body")
        self.assertEqual((data["view"], data["columns"]), ("body", ["front", "three_quarter", "profile", "back"]))
        self.assertEqual((data["width"], data["height"]), (len(rows[0]), len(rows)))
        self.assertEqual(len(rows), 64)
        self.assertTrue(any(g > 100 and not r and not b for row in rows for r, g, b in row))      # clothing, on top
        self.assertFalse(any(g > 100 and not r and not b for row in draw()[1] for r, g, b in row))    # does not appear here

    def test_builds(self):
        doc = json.dumps({"id": ANA, "physique": [1, 0, 0.57]})

        def rows():
            self.build()
            env, code = self.run_cli(*self.argv("--doc", doc, "--force"))
            self.assertEqual((code, len(env.get("warnings"))), (0, 0), env)
            got = pixels(self.read(self.out))
            return got[:64], got[64:]
        before, after = rows()                                              # the game does not have all the maps
        self.assertEqual(before, after)
        self.resources[Key(dmap.DMAP, 0, fnv64("yfbody_Heavy_Shape"))] = self.shrink()
        before, after = rows()
        self.assertNotEqual(before, after)

    def test_looks(self):
        def center():
            self.build()
            env, code = self.run_cli(*self.argv("--sim", ANA, "--force"))
            self.assertEqual(code, 0, env)
            return env.get("warnings"), pixels(self.read(self.out))[32][32]
        warnings, (r, g, b) = center()
        self.assertFalse(warnings)                                  # layer 0x52 is of the other sex: not even looked up
        self.assertTrue(r > g > b, (r, g, b))
        self.assertAlmostEqual(g / b, 2, delta=0.1)
        self.resources[Key(types.LRLE, 0, 0x99)] = flat((0, 0, 255, 255))
        self.resources[Key(types.RLE2, 0, 0x99)] = b"no se lee: hay LRLE"
        warnings, painted = center()                                # the head texture, blended over the skin
        self.assertFalse(warnings)
        self.assertEqual(painted[:2], (0, 0))
        self.resources[Key(types.LRLE, 0, 0x99)] = b"LRLE rota"
        del self.resources[Key(types.RLE2, 0, 0x99)]
        del self.resources[Key(preview.TONE, 0, 0x77D6)]
        warnings, (r, g, b) = center()                              # without tone or texture: gray, with a warning
        self.assertEqual(r, g)
        self.assertEqual(len(warnings), 1)
        self.assertIn("2 textures or parts", warnings[0])
        self.assertIn(f"0x{0x77D6:016X}", warnings[0])

    def test_errors(self):
        self.err("AMBIGUOUS", *self.argv())
        self.err("BAD_VALUE", *self.argv("--sim", ANA, "--size", "20"))
        self.err("BAD_VALUE", *self.argv("--sim", ANA, "--doc", '{"id": "%s", "nada": 1}' % ANA))
        for key in (HEAD, Key(preview.RIG, 0, fnv64("auRig")), Key(types.CASP, 0, 0x111)):
            del self.resources[key]
            self.build()
            self.err("ITEM_NOT_FOUND", *self.argv("--sim", ANA))
        self.assertFalse(os.path.exists(self.out))

    def test_read_some(self):
        with index.Index(self.db) as ix:
            self.assertEqual([k.instance for k in ix.read_all(sliders.MODIFIER, "game", [10, 77])], [10])
            self.assertEqual(len(ix.read_all(sliders.MODIFIER)), 6)
            self.assertEqual(ix.read_all(sliders.MODIFIER, "mods", [10]), {})
            opened = list(ix._packages.values())
            self.assertEqual(len(opened), 1)                        # the package is opened only once
        self.assertEqual(ix._packages, {})


class Headless(Command):
    kinds = (2, 6)

    def test_errors(self):
        self.err("UNSUPPORTED", *self.argv("--sim", ANA))

    test_current = test_changes = test_what_is_not_shown = test_looks = test_read_some = None
    test_maps = test_body = test_builds = test_figure = None


class Hair(Command):
    kinds = (preview.HEAD, 2)

    def test_hair(self):
        hair = Key(preview.GEOM, 0, 0x71)

        def draw(**head):
            self.resources.update({
                Key(types.CASP, 0, 0x111): casp_bytes(meshes=[HEAD], **head), hair: geom_bytes(),
                Key(types.CASP, 0, 0x222): casp_bytes(meshes=[hair], texture=0x98),
                Key(types.LRLE, 0, 0x98): flat((0, 255, 0, 255)), Key(preview.REGIONS, 0, 0x98): regions((0, 0, [hair]))})
            self.build()
            env, code = self.run_cli(*self.argv("--sim", ANA, "--force"))
            self.assertEqual((code, env.get("warnings")), (0, []), env)
            return pixels(self.read(self.out))[32][32]
        r, g, b = draw()
        self.assertEqual((r, b), (0, 0))
        worn = next(s for s in self.figure().surfaces if s.clear)
        self.assertEqual(worn.name, "Hair")
        self.assertIsInstance(worn.image, paint.Texture)
        self.assertEqual(worn.paint, worn.image.at)
        r, g, b = draw(hides=1 << 2)                                # another part hides it, as a helmet does
        self.assertTrue(r > g > b, (r, g, b))

    test_current = test_changes = test_what_is_not_shown = test_looks = test_errors = test_read_some = None
    test_maps = test_body = test_builds = test_figure = None


if __name__ == "__main__":
    unittest.main()
