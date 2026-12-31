import copy
import unittest

from s4aimod.core.dbpf import Key
from s4aimod.core.errors import S4Error
from s4aimod.res import meshdoc
from s4aimod.res.rcol import Rcol


def quad(**over):
    g = {"index": 0, "name": "g", "positions": [0, 0, 0, 1, 0, 0, 1, 1, 0, 0, 1, 0], "normals": [0, 0, 1] * 4,
         "uvs": [[0, 0, 1, 0, 1, 1, 0, 1]], "colors": [], "bones": ["0x00000001", "0x00000002"],
         "weights": [[[0, 1.0]], [[0, 0.5], [1, 0.5]], [[1, 1.0]], [[1, 1.0]]], "triangles": [0, 1, 2, 0, 2, 3]}
    g.update(over)
    return g


class RcolTest(unittest.TestCase):
    def setUp(self):
        self.r = Rcol(1, 0, [Key(0x01D10F34, 0, 5), Key(0x01D0E6FB, 0, 6)], [Key(0x01D0E75D, 0, 7)],
                      [b"MLODxyz", b"VBUF"])

    def test_round_trip(self):
        data = self.r.pack()
        r = Rcol.parse(data)
        self.assertEqual((r.keys, r.external, r.chunks), (self.r.keys, self.r.external, self.r.chunks))
        self.assertEqual(r.pack(), data)
        self.assertEqual(r.tag(1), "VBUF")

    def test_references(self):
        i = self.r.add(Key(1, 0, 8), b"\x01\0\0\0")
        self.assertEqual(self.r.tag(i), "")
        for n in range(3):
            self.assertEqual(self.r.resolve(self.r.ref(n)), n)
        self.assertIsNone(self.r.resolve(0))
        self.assertEqual(self.r.resolve(0x30000001).instance, 7)
        for bad in (2, 0x10000003, 0x30000002, 0x20000001, 0x10000000):
            with self.assertRaises(S4Error):
                self.r.resolve(bad)

    def test_damaged(self):
        data = self.r.pack()
        for bad in (b"", data[:30], b"\x02" + data[1:], data[:-1]):
            with self.assertRaises(S4Error) as e:
                Rcol.parse(bad)
            self.assertEqual(e.exception.code, "BAD_FORMAT")


class MeshdocTest(unittest.TestCase):
    def test_validate(self):
        doc = meshdoc.new("object", "k", [quad()])
        self.assertIs(meshdoc.validate(doc), doc)
        for over in ({"positions": [0, 0]}, {"positions": [float("nan")] * 12}, {"normals": [0]}, {"uvs": None},
                     {"triangles": [0, 1, 4]}, {"triangles": [0, 1]}, {"weights": [[[2, 1.0]]] * 4},
                     {"weights": []}, {"index": True}, {"bones": [1]}):
            with self.assertRaises(S4Error, msg=over):
                meshdoc.validate(meshdoc.new("object", "k", [quad(**over)]))
        with self.assertRaises(S4Error):
            meshdoc.validate(meshdoc.new("object", "k", [quad(), quad()]))
        with self.assertRaises(S4Error) as e:
            meshdoc.validate(dict(doc, version=2))
        self.assertEqual(e.exception.code, "UNSUPPORTED")

    def test_same_geometry(self):
        a = quad()
        self.assertTrue(meshdoc.same_geometry(a, copy.deepcopy(a)))
        # the same triangles with repeated vertices and the bones in another order
        t = a["triangles"]
        b = quad(positions=[x for i in t for x in a["positions"][3 * i:3 * i + 3]], normals=[0, 0, 1] * 6,
                 uvs=[[x for i in t for x in a["uvs"][0][2 * i:2 * i + 2]]], bones=a["bones"][::-1],
                 weights=[[[1 - k, w] for k, w in a["weights"][i]] for i in t], triangles=list(range(6)))
        self.assertTrue(meshdoc.same_geometry(a, b))
        for over in ({"triangles": [0, 2, 1, 0, 2, 3]}, {"triangles": [0, 1, 2]}, {"normals": [0, 0, -1] * 4},
                     {"uvs": [[0, 0, 1, 0, 1, 1, 0, .9]]}, {"weights": None}, {"uvs": []},
                     {"positions": [0, 0, 0, 1, 0, 0, 1, 1, 0, 0, 1, .1]}):
            self.assertFalse(meshdoc.same_geometry(a, quad(**over)), over)

    def test_same_geometry_sees_one_byte(self):
        a = quad(colors=[[0.5] * 16])
        self.assertFalse(meshdoc.same_geometry(a, quad(colors=[[0.5 + 1 / 255] + [0.5] * 15])))
        self.assertTrue(meshdoc.same_geometry(a, quad(colors=[[0.5 + 1e-4] + [0.5] * 15])))

    def test_bounds_and_tangents(self):
        self.assertEqual(meshdoc.bounds(quad()["positions"]), (0, 0, 0, 1, 1, 0))
        self.assertEqual(meshdoc.bounds([]), (0,) * 6)
        self.assertEqual(meshdoc.tangents(quad())[:4], [1, 0, 0, 1])
        self.assertEqual(meshdoc.tangents(quad(uvs=[[0, 1, 1, 1, 1, 0, 0, 0]]))[:4], [1, 0, 0, -1])
        flat = meshdoc.tangents(quad(uvs=[]))
        self.assertAlmostEqual(sum(x * x for x in flat[:3]), 1)


if __name__ == "__main__":
    unittest.main()
