"""casp: get, set, set-key. object: get, set (OBJD and COBJ)."""

from ..core import types
from ..core.dbpf import Key, Package
from ..core.errors import S4Error
from ..res import casp, objects
from . import clone
from .common import (add_write, command, edit_resource, group, guard, is_instance, live, resolve, resource_json)


def _pairs(items):
    out = []
    for a in items:
        k, sep, v = a.partition("=")
        if not sep or not k:
            raise S4Error("BAD_VALUE", f"--set espera campo=valor: {a}")
        out.append((k, v))
    return out


def casp_get(args, ctx):
    with Package.open(args.package) as p:
        e = resolve(p, args.selector, ("casp",))
        return {"key": str(e.key), "casp": resource_json(e.key, p.data(e)), "editable": casp.EDITABLE}


def casp_set(args, ctx):
    pairs = _pairs(args.set)

    def fn(data, e, p):
        with guard(str(e.key)):
            c = casp.Casp(data)
            for name, text in pairs:
                if name not in casp.EDITABLE:
                    raise S4Error("BAD_VALUE", f"campo no editable: {name}", valid=casp.EDITABLE)
                c.set(name, casp.parse_field(name, text))
            return c.data
    res = edit_resource(args, ctx, args.selector, ("casp",), fn)
    for c in res["changes"]:
        c["fields"] = dict(pairs)
    return res


def casp_set_key(args, ctx):
    key = Key.parse(args.key)

    def fn(data, e, p):
        with guard(str(e.key)):
            c = casp.Casp(data)
            c.set_key(args.index, key)
            return c.data
    res = edit_resource(args, ctx, args.selector, ("casp",), fn)
    for c in res["changes"]:
        c.update(index=args.index, new_key=str(key))
    return res


def _object_entries(p, args):
    """A lone instance can have OBJD and COBJ at the same time."""
    kinds = (args.part,) if args.part else ("objd", "cobj")
    if is_instance(args.selector):
        text = args.selector.strip()
        inst = int(text[2:]) if text.lower().startswith("d:") else int(text, 16)
        out = [e for e in live(p) if e.key.instance == inst and types.kind(e.key.type) in kinds]
        if not out:
            raise S4Error("RESOURCE_NOT_FOUND", f"no hay objeto con la instancia {args.selector}")
        return out
    return [resolve(p, args.selector, kinds)]


def object_get(args, ctx):
    with Package.open(args.package) as p:
        return {"parts": [{"key": str(e.key), "part": types.kind(e.key.type), "data": resource_json(e.key, p.data(e))}
                          for e in _object_entries(p, args)]}


def object_set(args, ctx):
    pairs = _pairs(args.set)
    if not args.part:
        cobj_only = all(n in objects.COBJ_FIELDS for n, _ in pairs)
        objd_only = all(n in objects.IDS for n, _ in pairs)
        if cobj_only == objd_only:
            raise S4Error("BAD_VALUE", "indica --part objd|cobj: los campos no determinan la parte",
                          objd=sorted(objects.IDS), cobj=list(objects.COBJ_FIELDS))
        args.part = "cobj" if cobj_only else "objd"

    def fn(data, e, p):
        with guard(str(e.key)):
            if args.part == "objd":
                o = objects.Objd(data)
                for name, text in pairs:
                    o.set_text(name, text)
                return o.encode()
            for name, text in pairs:
                try:
                    value = int(text, 0)
                except ValueError:
                    raise S4Error("BAD_VALUE", f"valor no válido para {name}: {text}") from None
                data = objects.cobj_set(data, name, value)
            return data
    res = edit_resource(args, ctx, args.selector, (args.part,), fn)
    for c in res["changes"]:
        c["fields"] = dict(pairs)
    return res


def register(sub):
    def pkg_sel(p):
        p.add_argument("package")
        p.add_argument("selector", help="T:G:I o instancia")

    g = group(sub, "casp", "partes de Crear un Sim")
    pkg_sel(command(g, "get", casp_get, "campos de una cas_part"))
    p = command(g, "set", casp_set, "cambia campos")
    pkg_sel(p)
    p.add_argument("--set", action="append", required=True, help="campo=valor (repetible)")
    add_write(p)
    p = command(g, "set-key", casp_set_key, "cambia una clave de la lista TGI")
    pkg_sel(p)
    p.add_argument("--index", type=int, required=True)
    p.add_argument("--key", required=True)
    add_write(p)

    g = group(sub, "object", "objetos (definición y catálogo)")
    p = command(g, "get", object_get, "OBJD y/o COBJ")
    pkg_sel(p)
    p.add_argument("--part", choices=["objd", "cobj"])
    p = command(g, "set", object_set, "cambia propiedades")
    pkg_sel(p)
    p.add_argument("--part", choices=["objd", "cobj"])
    p.add_argument("--set", action="append", required=True, help="Propiedad=valor (repetible)")
    add_write(p)
    clone.register(g)
