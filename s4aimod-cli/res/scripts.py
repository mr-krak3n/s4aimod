"""Script mods (.ts4script): inspect, disassemble, compile and decompile.

A .ts4script is a zip with Python 3.7 .pyc files (and sometimes the .py). The bytecode
is read here with its own marshal reader, without executing anything; only compiling and
decompiling launch an external Python 3.7. The file content is hostile
until proven otherwise: everything has limits.
"""

import ast
import json
import os
import re
import struct
import subprocess
import tempfile
import time
import zipfile
import zlib

from ..core.binary import Reader
from ..core.compat import constant, definition_lines, realpath
from ..core.errors import S4Error

MAGIC = struct.pack("<H", 3394) + b"\r\n"
HEADER = 16
MAX_ARCHIVE = 256 << 20
MAX_MEMBER = 16 << 20
MAX_TOTAL = 256 << 20
MAX_MEMBERS = 20000
MAX_DEPTH = 100
MAX_OBJECTS = 2_000_000
MAX_REPR = 200
ZIP_DATE = (1980, 1, 1, 0, 0, 0)

# ---------------------------------------------------------------- 3.7 opcodes

_OPS = """
1 POP_TOP 2 ROT_TWO 3 ROT_THREE 4 DUP_TOP 5 DUP_TOP_TWO 9 NOP 10 UNARY_POSITIVE 11 UNARY_NEGATIVE
12 UNARY_NOT 15 UNARY_INVERT 16 BINARY_MATRIX_MULTIPLY 17 INPLACE_MATRIX_MULTIPLY 19 BINARY_POWER
20 BINARY_MULTIPLY 22 BINARY_MODULO 23 BINARY_ADD 24 BINARY_SUBTRACT 25 BINARY_SUBSCR
26 BINARY_FLOOR_DIVIDE 27 BINARY_TRUE_DIVIDE 28 INPLACE_FLOOR_DIVIDE 29 INPLACE_TRUE_DIVIDE
50 GET_AITER 51 GET_ANEXT 52 BEFORE_ASYNC_WITH 55 INPLACE_ADD 56 INPLACE_SUBTRACT 57 INPLACE_MULTIPLY
59 INPLACE_MODULO 60 STORE_SUBSCR 61 DELETE_SUBSCR 62 BINARY_LSHIFT 63 BINARY_RSHIFT 64 BINARY_AND
65 BINARY_XOR 66 BINARY_OR 67 INPLACE_POWER 68 GET_ITER 69 GET_YIELD_FROM_ITER 70 PRINT_EXPR
71 LOAD_BUILD_CLASS 72 YIELD_FROM 73 GET_AWAITABLE 75 INPLACE_LSHIFT 76 INPLACE_RSHIFT 77 INPLACE_AND
78 INPLACE_XOR 79 INPLACE_OR 80 BREAK_LOOP 81 WITH_CLEANUP_START 82 WITH_CLEANUP_FINISH
83 RETURN_VALUE 84 IMPORT_STAR 85 SETUP_ANNOTATIONS 86 YIELD_VALUE 87 POP_BLOCK 88 END_FINALLY
89 POP_EXCEPT 90 STORE_NAME 91 DELETE_NAME 92 UNPACK_SEQUENCE 93 FOR_ITER 94 UNPACK_EX 95 STORE_ATTR
96 DELETE_ATTR 97 STORE_GLOBAL 98 DELETE_GLOBAL 100 LOAD_CONST 101 LOAD_NAME 102 BUILD_TUPLE
103 BUILD_LIST 104 BUILD_SET 105 BUILD_MAP 106 LOAD_ATTR 107 COMPARE_OP 108 IMPORT_NAME
109 IMPORT_FROM 110 JUMP_FORWARD 111 JUMP_IF_FALSE_OR_POP 112 JUMP_IF_TRUE_OR_POP 113 JUMP_ABSOLUTE
114 POP_JUMP_IF_FALSE 115 POP_JUMP_IF_TRUE 116 LOAD_GLOBAL 119 CONTINUE_LOOP 120 SETUP_LOOP
121 SETUP_EXCEPT 122 SETUP_FINALLY 124 LOAD_FAST 125 STORE_FAST 126 DELETE_FAST 130 RAISE_VARARGS
131 CALL_FUNCTION 132 MAKE_FUNCTION 133 BUILD_SLICE 135 LOAD_CLOSURE 136 LOAD_DEREF 137 STORE_DEREF
138 DELETE_DEREF 141 CALL_FUNCTION_KW 142 CALL_FUNCTION_EX 143 SETUP_WITH 144 EXTENDED_ARG
145 LIST_APPEND 146 SET_ADD 147 MAP_ADD 148 LOAD_CLASSDEREF 149 BUILD_LIST_UNPACK
150 BUILD_MAP_UNPACK 151 BUILD_MAP_UNPACK_WITH_CALL 152 BUILD_TUPLE_UNPACK 153 BUILD_SET_UNPACK
154 SETUP_ASYNC_WITH 155 FORMAT_VALUE 156 BUILD_CONST_KEY_MAP 157 BUILD_STRING
158 BUILD_TUPLE_UNPACK_WITH_CALL 160 LOAD_METHOD 161 CALL_METHOD
""".split()
OPNAMES = {int(n): name for n, name in zip(_OPS[::2], _OPS[1::2])}
HAVE_ARGUMENT, EXTENDED_ARG = 90, 144
_HASNAME = {90, 91, 95, 96, 97, 98, 101, 106, 108, 109, 116, 160}
_HASLOCAL = {124, 125, 126}
_HASFREE = {135, 136, 137, 138, 148}
_JREL = {93, 110, 120, 121, 122, 143, 154}
_CMP = ("<", "<=", "==", "!=", ">", ">=", "in", "not in", "is", "is not", "exception match", "BAD")


# ---------------------------------------------------------------- 3.7 marshal

class Code:
    __slots__ = ("argcount", "kwonlyargcount", "nlocals", "stacksize", "flags", "code", "consts", "names",
                 "varnames", "freevars", "cellvars", "filename", "name", "firstlineno", "lnotab")


_PENDING = object()
_NULL = object()


class _Marshal:
    def __init__(self, data, what):
        self.r, self.what = Reader(data, what=what), what
        self.refs, self.count = [], 0

    def bad(self, why):
        return S4Error("BAD_FORMAT", f"{self.what}: {why}", offset=self.r.pos)

    def size(self):
        n = self.r.i32()
        if n < 0 or n > len(self.r.data) - self.r.pos:
            raise self.bad("tamaño imposible")
        return n

    def obj(self, depth=0):
        if depth > MAX_DEPTH:
            raise self.bad("demasiado anidamiento")
        self.count += 1
        if self.count > MAX_OBJECTS:
            raise self.bad("demasiados objetos")
        r = self.r
        b = r.u8()
        t, idx = chr(b & 0x7F), None
        if b & 0x80:
            idx = len(self.refs)
            self.refs.append(_PENDING)
        d = depth + 1
        if t in "0NFTS.":
            v = {"0": _NULL, "N": None, "F": False, "T": True, "S": StopIteration, ".": Ellipsis}[t]
        elif t == "r":
            i = r.u32()
            if i >= len(self.refs) or self.refs[i] is _PENDING:
                raise self.bad("referencia inválida")
            v = self.refs[i]
        elif t == "i":
            v = r.i32()
        elif t == "I":
            v = r.unpack("q")
        elif t == "l":
            n = r.i32()
            if abs(n) > 4096:
                raise self.bad("entero demasiado grande")
            v = 0
            for k in range(abs(n)):
                v |= r.u16() << (15 * k)
            v = -v if n < 0 else v
        elif t == "g":
            v = r.unpack("d")
        elif t == "y":
            v = complex(r.unpack("d"), r.unpack("d"))
        elif t == "f":
            v = float(r.take(r.u8()))
        elif t == "x":
            v = complex(float(r.take(r.u8())), float(r.take(r.u8())))
        elif t == "s":
            v = r.take(self.size())
        elif t in "tuaA":
            v = r.take(self.size()).decode("utf-8", "surrogatepass")
        elif t in "zZ":
            v = r.take(r.u8()).decode("latin-1")
        elif t in "()[<>":
            n = r.u8() if t == ")" else self.size()
            items = [self.item(d) for _ in range(n)]
            v = items if t == "[" else set(items) if t == "<" else frozenset(items) if t == ">" else tuple(items)
        elif t == "{":
            v = {}
            while True:
                k = self.obj(d)
                if k is _NULL:
                    break
                v[k] = self.item(d)
        elif t == "c":
            v = self.code(d)
        else:
            raise self.bad(f"tipo marshal desconocido 0x{b:02X}")
        if idx is not None:
            self.refs[idx] = v
        return v

    def item(self, depth):
        v = self.obj(depth)
        if v is _NULL:
            raise self.bad("objeto nulo inesperado")
        return v

    def code(self, d):
        c, r = Code(), self.r
        c.argcount, c.kwonlyargcount, c.nlocals, c.stacksize, c.flags = (r.i32() for _ in range(5))
        c.code, c.consts, c.names, c.varnames, c.freevars, c.cellvars, c.filename, c.name = (
            self.item(d) for _ in range(8))
        c.firstlineno = r.i32()
        c.lnotab = self.item(d)
        strs = (c.names, c.varnames, c.freevars, c.cellvars)
        if not (isinstance(c.code, bytes) and len(c.code) % 2 == 0 and isinstance(c.lnotab, bytes)
                and isinstance(c.consts, tuple) and isinstance(c.filename, str) and isinstance(c.name, str)
                and all(isinstance(t, tuple) and all(isinstance(s, str) for s in t) for t in strs)):
            raise self.bad("objeto código mal formado")
        return c


def load_pyc(data, what="pyc"):
    """Returns the code object of a 3.7 .pyc."""
    if len(data) < HEADER:
        raise S4Error("BAD_FORMAT", f"{what}: datos truncados", size=len(data))
    if data[:4] != MAGIC:
        if data[2:4] == b"\r\n":
            raise S4Error("UNSUPPORTED", f"{what}: pyc de otra versión de Python",
                          magic=struct.unpack("<H", data[:2])[0], expected=3394)
        raise S4Error("BAD_FORMAT", f"{what}: no es un pyc")
    m = _Marshal(data[HEADER:], what)
    try:
        c = m.obj()
    except S4Error:
        raise
    except (TypeError, ValueError, OverflowError, RecursionError, MemoryError, struct.error) as e:
        raise m.bad(f"marshal no válido ({type(e).__name__})") from None
    if not isinstance(c, Code):
        raise m.bad("el pyc no contiene código")
    return c


# ---------------------------------------------------------------- bytecode

def _lines(c):
    table, addr, line = [(0, c.firstlineno)], 0, c.firstlineno
    for inc, delta in zip(c.lnotab[::2], c.lnotab[1::2]):
        addr += inc
        line += delta - 256 if delta >= 128 else delta
        table.append((addr, line))
    return table


def _instructions(c, what):
    """Yields (offset, line, opcode, arg, resolved value)."""
    table, k, line, ext = _lines(c), 0, c.firstlineno, 0
    free = c.cellvars + c.freevars
    for off in range(0, len(c.code), 2):
        while k < len(table) and table[k][0] <= off:
            line = table[k][1]
            k += 1
        op, arg = c.code[off], c.code[off + 1] | ext
        ext = (arg << 8) & 0xFFFFFF00 if op == EXTENDED_ARG else 0
        if op < HAVE_ARGUMENT:
            yield off, line, op, None, None
            continue
        val = None
        try:
            if op == 100:
                val = c.consts[arg]
            elif op in _HASNAME:
                val = c.names[arg]
            elif op in _HASLOCAL:
                val = c.varnames[arg]
            elif op in _HASFREE:
                val = free[arg]
            elif op == 107:
                val = _CMP[arg]
            elif op in _JREL:
                val = off + 2 + arg
            elif 111 <= op <= 115 or op == 119:
                val = arg
        except IndexError:
            raise S4Error("BAD_FORMAT", f"{what}: argumento fuera de rango", offset=off, opcode=op) from None
        yield off, line, op, arg, val


def _show(v, budget=MAX_REPR):
    """Bounded repr (shared constants can expand without limit)."""
    if isinstance(v, Code):
        return f"<code {v.name}>"
    if isinstance(v, (str, bytes)):
        return repr(v[:budget]) + ("..." if len(v) > budget else "")
    if isinstance(v, (tuple, list, set, frozenset, dict)):
        out, left = [], budget
        for x in v:
            if left <= 0:
                out.append("...")
                break
            s = _show(x, left // 2)
            left -= len(s) + 2
            out.append(s)
        o, e = ("(", ")") if isinstance(v, tuple) else ("[", "]") if isinstance(v, list) else ("{", "}")
        return o + ", ".join(out) + e
    if isinstance(v, int) and v.bit_length() > 2000:
        return "<entero enorme>"
    return repr(v)


# ---------------------------------------------------------------- analysis

class _Sym:
    """Symbolic stack value: kind is const, name, func, call, class or ?."""

    def __init__(self, kind, value=None, args=(), kw=None):
        self.kind, self.value, self.args, self.kw = kind, value, list(args), kw or {}

    def text(self, depth=0):
        if depth > 6:
            return "..."
        if self.kind == "name":
            return self.value[:MAX_REPR]
        if self.kind == "const":
            return _show(self.value)
        if self.kind == "call":
            return f"{self.value.text(depth + 1)}()"
        return "?"


_UNK = _Sym("?")
_BINARY = {16, 17, 19, 20, 22, 23, 24, 25, 26, 27, 28, 29, 55, 56, 57, 59, 62, 63, 64, 65, 66, 67, 75, 76,
           77, 78, 79, 107}
_KEEP = {9, 10, 11, 12, 15, 68, 69, 87, 110, 113, 120, 121, 122, 144, 155}
_COLLECT = {102, 103, 104, 149, 150, 151, 152, 153, 157, 158}


def _scan(c, what, out):
    """Linear symbolic interpreter: extracts imports, functions, classes, injections and commands.

    Returns {id(child code): qualname} and the constants that are only names.
    """
    stack, quals, noise = [], {}, set()

    def pop(n=1):
        got = [stack.pop() if stack else _UNK for _ in range(n)]
        return got[::-1]

    def call(f, args, kw):
        if f.kind == "build_class" and len(args) >= 2 and args[0].kind == "func":
            name = args[0].value[1]
            out["classes"].append({"name": name, "line": args[0].value[0].firstlineno,
                                   "bases": [a.text() for a in args[2:]]})
            return _Sym("class", name)
        if len(args) == 1 and args[0].kind in ("func", "class") and not kw:
            if args[0].kind == "func":
                _decorator(f, args[0].value[1], out)
            return args[0]
        _direct(f, args, out)
        return _Sym("call", f, args, kw)

    for off, _, op, arg, val in _instructions(c, what):
        if op == 100:
            stack.append(_Sym("const", val))
        elif op in (101, 116, 124, 136, 148, 135):
            stack.append(_Sym("name", val))
        elif op in (106, 160):
            base = pop()[0]
            stack.append(_Sym("name", f"{base.text()}.{val}"[:MAX_REPR]))
        elif op == 71:
            stack.append(_Sym("build_class"))
        elif op == 132:
            qual = pop()[0]
            code = pop()[0]
            pop(bin(arg & 0x0F).count("1"))
            if code.kind == "const" and isinstance(code.value, Code) and qual.kind == "const":
                q = str(qual.value)
                quals[id(code.value)] = q
                noise.add(id(qual))
                noise.add(id(qual.value))
                stack.append(_Sym("func", (code.value, q)))
            else:
                stack.append(_UNK)
        elif op == 131:
            args = pop(arg if arg < 256 else 255)
            stack.append(call(pop()[0], args, {}))
        elif op == 161:
            args = pop(arg if arg < 256 else 255)
            stack.append(call(pop()[0], args, {}))
        elif op == 141:
            keys = pop()[0]
            args = pop(arg if arg < 256 else 255)
            keys = keys.value if keys.kind == "const" and isinstance(keys.value, tuple) else ()
            n = len(args) - len(keys)
            stack.append(call(pop()[0], args[:n], dict(zip((str(k) for k in keys), args[n:]))))
        elif op == 142:
            pop(1 + (arg & 1))
            pop()
            stack.append(_UNK)
        elif op == 108:
            level, fromlist = pop(2)
            names = fromlist.value if fromlist.kind == "const" and isinstance(fromlist.value, tuple) else None
            imp = {"module": val, "names": None if names is None else [str(x) for x in names],
                   "level": level.value if level.kind == "const" and isinstance(level.value, int) else 0}
            if imp not in out["imports"]:
                out["imports"].append(imp)
            stack.append(_Sym("name", val if names is not None else val.split(".")[0]))
        elif op == 109:
            stack.append(_Sym("name", val))
        elif op in (90, 97, 125, 137):
            if val == "__qualname__" and stack and stack[-1].kind == "const":
                noise.add(id(stack[-1].value))
            pop()
        elif op in _BINARY:
            pop(2)
            stack.append(_UNK)
        elif op in _COLLECT:
            pop(min(arg, 512))
            stack.append(_UNK)
        elif op == 105:
            pop(min(2 * arg, 512))
            stack.append(_UNK)
        elif op == 156:
            pop(min(arg + 1, 512))
            stack.append(_UNK)
        elif op in (1, 83, 84, 114, 115):
            pop()
        elif op not in _KEEP:
            stack.clear()
        del stack[:-512]
    return quals, noise


def _tail(sym):
    return sym.value.rsplit(".", 1)[-1] if sym.kind == "name" else ""


def _is_command(sym):
    return _tail(sym) == "Command"


def _decorator(f, handler, out):
    if f.kind != "call":
        return
    fn, args = f.value, f.args
    if _is_command(fn):
        names = [a.value for a in args if a.kind == "const" and isinstance(a.value, str)]
        if names:
            ct = f.kw.get("command_type")
            out["commands"].append({"name": names[0], "names": names,
                                    "command_type": None if ct is None else ct.text().rsplit(".", 1)[-1],
                                    "handler": handler})
    elif "inject" in _tail(fn).lower():
        _injection(fn, args + list(f.kw.values()), handler, out)


def _direct(f, args, out):
    """inject_to(Obj, 'name', function) without decorator syntax."""
    if "inject" in _tail(f).lower() and len(args) >= 2:
        funcs = [a for a in args if a.kind == "func"]
        # with two arguments and no function it is a decorator factory, not an injection
        if funcs or len(args) >= 3 and any(a.kind == "const" and isinstance(a.value, str) for a in args):
            handler = funcs[0].value[1] if funcs else args[-1].text()
            _injection(f, [a for a in args if a.kind != "func"], handler, out)


def _injection(fn, args, handler, out):
    target = name = None
    strs = [a.value for a in args if a.kind == "const" and isinstance(a.value, str)]
    objs = [a for a in args if a.kind in ("name", "call")]
    if objs:
        target = objs[0].text()
    if strs:
        name = strs[0]
    elif objs and objs[0].kind == "name" and "." in target:
        target, name = target.rsplit(".", 1)
    out["injections"].append({"decorator": fn.text(), "target": target, "function": name, "handler": handler})


def _args(c):
    n = c.argcount + c.kwonlyargcount
    names = list(c.varnames[:n])
    for flag, star in ((4, "*"), (8, "**")):
        if c.flags & flag and n < len(c.varnames):
            names.append(star + c.varnames[n])
            n += 1
    return names


def _walk(root, what):
    """Walks the code objects: (qualname, code, analysis data, noise ids)."""
    out = {"imports": [], "classes": [], "injections": [], "commands": []}
    todo, seen, found = [("<module>", root)], set(), []
    while todo:
        qual, c = todo.pop()
        if id(c) in seen:
            continue
        seen.add(id(c))
        quals, noise = _scan(c, what, out)
        found.append((qual, c, noise))
        prefix = "" if qual == "<module>" else qual + "."
        kids = [(quals.get(id(k), prefix + k.name), k) for k in c.consts if isinstance(k, Code)]
        todo.extend(reversed(kids))
    return found, out


def _strings_of(c, noise):
    todo, seen = list(reversed(c.consts)), set()
    while todo:
        v = todo.pop()
        if isinstance(v, str):
            if id(v) not in noise:
                yield v
        elif isinstance(v, (tuple, frozenset)) and id(v) not in seen:
            seen.add(id(v))
            todo.extend(sorted(v, key=repr) if isinstance(v, frozenset) and len(v) < 1000
                        else reversed(list(v)))


def _analyze(data, what):
    found, out = _walk(load_pyc(data, what), what)
    functions = [{"name": q, "args": _args(c), "line": c.firstlineno} for q, c, _ in found
                 if not c.name.startswith("<") and "__qualname__" not in c.names]  # leave out class bodies
    return {"source": found[0][1].filename, "imports": out["imports"], "functions": functions,
            "classes": out["classes"], "injections": out["injections"], "commands": out["commands"]}


# ---------------------------------------------------------------- .py sources

def _parse_source(data, what):
    try:
        return definition_lines(data, ast.parse(data))
    except (SyntaxError, ValueError, RecursionError, MemoryError) as e:
        raise S4Error("BAD_FORMAT", f"{what}: fuente no analizable", error=str(e)[:MAX_REPR]) from None


def _dotted(node):
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        return _Sym("name", ".".join([node.id] + parts[::-1]))
    literal, value = constant(node)
    if literal and not parts:
        return _Sym("const", value)
    return _UNK


def _analyze_source(data, path):
    out = {"imports": [], "classes": [], "injections": [], "commands": []}
    functions = []
    todo = [(n, "") for n in reversed(_parse_source(data, path).body)]
    while todo:
        n, prefix = todo.pop()
        if isinstance(n, ast.Import):
            out["imports"] += [{"module": a.name, "names": None, "level": 0} for a in n.names]
        elif isinstance(n, ast.ImportFrom):
            out["imports"].append({"module": n.module or "", "names": [a.name for a in n.names], "level": n.level})
        elif isinstance(n, ast.ClassDef):
            out["classes"].append({"name": prefix + n.name, "line": n.lineno,
                                   "bases": [_dotted(b).text() for b in n.bases]})
            prefix += n.name + "."
        elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            qual = prefix + n.name
            a = n.args
            functions.append({"name": qual, "line": n.lineno,
                              "args": [x.arg for x in getattr(a, "posonlyargs", []) + a.args + a.kwonlyargs]})
            for d in n.decorator_list:
                if isinstance(d, ast.Call):
                    _decorator(_Sym("call", _dotted(d.func), [_dotted(x) for x in d.args],
                                    {k.arg: _dotted(k.value) for k in d.keywords}), qual, out)
            prefix = qual + ".<locals>."
        todo.extend((k, prefix) for k in reversed(list(ast.iter_child_nodes(n))) if isinstance(k, ast.stmt))
    return {"source": path, "functions": functions, **out}


# ---------------------------------------------------------------- file

class _Archive:
    def __init__(self, path):
        self.path = os.fspath(path)
        if not os.path.isfile(self.path):
            raise S4Error("FILE_NOT_FOUND", f"no existe: {self.path}", path=self.path)
        if os.path.getsize(self.path) > MAX_ARCHIVE:
            raise S4Error("UNSUPPORTED", "archivo demasiado grande", path=self.path, max=MAX_ARCHIVE)
        try:
            self.zip = zipfile.ZipFile(self.path)
        except (zipfile.BadZipFile, ValueError, NotImplementedError, struct.error) as e:
            raise S4Error("BAD_FORMAT", "no es un zip válido", path=self.path, error=str(e)) from None
        except OSError as e:
            raise S4Error("IO", str(e), path=self.path) from None
        self.members = [i for i in self.zip.infolist() if not i.is_dir()]
        if len(self.members) > MAX_MEMBERS:
            raise S4Error("BAD_FORMAT", "demasiados miembros en el zip", count=len(self.members))
        self.total = 0
        # module name -> {"pyc": info, "py": info}
        self.modules, self.other = {}, []
        for i in self.members:
            stem, ext = os.path.splitext(i.filename)
            ext = ext.lower()[1:]
            if ext in ("py", "pyc"):
                stem = stem.replace("\\", "/")
                if "__pycache__/" in stem:
                    stem = re.sub(r"__pycache__/|\.cpython-\d+(\.opt-\d)?$", "", stem)
                self.modules.setdefault(stem.replace("/", "."), {})[ext] = i
            else:
                self.other.append(i)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.zip.close()

    def read(self, info):
        if info.file_size > MAX_MEMBER:
            raise S4Error("BAD_FORMAT", "miembro demasiado grande", member=info.filename, max=MAX_MEMBER)
        try:
            with self.zip.open(info) as f:
                data = f.read(MAX_MEMBER + 1)
        except (zipfile.BadZipFile, zlib.error, EOFError, RuntimeError, NotImplementedError,
                ValueError, OSError, struct.error) as e:
            raise S4Error("BAD_FORMAT", "miembro dañado", member=info.filename, error=str(e)) from None
        self.total += len(data)
        if len(data) > MAX_MEMBER or self.total > MAX_TOTAL:
            raise S4Error("BAD_FORMAT", "el contenido descomprimido excede el límite", member=info.filename)
        return data

    def find(self, module):
        name = module.replace("\\", "/")
        if name.lower().endswith((".py", ".pyc")):
            name = name.rsplit(".", 1)[0]
        name = name.replace("/", ".")
        for n in (name, name + ".__init__"):
            if n in self.modules:
                return n
        raise S4Error("ITEM_NOT_FOUND", f"módulo no encontrado: {module}", available=sorted(self.modules)[:200])


def inspect(path):
    """Summary of modules (imports, functions, classes, injections, commands) and other members."""
    with _Archive(path) as a:
        modules = []
        for name, m in sorted(a.modules.items()):
            info = m.get("pyc") or m["py"]
            d = {"module": name, "path": info.filename, "size": info.file_size,
                 "compiled": "pyc" in m, "source_path": m["py"].filename if "py" in m else None}
            try:
                data = a.read(info)
                d.update(_analyze(data, info.filename) if "pyc" in m else _analyze_source(data, info.filename))
            except S4Error as e:
                d["error"] = e.as_dict()
            modules.append(d)
        return {"path": a.path, "modules": modules,
                "other": [{"path": i.filename, "size": i.file_size} for i in a.other]}


def strings(path, module=None):
    """Text constants: [{module, function, value}]."""
    with _Archive(path) as a:
        out = []
        for name in [a.find(module)] if module else sorted(a.modules):
            m = a.modules[name]
            info = m.get("pyc") or m["py"]
            data = a.read(info)
            if "pyc" in m:
                for qual, c, noise in _walk(load_pyc(data, info.filename), info.filename)[0]:
                    out += [{"module": name, "function": qual, "value": s} for s in _strings_of(c, noise)]
            else:
                out += [{"module": name, "function": None, "value": v}
                        for _, v in map(constant, ast.walk(_parse_source(data, info.filename)))
                        if isinstance(v, str)]
            if len(out) > MAX_OBJECTS:
                raise S4Error("BAD_FORMAT", "demasiadas cadenas")
        return out


def disasm(path, module, function=None):
    """Instructions: [{function, offset, line, opname, arg, argval}]."""
    with _Archive(path) as a:
        name = a.find(module)
        if "pyc" not in a.modules[name]:
            raise S4Error("UNSUPPORTED", f"el módulo {name} no tiene bytecode, solo fuente")
        info = a.modules[name]["pyc"]
        found = _walk(load_pyc(a.read(info), info.filename), info.filename)[0]
    if function:
        sel = [f for f in found if f[0] == function]
        sel = sel or [f for f in found if f[0].replace(".<locals>", "") == function]
        if not sel:
            raise S4Error("ITEM_NOT_FOUND", f"función no encontrada: {function}",
                          available=[q for q, _, _ in found][:200])
        found = sel
    out = []
    for qual, c, _ in found:
        for off, line, op, arg, val in _instructions(c, info.filename):
            shown = None if val is None and op != 100 else val if isinstance(val, str) and op != 100 else _show(val)
            out.append({"function": qual, "offset": off, "line": line, "opname": OPNAMES.get(op, f"<{op}>"),
                        "arg": arg, "argval": shown})
        if len(out) > MAX_OBJECTS:
            raise S4Error("BAD_FORMAT", "demasiadas instrucciones")
    return out


# ---------------------------------------------------------------- external Python 3.7

# The code that runs under 3.7 uses the minimum: its stdlib may be incomplete.
_COMPILE_HELPER = """
import sys, json, py_compile, importlib.util
with open(sys.argv[1], encoding='utf-8') as f:
    job = json.load(f)
res = {'magic': list(importlib.util.MAGIC_NUMBER), 'errors': []}
for src, cfile, dfile in job['files']:
    try:
        py_compile.compile(src, cfile=cfile, dfile=dfile, doraise=True, optimize=2)
    except py_compile.PyCompileError as e:
        v = e.exc_value
        res['errors'].append({'file': dfile, 'line': getattr(v, 'lineno', None),
                              'column': getattr(v, 'offset', None),
                              'error': '%s: %s' % (e.exc_type_name, getattr(v, 'msg', v))})
    except Exception as e:
        res['errors'].append({'file': dfile, 'line': None, 'error': '%s: %s' % (type(e).__name__, e)})
with open(job['result'], 'w', encoding='utf-8') as f:
    json.dump(res, f)
"""

_DECOMPILE_HELPER = """
import sys, json, io
with open(sys.argv[1], encoding='utf-8') as f:
    job = json.load(f)
out = open(job['result'], 'a', encoding='utf-8')
def say(**kw):
    out.write(json.dumps(kw) + '\\n')
    out.flush()
sys.path.append(job['unpyc3'])
try:
    import unpyc3
except BaseException as e:
    say(fatal='%s: %s' % (type(e).__name__, e))
    sys.exit(3)

# Una función que no se puede descompilar no estropea el módulo: queda su firma con una marca.
failed = []
display = unpyc3.DefStatement.display_undecorated
def tolerant(self, indent):
    n = len(indent.lines)
    try:
        display(self, indent)
    except Exception:
        del indent.lines[n:]
        code = self.code.code_obj
        count = code.co_argcount + code.co_kwonlyargcount
        names = list(code.co_varnames[:count])
        if code.co_kwonlyargcount and not code.co_flags & 4:
            names.insert(code.co_argcount, '*')
        if code.co_flags & 4:
            names.insert(code.co_argcount, '*' + code.co_varnames[count])
        if code.co_flags & 8:
            names.append('**' + code.co_varnames[count + bool(code.co_flags & 4)])
        indent.write('{}', 'def %s(%s):' % (code.co_name, ', '.join(names)))
        (indent + 1).write('{}', job['mark'])
        failed.append(code.co_name)
unpyc3.DefStatement.display_undecorated = tolerant
# `x: int` a nivel de clase o módulo: unpyc3 no la conoce y no tiene efecto por sí misma
if not hasattr(unpyc3.SuiteDecompiler, 'SETUP_ANNOTATIONS'):
    unpyc3.SuiteDecompiler.SETUP_ANNOTATIONS = lambda self, addr: None

say(ready=True)
for i, pyc, target in job['files']:
    say(start=i)
    del failed[:]
    try:
        r = unpyc3.decompile(pyc)
        text = ''.join(str(st) + '\\n' for st in r.statements)
        with io.open(target, 'w', encoding='utf-8', errors='backslashreplace') as f:
            f.write(text)
        say(done=i, failed=failed)
    except BaseException as e:
        say(done=i, error=('%s: %s' % (type(e).__name__, e))[:500])
"""


# Body left in the functions that `unpyc3` cannot decompile.
UNDECOMPILED = "raise NotImplementedError('s4aimod-cli: función no descompilada, usa script disasm')"


def _require(path, what):
    if not path or not os.path.isfile(path):
        raise S4Error("TOOL_MISSING", f"no se encuentra {what}: {path}", path=str(path))
    return os.path.abspath(path)


def _run37(python37, helper, job, stdlib, work, timeout):
    """Runs a helper script with Python 3.7; returns (code, stderr) or (None, ...) if it times out."""
    script, jobfile = os.path.join(work, "helper.py"), os.path.join(work, "job.json")
    with open(script, "w", encoding="utf-8") as f:
        f.write(helper)
    with open(jobfile, "w", encoding="utf-8") as f:
        json.dump(job, f)
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("PYTHON")}
    env.update(PYTHONDONTWRITEBYTECODE="1", PYTHONHASHSEED="0")
    if stdlib:
        home = os.path.join(work, "home")
        os.makedirs(home, exist_ok=True)
        env.update(PYTHONPATH=os.fspath(stdlib), PYTHONHOME=home)
    try:
        p = subprocess.run([python37, "-S", "-B", "-X", "utf8", script, jobfile], env=env, cwd=work,
                           capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return None, "tiempo de espera agotado"
    except OSError as e:
        raise S4Error("TOOL_FAILED", f"no se pudo ejecutar Python 3.7: {e}", path=python37) from None
    return p.returncode, p.stderr.decode("utf-8", "replace")[-2000:]


def _write_atomic(path, write):
    folder = os.path.dirname(os.path.abspath(path))
    tmp = None
    try:
        os.makedirs(folder, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=folder, suffix=".tmp")
        with os.fdopen(fd, "wb") as f:
            write(f)
        os.replace(tmp, path)
    except OSError as e:
        raise S4Error("IO", f"no se pudo escribir {path}: {e}", path=str(path)) from None
    finally:
        if tmp and os.path.exists(tmp):
            os.remove(tmp)


def compile_dir(src, out, python37, stdlib=None, include_sources=False):
    """Compiles the sources of `src` (optimize=2) and packs them uncompressed into `out`."""
    src, out = os.path.abspath(src), os.path.abspath(out)
    if not os.path.isdir(src):
        raise S4Error("FILE_NOT_FOUND", f"no existe la carpeta: {src}", path=src)
    python37 = _require(python37, "Python 3.7")
    sources, skipped = [], []
    for root, dirs, files in os.walk(src):
        dirs[:] = [d for d in dirs if d != "__pycache__" and not d.startswith(".")]
        for f in files:
            full = os.path.join(root, f)
            rel = os.path.relpath(full, src).replace(os.sep, "/")
            if f.lower().endswith(".py"):
                sources.append((rel, full))
            elif os.path.normcase(full) != os.path.normcase(out):
                skipped.append(rel)
    if not sources:
        raise S4Error("ITEM_NOT_FOUND", "no hay ficheros .py que compilar", path=src)
    sources.sort()
    # zipimport compares this date with that of the source inside the zip
    mtime = struct.pack("<I", int(time.mktime(ZIP_DATE + (0, 0, -1))) & 0xFFFFFFFF)
    entries = []
    with tempfile.TemporaryDirectory(prefix="s4aimod_") as work:
        result = os.path.join(work, "result.json")
        job = {"result": result,
               "files": [(full, os.path.join(work, f"{n}.pyc"), rel) for n, (rel, full) in enumerate(sources)]}
        code, err = _run37(python37, _COMPILE_HELPER, job, stdlib, work, 120 + len(sources))
        try:
            with open(result, encoding="utf-8") as f:
                res = json.load(f)
        except (OSError, ValueError):
            raise S4Error("TOOL_FAILED", "Python 3.7 no pudo compilar", exit_code=code, stderr=err) from None
        if bytes(res["magic"]) != MAGIC:
            raise S4Error("TOOL_FAILED", "el intérprete no es Python 3.7 (magic distinto de 3394)",
                          magic=int.from_bytes(bytes(res["magic"][:2]), "little"), path=python37)
        if res["errors"]:
            first = res["errors"][0]
            raise S4Error("TOOL_FAILED", f"error de compilación en {first['file']}, línea {first['line']}: "
                          f"{first['error']}", **first, errors=res["errors"])
        for n, (rel, full) in enumerate(sources):
            try:
                with open(os.path.join(work, f"{n}.pyc"), "rb") as f:
                    data = f.read()
                if data[:4] != MAGIC:
                    raise S4Error("TOOL_FAILED", "pyc con magic inesperado", file=rel)
                entries.append((rel[:-3] + ".pyc", data[:8] + mtime + data[12:]))
                if include_sources:
                    with open(full, "rb") as f:
                        entries.append((rel, f.read()))
            except OSError as e:
                raise S4Error("IO", str(e), file=rel) from None
    entries.sort()

    def write(f):
        with zipfile.ZipFile(f, "w", zipfile.ZIP_STORED) as z:
            for name, data in entries:
                info = zipfile.ZipInfo(name, ZIP_DATE)
                info.external_attr = 0o644 << 16
                z.writestr(info, data)

    _write_atomic(out, write)
    return {"out": out, "modules": len(sources), "members": [n for n, _ in entries],
            "skipped": sorted(skipped), "size": os.path.getsize(out)}


_RESERVED = re.compile(r"^(con|prn|aux|nul|com\d|lpt\d)(\..*)?$", re.I)


def _safe_target(out_dir, module_path):
    """.py path inside out_dir for a zip member, or BAD_FORMAT."""
    parts = module_path.replace("\\", "/").split("/")
    for p in parts:
        if (p in ("", ".", "..") or p != p.rstrip(". ") or _RESERVED.match(p)
                or any(c in '<>:"|?*' or ord(c) < 32 for c in p)):
            raise S4Error("BAD_FORMAT", "nombre de miembro peligroso", member=module_path)
    parts[-1] = os.path.splitext(parts[-1])[0] + ".py"
    target = os.path.join(out_dir, *parts)
    real = realpath(out_dir)
    try:
        inside = os.path.commonpath([real, realpath(target)]) == real
    except ValueError:
        inside = False
    if not inside:
        raise S4Error("BAD_FORMAT", "el miembro escapa de la carpeta de salida", member=module_path)
    return target


def decompile(path, out_dir, python37, unpyc3, stdlib=None, modules=None):
    """One .py per module in `out_dir`; failures are noted per module."""
    python37 = _require(python37, "Python 3.7")
    if unpyc3 and os.path.isdir(unpyc3):
        unpyc3 = os.path.join(unpyc3, "unpyc3.py")
    unpyc3 = _require(unpyc3, "unpyc3")
    out_dir = os.path.abspath(out_dir)
    results, pending, used = [], [], set()
    with _Archive(path) as a, tempfile.TemporaryDirectory(prefix="s4aimod_") as work:
        names = list(dict.fromkeys(a.find(m) for m in modules)) if modules else sorted(a.modules)
        for name in names:
            m = a.modules[name]
            info = m.get("pyc") or m["py"]
            r = {"module": name, "path": info.filename, "output": None, "ok": False,
                 "has_source": "py" in m, "from_source": "pyc" not in m}
            results.append(r)
            try:
                target = _safe_target(out_dir, info.filename)
                if target.lower() in used:
                    raise S4Error("BAD_FORMAT", "dos módulos producen el mismo fichero", member=info.filename)
                used.add(target.lower())
                data = a.read(info)
                if "pyc" not in m:  # without bytecode: the source is copied
                    _write_atomic(target, lambda f: f.write(data))
                    r.update(ok=True, output=target)
                    continue
                load_pyc(data, info.filename)  # nothing unvalidated reaches the external interpreter
                i = len(results) - 1
                pyc = os.path.join(work, f"{i}.pyc")
                with open(pyc, "wb") as f:
                    f.write(MAGIC + bytes(12) + data[HEADER:])
                pending.append((i, pyc, os.path.join(work, f"{i}.txt"), target))
            except S4Error as e:
                r["error"] = e.as_dict()
        _decompile_pending(pending, results, python37, unpyc3, stdlib, work)
        for i, _, text_path, target in pending:
            r = results[i]
            if "error" in r:
                continue
            try:
                with open(text_path, "rb") as f:
                    text = f.read()
                _write_atomic(target, lambda f: f.write(text))
                r.update(ok=True, output=target)
                _parse_source(text, r["path"])
                r["valid_syntax"] = True
            except S4Error as e:
                if r["ok"]:
                    r["valid_syntax"] = False
                else:
                    r["error"] = e.as_dict()
    ok = sum(r["ok"] for r in results)
    return {"out": out_dir, "modules": results, "ok_count": ok, "failed_count": len(results) - ok}


def _decompile_pending(pending, results, python37, unpyc3, stdlib, work):
    """Launches the helper; if it hangs or dies, blames the current module and goes on."""
    todo = list(pending)
    round_ = 0
    while todo:
        round_ += 1
        log = os.path.join(work, f"log{round_}.jsonl")
        job = {"result": log, "unpyc3": os.path.dirname(unpyc3), "mark": UNDECOMPILED,
               "files": [t[:3] for t in todo]}
        code, err = _run37(python37, _DECOMPILE_HELPER, job, stdlib, work, min(60 + 5 * len(todo), 600))
        lines = []
        try:
            with open(log, encoding="utf-8") as f:
                for line in f:
                    lines.append(json.loads(line))
        except (OSError, ValueError):
            pass
        fatal = next((x["fatal"] for x in lines if "fatal" in x), None)
        if fatal or not any("ready" in x for x in lines):
            raise S4Error("TOOL_FAILED", "Python 3.7 no pudo cargar unpyc3", exit_code=code,
                          stderr=fatal or err)
        done, current = set(), None
        for x in lines:
            if "start" in x:
                current = x["start"]
            elif "done" in x:
                done.add(x["done"])
                current = None
                if x.get("failed"):
                    results[x["done"]]["failed_functions"] = x["failed"]
                if "error" in x:
                    results[x["done"]]["error"] = S4Error("TOOL_FAILED", x["error"]).as_dict()
        if current is not None:
            results[current]["error"] = S4Error("TOOL_FAILED", "el decompilador murió o se colgó",
                                                exit_code=code, stderr=err).as_dict()
            done.add(current)
        rest = [t for t in todo if t[0] not in done]
        if len(rest) == len(todo):
            raise S4Error("TOOL_FAILED", "el decompilador no avanza", exit_code=code, stderr=err)
        todo = rest


# ---------------------------------------------------------------- template

_TEMPLATE = '''"""@NAME@ por @CREATOR@."""

import functools
import inspect

import sims4.commands


def inject(target_object, target_function_name, new_function):
    """Sustituye target_object.<nombre>; new_function recibe la original como primer argumento.

    En métodos, métodos de clase y propiedades le siguen self/cls, así que la
    original se llama siempre como original(*args).
    """
    raw = inspect.getattr_static(target_object, target_function_name)
    if isinstance(raw, property):
        original = raw.fget
    elif isinstance(raw, classmethod):
        original = raw.__func__
    else:
        original = getattr(target_object, target_function_name)

    @functools.wraps(original)
    def wrapper(*args, **kwargs):
        return new_function(original, *args, **kwargs)

    if isinstance(raw, property):
        replacement = property(wrapper, raw.fset, raw.fdel)
    elif isinstance(raw, classmethod):
        replacement = classmethod(wrapper)
    elif isinstance(raw, staticmethod):
        replacement = staticmethod(wrapper)
    else:
        replacement = wrapper
    setattr(target_object, target_function_name, replacement)


def inject_to(target_object, target_function_name):
    """Versión decorador de inject."""
    def decorator(new_function):
        inject(target_object, target_function_name, new_function)
        return new_function
    return decorator


# Ejemplo de inyección:
# from sims.sim_info import SimInfo
#
# @inject_to(SimInfo, 'load_sim_info')
# def _on_load_sim_info(original, self, *args, **kwargs):
#     return original(self, *args, **kwargs)


@sims4.commands.Command(@COMMAND@, command_type=sims4.commands.CommandType.Live)
def _hello_command(_connection=None):
    output = sims4.commands.CheatOutput(_connection)
    output(@MESSAGE@)
'''


def template(name, creator):
    """Starter script with inject/inject_to and an example cheat."""
    def clean(s, what):
        s = re.sub(r"[^\w .-]", "", str(s)).strip()
        if not re.search(r"\w", s):
            raise S4Error("BAD_VALUE", f"{what} no válido")
        return s

    name, creator = clean(name, "nombre"), clean(creator, "creador")
    command = ".".join(re.sub(r"\W+", "_", x).strip("_").lower() for x in (creator, name))
    values = {"NAME": name, "CREATOR": creator, "COMMAND": repr(command),
              "MESSAGE": repr(f"{name} de {creator} cargado")}
    return re.sub(r"@([A-Z]+)@", lambda m: values[m.group(1)], _TEMPLATE)
