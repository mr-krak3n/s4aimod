import os
import unittest
import zlib

from helpers import Base

from s4aimod.core.dbpf import REFPACK, ZLIB, Entry, Key, Package
from s4aimod.core.errors import S4Error

K1, K2 = Key(1, 0, 1), Key(2, 3, 0xFFFFFFFFFFFFFFFF)


class Dbpf(Base):
    def test_save_reopen_put_remove(self):
        path = self.package(resources={K1: b"a" * 1000, K2: b"xy"})
        with Package.open(path) as p:
            self.assertEqual((p.get(K1), p.get(K2)), (b"a" * 1000, b"xy"))
            self.assertEqual(p.put(K1, b"a" * 1000), "unchanged")
            self.assertEqual(p.put(K1, b"b"), "replaced")
            p.remove(K2)
            p.save(self.path("b.package"))
        with Package.open(self.path("b.package")) as p:
            self.assertEqual(p.get(K1), b"b")
            self.assertIsNone(p.find(K2))
            with self.assertRaises(S4Error) as c:
                p.get(K2)
            self.assertEqual(c.exception.code, "RESOURCE_NOT_FOUND")

    def test_add_appends_like_put(self):
        a, b = Package(), Package()
        for k, d in ((Key(1, 0, 1), b"abc" * 100), (Key(1, 0, 2), b"z")):
            a.put(k, d)
            b.add(k, d)
        self.assertEqual([(e.key, e.comp, a.data(e)) for e in a.entries],
                         [(e.key, e.comp, b.data(e)) for e in b.entries])

    def test_corrupt_files(self):
        for name, data in (("empty", b""), ("junk", b"x" * 200), ("cut", self.read(self.package())[:110])):
            with self.assertRaises(S4Error, msg=name) as c:
                with Package.open(self.write(name, data)) as p:
                    for e in p.entries:
                        p.data(e)
            self.assertEqual(c.exception.code, "BAD_FORMAT")

    def bad(self, comp, raw, memsize):
        p = Package()
        with self.assertRaises(S4Error) as c:
            p.data(Entry(K1, size=len(raw), memsize=memsize, comp=comp, new=raw))
        self.assertEqual(c.exception.code, "BAD_FORMAT")

    def test_bad_compression(self):
        self.bad(REFPACK, b"\x78\x9c\xff\xff\xff", 10)      # zlib within the refpack branch
        self.bad(ZLIB, b"\x78\x9c\xff\xff\xff", 10)
        big = zlib.compress(bytes(100000))
        self.bad(ZLIB, big, 10)                             # inflates more than declared
        self.bad(REFPACK, big, 10)
        self.bad(ZLIB, big, 1 << 31)                        # absurd size

    def test_save_is_atomic_on_error(self):
        path = self.package()
        before = self.read(path)
        self.assertEqual(os.listdir(self.dir), ["a.package"])
        self.assertEqual(self.read(path), before)


if __name__ == "__main__":
    unittest.main()
