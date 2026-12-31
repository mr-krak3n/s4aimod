"""Reading by name of the game's or a mod's scripts: who defines or uses something and its code."""

import ast
import os
import tempfile

from ..core.errors import S4Error
from . import scripts

STORE_NAME, IMPORT_NAME, IMPORT_FROM = 90, 108, 109


# ---------------------------------------------------------------- find

def _codes(root):
    """(full name, code, whether it is a class body) of a module, without interpreting the bytecode."""
    todo, seen = [("", root, False)], set()
    while todo:
        qual, c, is_class = todo.pop()
        if id(c) in seen:
            continue
        seen.add(id(c))
        yield qual, c, is_class
        prefix = qual + ("." if is_class else ".<locals>.") if qual else ""
        todo.extend((prefix + k.name, k, "__qualname__" in k.names)
                    for k in reversed(c.consts) if isinstance(k, scripts.Code))


def find(paths, word, partial=False):
    """{defined: [{module, name, kind, args}], used: [{module, in: [functions]}]}."""
    if not word:
        raise S4Error("BAD_VALUE", "indica un nombre")
    raw = word.encode("utf-8")
    match = (lambda s: word in s) if partial else (lambda s: s == word)
    defined, used, seen = [], [], set()
    for path in paths:
        with scripts._Archive(path) as a:
            for module, m in sorted(a.modules.items()):
                if "pyc" not in m or module in seen:
                    continue
                seen.add(module)
                data = a.read(m["pyc"])
                if raw not in data:
                    continue
                places = []
                for qual, c, is_class in _codes(scripts.load_pyc(data, m["pyc"].filename)):
                    own = set()
                    if qual and not c.name.startswith("<") and match(c.name):
                        defined.append({"module": module, "name": qual, "kind": "class" if is_class else "def",
                                        "args": None if is_class else scripts._args(c)})
                    own.update(k.name for k in c.consts if isinstance(k, scripts.Code))
                    if is_class or not qual:
                        last = None
                        for _, _, op, _, val in scripts._instructions(c, module):
                            # storing what has just been imported is not defining it
                            imported, last = last in (IMPORT_NAME, IMPORT_FROM), op
                            if op == STORE_NAME and not imported and val not in own and match(val):
                                own.add(val)
                                if not val.startswith("__"):
                                    defined.append({"module": module, "name": f"{qual}.{val}" if qual else val,
                                                    "kind": "var", "args": None})
                    names = set(c.names).union(scripts._strings_of(c, ()))
                    if any(match(n) for n in names - own):
                        places.append(qual or "<module>")
                if places:
                    used.append({"module": module, "in": places})
    defined.sort(key=lambda d: ("class", "def", "var").index(d["kind"]))
    return {"defined": defined, "used": used}


# ---------------------------------------------------------------- show

def _start(node):
    line = min([node.lineno] + [d.lineno for d in getattr(node, "decorator_list", [])])
    if isinstance(node, ast.Expr):          # 3.7 gives the last line of a multi-line text
        text = getattr(node.value, "s", None)
        if isinstance(text, (str, bytes)):
            line -= text.count("\n" if isinstance(text, str) else b"\n") if node.col_offset < 0 else 0
    return line


def _blocks(body, end, prefix=""):
    """(full name, node, first line, last line) of definitions and assignments."""
    for k, n in enumerate(body):
        first = _start(n)
        last = _start(body[k + 1]) - 1 if k + 1 < len(body) else end
        if isinstance(n, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            yield prefix + n.name, n, first, last
            yield from _blocks(n.body, last, prefix + n.name + ".")
            continue
        targets = n.targets if isinstance(n, ast.Assign) else [n.target] if isinstance(n, ast.AnnAssign) else []
        for t in targets:
            if isinstance(t, ast.Name):
                yield prefix + t.id, n, first, last
        parts = [getattr(n, f, None) for f in ("body", "orelse", "finalbody")]
        parts += [h.body for h in getattr(n, "handlers", [])]
        parts = sorted((p for p in parts if isinstance(p, list) and p and isinstance(p[0], ast.stmt)),
                       key=lambda p: _start(p[0]))
        for j, p in enumerate(parts):
            yield from _blocks(p, _start(parts[j + 1][0]) - 1 if j + 1 < len(parts) else last, prefix)


def _indent(line):
    return len(line) - len(line.lstrip())


def _head(lines, node, first):
    """Decorators and signature of a definition."""
    out = lines[first - 1:max(node.lineno, _start(node.body[0]) - 1)]
    margin = _indent(out[0])
    return [x[margin:] for x in out if x.strip()]


def _slice(lines, first, last):
    out = lines[first - 1:last]
    margin = _indent(out[0])
    # what remains at the end with less indentation belongs to the outer block (an `else:`, for example)
    while len(out) > 1 and (not out[-1].strip() or _indent(out[-1]) <= margin and out[-1].strip()[0] not in ")]}"):
        out.pop()
    return [x[margin:] if not x[:margin].strip() else x for x in out]


def _outline(lines, body, end, level=0):
    """Signatures, decorators and attributes, without the code of the functions."""
    out, pad = [], "    " * level
    for name, n, first, last in _blocks(body, end):
        if "." in name:
            continue
        if isinstance(n, (ast.Assign, ast.AnnAssign)):
            text = _slice(lines, first, last)
            line = text[0] if len(text) == 1 and len(text[0]) <= 100 else f"{name} = …"
            out.append(pad + line)
            continue
        out += [pad + x for x in _head(lines, n, first)]
        if isinstance(n, ast.ClassDef):
            out += _outline(lines, n.body, last, level + 1)
    return out


def _from_source(text, symbol, full):
    """(text, form) of a symbol, or None if it is not there."""
    tree = scripts._parse_source(text.encode("utf-8"), "fuente")
    lines = text.split("\n")
    if not symbol:
        return (text.strip("\n"), "source") if full else ("\n".join(_outline(lines, tree.body, len(lines))), "outline")
    hits = [b for b in _blocks(tree.body, len(lines)) if b[0] == symbol]
    if not hits:
        return None
    out, form = [], "source"
    for _, n, first, last in hits:          # several: a property and its setter
        if isinstance(n, ast.ClassDef) and not full:
            form = "outline"
            out += _head(lines, n, first) + _outline(lines, n.body, last, 1)
        else:
            out += _slice(lines, first, last)
    return "\n".join(out), form


def _bytecode(path, module, symbol):
    """The same without decompiling: instructions of a function or signatures of a class or module."""
    with scripts._Archive(path) as a:
        info = a.modules[module]["pyc"]
        found = scripts._analyze(a.read(info), info.filename)
    if symbol and any(f["name"].replace(".<locals>", "") == symbol for f in found["functions"]):
        rows = scripts.disasm(path, module, symbol)
        return "\n".join(f"{r['offset']} {r['opname']}" + ("" if r["argval"] is None else f" {r['argval']}")
                         for r in rows), "disasm"
    pre = symbol + "." if symbol else ""
    classes = [c for c in found["classes"] if not symbol or c["name"] == symbol or c["name"].startswith(pre)]
    if symbol and not classes:
        return None
    out = [(c["line"], f"class {c['name']}({', '.join(c['bases'])})") for c in classes]
    out += [(f["line"], f"def {f['name']}({', '.join(f['args'])})") for f in found["functions"]
            if f["name"].startswith(pre) and "<locals>" not in f["name"]]
    return "\n".join(t for _, t in sorted(out)), "outline"


def _locate(paths, target):
    """(file, module, symbol): the module is the longest prefix that exists."""
    parts = target.split(".")
    best = None
    for path in paths:
        with scripts._Archive(path) as a:
            for n in range(len(parts), 0, -1):
                name = ".".join(parts[:n])
                name = name if name in a.modules else name + ".__init__"
                if name in a.modules:
                    if best is None or n > best[0]:
                        best = n, path, name
                    break
    if best is None:
        raise S4Error("ITEM_NOT_FOUND", f"ningún módulo coincide con: {target}",
                      hint=f"busca dónde está con `s4aimod-cli script find {parts[0]}`")
    return best[1], best[2], ".".join(parts[best[0]:])


def _cache_dir(cache, path):
    st = os.stat(path)          # changes when the game is updated
    stem = os.path.splitext(os.path.basename(path))[0]
    return os.path.join(cache, f"{stem}-{st.st_size}-{int(st.st_mtime)}")


def _sources(path, modules, tools, cache):
    """{module: source or None if it cannot be decompiled}."""
    with tempfile.TemporaryDirectory(prefix="s4aimod_") as tmp:
        folder = _cache_dir(cache, path) if cache else tmp
        out = {}
        for m in modules:
            out[m] = _read(os.path.join(folder, *m.split(".")) + ".py")
        todo = [m for m in modules if out[m] is None]
        if todo and tools:
            try:
                res = scripts.decompile(path, folder, tools["python37"], tools["unpyc3"], stdlib=tools["stdlib"],
                                        modules=todo)
            except S4Error as e:
                if e.code != "TOOL_FAILED":
                    raise
                res = {"modules": []}
            for r in res["modules"]:
                if r["ok"]:
                    out[r["module"]] = _read(r["output"])
        return out


def _read(path):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except FileNotFoundError:
        return None


def source(paths, module, tools, cache=None):
    """Source of a module, or None if it is not there or cannot be decompiled."""
    for path in paths:
        with scripts._Archive(path) as a:
            name = next((n for n in (module, module + ".__init__") if n in a.modules), None)
        if name:
            return _sources(path, [name], tools, cache)[name]
    return None


def show(paths, targets, tools, cache=None, full=False):
    """([{target, form, text}], [errors]). `form`: source, outline or disasm."""
    items, errors, places, groups = [], [], [], {}
    for t in dict.fromkeys(targets):
        try:
            place = _locate(paths, t)
        except S4Error as e:
            errors.append(e)
            continue
        places.append(place)
        groups.setdefault(place[0], []).append(place[1])
    sources = {p: _sources(p, list(dict.fromkeys(ms)), tools, cache) for p, ms in groups.items()}
    for path, module, symbol in places:
        text, got = sources[path][module], None
        if text is not None:
            try:
                got = _from_source(text, symbol, full)
            except S4Error:         # the decompiled code is not valid
                text = None
        if text is None or got and got[1] == "source" and symbol and scripts.UNDECOMPILED in got[0] and not full:
            got = _bytecode(path, module, symbol)
        name = f"{module}.{symbol}" if symbol else module
        if got is None:
            errors.append(S4Error("ITEM_NOT_FOUND", f"{module} no define {symbol}; puede ser heredado",
                                  hint=f"s4aimod-cli script show {module} | s4aimod-cli script find {symbol.split('.')[-1]}"))
            continue
        items.append({"target": name, "form": got[1], "text": got[0]})
    return items, errors
