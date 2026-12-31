import copy
import struct
import unittest

from s4aimod.core.dbpf import Key
from s4aimod.core.errors import S4Error
from s4aimod.res import geom, meshdoc
from s4aimod.res.rcol import Rcol

FORMAT = [(1, 1, 12), (2, 1, 12), (3, 1, 8), (3, 1, 8), (7, 3, 4), (4, 2, 4), (5, 2, 4), (10, 4, 4), (6, 1, 12)]
BONES = [0x11, 0x22, 0x33, 0x44, 0x55]
KEYS = b"LISTA DE CLAVES!"


def geom_bytes(version=15, seams=True, joins=False, rays=False, shader=0x1234):
    """A square of two triangles; vertices 0 and 1 have mirrored second UVs."""
    positions = [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)]
    uv1 = [(-0.25, 0.5), (-1.0, 0.5), (0.75, 0.25), (0.5, 0.25)]
    body = struct.pack("<I", shader)
    if shader:
        body += struct.pack("<I", 4) + b"MTNF"
    body += struct.pack("<4I", 7, 8, 4, len(FORMAT)) + b"".join(struct.pack("<IIB", *f) for f in FORMAT)
    for i, p in enumerate(positions):
        body += struct.pack("<3f3f2f2f", *p, 0, 0, 1, p[0], p[1], *uv1[i])
        body += struct.pack("<4B4B4BI3f", 0, 255, 0, 5, 0, 1, 2, 3, 200, 55, 0, 0, 900 + i, 1, 0, 0)
    body += struct.pack("<IBI6H", 1, 2, 6, 0, 1, 2, 0, 2, 3)

    entries = [(0, [(0.25, 0.5), (0.25, 0.5)]), (1, [(1.0, 0.5), (0.9, 0.9)])] if seams else []
    tail = struct.pack("<I", len(entries))
    for v, uvs in entries:
        tail += struct.pack("<2I", v, len(uvs)) + b"".join(struct.pack("<2f", *q) for q in uvs)
    if version >= 13:
        tail += struct.pack("<I", joins) + struct.pack("<IH", 2, 0x3000) * joins
    tail += struct.pack("<I", rays) + bytes(63 if version <= 13 else 66) * rays
    tail += struct.pack("<I5I", len(BONES), *BONES)
    if version == 15:
        tail += bytes(4)
    body += tail

    head = b"GEOM" + struct.pack("<3I", version, len(body) + 4 + 4, len(KEYS))
    # the position of the keys is counted from byte 12
    head = head[:8] + struct.pack("<I", 16 + len(body) - 12) + head[12:]
    return Rcol(0, 0, [Key(0x015A1849, 0, 1)], [], [head + body + KEYS]).pack()


class GeomTest(unittest.TestCase):
    def edit(self, data, **fields):
        doc = geom.to_doc(data, "k")
        doc["groups"][0].update(fields)
        return doc

    def code(self, code, data, doc):
        with self.assertRaises(S4Error) as ctx:
            geom.from_doc(data, doc)
        self.assertEqual(ctx.exception.code, code, ctx.exception.message)

    def test_read(self):
        data = geom_bytes()
        doc = meshdoc.validate(geom.to_doc(data, "k"))
        g = doc["groups"][0]
        self.assertEqual((doc["kind"], g["index"], len(g["uvs"]), len(g["colors"])), ("cas", 0, 2, 1))
        self.assertEqual(g["bones"][:2], ["0x00000011", "0x00000022"])
        self.assertEqual(g["weights"][0], [[0, 200 / 255], [1, 55 / 255]])
        self.assertEqual(g["triangles"], [0, 1, 2, 0, 2, 3])
        info = geom.info(data)["groups"][0]
        self.assertEqual((info["vertices"], info["triangles"], info["bones"]), (4, 2, 5))
        self.assertEqual(info["bounds"], [0, 0, 0, 1, 1, 0])

    def test_unchanged(self):
        for version in (12, 13, 14, 15):
            data = geom_bytes(version, rays=2, joins=1 if version > 12 else 0)
            self.assertEqual(geom.from_doc(data, geom.to_doc(data, "k")), (data, []))
            # re-encoding without the shortcut also reproduces the bytes
            parsed = geom._Geom(data)
            self.assertEqual(geom._encode(parsed, parsed.group(), geom.to_doc(data, "k")["groups"][0]), data)

    def test_move_uv_weights(self):
        data = geom_bytes(rays=1, joins=1)
        doc = geom.to_doc(data, "k")
        g = doc["groups"][0]
        g["positions"][0] = -0.5
        g["uvs"][1][0:2] = [-0.125, 0.375]
        g["weights"][2] = [[i, 0.25] for i in range(5)]
        out, changes = geom.from_doc(data, doc)
        self.assertEqual(changes, [{"group": 0, "vertices": [4, 4], "triangles": [2, 2]}])
        a, b = geom._Geom(data), geom._Geom(out)
        h = b.group()
        self.assertEqual(h["positions"], g["positions"])
        self.assertEqual(h["uvs"], g["uvs"])
        self.assertEqual([x for _, x in h["weights"][2]], [64 / 255, 64 / 255, 64 / 255, 63 / 255])
        self.assertEqual(h["weights"][3], g["weights"][3])
        self.assertEqual((b.keys, len(b.tail), b.joins, b.rays), (KEYS, len(a.tail), 1, 1))
        # the seam of vertex 0 follows its UVs; the other entry, which belongs to nobody, stays
        seam = [[struct.unpack_from("<2f", b.tail, o + 8 * k) for k in range(m)] for _, o, m in b.seams]
        self.assertEqual(seam[0], [(0.125, 0.375), (0.125, 0.375)])
        self.assertEqual(seam[1][0], (1.0, 0.5))
        self.assertAlmostEqual(seam[1][1][0], 0.9, 6)

    def test_topology(self):
        data = geom_bytes(seams=False)
        doc = self.edit(data, triangles=[0, 1, 2])
        out, changes = geom.from_doc(data, doc)
        self.assertEqual(changes[0]["triangles"], [2, 1])
        self.assertEqual(geom.to_doc(out, "k")["groups"][0]["triangles"], [0, 1, 2])

        doc = geom.to_doc(data, "k")
        g = doc["groups"][0]
        g["positions"] += [2, 0, 0]
        g["normals"] += [0, 0, 1]
        g["uvs"] = [g["uvs"][0] + [2, 0]]  # the second layer is missing
        g["colors"] = []
        g["weights"].append([[2, 3.0]])
        g["triangles"] += [1, 4, 2]
        out, _ = geom.from_doc(data, doc)
        b = geom._Geom(out)
        h = b.group()
        self.assertEqual(h["positions"], g["positions"])
        self.assertEqual(h["uvs"], [g["uvs"][0], g["uvs"][0]])
        self.assertEqual(h["colors"][0][-4:], [0, 1, 0, 5 / 255])
        self.assertEqual(h["weights"][4], [[2, 1.0]])
        ids = b.fields[10][0]
        self.assertEqual([row[ids] for row in b.rows][:4], [900, 901, 902, 903])
        self.assertIn(b.rows[4][ids], (901, 902))  # that of a neighbor
        self.assertEqual(b.keys, KEYS)

    def test_delete_vertex_keeps_ids(self):
        data = geom_bytes(seams=False)
        g = geom.to_doc(data, "k")["groups"][0]
        for field, width in (("positions", 3), ("normals", 3)):
            del g[field][:width]
        for layer in g["uvs"]:
            del layer[:2]
        del g["colors"][0][:4]
        del g["weights"][0]
        g["triangles"] = [0, 1, 2]
        out, _ = geom.from_doc(data, self.edit(data, **g))
        b = geom._Geom(out)
        self.assertEqual([row[b.fields[10][0]] for row in b.rows], [901, 902, 903])

    def test_locked_topology(self):
        for data in (geom_bytes(), geom_bytes(seams=False, rays=1), geom_bytes(seams=False, joins=1)):
            self.code("UNSUPPORTED", data, self.edit(data, triangles=[0, 1, 2]))

    def test_bad_values(self):
        data = geom_bytes()
        g = geom.to_doc(data, "k")["groups"][0]
        self.code("BAD_VALUE", data, self.edit(data, normals=None, positions=[x + 1 for x in g["positions"]]))
        self.code("BAD_VALUE", data, self.edit(data, uvs=[]))
        self.code("UNSUPPORTED", data, self.edit(data, uvs=g["uvs"] * 2))
        self.code("BAD_VALUE", data, self.edit(data, positions=[1e39] * 12))
        self.code("BAD_VALUE", data, self.edit(data, weights=[[]] + g["weights"][1:]))
        self.code("BAD_VALUE", data, self.edit(data, bones=["0x000000FF"] + g["bones"][1:]))
        self.code("ITEM_NOT_FOUND", data, self.edit(data, index=1))
        doc = geom.to_doc(data, "k")
        doc["kind"] = "object"
        self.code("BAD_VALUE", data, doc)

    def test_missing_weights_go_to_first_bone(self):
        data = geom_bytes()
        out, _ = geom.from_doc(data, self.edit(data, weights=None))
        self.assertEqual(geom.to_doc(out, "k")["groups"][0]["weights"], [[[0, 1.0]]] * 4)

    def test_without_shader(self):
        data = geom_bytes(shader=0)
        self.assertEqual(geom.info(data)["groups"][0]["vertices"], 4)

    def test_unsupported_and_truncated(self):
        data = geom_bytes()
        r = Rcol.parse(data)
        good = r.chunks[0]
        for bad, code in ((good[:4] + struct.pack("<I", 5) + good[8:], "UNSUPPORTED"), (good[:80], "BAD_FORMAT")):
            r.chunks[0] = copy.copy(bad)
            with self.assertRaises(S4Error) as ctx:
                geom.to_doc(r.pack(), "k")
            self.assertEqual(ctx.exception.code, code)


if __name__ == "__main__":
    unittest.main()
