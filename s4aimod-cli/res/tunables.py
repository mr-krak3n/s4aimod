"""The options a tuning class accepts, read from the decompiled source of the class and of its bases."""

import ast

from ..core.errors import S4Error
from . import scripts

DICTS = ("INSTANCE_TUNABLES", "FACTORY_TUNABLES")
REMOVE = "REMOVE_INSTANCE_TUNABLES"
QUIET = ("description", "tuning_group", "export_modes", "tuning_filter", "display_name", "tuning_name")


def _literal(node):
    try:
        return ast.literal_eval(node)
    except ValueError:
        return None


def expression(node, quiet=QUIET):
    """Code of an expression in one line, without the keywords that only matter to the game's tuning editor."""
    def again(n):
        return expression(n, quiet)

    kind = type(node).__name__
    if kind == "Name":
        return node.id
    if kind == "Attribute":
        return f"{again(node.value)}.{node.attr}"
    if kind == "Call":
        args = [again(a) for a in node.args]
        args += [f"{k.arg}={again(k.value)}" if k.arg else f"**{again(k.value)}"
                 for k in node.keywords if k.arg not in quiet]
        return f"{again(node.func)}({', '.join(args)})"
    if kind in ("Tuple", "List", "Set"):
        items = ", ".join(again(e) for e in node.elts)
        if kind == "Tuple":
            return f"({items}{',' if len(node.elts) == 1 else ''})"
        return f"[{items}]" if kind == "List" else f"{{{items}}}"
    if kind == "Dict":
        return "{" + ", ".join(f"{again(k)}: {again(v)}" if k is not None else f"**{again(v)}"
                               for k, v in zip(node.keys, node.values)) + "}"
    if kind == "Starred":
        return "*" + again(node.value)
    if kind == "UnaryOp" and isinstance(node.op, ast.USub):
        return "-" + again(node.operand)
    if kind == "BinOp" and isinstance(node.op, (ast.BitOr, ast.Add)):
        return f"{again(node.left)} {'|' if isinstance(node.op, ast.BitOr) else '+'} {again(node.right)}"
    value = _literal(node)
    if value is None and kind not in ("NameConstant", "Constant"):
        return "…"
    return "..." if value is Ellipsis else repr(value)


def _option(key, node, declared_in):
    out = {"name": key, "kind": None, "declared_in": declared_in, "description": None, "declaration": expression(node)}
    if isinstance(node, ast.Call):
        out["kind"] = expression(node.func)
        for k in node.keywords:
            if k.arg == "description":
                text = _literal(k.value)
                if isinstance(text, str):
                    out["description"] = " ".join(text.split()) or None
    return out


def _imports(tree, module):
    """{local name: (module, name|None)} of the imports of a module."""
    out = {}
    package = module.split(".")
    if package[-1] == "__init__":
        package.append("")          # `from .x` inside a package starts at the package itself
    for n in ast.walk(tree):
        if isinstance(n, ast.ImportFrom):
            base = ".".join(package[:-n.level] + ([n.module] if n.module else [])) if n.level else n.module
            for a in n.names:
                out[a.asname or a.name] = base, a.name
        elif isinstance(n, ast.Import):
            for a in n.names:
                out[a.asname or a.name.split(".")[0]] = a.name if a.asname else a.name.split(".")[0], None
    return out


def _dotted(node):
    if isinstance(node, ast.Call):          # a base built by a function: nothing can be followed
        return None
    if isinstance(node, ast.Attribute):
        head = _dotted(node.value)
        return head and f"{head}.{node.attr}"
    return node.id if isinstance(node, ast.Name) else None


def class_options(load, module, name):
    """{options, bases, missing}. `load(module)` gives the source of a module, or None if there is none.
    A subclass wins over its bases, and the first base over the next one."""
    options, bases, missing, seen, removed, trees = {}, [], [], set(), set(), {}

    def tree_of(mod):
        if mod not in trees:
            source = load(mod)
            try:
                trees[mod] = None if source is None else scripts._parse_source(source.encode("utf-8"), mod)
            except S4Error:          # the decompiled code is not valid
                trees[mod] = None
        return trees[mod]

    def visit(mod, cls, depth):
        if (mod, cls) in seen or depth > 20:
            return
        seen.add((mod, cls))
        tree = tree_of(mod)
        if tree is None:
            missing.append(f"{mod}.{cls}")
            return
        node = next((n for n in ast.walk(tree) if isinstance(n, ast.ClassDef) and n.name == cls), None)
        imports = _imports(tree, mod)
        if node is None:
            if cls in imports and imports[cls][1]:          # re-exported from another module
                visit(imports[cls][0], imports[cls][1], depth + 1)
            else:
                missing.append(f"{mod}.{cls}")
            return
        if depth:
            bases.append(f"{mod}.{cls}")
        for stmt in node.body:
            if not isinstance(stmt, ast.Assign):
                continue
            targets = [t.id for t in stmt.targets if isinstance(t, ast.Name)]
            if REMOVE in targets:
                removed.update(x for x in (_literal(stmt.value) or ()) if isinstance(x, str))
            if isinstance(stmt.value, ast.Dict) and any(t in DICTS for t in targets):
                for k, v in zip(stmt.value.keys, stmt.value.values):
                    key = None if k is None else _literal(k)
                    if isinstance(key, str) and key not in options and key not in removed:
                        options[key] = _option(key, v, f"{mod}.{cls}")
        for base in node.bases:
            dotted = _dotted(base)
            if dotted is None or dotted == "object":
                continue
            head, _, rest = dotted.partition(".")
            if head in imports:
                base_module, base_name = imports[head]
                if base_name is None:          # import a.b  ->  a.b.Class
                    full = f"{base_module}.{rest}"
                    visit(full.rpartition(".")[0], full.rpartition(".")[2], depth + 1)
                elif rest:          # from a import b  ->  b.Class
                    visit(f"{base_module}.{base_name}", rest, depth + 1)
                else:
                    visit(base_module, base_name, depth + 1)
            elif any(isinstance(n, ast.ClassDef) and n.name == dotted for n in ast.walk(tree)):
                visit(mod, dotted, depth + 1)

    visit(module, name, 0)
    return {"options": list(options.values()), "bases": bases, "missing": missing}
