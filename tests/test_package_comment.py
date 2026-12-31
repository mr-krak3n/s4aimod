"""`package comment`: commented copy of any package."""

import os
import unittest

from helpers import TRAIT
from test_comment_cli import CommentBase

from s4aimod.core.dbpf import Key, Package


class PackageComment(CommentBase):
    def comment(self, pkg):
        out = self.path("copia.package")
        self.ok("package", "comment", pkg, "--out", out, "--db", self.db)
        return out

    def test_copia_comentada_sin_tocar_el_original(self):
        self.index()
        pkg = self.mod('  <T n="a">88888</T>\n  <T n="b">55555</T>\n  <T n="c">0x0000BEEF</T>')
        before = self.read(pkg)
        out = self.comment(pkg)
        self.assertEqual(self.read(pkg), before)
        self.assertEqual(self.keys(out), self.keys(pkg))
        for want in ("buff_Juego-->", "yo:rasgo", "<!--Hello-->"):
            self.assertIn(want, self.text(out))

    def test_un_recurso_dañado_no_impide_comentar(self):
        self.index()
        pkg = self.mod('  <T n="a">88888</T>')
        with Package.open(pkg) as p:
            start = p.find(Key(TRAIT, 0, 55555)).offset
        data = bytearray(self.read(pkg))
        data[start:start + 2] = b"\0\0"
        self.write("mod.package", bytes(data))
        self.assertIn("buff_Juego-->", self.text(self.comment(pkg)))

    def test_la_salida_solo_puede_ser_package(self):
        pkg = self.mod()
        self.err("BAD_VALUE", "package", "comment", pkg, "--out", self.path("carpeta"), "--db", self.db)
        self.assertFalse(os.path.exists(self.path("carpeta")))

    def test_la_copia_no_puede_ser_el_original(self):
        pkg = self.mod()
        self.err("USAGE", "package", "comment", pkg, "--out", pkg, "--force", "--db", self.db)


if __name__ == "__main__":
    unittest.main()
