"""Synthetic data and common utilities of the tests."""

import json
import os
import shutil
import struct
import tempfile
import unittest
from unittest import mock

from s4aimod import cli
from s4aimod.core import types
from s4aimod.core.dbpf import Key, Package
from s4aimod.res import objects, stbl

TRAIT = types.TUNING_IDS["trait"]
BUFF = types.TUNING_IDS["buff"]
NS = 0x00AABBCCDDEEFF00          # instance of the sample table (without language byte)


def tuning_xml(name="mod:buff", s=1234567, itype="buff", value="10"):
    return (f'<?xml version="1.0" encoding="utf-8"?>\n<I c="Buff" i="{itype}" m="buffs.buff" n="{name}" s="{s}">\n'
            f'  <T n="weight">{value}</T>\n  <T n="title">0x0000BEEF</T>\n'
            f'  <L n="items">\n    <T>77777<!--otro--></T>\n  </L>\n</I>').encode()


def simdata_doc(name="mod:buff", value=5):
    return {"version": 0x101, "unused": 0,
            "schemas": [{"name": "Buff", "hash": "0x12345678",
                         "fields": [{"name": "weight", "type": "Int32"}, {"name": "label", "type": "String"}]}],
            "instances": [{"name": name, "schema": "Buff", "rows": [{"weight": value, "label": "hola"}]}]}


def casp_bytes(version=27, price=100, meshes=(), texture=0x99, hides=0, maps=()):
    """`maps`: keys of the normal and shine maps."""
    lods = struct.pack("<BBIBB", 1, 0, 0, 0, len(meshes)) + bytes(range(1, 1 + len(meshes))) if meshes else b"\0"
    body = bytes([8]) + "test".encode("utf-16-be")
    body += struct.pack("<fHIIB", 1.0, 2, 3, 4, 0) + struct.pack("<QI", hides, 0) + struct.pack("<I", 0)
    body += struct.pack("<III", price, 0x11, 0x22) + struct.pack("<BiiI", 0, 5, 0, 0x2078) + b"\0"
    body += b"\0" + b"\0\0" + struct.pack("<BBi", 0, 0, 0) + lods + b"\0" + bytes(4) + b"\0"
    body += bytes(1 + len(meshes) + i if i < len(maps) else 255 for i in range(2))
    body += struct.pack("<I", 0)
    head = struct.pack("<III", version, len(body) + 4, 0)
    keys = [Key(types.DST, 0, texture)] + list(meshes) + list(maps)
    return head + body + bytes([len(keys)]) + b"".join(struct.pack("<QII", k.instance, k.group, k.type) for k in keys)


def cobj_bytes(price=50):
    return (struct.pack("<5I", 25, 11, 0xAAA, 0xBBB, price) + struct.pack("<QI", 1, 2) + b"\0"
            + struct.pack("<h", 0) + bytes(10) + struct.pack("<II", 0, 0) + struct.pack("<IIHQ", 0, 0, 0, 0))


def objd_bytes():
    o = objects.Objd(struct.pack("<HI", 2, 6) + struct.pack("<H", 0))
    o.set("Name", "silla")
    o.set("SimoleonPrice", 10)
    return o.encode()


class FakeSystem:
    """Simulated machine for detection: nothing leaves the `home` folder."""

    def __init__(self, home, registry=None, env=None, windows=True):
        self.home, self.env, self.windows = home, env or {}, windows
        self.values = registry or {}

    def registry(self, hive, key, value, view=0):
        return self.values.get((hive, key, value, view), self.values.get((hive, key, value)))


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="s4aimod_test_")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.cfg = self.path("cfg.json")
        # the default index hangs from config/: without this, commenting the XML would read the user's
        data = mock.patch("s4aimod.config.default_dir", return_value=self.path("config"))
        data.start()
        self.addCleanup(data.stop)

    def path(self, *parts):
        return os.path.join(self.dir, *parts)

    def write(self, name, data):
        p = self.path(name)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        if not isinstance(data, (bytes, str)):
            data = json.dumps(data)
        with open(p, "wb") as f:
            f.write(data.encode("utf-8") if isinstance(data, str) else data)
        return p

    def read(self, path):
        with open(path, "rb") as f:
            return f.read()

    def package(self, name="a.package", resources=None):
        if resources is None:
            resources = {Key(BUFF, 0, 1234567): tuning_xml(),
                         Key(types.STBL, 0, NS): stbl.encode([(0xBEEF, 0, "Hello"), (1, 0, "Bye")])}
        p = Package()
        for k, d in resources.items():
            p.put(k, d)
        out = self.path(name)
        p.save(out)
        return out

    def get(self, path, key):
        with Package.open(path) as p:
            return p.get(key)

    def keys(self, path):
        with Package.open(path) as p:
            return [e.key for e in p.entries if not e.deleted]

    def run_cli(self, *argv):
        env, code = cli.run([str(a) for a in argv], config_path=self.cfg)
        json.dumps(env)
        return env, code

    def ok(self, *argv):
        env, code = self.run_cli(*argv)
        self.assertEqual((env["ok"], code), (True, 0), env)
        return env["data"]

    def err(self, error, *argv):
        env, code = self.run_cli(*argv)
        self.assertFalse(env["ok"], env)
        self.assertEqual(env["error"]["code"], error, env)
        self.assertNotEqual(code, 0)
        return env
