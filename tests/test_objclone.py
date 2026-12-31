import struct
import unittest
from unittest import mock

from helpers import cobj_bytes
from s4aimod import objclone
from s4aimod.core import types
from s4aimod.core.dbpf import Key
from s4aimod.core.errors import S4Error
from s4aimod.core.hashing import fnv32, high_bit64
from s4aimod.res import material, objects
from s4aimod.res.rcol import Rcol

SEED = "Yo:Silla"
N = high_bit64(SEED)
G = 0x80000000
MI = 0x1111222233334444          # instance of the model
SRC = Key(types.OBJD, G, 0xABCDEF)
COBJ = Key(types.COBJ, G, 0xABCDEF)
MODL = Key(0x01661233, 0, MI)
MLOD = Key(0x01D10F34, 0x10000, MI)
LIGHT = Key(0x03B4C61D, 0, MI)
CUTOUT = Key(0x81CA1A10, 0, MI)   # companion that is not RCOL
FOOT = Key(0xD382BF57, G, 0x55)
SLOT = Key(0xD3044521, 0, 0x66)
RIG = Key(0x8EAF13DE, 0, 0x77)
TEX_A = Key(types.DST, 0, 0x100)
TEX_B = Key(types.DST, 0, 0x200)  # that of the other variant
CUBE = Key(types.DST, 0, 0x300)
OTHER = Key(0x02019972, 0, 0x999)  # external of another instance: not touched


def matd(*textures):
    """MATD with textures: (key, parameter type)."""
    head = 16 + 16 * len(textures)
    entries = b"".join(struct.pack("<4I", 1 + i, kind, 4, head + 16 * i) for i, (_, kind) in enumerate(textures))
    body = b"MTRL" + struct.pack("<3I", 0, 16 * len(textures), len(textures)) + entries
    body += b"".join(struct.pack("<QII", k.instance, k.type, k.group) for k, _ in textures)
    return b"MATD" + struct.pack("<6I", 0x103, 1, 2, len(body), 0, 0) + body


def mtst(*entries):
    return b"MTST" + struct.pack("<4I", 0x300, 0, 0, len(entries)) + b"".join(
        struct.pack("<3I", ref, 0, fnv32(v)) for ref, v in entries)


def rcol(key, *chunks, external=()):
    own = [key] + [Key(0x01D0E75D, 0, key.instance)] * (len(chunks) - 1)
    return Rcol(1, 0, own, list(external), list(chunks)).pack()


def objd(models=(MODL,), **extra):
    o = objects.Objd(struct.pack("<HI", 2, 6) + struct.pack("<H", 0))
    values = {"Name": "silla", "Tuning": "object_silla", "TuningId": 12345, "MaterialVariant": "rojo",
              "SimoleonPrice": 10, "Model": [str(k) for k in models], "Rig": [str(RIG)], "Slot": [str(SLOT)],
              "Footprint": [str(FOOT)], "Icon": [str(TEX_A)]}
    values.update(extra)
    for name, value in values.items():
        o.set(name, value)
    return o.encode()


def game():
    ref = lambda i: (1 << 28) | i
    modl = rcol(MODL, b"MODL" + bytes(12), mtst((ref(2), "rojo"), (ref(3), "azul")),
                matd((TEX_A, 4), (CUBE, 0x40004)), matd((TEX_B, 4)), external=[MLOD, LIGHT, OTHER])
    return {
        SRC: objd(), COBJ: cobj_bytes(), MODL: modl,
        MLOD: rcol(MLOD, b"MLOD" + bytes(12), matd((TEX_A, 0x10004))),
        LIGHT: rcol(LIGHT, b"LITE" + bytes(8)),
        CUTOUT: b"tabla", RIG: b"rig sin formato",
        # the internal key of the footprint does not carry the group of the package one
        FOOT: rcol(FOOT._replace(group=0), b"FTPT" + bytes(8)),
        SLOT: rcol(SLOT, b"RSLT" + bytes(8)),
        TEX_A: b"textura a", TEX_B: b"textura b", CUBE: b"cubo",
    }


def run(res, **kw):
    return objclone.clone(SRC, res.get, lambda i: [k for k in res if k.instance == i], SEED, **kw)


def new(key):
    return key._replace(instance=N)


def tex(key):
    return Key(key.type, G, high_bit64(f"{SEED}:{key}"))


def props(c):
    return objects.Objd(c.resources[c.key]).as_dict()


class CloneTest(unittest.TestCase):
    def test_claves(self):
        res = game()
        c = run(res)
        self.assertEqual(c.warnings, [])
        self.assertEqual(c.key, Key(types.OBJD, G, N))
        self.assertEqual(c.mapping, {
            SRC: new(SRC), COBJ: new(COBJ), MODL: new(MODL), MLOD: new(MLOD), LIGHT: new(LIGHT),
            CUTOUT: new(CUTOUT), RIG: new(RIG), SLOT: new(SLOT), FOOT: new(FOOT), TEX_A: tex(TEX_A)})
        self.assertEqual(set(c.resources), {v for k, v in c.mapping.items() if k != TEX_A})
        self.assertEqual(c.images, {tex(TEX_A): b"textura a"})
        self.assertEqual(c.resources[new(RIG)], res[RIG])
        self.assertEqual(c.resources[new(CUTOUT)], res[CUTOUT])
        modl = Rcol.parse(c.resources[new(MODL)])
        self.assertEqual(modl.external, [new(MLOD), new(LIGHT), OTHER])
        self.assertEqual({k.instance for k in modl.keys}, {N})
        self.assertEqual(material.textures(c.resources[new(MODL)]), [tex(TEX_A), TEX_B])
        self.assertEqual(material.textures(c.resources[new(MLOD)]), [tex(TEX_A)])
        for key in (MLOD, LIGHT, FOOT, SLOT):
            self.assertEqual(Rcol.parse(c.resources[new(key)]).keys[0].instance, N)
        for data in c.resources.values():
            for old in c.mapping:
                self.assertNotIn(struct.pack("<QII", old.instance, old.type, old.group), data)
            self.assertNotIn(struct.pack("<Q", MI), data)

    def test_objeto_y_catalogo(self):
        c = run(game(), price=250, tuning=("Yo:Silla", 0xF000000000000001))
        o = props(c)
        self.assertEqual((o["Name"], o["SimoleonPrice"], o["MaterialVariant"]), ("Yo_Silla", 250, "rojo"))
        self.assertEqual((o["Tuning"], o["TuningId"]), ("Yo:Silla", 0xF000000000000001 - (1 << 64)))
        self.assertEqual((o["Model"], o["Rig"], o["Slot"], o["Footprint"]),
                         ([str(new(MODL))], [str(new(RIG))], [str(new(SLOT))], [str(new(FOOT))]))
        self.assertEqual(o["Icon"], [str(TEX_A)])
        cat = objects.cobj_read(c.resources[new(COBJ)])
        keys = fnv32(SEED + ":name"), fnv32(SEED + ":description")
        self.assertEqual((cat["price"], int(cat["name_key"], 16), int(cat["description_key"], 16)), (250, *keys))
        self.assertEqual((c.name_key, c.description_key), keys)
        self.assertEqual(c.original, {"name": "silla", "price": 10, "name_key": 0xAAA, "description_key": 0xBBB,
                                      "tuning": "object_silla", "tuning_id": 12345})

    def test_sin_precio_ni_tuning(self):
        res = game()
        res[SRC] = objd(TuningId=-1)
        c = run(res)
        o = props(c)
        self.assertEqual((o["SimoleonPrice"], o["Tuning"], o["TuningId"]), (10, "object_silla", -1))
        self.assertEqual(c.original["tuning_id"], (1 << 64) - 1)
        self.assertEqual(objects.cobj_read(c.resources[new(COBJ)])["price"], 50)

    def test_determinista(self):
        a, b = run(game()), run(game())
        self.assertEqual((a.resources, a.images, a.mapping), (b.resources, b.images, b.mapping))

    def test_sin_texturas(self):
        c = run(game(), textures=False)
        self.assertEqual((c.images, c.warnings), ({}, []))
        self.assertEqual(material.textures(c.resources[new(MLOD)]), [TEX_A])

    def test_piezas_ausentes_o_vacias(self):
        for empty in (None, b""):
            res = game()
            for key in (MLOD, CUTOUT, RIG, SLOT, FOOT, TEX_A):
                res[key] = empty
            c = run(res)
            self.assertEqual(len(c.warnings), 6, c.warnings)
            o = props(c)
            self.assertEqual((o["Rig"], o["Slot"], o["Footprint"]), ([str(RIG)], [str(SLOT)], [str(FOOT)]))
            # the missing MLOD shares instance with the model and is still cited anyway
            self.assertEqual(Rcol.parse(c.resources[new(MODL)]).external, [MLOD, new(LIGHT), OTHER])
            self.assertEqual(material.textures(c.resources[new(MODL)]), [TEX_A, TEX_B])
            self.assertEqual(c.images, {})
            self.assertEqual(set(c.resources), {new(k) for k in (SRC, COBJ, MODL, LIGHT)})

    def test_dos_piezas_del_mismo_grupo(self):
        res = game()
        second = FOOT._replace(instance=0x56)
        res[second] = rcol(second, b"FTPT" + bytes(8))
        res[SRC] = objd(Footprint=[str(FOOT), str(second), str(Key(0, 0, 0))])
        c = run(res)
        other = c.mapping[second]
        self.assertNotEqual(other, c.mapping[FOOT])
        self.assertEqual(Rcol.parse(c.resources[other]).keys, [other])
        self.assertEqual(props(c)["Footprint"], [str(c.mapping[FOOT]), str(other), str(Key(0, 0, 0))])

    def test_tabla_de_huecos(self):
        def table(a, b):
            return (b"MTBL" + struct.pack("<II", 3, 2) + struct.pack("<QQ", a, b) + bytes(40)
                    + struct.pack("<QQ", 77, 0) + bytes(40))
        for second in (0, MI):
            res = game()
            res[CUTOUT] = table(MI, second)
            c = run(res)
            self.assertEqual(c.resources[c.mapping[CUTOUT]], table(N, N if second else 0))

    def test_material_desconocido(self):
        res = game()
        bad = bytearray(matd((TEX_A, 4)))
        struct.pack_into("<I", bad, 4, 0x999)
        res[MLOD] = rcol(MLOD, b"MLOD" + bytes(12), bytes(bad))
        for textures in (True, False):
            with self.assertRaises(S4Error) as e:
                run(res, textures=textures)
            self.assertEqual(e.exception.code, "UNSUPPORTED")

    def test_avisos_de_malla_y_desbloqueo(self):
        res = game()
        cobj = bytearray(res[COBJ])
        struct.pack_into("<I", cobj, len(cobj) - 18, 7)  # unlock_by
        res[COBJ] = bytes(cobj)
        summary = {"groups": [{"index": 0, "editable": "vertices"}, {"index": 1, "editable": "full"}]}
        with mock.patch.object(objclone.mlod, "info", return_value=summary):
            c = run(res)
        self.assertEqual(len([w for w in c.warnings if "los grupos [0] " in w]), 2, c.warnings)
        self.assertTrue(any("0x00000007" in w for w in c.warnings), c.warnings)

    def test_errores(self):
        cases = [("UNSUPPORTED", SRC, objd(models=(MODL, MODL._replace(instance=5)))),
                 ("RESOURCE_NOT_FOUND", SRC, None), ("RESOURCE_NOT_FOUND", COBJ, None),
                 ("RESOURCE_NOT_FOUND", MODL, None), ("RESOURCE_NOT_FOUND", MODL, b"")]
        for code, key, value in cases:
            res = game()
            res[key] = value
            with self.assertRaises(S4Error) as e:
                run(res)
            self.assertEqual(e.exception.code, code, key)


if __name__ == "__main__":
    unittest.main()
