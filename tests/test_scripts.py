"""Tests of s4aimod.res.scripts.

The 3.7 pyc files are fabricated here (minimal marshal writer and assembler). The
tests with a real interpreter need S4AIMOD_TEST_PYTHON37 (under 3.7 its own works; and, if needed,
S4AIMOD_TEST_STDLIB).
"""

import ast
import os
import struct
import sys
import tempfile
import types
import unittest
import zipfile
from unittest import mock

from s4aimod import config
from s4aimod.core.errors import S4Error
from s4aimod.res import scripts, scriptview

PY37 = (os.environ.get("S4AIMOD_TEST_PYTHON37")
        or (sys.executable if sys.version_info[:2] == (3, 7) else None))
STDLIB = os.environ.get("S4AIMOD_TEST_STDLIB")
UNPYC3 = config.UNPYC3
OPS = {v: k for k, v in scripts.OPNAMES.items()}


class Code:
    """3.7 code from [(opname, value)]; the tables fill themselves."""

    def __init__(self, name, asm, args=(), firstlineno=1):
        self.name, self.args, self.firstlineno = name, list(args), firstlineno
        self.consts, self.names = [], []
        code = bytearray()
        for op, val in asm:
            arg = val
            if op == "LOAD_CONST":
                self.consts.append(val)
                arg = len(self.consts) - 1
            elif OPS[op] in scripts._HASNAME:
                if val not in self.names:
                    self.names.append(val)
                arg = self.names.index(val)
            arg = arg or 0
            if arg > 255:
                code += bytes([scripts.EXTENDED_ARG, arg >> 8])
            code += bytes([OPS[op], arg & 0xFF])
        self.code = bytes(code)


def dump(v, refs):
    def i32(n):
        return struct.pack("<i", n)
    if v is None:
        return b"N"
    if isinstance(v, int):
        return b"i" + i32(v)
    if isinstance(v, str):
        if v in refs:
            return b"r" + i32(refs[v])
        refs[v] = len(refs)
        data = v.encode()
        return bytes([ord("u") | 0x80]) + i32(len(data)) + data
    if isinstance(v, bytes):
        return b"s" + i32(len(v)) + v
    if isinstance(v, tuple):
        return b")" + bytes([len(v)]) + b"".join(dump(x, refs) for x in v)
    fields = [v.code, tuple(v.consts), tuple(v.names), tuple(v.args), (), (), "mod.py", v.name]
    head = b"c" + b"".join(map(i32, (len(v.args), 0, len(v.args), 8, 64)))
    return head + b"".join(dump(x, refs) for x in fields) + i32(v.firstlineno) + dump(b"", refs)


def pyc(code, magic=scripts.MAGIC):
    return magic + bytes(12) + dump(code, {})


def sample_module():
    f = Code("f", [("LOAD_CONST", "hola"), ("RETURN_VALUE", None)], ["_connection"], 3)
    g = Code("g", [("LOAD_CONST", None), ("RETURN_VALUE", None)], ["original", "self"], 8)
    return Code("<module>", [
        ("LOAD_CONST", 0), ("LOAD_CONST", None), ("IMPORT_NAME", "sims4.commands"), ("STORE_NAME", "sims4"),
        ("LOAD_NAME", "sims4"), ("LOAD_ATTR", "commands"), ("LOAD_ATTR", "Command"), ("LOAD_CONST", "a.b"),
        ("LOAD_NAME", "sims4"), ("LOAD_ATTR", "commands"), ("LOAD_ATTR", "CommandType"), ("LOAD_ATTR", "Live"),
        ("LOAD_CONST", ("command_type",)), ("CALL_FUNCTION_KW", 2),
        ("LOAD_CONST", (None,)), ("LOAD_CONST", f), ("LOAD_CONST", "f"), ("MAKE_FUNCTION", 1),
        ("CALL_FUNCTION", 1), ("STORE_NAME", "f"),
        ("LOAD_NAME", "inject_to"), ("LOAD_NAME", "Foo"), ("LOAD_CONST", "bar"), ("CALL_FUNCTION", 2),
        ("LOAD_CONST", g), ("LOAD_CONST", "g"), ("MAKE_FUNCTION", 0), ("CALL_FUNCTION", 1), ("STORE_NAME", "g"),
        ("LOAD_CONST", None), ("RETURN_VALUE", None),
    ])


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name

    def archive(self, members, name="m.ts4script"):
        path = os.path.join(self.tmp, name)
        with zipfile.ZipFile(path, "w") as z:
            for n, d in members.items():
                z.writestr(n, d)
        return path

    def assertCode(self, code, fn, *args, **kw):
        with self.assertRaises(S4Error) as cm:
            fn(*args, **kw)
        self.assertEqual(cm.exception.code, code)
        return cm.exception


class ReadTest(Base):
    def test_inspect(self):
        path = self.archive({"pkg/mod.pyc": pyc(sample_module()), "pkg/mod.py": "x = 1", "data.txt": "abc"})
        r = scripts.inspect(path)
        self.assertEqual(r["other"], [{"path": "data.txt", "size": 3}])
        (m,) = r["modules"]
        self.assertEqual((m["module"], m["source"], m["source_path"]), ("pkg.mod", "mod.py", "pkg/mod.py"))
        self.assertEqual(m["imports"], [{"module": "sims4.commands", "names": None, "level": 0}])
        self.assertEqual([f["name"] for f in m["functions"]], ["f", "g"])
        self.assertEqual(m["commands"], [{"name": "a.b", "names": ["a.b"], "command_type": "Live",
                                          "handler": "f"}])
        self.assertEqual(m["injections"], [{"decorator": "inject_to", "target": "Foo", "function": "bar",
                                            "handler": "g"}])

    def test_strings_and_disasm(self):
        path = self.archive({"mod.pyc": pyc(sample_module())})
        found = {(s["function"], s["value"]) for s in scripts.strings(path)}
        self.assertIn(("f", "hola"), found)
        self.assertIn(("<module>", "bar"), found)
        self.assertNotIn(("<module>", "g"), found)  # qualnames are not strings of the mod
        rows = scripts.disasm(path, "mod.pyc", "f")
        self.assertEqual([(r["offset"], r["line"], r["opname"], r["arg"], r["argval"]) for r in rows],
                         [(0, 3, "LOAD_CONST", 0, "'hola'"), (2, 3, "RETURN_VALUE", None, None)])
        self.assertEqual(scripts.disasm(path, "mod")[2]["argval"], "sims4.commands")
        self.assertCode("ITEM_NOT_FOUND", scripts.disasm, path, "mod", "nada")
        self.assertCode("ITEM_NOT_FOUND", scripts.strings, path, "otro")

    def test_extended_arg(self):
        code = Code("<module>", [("LOAD_CONST", None), ("JUMP_ABSOLUTE", 300)])
        rows = scripts.disasm(self.archive({"m.pyc": pyc(code)}), "m")
        self.assertEqual((rows[-1]["arg"], rows[-1]["argval"]), (300, "300"))

    def test_source_only(self):
        src = ("from x import y\nclass C(y):\n    @inject_to(y.Z, 'w')\n    def f(self):\n        return 'k'\n"
               "@commands.Command('c.d', 'alias', command_type=T.Cheat)\ndef g():\n    pass\n")
        path = self.archive({"s.py": src})
        (m,) = scripts.inspect(path)["modules"]
        self.assertEqual([f["name"] for f in m["functions"]], ["C.f", "g"])
        self.assertEqual(m["injections"][0]["target"], "y.Z")
        self.assertEqual((m["commands"][0]["names"], m["commands"][0]["command_type"]), (["c.d", "alias"], "Cheat"))
        self.assertIn("k", [s["value"] for s in scripts.strings(path)])
        self.assertCode("UNSUPPORTED", scripts.disasm, path, "s")


def class_module():
    m = Code("m", [("LOAD_GLOBAL", "helper"), ("RETURN_VALUE", None)], ["self", "x"], 3)
    body = Code("C", [("LOAD_CONST", "C"), ("STORE_NAME", "__qualname__"), ("LOAD_CONST", 5), ("STORE_NAME", "LIMIT"),
                      ("LOAD_CONST", m), ("LOAD_CONST", "C.m"), ("MAKE_FUNCTION", 0), ("STORE_NAME", "m"),
                      ("LOAD_CONST", None), ("RETURN_VALUE", None)], firstlineno=2)
    return Code("<module>", [
        ("LOAD_CONST", 0), ("LOAD_CONST", ("helper",)), ("IMPORT_NAME", "lib"), ("IMPORT_FROM", "helper"),
        ("STORE_NAME", "helper"), ("POP_TOP", None),
        ("LOAD_BUILD_CLASS", None), ("LOAD_CONST", body), ("LOAD_CONST", "C"), ("MAKE_FUNCTION", 0),
        ("LOAD_CONST", "C"), ("CALL_FUNCTION", 2), ("STORE_NAME", "C"), ("LOAD_CONST", None), ("RETURN_VALUE", None)])


class ViewTest(Base):
    def setUp(self):
        super().setUp()
        self.zip = self.archive({"pkg/mod.pyc": pyc(class_module())})

    def names(self, word, **kw):
        r = scriptview.find([self.zip], word, **kw)
        return ([(d["kind"], d["name"]) for d in r["defined"]], [(u["module"], u["in"]) for u in r["used"]])

    def test_find(self):
        self.assertEqual(self.names("m"), ([("def", "C.m")], []))
        self.assertEqual(self.names("C")[0], [("class", "C")])
        self.assertEqual(self.names("LIMIT"), ([("var", "C.LIMIT")], []))
        # importing is not defining
        self.assertEqual(self.names("helper"), ([], [("pkg.mod", ["<module>", "C.m"])]))
        self.assertEqual(self.names("help"), ([], []))
        self.assertEqual(self.names("help", partial=True)[1], [("pkg.mod", ["<module>", "C.m"])])

    def test_show_without_decompiler(self):
        items, errors = scriptview.show([self.zip], ["pkg.mod.C.m", "pkg.mod.C", "pkg.mod.D", "nada.x"], {})
        self.assertEqual([i["form"] for i in items], ["disasm", "outline"])
        self.assertIn("LOAD_GLOBAL helper", items[0]["text"])
        self.assertEqual(items[1]["text"], "class C()\ndef C.m(self, x)")
        self.assertEqual([e.code for e in errors], ["ITEM_NOT_FOUND"] * 2)

    def test_source_pieces(self):
        src = ("import a\nK = 1\nclass C(a.B):\n    Z = 2\n\n    @property\n    def p(self):\n        return 1\n\n"
               "    @p.setter\n    def p(self, v):\n        if v:\n            self.v = v\n\n"
               "if K:\n    def g():\n        return 1\nelse:\n    def g():\n        return 2\n")
        text, form = scriptview._from_source(src, "C.p", False)
        self.assertEqual((form, text), ("source", "@property\ndef p(self):\n    return 1\n"
                                        "@p.setter\ndef p(self, v):\n    if v:\n        self.v = v"))
        self.assertEqual(scriptview._from_source(src, "g", False)[0],
                         "def g():\n    return 1\ndef g():\n    return 2")
        text, form = scriptview._from_source(src, "C", False)
        self.assertEqual((form, text), ("outline", "class C(a.B):\n    Z = 2\n    @property\n    def p(self):\n"
                                        "    @p.setter\n    def p(self, v):"))
        self.assertIn("self.v = v", scriptview._from_source(src, "C", True)[0])
        self.assertTrue(scriptview._from_source(src, "", False)[0].startswith("K = 1\nclass C(a.B):"))
        self.assertIsNone(scriptview._from_source(src, "C.q", False))


class HostileTest(Base):
    def test_not_an_archive(self):
        path = os.path.join(self.tmp, "x.ts4script")
        with open(path, "wb") as f:
            f.write(b"no soy un zip")
        self.assertCode("BAD_FORMAT", scripts.inspect, path)
        self.assertCode("FILE_NOT_FOUND", scripts.inspect, path + "no")

    def test_bad_pyc(self):
        for data, code in ((b"abc", "BAD_FORMAT"), (pyc(sample_module(), b"U\r\r\n"), "UNSUPPORTED"),
                           (scripts.MAGIC + bytes(12) + b")\x01" * 5000, "BAD_FORMAT"),
                           (scripts.MAGIC + bytes(12) + b"(\xff\xff\xff\x7f", "BAD_FORMAT"),
                           (scripts.MAGIC + bytes(12) + b"\xa9\x01r\0\0\0\0", "BAD_FORMAT")):
            path = self.archive({"m.pyc": data})
            self.assertEqual(scripts.inspect(path)["modules"][0]["error"]["code"], code)
            self.assertCode(code, scripts.strings, path)

    def test_mutations_never_traceback(self):
        good = pyc(sample_module())
        cases = [good[:n] for n in range(16, len(good), 3)]
        cases += [good[:i] + bytes([b]) + good[i + 1:] for i in range(16, len(good), 2) for b in (0, 0x29, 0xFF)]
        for data in cases:
            try:
                scripts._analyze(data, "m")
            except S4Error:
                pass

    def test_member_names_stay_inside(self):
        for name in ("../x.pyc", "a/../../x.pyc", "/x.pyc", "C:/x.pyc", "a\\..\\x.pyc", "con.pyc", "a./x.pyc"):
            self.assertCode("BAD_FORMAT", scripts._safe_target, self.tmp, name)
        self.assertEqual(scripts._safe_target(self.tmp, "a/b.pyc"), os.path.join(self.tmp, "a", "b.py"))

    def test_member_too_big(self):
        path = self.archive({"m.pyc": pyc(sample_module())})
        with mock.patch.object(scripts, "MAX_MEMBER", 10):
            self.assertCode("BAD_FORMAT", scripts.strings, path)

    def test_tools_missing(self):
        path = self.archive({"m.pyc": pyc(sample_module())})
        no = os.path.join(self.tmp, "no.exe")
        self.assertCode("TOOL_MISSING", scripts.compile_dir, self.tmp, path, no)
        self.assertCode("TOOL_MISSING", scripts.decompile, path, self.tmp, no, no)
        self.assertCode("TOOL_MISSING", scripts.decompile, path, self.tmp, sys.executable, no)
        self.assertCode("FILE_NOT_FOUND", scripts.compile_dir, no, path, sys.executable)


class TemplateTest(unittest.TestCase):
    def test_template_runs_and_injects(self):
        text = scripts.template("Mi Mod", "Krak3n")
        # the 3.7 grammar: the parser itself under 3.7, feature_version in newer ones
        ast.parse(text, **({"feature_version": (3, 7)} if sys.version_info >= (3, 8) else {}))
        commands = types.ModuleType("sims4.commands")
        commands.Command = lambda *a, **k: lambda f: f
        commands.CommandType = types.SimpleNamespace(Live=1)
        sims4 = types.ModuleType("sims4")
        sims4.commands = commands
        ns = {}
        with mock.patch.dict(sys.modules, {"sims4": sims4, "sims4.commands": commands}):
            exec(compile(text, "t", "exec"), ns)

        class A:
            def m(self):
                return "m"

            @classmethod
            def c(cls):
                return cls.__name__

            @staticmethod
            def s():
                return "s"

            @property
            def p(self):
                return "p"

        for name in ("m", "c", "s", "p"):
            ns["inject_to"](A, name)(lambda original, *a: original(*a) + "!")
        self.assertEqual((A().m(), A.c(), A.s(), A().s(), A().p), ("m!", "A!", "s!", "s!", "p!"))

    def test_bad_name(self):
        with self.assertRaises(S4Error):
            scripts.template("'''", "x")


@unittest.skipUnless(PY37, "S4AIMOD_TEST_PYTHON37 sin definir")
class RealTest(Base):
    def source(self, files):
        src = os.path.join(self.tmp, "src")
        for name, text in files.items():
            path = os.path.join(src, name)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)
        return src

    def test_round_trip(self):
        src = self.source({"mod.py": scripts.template("Prueba", "yo"), "pkg/__init__.py": "X = 'ñ'\n"})
        out = os.path.join(self.tmp, "o.ts4script")
        r = scripts.compile_dir(src, out, PY37, stdlib=STDLIB)
        self.assertEqual(r["members"], ["mod.pyc", "pkg/__init__.pyc"])
        with open(out, "rb") as f:
            first = f.read()
        scripts.compile_dir(src, out, PY37, stdlib=STDLIB)
        with open(out, "rb") as f:
            self.assertEqual(f.read(), first)
        mods = {m["module"]: m for m in scripts.inspect(out)["modules"]}
        self.assertEqual(mods["mod"]["commands"][0]["name"], "yo.prueba")
        self.assertEqual(mods["mod"]["source"], "mod.py")
        self.assertIn("ñ", [s["value"] for s in scripts.strings(out, "pkg")])
        d = scripts.decompile(out, os.path.join(self.tmp, "dec"), PY37, UNPYC3, stdlib=STDLIB)
        self.assertEqual((d["ok_count"], d["failed_count"]), (2, 0))

    def test_show_uses_cache(self):
        src = self.source({"mod.py": "class C:\n    def m(self):\n        return 1\n"})
        out, cache = os.path.join(self.tmp, "o.ts4script"), os.path.join(self.tmp, "cache")
        scripts.compile_dir(src, out, PY37, stdlib=STDLIB)
        tools = {"python37": PY37, "unpyc3": UNPYC3, "stdlib": STDLIB}
        want = [{"target": "mod.C.m", "form": "source", "text": "def m(self):\n    return 1"}]
        self.assertEqual(scriptview.show([out], ["mod.C.m"], tools, cache)[0], want)
        with mock.patch.object(scripts, "decompile", side_effect=AssertionError):
            self.assertEqual(scriptview.show([out], ["mod.C.m"], tools, cache)[0], want)

    def test_module_annotations(self):
        src = self.source({"mod.py": "class C:\n    x: int = 1\n    y: str\n\n    def m(self):\n        return 1\n"})
        out = os.path.join(self.tmp, "o.ts4script")
        scripts.compile_dir(src, out, PY37, stdlib=STDLIB)
        (m,) = scripts.decompile(out, os.path.join(self.tmp, "dec"), PY37, UNPYC3, stdlib=STDLIB)["modules"]
        self.assertEqual((m["ok"], m["valid_syntax"]), (True, True))

    def test_bad_function_does_not_spoil_module(self):
        src = self.source({"mod.py": "def bad(a, *b, c=1, **d):\n    return a\n"
                                     "def good(self):\n    return 1\n"})
        out = os.path.join(self.tmp, "o.ts4script")
        scripts.compile_dir(src, out, PY37, stdlib=STDLIB)
        with open(UNPYC3, encoding="utf-8") as f:
            broken = f.read().replace("    def display_undecorated(self, indent):\n        paramlist",
                                      "    def display_undecorated(self, indent):\n"
                                      "        if self.code.name == 'bad':\n            raise Exception('x')\n"
                                      "        paramlist", 1)
        fake = os.path.join(self.tmp, "unpyc3.py")
        with open(fake, "w", encoding="utf-8") as f:
            f.write(broken)
        (m,) = scripts.decompile(out, os.path.join(self.tmp, "dec"), PY37, fake, stdlib=STDLIB)["modules"]
        self.assertEqual((m["ok"], m["valid_syntax"], m["failed_functions"]), (True, True, ["bad"]))
        tools = {"python37": PY37, "unpyc3": fake, "stdlib": STDLIB}
        items, _ = scriptview.show([out], ["mod.bad", "mod.good"], tools)
        self.assertEqual([i["form"] for i in items], ["disasm", "source"])

    def test_syntax_error(self):
        src = self.source({"bad.py": "x = 1\ndef f(:\n  pass\n"})
        out = os.path.join(self.tmp, "o.ts4script")
        e = self.assertCode("TOOL_FAILED", scripts.compile_dir, src, out, PY37, stdlib=STDLIB)
        self.assertEqual((e.details["file"], e.details["line"]), ("bad.py", 2))
        self.assertFalse(os.path.exists(out))


if __name__ == "__main__":
    unittest.main()
