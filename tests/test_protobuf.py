"""Reading of protobuf schemas and messages, with synthetic data."""

import json
import struct
import unittest
import zipfile

from s4aimod.core.errors import S4Error
from s4aimod.game import protobuf

import save_fixtures as fx
from helpers import Base

T = "t.All"


def fixed32(num, v):
    return fx.varint(num << 3 | 5) + struct.pack("<I", v)


def double(num, v):
    return fx.varint(num << 3 | 1) + struct.pack("<d", v)


def all_types():
    """A message with one field of each type; the field number is that of the type (+30 if repeated)."""
    kinds = [k for k in range(1, 19) if k != 10]
    ref = {fx.MESSAGE: T, fx.ENUM: "t.Color"}
    fields = [fx.field(f"f{k}", k, k, ref=ref.get(k)) for k in kinds]
    fields += [fx.field(f"r{k}", k + 30, k, fx.REP, ref=ref.get(k)) for k in kinds]
    return fx.proto_file("a.proto", "t", [fx.message("All", *fields)], [fx.enum("Color", RED=0, BLUE=1, NEG=-1)])


def extensions():
    def extend(name, num, target):
        return fx.f_bytes(6, fx.field(name, num, fx.STRING) + fx.f_bytes(2, "." + target))

    base = fx.message("Base", fx.field("id", 1, fx.UINT32))
    one = fx.message("One") + extend("data", 100, "t.Base")
    two = fx.message("Two") + extend("data", 101, "t.Base")
    three = fx.message("Three") + extend("solo", 102, "t.Base") + extend("x", 103, "no.Existe")
    return fx.proto_file("e.proto", "t", [base, one, two, three])


class SchemaTest(Base):
    def assert_code(self, code, call, *args):
        with self.assertRaises(S4Error) as ctx:
            call(*args)
        self.assertEqual(ctx.exception.code, code, ctx.exception.message)

    def schema(self):
        return protobuf.Schema.from_descriptors([all_types()])

    def one(self, data):
        return self.schema().decode(T, data)

    # ------------------------------------------------------------ schemas

    def test_zip(self):
        s = protobuf.Schema.from_zip(fx.write_generated(self.path("generated.zip")))
        self.assertIn("EA.Sims4.IdList", s.messages)
        self.assertEqual(s.enums[fx.NS + ".SimData.SimCreationPath"], {0: "SIMCREATION_NONE", 1: "SIMCREATION_INIT"})

    def test_nested_message(self):
        inner = fx.message("In", fx.field("v", 1, fx.UINT32))
        out = fx.message("Out", fx.field("i", 1, fx.MESSAGE, ref="t.Out.In"), nested=[inner])
        s = protobuf.Schema.from_descriptors([fx.proto_file("n.proto", "t", [out])])
        self.assertIn("t.Out.In", s.messages)
        self.assertEqual(s.decode("t.Out", fx.f_bytes(1, fx.f_int(1, 4))).to_dict(), {"i": {"v": 4}})

    def test_extensions(self):
        s = protobuf.Schema.from_descriptors([extensions()])
        m = s.decode("t.Base", fx.f_int(1, 1) + fx.f_bytes(100, "a") + fx.f_bytes(101, "b") + fx.f_bytes(102, "c"))
        self.assertEqual(m.to_dict(), {"id": 1, "One": "a", "Two": "b", "solo": "c"})
        self.assertEqual(m.unknown, 0)

    def test_zip_errors(self):
        self.assert_code("FILE_NOT_FOUND", protobuf.Schema.from_zip, self.path("no.zip"))
        self.assert_code("BAD_FORMAT", protobuf.Schema.from_zip, self.write("malo.zip", b"no es un zip"))
        empty = fx.write_generated(self.path("vacio.zip"), [])
        self.assert_code("BAD_FORMAT", protobuf.Schema.from_zip, empty)
        broken = self.path("roto.zip")
        with zipfile.ZipFile(broken, "w") as z:
            z.writestr("protocolbuffers/X_pb2.pyc", fx.pyc(fx.descriptors()[0])[:40])
        self.assert_code("BAD_FORMAT", protobuf.Schema.from_zip, broken)
        good = self.read(fx.write_generated(self.path("g.zip")))
        cut = good.replace(b"S4Common.proto", b"S4Commox.proto", 1)         # CRC that does not match
        self.assertNotEqual(cut, good)
        self.assert_code("BAD_FORMAT", protobuf.Schema.from_zip, self.write("crc.zip", cut))

    def test_bad_descriptors(self):
        for blob in (b"", b"\x0a\xff", b"\x22\x02\x0a\x05", fx.f_bytes(4, b""), fx.f_int(4, 1),
                     fx.f_bytes(4, fx.message("M", fx.f_bytes(1, "sin_numero")))):
            self.assert_code("BAD_FORMAT", protobuf.Schema.from_descriptors, [blob])
        deep = fx.message("M")
        for _ in range(150):
            deep = fx.message("M", nested=[deep])
        self.assert_code("BAD_FORMAT", protobuf.Schema.from_descriptors, [fx.proto_file("d", "t", [deep])])

    # ------------------------------------------------------------ scalars

    def test_scalars(self):
        data = (double(1, -2.5) + fx.f_float(2, 0.1) + fx.f_int(3, -5) + fx.f_int(4, 2 ** 64 - 1) + fx.f_int(5, -7)
                + fx.f_fixed64(6, 2 ** 64 - 2) + fixed32(7, 0xFFFFFFFF) + fx.f_int(8, 1) + fx.f_bytes(9, "Ñandú")
                + fx.f_bytes(12, bytes(range(20))) + fx.f_int(13, 2 ** 32 - 1) + fx.f_int(14, -1)
                + fixed32(15, 0xFFFFFFFD) + fx.f_fixed64(16, 2 ** 64 - 3) + fx.f_int(17, 5) + fx.f_int(18, 6))
        m = self.one(data)
        expected = {1: -2.5, 3: -5, 4: 2 ** 64 - 1, 5: -7, 6: 2 ** 64 - 2, 7: 0xFFFFFFFF, 8: True, 9: "Ñandú",
                    12: bytes(range(20)), 13: 2 ** 32 - 1, 14: -1, 15: -3, 16: -3, 17: -3, 18: 3}
        for k, v in expected.items():
            self.assertEqual(m.get(f"f{k}"), v, k)
        self.assertAlmostEqual(m.get("f2"), 0.1, places=6)
        d = m.to_dict()
        json.dumps(d)
        self.assertEqual(d["f2"], 0.1)
        self.assertEqual(d["f4"], "0xFFFFFFFFFFFFFFFF")
        self.assertEqual(d["f6"], "0xFFFFFFFFFFFFFFFE")
        self.assertEqual(d["f16"], "0xFFFFFFFFFFFFFFFD")
        self.assertEqual(d["f14"], "NEG")
        self.assertEqual(d["f12"], {"bytes": 20, "head": bytes(range(16)).hex()})
        self.assertEqual(list(d), [f"f{k}" for k in range(1, 19) if k not in (10, 11)])

    def test_zigzag(self):
        for raw, value in ((0, 0), (1, -1), (2, 1), (3, -2), (2 ** 32 - 1, -2 ** 31)):
            self.assertEqual(self.one(fx.f_int(17, raw)).get("f17"), value)
        self.assertEqual(self.one(fx.f_int(18, 2 ** 64 - 1)).get("f18"), -2 ** 63)

    def test_big_integers_and_floats(self):
        d = self.one(fx.f_int(3, 2 ** 53 - 1) + fx.f_int(4, 2 ** 53)).to_dict()
        self.assertEqual(d, {"f3": 2 ** 53 - 1, "f4": "0x0020000000000000"})
        self.assertEqual(self.one(fx.f_int(3, -2 ** 60)).to_dict(), {"f3": "0xF000000000000000"})
        d = self.one(double(1, float("nan")) + fx.f_float(2, float("-inf"))).to_dict()
        self.assertEqual(d, {"f1": "nan", "f2": "-inf"})
        self.assertEqual(self.one(double(1, 1.23456789)).to_dict(), {"f1": 1.23457})

    def test_enum_and_string(self):
        self.assertEqual(self.one(fx.f_int(14, 1)).to_dict(), {"f14": "BLUE"})
        self.assertEqual(self.one(fx.f_int(14, 9)).to_dict(), {"f14": 9})
        self.assertEqual(self.one(fx.f_bytes(9, b"\xff")).get("f9"), "\ufffd")

    def test_repeated(self):
        packed = (fx.f_bytes(35, fx.varint(1) + fx.varint(-1)) + fx.f_int(35, 3)
                  + fx.f_bytes(36, struct.pack("<2Q", 4, 5)) + fx.f_fixed64(36, 6)
                  + fx.f_bytes(32, struct.pack("<2f", 0.5, 1.5)) + fx.f_float(32, 2.5)
                  + fx.f_bytes(47, fx.varint(1) + fx.varint(2)) + fx.f_bytes(39, "a") + fx.f_bytes(39, "")
                  + fx.f_int(44, 1) + fx.f_bytes(44, fx.varint(0)) + fx.f_bytes(33, b""))
        m = self.one(packed)
        self.assertEqual(m.get("r5"), [1, -1, 3])
        self.assertEqual(m.get("r6"), [4, 5, 6])
        self.assertEqual(m.get("r2"), [0.5, 1.5, 2.5])
        self.assertEqual(m.get("r17"), [-1, 1])
        self.assertEqual(m.get("r9"), ["a", ""])
        self.assertEqual(m.to_dict()["r14"], ["BLUE", "RED"])
        self.assertEqual(m.get("r4", "x"), [])
        self.assertFalse(m.has("r3"))                                      # empty packed
        self.assertEqual(m.get("r3"), [])

    def test_last_wins_and_presence(self):
        m = self.one(fx.f_int(5, 1) + fx.f_bytes(11, fx.f_int(5, 2)) + fx.f_int(5, 3)
                     + fx.f_bytes(11, fx.f_int(3, 4)) + fx.f_int(999, 1) + fx.f_int(999, 2) + fixed32(998, 1))
        self.assertEqual(m.get("f5"), 3)
        self.assertEqual(m.get("f11").to_dict(), {"f3": 4})
        self.assertEqual(m.fields(), ["f5", "f11"])
        self.assertTrue(m.has("f5"))
        self.assertFalse(m.has("f9"))
        self.assertIsNone(m.get("f9"))
        self.assertEqual(m.get("f9", "x"), "x")
        self.assertIsNone(m.get("f11").get("f11"))
        self.assertEqual(m.unknown, 2)
        self.assertEqual(m.name, T)

    def test_unsupported(self):
        m = self.one(b"")
        self.assert_code("UNSUPPORTED", m.get, "nada")
        self.assert_code("UNSUPPORTED", m.has, "nada")
        self.assert_code("UNSUPPORTED", self.schema().decode, "t.Nada", b"")
        hole = fx.message("H", fx.field("x", 1, fx.MESSAGE, ref="t.Falta"))
        s = protobuf.Schema.from_descriptors([fx.proto_file("h", "t", [hole])])
        self.assert_code("UNSUPPORTED", s.decode("t.H", fx.f_bytes(1, b"")).get, "x")

    # ------------------------------------------------------------ depth

    def test_depth(self):
        data = fx.f_bytes(11, fx.f_bytes(11, fx.f_int(5, 1))) + fx.f_bytes(41, b"") + fx.f_bytes(41, fx.f_int(5, 2))
        m = self.one(data)
        self.assertEqual(m.to_dict(0), {"f11": {"message": T, "fields": 1}, "r11": {"message": T, "count": 2}})
        self.assertEqual(m.to_dict(1), {"f11": {"f11": {"message": T, "fields": 1}}, "r11": [{}, {"f5": 2}]})
        full = {"f11": {"f11": {"f5": 1}}, "r11": [{}, {"f5": 2}]}
        self.assertEqual(m.to_dict(2), full)
        self.assertEqual(m.to_dict(), full)
        self.assertEqual([x.get("f5") for x in m.get("r11")], [None, 2])
        m.get("r11").clear()
        self.assertEqual(len(m.get("r11")), 2)

    def test_nesting_limit(self):
        data = b""
        for _ in range(100):
            data = fx.f_bytes(11, data)
        m = self.one(data)
        m.to_dict()
        for _ in range(100):
            m = m.get("f11")
        deeper = self.one(fx.f_bytes(11, data))
        self.assert_code("BAD_FORMAT", deeper.to_dict)
        for _ in range(100):
            deeper = deeper.get("f11")
        self.assert_code("BAD_FORMAT", deeper.get, "f11")

    # ------------------------------------------------------------ damaged data

    def test_corrupt(self):
        cases = [
            b"\x80", b"\x18", b"\x18\x80", b"\x18" + b"\xff" * 10 + b"\x01",      # varint
            b"\x31\x00\x00", b"\x3d\x00",                                         # fixed 8 and 4
            b"\x4a", b"\x4a\x05ab", b"\x4a" + b"\xff" * 9 + b"\x01",              # length-delimited
            b"\x1b", b"\x1c", b"\x1e", b"\x1f",                                   # groups and wire types 6 and 7
            b"\x00\x01",                                                          # field 0
            fx.f_bytes(3, b"a"), fx.f_int(9, 1), fx.f_fixed64(5, 1), fixed32(6, 1), fx.f_int(39, 1),
        ]
        for data in cases:
            with self.subTest(data=data):
                self.assert_code("BAD_FORMAT", self.one, data)

    def test_corrupt_lazy(self):
        for data, field in ((fx.f_bytes(35, b"\x80"), "r5"), (fx.f_bytes(36, b"123"), "r6"),
                            (fx.f_bytes(32, b"12345"), "r2"), (fx.f_bytes(11, b"\x80"), "f11"),
                            (fx.f_bytes(41, b"\x4a\x09"), "r11")):
            with self.subTest(field=field):
                m = self.one(data)
                self.assert_code("BAD_FORMAT", m.get, field)
                self.assert_code("BAD_FORMAT", m.to_dict)

    def test_truncations(self):
        s = protobuf.Schema.from_descriptors(fx.descriptors())
        data = fx.save_game()
        for n in range(len(data)):
            try:
                s.decode(fx.NS + ".SaveGameData", data[:n]).to_dict()
            except S4Error as e:
                self.assertEqual(e.code, "BAD_FORMAT")

    def test_save_game(self):
        s = protobuf.Schema.from_descriptors(fx.descriptors())
        root = s.decode(fx.NS + ".SaveGameData", fx.save_game())
        self.assertEqual([x.get("first_name") for x in root.get("sims")], ["Ana", None])
        self.assertEqual(root.get("households")[0].get("sims").get("ids"), [fx.SIM_A, fx.SIM_B])
        self.assertEqual(root.unknown, 1)
        json.dumps(root.to_dict())


if __name__ == "__main__":
    unittest.main()
