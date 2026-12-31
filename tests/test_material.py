import struct
import unittest

from s4aimod.core.dbpf import Key
from s4aimod.core.errors import S4Error
from s4aimod.res import material
from s4aimod.res.rcol import Rcol

IMG = 0x3453CF95


def tex(n):
    return Key(IMG, 0, n)


def matd(*params):
    """MATD with parameters (type, count, bytes)."""
    head = 16 + 16 * len(params)
    entries, body = b"", b""
    for i, (kind, count, data) in enumerate(params):
        entries += struct.pack("<4I", 100 + i, kind, count, head + len(body))
        body += data
    mtrl = b"MTRL" + struct.pack("<3I", 0, len(body), len(params)) + entries + body
    return b"MATD" + struct.pack("<6I", 0x103, 1, 2, len(mtrl), 0, 0) + mtrl


def ref_data(k, kind=4):
    return kind, 4, struct.pack("<QII", k.instance, k.type, k.group)


def mtst(*entries):
    out = b"MTST" + struct.pack("<4I", 0x300, 0, 0, len(entries))
    return out + b"".join(struct.pack("<3I", ref, 0, variant) for ref, variant in entries)


OWN = Key(0x01D10F34, 0, 0x55)
OTHER = Key(0x01D0E75D, 0x17, 0x55)  # same instance, another type
ALIEN = Key(0x01D0E75D, 0, 0x99)


def build(chunks, external=()):
    keys = [OWN] + [Key(0x01D0E75D, 0, i) for i in range(1, len(chunks))]
    return Rcol(len(chunks), 0, keys, list(external), chunks).pack()


# 0: MTST; 1 and 2: its variants 0xA and 0xB; 3: loose MATD; RCOL refs = index + 1
SAMPLE = build([mtst((2, 0xA), (3, 0xB)), matd(ref_data(tex(1)), (1, 4, bytes(16))), matd(ref_data(tex(2), 0x10004)),
                matd(ref_data(tex(3)), ref_data(tex(1)), ref_data(tex(0)), ref_data(tex(7), 0x40004))],
               [OTHER, ALIEN])


class TexturesTest(unittest.TestCase):
    def test_all(self):
        self.assertEqual(material.textures(SAMPLE), [tex(1), tex(2), tex(3)])

    def test_variants(self):
        self.assertEqual(material.textures(SAMPLE, 0xA), [tex(1), tex(3)])
        self.assertEqual(material.textures(SAMPLE, 0xB), [tex(2), tex(3), tex(1)])

    def test_missing_variant_takes_all(self):
        self.assertEqual(material.textures(SAMPLE, 0xC), [tex(1), tex(2), tex(3)])


class RetargetTest(unittest.TestCase):
    def test_unchanged(self):
        data = SAMPLE + b"cola"  # not repacked
        self.assertIs(material.retarget(data, {}, {}), data)
        self.assertIs(material.retarget(data, {tex(50): tex(51), tex(7): tex(8)}, {123: 4}), data)

    def test_keys_and_instances(self):
        exact = Key(OWN.type, 0x80000000, 0x77)
        out = material.retarget(SAMPLE, {OWN: exact, tex(1): tex(11), tex(7): tex(17)}, {0x55: 0x66})
        rcol = Rcol.parse(out)
        self.assertEqual(rcol.keys[0], exact)
        self.assertEqual(rcol.external, [OTHER._replace(instance=0x66), ALIEN])
        self.assertEqual(material.textures(out), [tex(11), tex(2), tex(3)])
        self.assertIn(struct.pack("<QII", 7, IMG, 0), rcol.chunks[4 - 1])  # the cube is not touched
        self.assertEqual([len(c) for c in rcol.chunks], [len(c) for c in Rcol.parse(SAMPLE).chunks])

    def test_instances_do_not_change_textures(self):
        self.assertEqual(material.textures(material.retarget(SAMPLE, {}, {1: 2})), [tex(1), tex(2), tex(3)])


class BadDataTest(unittest.TestCase):
    def assert_bad(self, data):
        for call in (lambda: material.textures(data), lambda: material.textures(data, 0xA),
                     lambda: material.retarget(data, {}, {})):
            with self.assertRaises(S4Error) as cm:
                call()
            self.assertEqual(cm.exception.code, "BAD_FORMAT")

    def test_truncated_rcol(self):
        for n in (0, 10, 30, len(SAMPLE) - 1):
            self.assert_bad(SAMPLE[:n])

    def test_truncated_chunks(self):
        good = matd(ref_data(tex(1)))
        for n in (6, 30, 42, 50, len(good) - 1):
            self.assert_bad(build([good[:n]]))
        huge = good[:40] + struct.pack("<I", 0xFFFFFFFF) + good[44:]
        far = good[:56] + struct.pack("<I", 0xFFFFFFFF) + good[60:]
        self.assert_bad(build([huge]))
        self.assert_bad(build([far]))

    def test_bad_mtst(self):
        for chunk in (mtst((2, 0xA))[:-1], mtst()[:16] + struct.pack("<I", 0xFFFFFFFF), mtst((9, 0xA))):
            with self.assertRaises(S4Error) as cm:
                material.textures(build([chunk]), 0xA)
            self.assertEqual(cm.exception.code, "BAD_FORMAT")


if __name__ == "__main__":
    unittest.main()
