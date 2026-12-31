"""simdata: get, set, import, export, clone."""

import json
import re

from ..core import types
from ..core.dbpf import Key, Package
from ..core.errors import S4Error
from ..core.hashing import high_bit64
from ..res import simdata
from .common import (add_write, atomic_write, command, edit_package, edit_resource, finish, group, guard,
                     json_input, live, parse_int, put_change, real_changes, resolve, target, text_input,
                     to_json_bytes)


def load(p, sel):
    e = resolve(p, sel, ("simdata",))
    with guard(str(e.key)):
        return e, simdata.decode(p.data(e))


def locate(doc, path):
    """(container, key) of a path like "instance.rows.0.field" or simply "field"."""
    segs = [s for s in re.split(r"[./]", path) if s]
    if not segs:
        raise S4Error("BAD_VALUE", "ruta vacía")
    if segs[0] not in doc:
        inst = next((i for i in doc["instances"] if i["name"] == segs[0]), None)
        if inst is not None:
            cur, segs = inst, segs[1:]
        elif doc["instances"] and doc["instances"][0]["rows"] and isinstance(doc["instances"][0]["rows"][0], dict):
            cur = doc["instances"][0]["rows"][0]     # shortcut: field of the first row
        else:
            cur = doc
        if segs and cur is inst and segs[0] != "rows" and segs[0] not in inst and inst["rows"]:
            cur = inst["rows"][0]
    else:
        cur = doc
    if not segs:
        raise S4Error("BAD_VALUE", f"la ruta no llega a un valor: {path}")
    for i, s in enumerate(segs):
        if isinstance(cur, dict):
            k = s
            ok = s in cur
        elif isinstance(cur, list):
            ok = bool(re.fullmatch(r"\d+", s)) and int(s) < len(cur)
            k = int(s) if ok else s
        else:
            ok = False
            k = s
        if not ok:
            raise S4Error("ITEM_NOT_FOUND", f"no existe '{s}' en la ruta '{path}'",
                          available=list(cur)[:50] if isinstance(cur, dict) else None)
        if i == len(segs) - 1:
            return cur, k
        cur = cur[k]


def get(args, ctx):
    with Package.open(args.package) as p:
        e, doc = load(p, args.selector)
    if args.path:
        c, k = locate(doc, args.path)
        return {"key": str(e.key), "path": args.path, "value": c[k]}
    return {"key": str(e.key), "simdata": doc}


def set_(args, ctx):
    text = text_input(args.value)
    try:
        value = json.loads(text)
    except ValueError:
        value = text
    detail = {"path": args.path, "new": value}

    def fn(data, e, p):
        with guard(str(e.key)):
            doc = simdata.decode(data)
            c, k = locate(doc, args.path)
            detail["old"] = c[k]
            c[k] = value
            return simdata.encode(doc)
    res = edit_resource(args, ctx, args.selector, ("simdata",), fn)
    for c in res["changes"]:
        c.update(detail)
    return res


def import_(args, ctx):
    doc = json_input(args.json)
    if isinstance(doc, dict) and "simdata" in doc:
        doc = doc["simdata"]
    if not isinstance(doc, dict) or not isinstance(doc.get("schemas"), list) or not isinstance(
            doc.get("instances"), list):
        raise S4Error("BAD_VALUE", "se esperaba {version, schemas, instances}")
    key = Key.parse(args.key)
    if key.type != types.SIMDATA:
        raise S4Error("BAD_VALUE", "la clave no es de tipo simdata")
    with guard("SimData"):
        data = simdata.encode(doc)
    return edit_package(args, ctx, args.package, lambda p: real_changes([put_change(p, key, data)]))


def export(args, ctx):
    with Package.open(args.package) as p:
        e, doc = load(p, args.selector)
    if args.out is None:
        return {"key": str(e.key), "simdata": doc}
    path = target(args, ctx, args.package)
    data = to_json_bytes(doc)
    return finish(args, ctx, path, [{"action": "export", "key": str(e.key)}], lambda x: atomic_write(x, data))


def clone(args, ctx):
    inst = parse_int(args.instance, 64, "instancia") if args.instance is not None else high_bit64(args.new_name)
    tid = None
    if args.tuning_type:
        tid = types.TUNING_IDS.get(args.tuning_type.lower())
        if tid is None:
            raise S4Error("BAD_VALUE", f"tipo de tuning desconocido: {args.tuning_type}")

    def run(p):
        e, doc = load(p, args.selector)
        group_ = types.simdata_group(tid) if tid is not None else e.key.group
        if tid is None:
            # if the tuning of the new instance is already in the package, its type takes precedence
            found = [x.key.type for x in live(p) if x.key.instance == inst and types.kind(x.key.type) == "tuning"]
            if found:
                group_ = types.simdata_group(found[0])
        key = Key(types.SIMDATA, group_, inst)
        if p.find(key):
            raise S4Error("EXISTS", f"ya existe {key}", key=str(key))
        if len(doc["instances"]) == 1:
            doc["instances"][0]["name"] = args.new_name
        else:
            ctx.warn("el SimData tiene varias instancias: no se renombra ninguna")
        with guard(str(key)):
            return [put_change(p, key, simdata.encode(doc))], {"key": str(key), "source": str(e.key)}
    return edit_package(args, ctx, args.package, run)


def register(sub):
    g = group(sub, "simdata", "SimData binario")

    def cmd(name, func, help, selector=True):
        p = command(g, name, func, help)
        if selector:
            p.add_argument("package")
            p.add_argument("selector", help="T:G:I o instancia")
        return p

    p = cmd("get", get, "SimData como JSON")
    p.add_argument("--path", help="p. ej. campo o instancia.rows.0.campo")
    p = cmd("set", set_, "cambia un valor")
    p.add_argument("--path", required=True)
    p.add_argument("--value", required=True, help="JSON o texto, @fichero o -")
    add_write(p)
    p = cmd("import", import_, "JSON -> SimData", selector=False)
    p.add_argument("json", help="JSON, @fichero o -")
    p.add_argument("--key", required=True, help="T:G:I de destino")
    p.add_argument("--package", help="paquete de entrada (sin él se crea)")
    add_write(p)
    add_write(cmd("export", export, "SimData -> JSON (sin --out lo devuelve)"), in_place=False)
    p = cmd("clone", clone, "copia para un tuning nuevo")
    p.add_argument("--new-name", required=True)
    p.add_argument("--instance", help="hex o d:decimal")
    p.add_argument("--tuning-type", help="tipo del tuning nuevo (fija el grupo)")
    add_write(p)
