import copy
import itertools
import struct
import unittest

from s4aimod.core.dbpf import Key
from s4aimod.core.errors import S4Error
from s4aimod.res import meshdoc, mlod
from s4aimod.res.rcol import Rcol

W = 511
POS = 1 / W
UV = 1 / 32767
BONES = [0x11, 0x22]
# 28-byte vertex: position, normal, UV, bones, weights
DECL = [(0, 0, 7, 0), (1, 0, 8, 8), (2, 0, 6, 12), (3, 0, 4, 16), (4, 0, 8, 20), (6, 0, 8, 24)]
STRIDE = 28
QUAD = [0, 1, 2, 0, 2, 3]


def matd(params):
    """MATD with parameters of 4 floats."""
    head = 16 + 16 * len(params)
    entries = b"".join(struct.pack("<4I", mlod.fnv32(name), 1, 4, head + 16 * i) for i, name in enumerate(params))
    body = b"MTRL" + struct.pack("<3I", 0, 16 * len(params), len(params)) + entries
    body += b"".join(struct.pack("<4f", *v) for v in params.values())
    return b"MATD" + struct.pack("<6I", 0x103, 1, 2, len(body), 0, 0) + body


def vertex(x, y, z, u=0.0, v=0.0, bone=0, w=W):
    return (struct.pack("<3hH", round(x * w), round(y * w), round(z * w), w) + bytes([128, 255, 128, 128])
            + struct.pack("<2h", round(u / UV), round(v / UV)) + bytes([bone, 0, 0, 0, 255, 0, 0, 0, 10, 20, 30, 255]))


def quad(z):
    return b"".join(vertex(x, y, z, u, v) for x, y, u, v in
                    ((0, 0, 0, 0), (1, 0, 0.5, 0), (1, 1, 0.5, 0.5), (0, 1, 0, 0.5)))


def build(meshes, modl=False, flags=0x1850, external_lod=False):
    """`meshes`: list of (vertices, base indices, [state indices]). They share VBUF, IBUF and material."""
    public = 2 if modl else 1
    ref = lambda i: (1 << 28) | (i + 1)  # private block number i
    vrtf, vbuf, swz, ibuf, mat, scale = (ref(i) for i in range(6))

    records, segments, indices, table = b"", [], [], b""
    for k, (verts, base, states) in enumerate(meshes):
        so, si, n = len(records), len(indices), len(verts) // STRIDE
        records += verts
        segments.append(struct.pack("<3I", STRIDE, n, so) + struct.pack("<7I", 2, 2, 1, 2, 1, 1, 1))
        indices += base
        state_rows = []
        for s in states:
            state_rows.append(struct.pack("<5I", 7, len(indices), min(s), max(s) - min(s) + 1, len(s) // 3))
            indices += s
        body = struct.pack("<6I", 100 + k, mat, vrtf, vbuf, ibuf, (flags << 8) | 3)
        body += struct.pack("<6I", so, 0, si, 0, n, len(base) // 3)
        body += struct.pack("<6f", 0, 0, 0, 1, 1, 0) + struct.pack("<II2I", 0, 2, *BONES) + struct.pack("<I", scale)
        body += struct.pack("<I", len(states)) + b"".join(state_rows) + bytes(24)
        if flags & 0x4000:
            body += bytes(48)
        table += struct.pack("<I", len(body)) + body

    version = 0x206 if flags & 0x4000 else 0x205
    diffs = [(b - a) & 0xFFFF for a, b in zip([0] + indices, indices)]
    private = [
        b"VRTF" + struct.pack("<4I", 2, STRIDE, len(DECL), 0) + bytes(itertools.chain.from_iterable(DECL)),
        b"VBUF" + struct.pack("<3I", 0x101, 0, swz) + records,
        struct.pack("<I", len(segments)) + b"".join(segments),
        b"IBUF" + struct.pack("<3I", 2, 1, 0) + struct.pack(f"<{len(diffs)}H", *diffs),
        matd({"uvScales": (UV, UV, 0, 0)}),
        matd({"posScale": (POS, POS, POS, 1)}),
    ]
    lod = b"MLOD" + struct.pack("<II", version, len(meshes)) + table
    chunks = [lod]
    if modl:
        target = 0x30000001 if external_lod else 2
        head = b"MODL" + struct.pack("<II6fI", 0x300, 2, 0, 0, 0, 1, 1, 0, 0) + bytes(16)
        head += struct.pack("<IIHHff", target, 0, 0, 0, 0, 10) + struct.pack("<IIHHff", 0x30000001, 0, 1, 0, 10, 20)
        chunks = [head, lod]
    keys = [Key(0x100 + i, 0, i) for i in range(len(chunks) + len(private))]
    external = [Key(0x01D10F34, 0, 0xABC)] if modl else []
    return Rcol(public, 0, keys, external, chunks + private).pack()


def two_meshes(**kw):
    return build([(quad(0), QUAD, []), (quad(0.5), QUAD, [])], **kw)


def add_vertex(g, source, position):
    """Copies a vertex with another position and returns its index."""
    n = len(g["positions"]) // 3
    g["positions"] += position
    g["normals"] += g["normals"][3 * source:3 * source + 3]
    for layer in g["uvs"]:
        layer += layer[2 * source:2 * source + 2]
    for layer in g["colors"]:
        layer += layer[4 * source:4 * source + 4]
    g["weights"].append(list(g["weights"][source]))
    return n


class MlodTest(unittest.TestCase):
    def assert_error(self, code, data, doc, lod=None):
        with self.assertRaises(S4Error) as cm:
            mlod.from_doc(data, doc, lod)
        self.assertEqual(cm.exception.code, code, cm.exception.message)

    def coherent(self, data):
        scene = mlod._Scene(data)
        cursor = 0
        for m in scene.meshes:
            segment = [s for s in scene.segments(scene.vbuf(m))[1] if s[3] == m.so]
            self.assertEqual([s[1:] for s in segment], [[STRIDE, scene.total_vertices(m), m.so]])
            start, end = mlod._index_range(m)
            self.assertEqual(start, cursor)
            cursor = end
            self.assertLess(max(scene.triangles(m)), m.vc)
        self.assertEqual(cursor, len(scene.indices(scene.chunk(scene.meshes[0].ibuf, "IBUF"))))

    def test_read(self):
        data = two_meshes()
        doc = meshdoc.validate(mlod.to_doc(data, "k"))
        self.assertEqual((doc["kind"], doc["key"], doc["lod"], doc["state"]), ("object", "k", None, None))
        g = doc["groups"][1]
        self.assertEqual(g["triangles"], QUAD)
        self.assertEqual(g["positions"][6:9], [1.0, 1.0, round(0.5 * W) / W])
        self.assertEqual(g["normals"][:3], [0, 1.0, 0])
        self.assertAlmostEqual(g["uvs"][0][4], 0.5, places=4)
        self.assertEqual(g["colors"][0][:4], [10 / 255, 20 / 255, 30 / 255, 1.0])
        self.assertEqual(g["bones"], ["0x00000011", "0x00000022"])
        self.assertEqual(g["weights"][0], [[0, 1.0]])
        info = mlod.info(data)
        self.assertEqual([(x["vertices"], x["triangles"], x["role"], x["editable"]) for x in info["groups"]],
                         [(4, 2, "model", "full")] * 2)

    def test_roundtrip(self):
        for data in (two_meshes(), two_meshes(modl=True)):
            out, changes = mlod.from_doc(data, mlod.to_doc(data, "k"))
            self.assertEqual((out, changes), (data, []))

    def test_edit_shared_buffers(self):
        data = two_meshes()
        doc = mlod.to_doc(data, "k")
        g = doc["groups"][0]
        new = add_vertex(g, 0, [2.0, 2.0, 0.0])
        g["triangles"] += [1, new, 2]
        out, changes = mlod.from_doc(data, dict(doc, groups=[g]))
        self.assertEqual(changes, [{"group": 0, "vertices": [4, 5], "triangles": [2, 3]}])
        self.coherent(out)
        after = mlod.to_doc(out, "k")["groups"]
        self.assertTrue(meshdoc.same_geometry(g, after[0], pos=POS, uv=1e-4))
        self.assertEqual(after[1], mlod.to_doc(data, "k")["groups"][1])
        first, second = mlod._Scene(out).meshes
        self.assertEqual((first.vc, first.pc, second.so, second.si), (5, 3, 5 * STRIDE, 9))
        self.assertAlmostEqual(first.bounds[3], 2.0, delta=POS)
        # the normal and tangent of the new vertex have been written
        self.assertEqual(after[0]["normals"][-3:], [0, 1.0, 0])

    def test_edit_fewer_vertices(self):
        data = two_meshes()
        doc = mlod.to_doc(data, "k")
        g = doc["groups"][0]
        for field, width in (("positions", 3), ("normals", 3)):
            g[field] = g[field][:3 * width]
        g["uvs"] = [g["uvs"][0][:6]]
        g["colors"] = [g["colors"][0][:12]]
        g["weights"] = g["weights"][:3]
        g["triangles"] = [0, 1, 2]
        out, _ = mlod.from_doc(data, dict(doc, groups=[g]))
        self.coherent(out)
        self.assertEqual(mlod._Scene(out).meshes[1].so, 3 * STRIDE)

    def test_separate_states_are_kept(self):
        # the state has its own vertices (4..6) after those of the base
        verts = quad(0) + quad(0.25)[:3 * STRIDE]
        data = build([(verts, QUAD, [[4, 5, 6]]), (quad(0.5), QUAD, [])])
        doc = mlod.to_doc(data, "k")
        g = doc["groups"][0]
        self.assertEqual(len(g["positions"]), 12)
        g["triangles"] += [0, add_vertex(g, 1, [0.5, 2.0, 0.0]), 1]
        out, _ = mlod.from_doc(data, dict(doc, groups=[g]))
        self.coherent(out)
        scene = mlod._Scene(out)
        m = scene.meshes[0]
        state = m.states[0]
        self.assertEqual((m.vc, state["mvi"], state["vc"], state["si"]), (8, 5, 3, 9))
        self.assertEqual(scene.triangles(m, state["si"], 1), [5, 6, 7])
        self.assertEqual(scene.records(m)[5 * STRIDE:], verts[4 * STRIDE:])
        self.assertEqual(scene.meshes[1].si, 12)

    def test_shared_state_edits_in_place(self):
        # the state shares vertices 0 and 2 with the base and also has one of its own (4)
        verts = quad(0) + vertex(0.25, 0.25, 0.25)
        data = build([(verts, QUAD, [[0, 4, 2]]), (quad(0.5), QUAD, [])])
        self.assertEqual([(g["vertices"], g["editable"]) for g in mlod.info(data)["groups"]],
                         [(5, "vertices"), (4, "full")])
        doc = meshdoc.validate(mlod.to_doc(data, "k"))
        self.assertEqual(len(doc["groups"][0]["positions"]), 15)
        self.assertEqual(mlod.from_doc(data, doc), (data, []))

        old = mlod._Scene(data)
        for vertex_index, value in ((0, -2.0), (4, 3.0)):  # 4 is only used by the state
            doc = mlod.to_doc(data, "k")
            g = doc["groups"][0]
            g["positions"][3 * vertex_index] = value
            g["uvs"][0][2 * vertex_index] = 0.25
            out, changes = mlod.from_doc(data, doc)
            self.assertEqual(changes, [{"group": 0, "vertices": [5, 5], "triangles": [2, 2]}])
            self.coherent(out)
            new = mlod._Scene(out)
            ibuf = lambda s: s.rcol.chunks[s.chunk(s.meshes[0].ibuf, "IBUF")]
            self.assertEqual(ibuf(new), ibuf(old))
            self.assertEqual([(m.si, m.pc, m.vc) for m in new.meshes], [(m.si, m.pc, m.vc) for m in old.meshes])
            after = mlod.to_doc(out, "k")["groups"]
            self.assertAlmostEqual(after[0]["positions"][3 * vertex_index], value, delta=POS)
            self.assertAlmostEqual(after[0]["uvs"][0][2 * vertex_index], 0.25, delta=1e-4)
            self.assertEqual(after[1], mlod.to_doc(data, "k")["groups"][1])
            m = new.meshes[0]
            self.assertAlmostEqual(m.bounds[0 if value < 0 else 3], value, delta=POS)

    def test_shared_state_topology_is_unsupported(self):
        data = build([(quad(0), QUAD, [[0, 1, 2]]), (quad(0.5), QUAD, [])])
        doc = mlod.to_doc(data, "k")
        doc["groups"][0]["triangles"] = [0, 1, 2]
        with self.assertRaises(S4Error) as cm:
            mlod.from_doc(data, doc)
        self.assertEqual(cm.exception.code, "UNSUPPORTED")
        self.assertIn("solo se pueden mover vértices", cm.exception.message)
        # the other group does admit topology changes and drags the state indices along
        doc = mlod.to_doc(data, "k")
        doc["groups"][1]["triangles"] = [0, 1, 2]
        out, _ = mlod.from_doc(data, doc)
        self.coherent(out)

    def test_shared_state_rescale(self):
        data = build([(quad(0), QUAD, [[0, 1, 2]]), (quad(0.5), QUAD, [])])
        doc = mlod.to_doc(data, "k")
        doc["groups"][0]["positions"][0] = -100.0
        doc["groups"][0]["uvs"][0][0] = 4.0
        out, _ = mlod.from_doc(data, doc)
        self.coherent(out)
        after = mlod.to_doc(out, "k")["groups"]
        self.assertAlmostEqual(after[0]["positions"][0], -100.0, delta=0.01)
        self.assertAlmostEqual(after[0]["uvs"][0][0], 4.0, delta=1e-3)
        self.assertTrue(meshdoc.same_geometry(mlod.to_doc(data, "k")["groups"][1], after[1], pos=0.01, uv=2e-4))

    def test_position_scale(self):
        data = two_meshes()
        doc = mlod.to_doc(data, "k")
        doc["groups"][0]["positions"][0] = -100.0  # does not fit in 32767 / 511
        out, _ = mlod.from_doc(data, doc)
        scene = mlod._Scene(out)
        first, second = scene.meshes
        scale = scene.pos_scale(first)[0]
        self.assertAlmostEqual(scale, 100 / 32767, places=7)
        for m in (first, second):
            ws = {v[0] for v in struct.iter_unpack("<6xH20x", scene.records(m))}
            self.assertEqual(ws, {int(1 / scale)})
        after = mlod.to_doc(out, "k")["groups"]
        self.assertAlmostEqual(after[0]["positions"][0], -100.0, delta=0.01)
        self.assertTrue(meshdoc.same_geometry(mlod.to_doc(data, "k")["groups"][1], after[1], pos=0.01))

    def test_uv_scale(self):
        data = two_meshes()
        doc = mlod.to_doc(data, "k")
        doc["groups"][0]["uvs"][0][0] = 4.0
        out, _ = mlod.from_doc(data, doc)
        scene = mlod._Scene(out)
        self.assertAlmostEqual(scene.uv_scales(scene.meshes[0])[0], 4 / 32767, places=9)
        after = mlod.to_doc(out, "k")["groups"]
        self.assertAlmostEqual(after[0]["uvs"][0][0], 4.0, delta=1e-3)
        self.assertTrue(meshdoc.same_geometry(mlod.to_doc(data, "k")["groups"][1], after[1], uv=2e-4))

    def test_weights(self):
        data = two_meshes()
        doc = mlod.to_doc(data, "k")
        g = doc["groups"][0]
        g["weights"][0] = [[0, 0.5], [1, 1.5]]
        out, _ = mlod.from_doc(data, doc)
        self.assertEqual(mlod.to_doc(out, "k")["groups"][0]["weights"][0], [[1, 191 / 255], [0, 64 / 255]])
        g["weights"][0] = []
        self.assert_error("BAD_VALUE", data, doc)
        g["weights"] = [[]] * 4
        out, _ = mlod.from_doc(data, doc)
        self.assertEqual(mlod.to_doc(out, "k")["groups"][0]["weights"], [[[0, 1.0]]] * 4)
        g["bones"] = ["0x00000099"]
        g["weights"] = [[[0, 1.0]]] * 4
        self.assert_error("BAD_VALUE", data, doc)

    def test_bone_bounds_and_modl_bounds(self):
        data = two_meshes(modl=True, flags=0x5850)
        doc = mlod.to_doc(data, "k")
        self.assertEqual(doc["lod"], 0)
        doc["groups"][0]["positions"][0] = -3.0
        out, _ = mlod.from_doc(data, doc)
        scene = mlod._Scene(out)
        m = scene.meshes[0]
        box = struct.unpack_from("<6f", scene.rcol.chunks[m.chunk], m.at["bone_bounds"])
        self.assertAlmostEqual(box[0], -3.0, delta=POS)
        self.assertAlmostEqual(struct.unpack_from("<6f", scene.rcol.chunks[scene.modl], 12)[0], -3.0, delta=POS)

    def test_lods(self):
        data = two_meshes(modl=True)
        info = mlod.info(data)
        self.assertEqual([(x["lod"], x["embedded"]) for x in info["lods"]], [(0, True), (1, False)])
        with self.assertRaises(S4Error) as cm:
            mlod.to_doc(data, "k", lod=1)
        self.assertEqual((cm.exception.code, cm.exception.details["key"]),
                         ("UNSUPPORTED", str(Key(0x01D10F34, 0, 0xABC))))
        with self.assertRaises(S4Error) as cm:
            mlod.to_doc(data, "k", lod=5)
        self.assertEqual(cm.exception.code, "ITEM_NOT_FOUND")
        with self.assertRaises(S4Error) as cm:
            mlod.to_doc(two_meshes(modl=True, external_lod=True), "k")
        self.assertEqual(cm.exception.code, "UNSUPPORTED")

    def test_errors(self):
        data = two_meshes()
        doc = mlod.to_doc(data, "k")
        other = copy.deepcopy(doc)
        other["groups"][0]["index"] = 9
        self.assert_error("ITEM_NOT_FOUND", data, other)
        other = copy.deepcopy(doc)
        other["groups"][0]["positions"][0] = 0.5
        other["groups"][0]["normals"] = None
        self.assert_error("BAD_VALUE", data, other)
        other = copy.deepcopy(doc)
        other["groups"][0]["uvs"].append(other["groups"][0]["uvs"][0])
        self.assert_error("UNSUPPORTED", data, other)
        other = copy.deepcopy(doc)
        other["groups"][0].update(positions=[], normals=[], uvs=[[]], colors=[[]], weights=[], triangles=[])
        self.assert_error("BAD_VALUE", data, other)
        with self.assertRaises(S4Error):
            mlod.to_doc(data[:100], "k")


if __name__ == "__main__":
    unittest.main()
