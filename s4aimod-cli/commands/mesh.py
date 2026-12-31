"""mesh: info, export and import of 3D meshes (MODL, MLOD and GEOM).

Where a package is accepted, a project folder is too: it works on its
`resources/T_G_I.*`.
The codecs and Blender are imported when used: the rest of the CLI does not depend on them.
See `.claude/docs/knowledge/knowledge-meshes.md`.
"""

import importlib
import json
import os

from ..core import types
from ..core.dbpf import Entry, Key, Package
from ..core.errors import S4Error
from ..res import meshdoc
from .common import (add_write, atomic_write, backup, candidates, command, decode_text, edit_package, finish, group, guard,
                     is_instance, live, parse_int, parse_json, read_file, resolve, same_file, target)
from .project import _files, _manifest

MODL, MLOD, GEOM = 0x01661233, 0x01D10F34, 0x015A1849
# type -> (codec module, `kind` of its neutral mesh)
CODECS = {MODL: ("mlod", "object"), MLOD: ("mlod", "object"), GEOM: ("geom", "cas")}


def _module(name):
    return importlib.import_module("s4aimod." + name)


def _codec(type_):
    return _module("res." + CODECS[type_][0])


def _not_mesh(key):
    return S4Error("BAD_VALUE", f"{key} no es una malla (model, model_lod o geometry)", key=str(key))


class _Project:
    """The `resources/T_G_I.*` of a project, with what `_find` uses of a package."""

    def __init__(self, folder):
        _manifest(folder)                               # FILE_NOT_FOUND if it is not a project
        self.paths = {}
        for path in _files(os.path.join(folder, "resources")):
            try:
                key = Key.parse(os.path.splitext(os.path.basename(path))[0])
            except S4Error:
                continue                                # `project build` already warns about that
            self.paths.setdefault(key, []).append(path)
        self.entries = [Entry(k) for k in self.paths]

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def find(self, key):
        return next((e for e in self.entries if e.key == key), None)

    def file(self, key):
        paths = self.paths[key]
        if len(paths) > 1:
            raise S4Error("EXISTS", f"dos ficheros producen la clave {key}", key=str(key), files=paths)
        return paths[0]

    def data(self, e):
        return read_file(self.file(e.key))


def _find(pkg, sel):
    """Like `resolve`, but a lone instance only searches among the meshes."""
    if not is_instance(sel):
        e = resolve(pkg, sel)
        if e.key.type not in CODECS:
            raise _not_mesh(e.key)
        return e
    inst = parse_int(sel, 64, "instancia")
    hits = [e for e in live(pkg) if e.key.instance == inst and e.key.type in CODECS]
    if not hits:
        raise S4Error("RESOURCE_NOT_FOUND", f"ninguna malla coincide con: {sel}", selector=sel)
    if len(hits) > 1:
        raise S4Error("AMBIGUOUS", f"varios recursos coinciden con: {sel}", candidates=candidates(hits))
    return hits[0]


def _read(args):
    with (_Project if os.path.isdir(args.package) else Package.open)(args.package) as p:
        e = _find(p, args.selector)
        return e.key, p.data(e)


def _extension(path):
    ext = path.lower().rsplit(".", 1)[-1]
    if ext not in ("blend", "json"):
        raise S4Error("BAD_VALUE", "el fichero de malla debe terminar en .blend o .json", path=path)
    return ext


def info(args, ctx):
    key, data = _read(args)
    with guard(str(key)):
        return {"key": str(key), "type": types.name(key.type), "size": len(data),
                **_codec(key.type).info(data, args.lod)}


def export(args, ctx):
    if not args.out:
        raise S4Error("USAGE", "indica --out FICHERO.blend|.json")
    ext = _extension(args.out)
    path = target(args, ctx, args.package)
    key, data = _read(args)
    with guard(str(key)):
        doc = _codec(key.type).to_doc(data, str(key), args.lod)

    def write(x):
        if ext == "json":
            atomic_write(x, json.dumps(doc, separators=(",", ":")).encode("ascii"))
        else:
            _module("blender").export(ctx.need("blender"), doc, x)
    changes = [{"action": "export", "key": str(key), "format": ext, "groups": len(doc["groups"])}]
    return finish(args, ctx, path, changes, write)


def _document(path, ctx):
    """Neutral mesh from a .blend (with Blender) or from a .json."""
    if _extension(path) == "json":
        return meshdoc.validate(parse_json(decode_text(read_file(path), path)))
    read_file(path)                                     # FILE_NOT_FOUND before looking for Blender
    doc, warnings = _module("blender").import_(ctx.need("blender"), path)
    for w in warnings:
        ctx.warn(w)
    return doc


def import_(args, ctx):
    if args.out and same_file(args.out, args.file):
        raise S4Error("USAGE", "--out es el propio fichero de la malla")
    doc = _document(args.file, ctx)
    text = args.key or doc.get("key")
    if not isinstance(text, str):
        raise S4Error("BAD_VALUE", "la malla no dice a qué recurso pertenece: indica --key T:G:I")
    key = Key.parse(text)
    if key.type not in CODECS:
        raise _not_mesh(key)
    kind = CODECS[key.type][1]
    if doc.get("kind") != kind:
        raise S4Error("BAD_VALUE", f"la malla es de clase {doc.get('kind')!r} y {key} necesita {kind!r}",
                      key=str(key))
    lod = doc.get("lod") if args.lod is None else args.lod
    if lod is not None and (not isinstance(lod, int) or isinstance(lod, bool)):
        raise S4Error("BAD_VALUE", f"lod no válido: {lod!r}")

    def convert(data):
        with guard(str(key)):
            return _codec(key.type).from_doc(data, doc, lod)

    if os.path.isdir(args.package):
        return _import_project(args, ctx, key, lod, convert)

    def run(p):
        e = p.find(key)
        if e is None:
            raise S4Error("RESOURCE_NOT_FOUND",
                          f"{key} no está en {args.package}: copia antes el original con "
                          f"`s4aimod-cli override {key} --from PAQUETE_DEL_JUEGO --package {args.package} --in-place`",
                          key=str(key))
        new, changes = convert(p.data(e))
        if changes:
            p.put(e.key, new)
        return changes, {"key": str(key), "lod": lod}
    return edit_package(args, ctx, args.package, run)


def _import_project(args, ctx, key, lod, convert):
    if args.out or not args.in_place:
        raise S4Error("USAGE", "en un proyecto `mesh import` solo admite --in-place")
    folder = args.package
    p = _Project(folder)
    e = p.find(key)
    if e is None:
        raise S4Error("RESOURCE_NOT_FOUND",
                      f"{key} no está en {os.path.join(folder, 'resources')}: trae el objeto con "
                      f"`s4aimod-cli object clone <objeto> --project {folder} --name NOMBRE`, o el recurso con "
                      f"`s4aimod-cli override {key} --out X.package` y "
                      f"`s4aimod-cli package extract X.package --all --out {os.path.join(folder, 'resources')}`",
                      key=str(key))
    path = p.file(key)
    ctx.guard_write(path)
    new, changes = convert(p.data(e))
    res = {"path": os.path.abspath(path), "size": None, "changes": changes, "written": False,
           "key": str(key), "lod": lod}
    if args.dry_run:
        res["dry_run"] = True
    elif changes:
        # outside resources/, or `project build` would package it
        res["backup"] = backup(ctx, path, os.path.join(os.path.abspath(folder), "build", "backup"))
        atomic_write(path, new)
        res.update(size=os.path.getsize(path), written=True)
    return res


def register(sub):
    g = group(sub, "mesh", "mallas 3D de objetos (MODL, MLOD) y CAS (GEOM); los .blend necesitan Blender")

    def cmd(name, func, help):
        p = command(g, name, func, help)
        p.add_argument("--lod", type=int, help="nivel de detalle de un MODL (ver `lods` en `mesh info`; por defecto, el primero incrustado)")
        return p

    def source(p):
        p.add_argument("package", help="paquete o carpeta de un proyecto")
        p.add_argument("selector", help="T:G:I o instancia")

    source(cmd("info", info, "grupos, vértices y materiales de una malla"))
    p = cmd("export", export, "a .blend o .json (--out)")
    source(p)
    add_write(p, in_place=False)
    p = cmd("import", import_, ".blend/.json -> malla de un paquete que ya tiene el original")
    p.add_argument("file", help="fichero .blend o .json")
    p.add_argument("--package", required=True,
                   help="paquete (ver `override`) o carpeta de proyecto (ver `object clone`) con el original")
    p.add_argument("--key", help="T:G:I (por defecto, el que trae la malla)")
    add_write(p)
