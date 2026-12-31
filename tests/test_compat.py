"""What must come out the same in Python 3.7 and in newer versions."""

import io
import os
import random
import subprocess
import sys
import types
import unittest
import zipfile
from unittest import mock

from helpers import Base
from test_scripts import PY37

from s4aimod import config
from s4aimod.core import compat
from s4aimod.res import dxt, scripts, tuning

OTHER = os.path.abspath(__file__)


def running(version, executable=sys.executable):
    """config believes it runs under `version`."""
    return mock.patch.object(config, "sys", types.SimpleNamespace(version_info=version, executable=executable))


class Python37Test(Base):
    def test_unset_on_37_uses_interpreter(self):
        with running((3, 7, 9)):
            self.assertEqual(config.python37({}), sys.executable)
            tool = self.ok("capabilities")["tools"]["python37"]
        self.assertEqual(tool, {"configured": None, "found": True, "path": sys.executable})
        self.assertFalse(os.path.exists(self.cfg))        # nothing is saved

    def test_explicit_wins(self):
        with running((3, 7, 9)):
            self.assertEqual(config.python37({"python37": OTHER}), OTHER)
            self.ok("config", "set", "python37", self.path("no.exe"))
            env = self.err("TOOL_MISSING", "script", "compile", self.dir, "--out", self.path("o.ts4script"))
        self.assertEqual(env["error"]["details"]["value"], self.path("no.exe"))

    def test_unset_elsewhere_is_missing(self):
        with running((3, 11, 0)):
            self.assertIsNone(config.python37({}))
            self.assertFalse(self.ok("capabilities")["tools"]["python37"]["found"])
            script = self.path("x.ts4script")
            with zipfile.ZipFile(script, "w") as z:
                z.writestr("m.py", "X = 1\n")
            for argv in (("compile", self.dir), ("decompile", script)):
                env = self.err("TOOL_MISSING", "script", *argv, "--out", self.path("o"))
                self.assertEqual(env["error"]["details"]["config_key"], "python37")

    @unittest.skipUnless(PY37, "S4AIMOD_TEST_PYTHON37 sin definir")
    def test_compile_with_nothing_configured(self):
        self.write("src/mod.py", "X = 1\n")
        with running((3, 7, 9), PY37):
            self.ok("script", "compile", self.path("src"), "--out", self.path("o.ts4script"))
            self.ok("project", "init", self.path("pr"), "--name", "n", "--creator", "c")
            self.ok("project", "build", self.path("pr"))


class XmlTest(unittest.TestCase):
    def test_attribute_order_comments_and_escapes(self):
        src = (b'<!--fuera--><I z="1" a="&#13;&#10;&#9;&quot;&amp;" m="x"><T n="b" c="2">5<!--nota-->cola</T>'
               b'<E/></I><!--fuera-->')
        out = tuning.dump(tuning.parse(src))
        self.assertEqual(out, b'<?xml version="1.0" encoding="utf-8"?>\n<I z="1" a="&#13;&#10;&#09;&quot;&amp;" '
                              b'm="x"><T n="b" c="2">5<!--nota-->cola</T><E /></I>')

    def test_namespaces(self):
        out = tuning.dump(tuning.parse(b'<r xmlns:q="urn:q" z="1" q:b="2" a="3"><q:c/></r>'))
        self.assertEqual(out.split(b"\n", 1)[1], b'<r xmlns:ns0="urn:q" z="1" ns0:b="2" a="3"><ns0:c /></r>')

    def test_indent(self):
        root = tuning.parse(b"<I><L><T>1</T><!--c--></L><T>2</T></I>")
        compat.indent(root)
        self.assertEqual(compat.tostring(root),
                         "<I>\n  <L>\n    <T>1</T>\n    <!--c-->\n  </L>\n  <T>2</T>\n</I>")


class SourceTest(unittest.TestCase):
    def test_lines_and_literals(self):
        src = (b"import sims4.commands\n\n@sims4.commands.Command('a.b',\n           y=1)\n# def\ndef f(q):\n    return 'doc'\n\n"
               b"@x\nclass C:\n    @x\n    async def g(self):\n        pass\n")
        r = scripts._analyze_source(src, "m.py")
        self.assertEqual([(f["name"], f["line"]) for f in r["functions"]], [("f", 6), ("C.g", 12)])
        self.assertEqual([(c["name"], c["line"]) for c in r["classes"]], [("C", 10)])
        self.assertEqual(r["commands"][0]["name"], "a.b")


class DxtTest(unittest.TestCase):
    def test_known_blocks(self):
        flat = bytes((10, 200, 30, 128)) * 16
        self.assertEqual(dxt.encode(flat, 4, 4, "DXT1").hex(), "430e430e00000000")
        self.assertEqual(dxt.encode(flat, 4, 4, "DXT5").hex(), "8080922449922449430e430e00000000")

    def test_matches_pillow(self):
        try:
            import PIL
            from PIL import Image
        except ImportError:
            self.skipTest("sin Pillow")
        if tuple(int(x) for x in PIL.__version__.split(".")[:2]) < (11, 2):
            self.skipTest("este Pillow no comprime DXT")
        rnd = random.Random(1)
        for n in range(100):
            data = bytes(rnd.choice((0, 1, 8, 40, 255, rnd.randrange(256))) for _ in range(8 * 8 * 4))
            for fcc in ("DXT1", "DXT5"):
                b = io.BytesIO()
                Image.frombytes("RGBA", (8, 8), data).save(b, "DDS", pixel_format=fcc)
                self.assertEqual(dxt.encode(data, 8, 8, fcc), b.getvalue()[128:], (n, fcc))


@unittest.skipUnless(os.name == "nt", "uniones de Windows")
class JunctionTest(Base):
    def test_game_folder_protected_through_junction(self):
        os.makedirs(self.path("game"))
        link = self.path("link")
        subprocess.run(["cmd", "/c", "mklink", "/J", link, self.path("game")], check=True, capture_output=True)
        self.addCleanup(os.rmdir, link)
        self.assertEqual(compat.realpath(os.path.join(link, "a", "b")),
                         os.path.join(compat.realpath(self.path("game")), "a", "b"))
        self.ok("config", "set", "game_folder", self.path("game"))
        self.err("PROTECTED_PATH", "script", "new", "n", "--creator", "c", "--out", os.path.join(link, "m.py"))


if __name__ == "__main__":
    unittest.main()
