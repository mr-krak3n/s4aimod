import struct
import unittest
import xml.etree.ElementTree as ET

from helpers import casp_bytes, cobj_bytes, objd_bytes, simdata_doc, tuning_xml

from s4aimod.core import hashing, refpack, types
from s4aimod.core.dbpf import Key
from s4aimod.core.errors import S4Error
from s4aimod.res import casp, combined, images, namemap, objects, simdata, stbl, tuning


class Codecs(unittest.TestCase):
    def test_hashing(self):
        self.assertEqual(hashing.fnv32("A"), hashing.fnv32("a"))
        self.assertTrue(hashing.high_bit64("x") >> 63)

    def test_stbl(self):
        rows = [(1, 0, "uno"), (2, 3, "ñandú €")]
        self.assertEqual(stbl.decode(stbl.encode(rows)), rows)

    def test_namemap(self):
        m = {"0000000000000001": "uno", "00000000000000FF": "dos"}
        self.assertEqual(namemap.decode(namemap.encode(m)), m)

    def test_simdata(self):
        data = simdata.encode(simdata_doc())
        doc = simdata.decode(data)
        self.assertEqual(doc["instances"][0]["rows"][0], {"weight": 5, "label": "hola"})
        self.assertEqual(simdata.encode(doc), data)

    def test_simdata_object_field_without_schema(self):
        # In the game Object fields do not declare their schema: the table they point to says it.
        doc = simdata_doc()
        doc["schemas"].append({"name": "Caja", "hash": "0x1", "fields": [{"name": "cosa", "type": "Object",
                                                                         "target": "Buff"},
                                                                        {"name": "nada", "type": "Object"}]})
        row = {"cosa": {"weight": 5, "label": "hola"}, "nada": None}
        doc["instances"] = [{"name": "caja", "schema": "Caja", "rows": [row]}]
        data = simdata.encode(doc)
        again = simdata.decode(data)
        self.assertEqual(again["instances"][0]["rows"], [row])
        fields = again["schemas"][1]["fields"]
        self.assertEqual([(f.get("schema"), f.get("target")) for f in fields], [(None, "Buff"), (None, None)])
        self.assertEqual(simdata.encode(again), data)
        del fields[0]["target"]
        with self.assertRaises(S4Error) as c:
            simdata.encode(again)
        self.assertEqual(c.exception.code, "BAD_VALUE")

    def test_tuning(self):
        root = tuning.parse(tuning_xml())
        tuning.set_value(root, "weight", "20")
        tuning.insert(root, "items", "<T>88888</T>")
        again = tuning.parse(tuning.dump(root))
        self.assertEqual(tuning.find(again, "weight").text, "20")
        self.assertEqual(len(tuning.kids(tuning.find(again, "items"))), 2)
        self.assertEqual(tuning.header(again)["s"], "1234567")

    def test_objects_and_casp(self):
        self.assertEqual(objects.Objd(objd_bytes()).as_dict()["SimoleonPrice"], 10)
        self.assertEqual(objects.cobj_read(objects.cobj_set(cobj_bytes(), "price", 7))["price"], 7)
        c = casp.Casp(casp_bytes())
        self.assertEqual((c.as_dict()["name"], c.as_dict()["price"]), ("test", 100))
        c.set("price", 250)
        self.assertEqual(casp.Casp(c.data).f["price"], 250)

    def test_combined(self):
        root = ET.Element("combined")
        i = ET.SubElement(ET.SubElement(root, "R", {"n": "buff"}), "I",
                          {"c": "Buff", "i": "buff", "m": "buffs.buff", "n": "b", "s": "42"})
        ET.SubElement(i, "T", {"n": "weight"}).text = "3"
        found = combined.Combined(combined.pack(root)).find(42, "buff")
        self.assertEqual(found.find("T").text, "3")

    def test_combined_text(self):
        body = ('<combined><g s="merged"><E x="1">A</E><L x="2"><r x="1" /><E>B</E></L><I s="9" /></g>'
                '<R n="buff"><I c="Buff" i="buff" m="buffs.buff" n="b" s="42"><r n="lista" x="2" />'
                '<T n="v">3</T></I><M n="mod" s="43" /></R></combined>')
        a, b = combined.read(body.encode()), combined.read(combined.pack(ET.fromstring(body)))
        self.assertEqual([x["s"] for _, x in a.instances()], ["42", "43"])
        self.assertEqual([x for _, x in a.instances()], [x for _, x in b.instances()])
        self.assertEqual(tuning.dump(a.find(42, "buff")), tuning.dump(b.find(42, "buff")))
        self.assertEqual([e.text for e in a.find(42).find("L")], ["A", "B"])
        self.assertIsNone(a.find(44))
        for bad, code in ((b"<combined>", "BAD_FORMAT"), (b"<no/>", "UNSUPPORTED"), (b"\0\1", "UNSUPPORTED")):
            with self.assertRaises(S4Error) as c:
                combined.read(bad)
            self.assertEqual(c.exception.code, code)

    def test_simdata_shifted_schema_pointers(self):
        # Schema pointers computed as if each header were followed by its fields (EP01).
        root = ET.fromstring('<combined><R n="buff"><I i="buff" n="b" s="42"><T n="v">3</T></I></R></combined>')
        good = combined.pack(root)
        d = bytearray(good)
        tables, schemas = (o + struct.unpack_from("<I", d, o)[0] for o in (8, 16))
        shift = 0
        for i in range(3):
            o = tables + 28 * i + 8
            self.assertEqual(o + struct.unpack_from("<i", d, o)[0], schemas + 24 * i)
            struct.pack_into("<i", d, o, schemas + shift - o)
            shift += 24 + 20 * struct.unpack_from("<I", d, schemas + 24 * i + 20)[0]
        self.assertNotEqual(bytes(d), good)
        self.assertEqual(combined.read(bytes(d)).find(42).find("T").text, "3")
        struct.pack_into("<i", d, o, schemas + shift + 4 - o)
        with self.assertRaises(S4Error):
            combined.read(bytes(d))

    def test_types(self):
        ids = [r["id"] for r in types.table()]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(types.name(0x03E9D964), "pie_menu_category")
        self.assertEqual(types.parse("cas_part"), types.CASP)

    def test_key_parse(self):
        k = Key.parse("cas_part:00000000:0000000000000001")
        self.assertEqual((k.type, k.instance), (types.CASP, 1))
        self.assertEqual(Key.parse("220557DA!0!FF"), Key(types.STBL, 0, 255))
        with self.assertRaises(S4Error):
            Key.parse("nada")

    def test_garbage_is_s4error(self):
        for fn in (simdata.decode, stbl.decode, casp.Casp, objects.cobj_read, namemap.decode):
            with self.assertRaises(S4Error, msg=fn):
                fn(b"\xff" * 40)
        with self.assertRaises(S4Error):
            refpack.decompress(b"\x10\xfb\x00\x10\x00", 4096)


class Rles(unittest.TestCase):
    def dds(self, blocks, w=8, h=4, fcc=b"DXT5"):
        head = bytearray(128)
        head[:4] = b"DDS "
        struct.pack_into("<II", head, 12, h, w)
        struct.pack_into("<I", head, 28, 1)
        head[84:88] = fcc
        return bytes(head) + b"".join(blocks)

    def test_layout_and_operations(self):
        full, empty = bytes(range(1, 17)), bytes(16)
        r = images.dds_to_rles(self.dds([full, empty]))
        self.assertEqual(r[:16], b"DXT5RLES" + struct.pack("<4H", 8, 4, 1, 0))
        self.assertEqual(struct.unpack_from("<6i", r, 16), (40, 44, 48, 52, 54, 60))
        self.assertEqual(struct.unpack_from("<2H", r, 40), (1 << 2 | 2, 1 << 2))
        self.assertEqual(r[44:], full[8:12] + full[12:] + full[:2] + full[2:8])

    def test_partial_cover_stores_the_mask(self):
        cover = [bytes([255] * 4 + [255, 0, 0, 0]) * 4]
        r = images.dds_to_rles(self.dds([bytes(range(1, 17))] * 2), cover)
        self.assertEqual(struct.unpack_from("<2H", r, 40), (1 << 2 | 2, 1 << 2 | 1))
        self.assertEqual(r[-16:], bytes([255, 0, 0, 0]) * 4)

    def test_rejects_other_formats_and_truncated_data(self):
        for d in (self.dds([bytes(16)] * 2, fcc=b"DXT1"), self.dds([bytes(16)])):
            with self.assertRaises(S4Error):
                images.dds_to_rles(d)


if __name__ == "__main__":
    unittest.main()
