"""package: info, list, get, extract, put, remove, merge, diff, validate, unpack, build, comment."""

import collections
import os
import re

from .. import comments
from ..core import types
from ..core.compat import realpath, removeprefix
from ..core.dbpf import COMP_NAMES, DELETED, NONE, ZLIB, Entry, Key, Package
from ..core.errors import S4Error
from ..res import casp, images, namemap, objects, simdata, stbl, tuning
from .annotate import add_comment_flags, commenter
from .common import (add_filters, add_page, add_write, atomic_write, command, describe, edit_package, filtered,
                     finish, group, guard, has_filters, live, names_of, page, parse_json, put_change, raw_meta,
                     read_file, read_stdin, real_changes, resolve, resource_json, same_file, target,
                     to_json_bytes, write_bytes)

# tuning types that normally need a paired SimData
SIMDATA_TYPES = {"buff", "trait", "recipe", "pie_menu_category", "aspiration", "aspiration_category",
                 "aspiration_track", "career", "career_level", "career_track", "objective", "achievement",
                 "reward", "holiday_definition", "holiday_tradition"}


def info(args, ctx):
    with Package.open(args.package) as p:
        es = live(p)
        by = collections.Counter(types.name(e.key.type) or f"{e.key.type:08X}" for e in es)
        comp = collections.Counter(COMP_NAMES.get(e.comp, f"0x{e.comp:04X}") for e in p.entries)
        return {"path": os.path.abspath(args.package), "size": os.path.getsize(args.package),
                "resources": len(es), "deleted": len(p.entries) - len(es), "types": dict(by.most_common()),
                "compression": dict(comp)}


def list_(args, ctx):
    with Package.open(args.package) as p:
        names = names_of(p) if args.name is not None else None
        res = page(filtered(p, args, names), args)
        if names is None:
            names = names_of(p, {e.key.instance for e in res["items"]})
        res["items"] = [describe(e, names) for e in res["items"]]
        return res


def get(args, ctx):
    with Package.open(args.package) as p:
        e = resolve(p, args.selector)
        data = p.data(e)
        out = describe(e, names_of(p, {e.key.instance}))
        kind = out["kind"]
        view = resource_json(e.key, data)
    if view is None:
        view = raw_meta(data)
        if kind in ("image", "audio"):
            try:
                with guard(str(e.key)):
                    if kind == "image":
                        view.update(images.info(data))
                    else:
                        from ..res import audio
                        view.update(audio.info(data))
            except S4Error as ex:
                if ex.code != "BAD_FORMAT":
                    raise
                ctx.warn(ex.message)
    elif kind == "stbl":
        view.update(page(view.pop("strings"), args, "strings"))
    out["data"] = view
    return out


def _decoded(key, data, ctx):
    """(bytes, extension) of the readable version, or the originals."""
    kind = types.kind(key.type)
    if kind in ("tuning", "xml"):
        return data, "xml"
    try:
        if kind == "image":
            with guard(str(key)):
                return images.to_png(data), "png"
        view = resource_json(key, data)
        if view is not None:
            return to_json_bytes(view), types.ext(key.type) + ".json"
    except S4Error as e:
        if e.code not in ("BAD_FORMAT", "UNSUPPORTED", "TOOL_MISSING"):
            raise
        ctx.warn(f"{key}: se extrae sin decodificar ({e.message})")
    return data, types.ext(key.type)


def file_name(key, ext):
    return f"{key.type:08X}_{key.group:08X}_{key.instance:016X}.{ext}"


def _out_dir(args, ctx):
    if not args.out:
        raise S4Error("USAGE", "indica --out CARPETA")
    if os.path.exists(args.out) and not os.path.isdir(args.out):
        raise S4Error("BAD_VALUE", "--out debe ser una carpeta", path=args.out)
    ctx.guard_write(args.out)
    return os.path.abspath(args.out)


def _write_files(args, ctx, folder, files):
    """files: [(name, bytes)]; checks everything before writing anything."""
    for name, _ in files:
        path = os.path.join(folder, name)
        ctx.guard_write(path)
        if os.path.exists(path) and not args.force:
            raise S4Error("EXISTS", f"ya existe: {path}", path=path)
    if not args.dry_run:
        os.makedirs(folder, exist_ok=True)
        for name, data in files:
            atomic_write(os.path.join(folder, name), data)
    res = {"path": folder, "size": sum(len(d) for _, d in files), "written": not args.dry_run,
           "changes": [{"action": "write", "file": n, "size": len(d)} for n, d in files]}
    if args.dry_run:
        res["dry_run"] = True
    return res


def extract(args, ctx):
    # a single resource and --out with extension: that is the file, not a folder
    single = bool(args.out and args.selector and not (has_filters(args) or args.all)
                  and os.path.splitext(args.out)[1] and not os.path.isdir(args.out))
    folder = None if single else _out_dir(args, ctx)
    if not (args.selector or has_filters(args) or args.all):
        raise S4Error("USAGE", "indica un selector, filtros o --all")
    files, used = [], set()
    with Package.open(args.package) as p:
        entries = [resolve(p, args.selector)] if args.selector else filtered(p, args)
        if not entries:
            raise S4Error("RESOURCE_NOT_FOUND", "ningún recurso coincide con los filtros")
        for e in entries:
            data, ext = p.data(e), types.ext(e.key.type)
            if args.decoded:
                data, ext = _decoded(e.key, data, ctx)
            name, n = file_name(e.key, ext), 1
            while name in used:
                n += 1
                name = file_name(e.key, ext).replace(f".{ext}", f"_{n}.{ext}")
            used.add(name)
            files.append((name, data))
    if single:
        data = files[0][1]
        return write_bytes(args, ctx, data, args.package,
                           [{"action": "write", "file": os.path.basename(args.out), "size": len(data)}])
    return _write_files(args, ctx, folder, files)


def put(args, ctx):
    key = Key.parse(args.key)
    data = read_stdin() if args.file == "-" else read_file(removeprefix(args.file, "@"))
    return edit_package(args, ctx, args.package, lambda p: real_changes([put_change(p, key, data)]))


def remove(args, ctx):
    if not (args.selectors or has_filters(args)):
        raise S4Error("USAGE", "indica selectores o filtros")

    def run(p):
        entries = [resolve(p, s) for s in args.selectors]
        if has_filters(args):
            entries += filtered(p, args)
        keys = list(dict.fromkeys(e.key for e in entries))
        if not keys:
            raise S4Error("RESOURCE_NOT_FOUND", "ningún recurso coincide")
        gone = set(keys)
        p.entries = [e for e in p.entries if e.key not in gone]
        return [{"action": "removed", "key": str(k)} for k in keys]
    return edit_package(args, ctx, args.package, run)


def merge(args, ctx):
    path = target(args, ctx)
    for src in args.packages:
        if same_file(src, path):
            raise S4Error("USAGE", "--out no puede ser una de las entradas")
    out, seen, sources, changes, conflicts, opened = Package(), {}, {}, [], [], []
    try:
        for src in args.packages:
            p = Package.open(src)
            opened.append(p)
            for e in live(p):
                data = p.data(e)
                k = e.key
                if k not in seen:
                    seen[k], sources[k] = data, src
                elif seen[k] != data:
                    if types.kind(k.type) == "namemap":
                        with guard(str(k)):
                            seen[k] = namemap.encode({**namemap.decode(seen[k]), **namemap.decode(data)})
                        changes.append({"action": "merged_namemap", "key": str(k), "from": src})
                        continue
                    conflicts.append({"key": str(k), "first": sources[k], "other": src})
                    if args.on_conflict == "last":
                        seen[k], sources[k] = data, src
        if conflicts and args.on_conflict == "error":
            raise S4Error("EXISTS", f"{len(conflicts)} claves con contenido distinto; usa --on-conflict first|last",
                          conflicts=conflicts[:50])
        for k, data in seen.items():
            out.add(k, data)
        changes += [{"action": f"conflict_{args.on_conflict}", **c} for c in conflicts]
        return finish(args, ctx, path, changes, out.save, resources=len(seen), inputs=len(args.packages))
    finally:
        for p in opened:
            p.close()


def diff(args, ctx):
    with Package.open(args.a) as a, Package.open(args.b) as b:
        left, right = {e.key: e for e in live(a)}, {e.key: e for e in live(b)}
        names = {**names_of(a), **names_of(b)}
        rows = [{"status": "removed", "key": k} for k in left if k not in right]
        rows += [{"status": "added", "key": k} for k in right if k not in left]
        same = 0
        for k in left:
            if k not in right:
                continue
            x, y = a.data(left[k]), b.data(right[k])
            if x == y:
                same += 1
            else:
                rows.append({"status": "changed", "key": k, "size_a": len(x), "size_b": len(y)})
    counts = collections.Counter(r["status"] for r in rows)
    for r in rows:
        k = r["key"]
        r.update(key=str(k), type=types.name(k.type), name=names.get(k.instance))
    return {"identical": not rows, "added": counts["added"], "removed": counts["removed"],
            "changed": counts["changed"], "unchanged": same, **page(rows, args)}


def check(p):
    """List of problems of an opened package."""
    issues = []

    def add(severity, code, key, message, **extra):
        issues.append({"severity": severity, "code": code, "key": str(key) if key else None,
                       "message": message, **extra})

    for key, n in collections.Counter(e.key for e in live(p)).items():
        if n > 1:
            add("error", "duplicate_key", key, f"la clave aparece {n} veces")
    for e in p.entries:
        if e.deleted:
            add("info", "deleted", e.key, "recurso marcado como borrado")
    tunings, sims, strings, wanted = {}, {}, set(), {}
    texts, clashes = {}, {}     # (language, key) -> (table, text); (table, table) -> keys
    for e in live(p):
        k, kind = e.key, types.kind(e.key.type)
        try:
            data = p.data(e)
            with guard(str(k)):
                if kind in ("tuning", "xml"):
                    root = tuning.parse(data)
                    if kind == "tuning":
                        tunings.setdefault(k.instance, []).append(k)
                        _check_tuning(add, k, root)
                        for r in tuning.refs(root):
                            if r["kind"] == "string":
                                wanted.setdefault(int(r["key"], 16), k)
                elif kind == "stbl":
                    rows = stbl.decode(data)
                    if len({r[0] for r in rows}) != len(rows):
                        add("warning", "duplicate_string", k, "claves de texto repetidas en la tabla")
                    strings.update(r[0] for r in rows)
                    table = k._replace(instance=k.instance & 0x00FFFFFFFFFFFFFF)
                    for key, _, text in rows:
                        other, first = texts.setdefault((k.instance >> 56, key), (table, text))
                        if other != table and first != text:
                            clashes.setdefault((other, table), set()).add(key)
                elif kind == "simdata":
                    simdata.decode(data)
                    sims.setdefault(k.instance, []).append(k)
                elif kind == "casp":
                    c = casp.Casp(data)
                    for f in ("title_key", "description_key"):
                        wanted.setdefault(c.f[f], k)
                elif kind == "objd":
                    objects.Objd(data).as_dict()
                elif kind == "cobj":
                    c = objects.cobj_read(data)
                    for f in ("name_key", "description_key"):
                        wanted.setdefault(int(c[f], 16), k)
                elif kind == "namemap":
                    namemap.decode(data)
        except S4Error as ex:
            add("warning" if ex.code == "UNSUPPORTED" else "error",
                "unsupported" if ex.code == "UNSUPPORTED" else "malformed", k, ex.message)
    for (a, b), keys in clashes.items():
        add("warning", "duplicate_string_tables", b,
            f"{len(keys)} claves tienen otro texto en la tabla {a}: el juego solo usará uno",
            keys=[f"0x{k:08X}" for k in sorted(keys)[:20]])
    for inst, keys in tunings.items():
        groups = {types.simdata_group(k.type): k for k in keys}
        have = {s.group for s in sims.get(inst, [])}
        for s in sims.get(inst, []):
            if s.group not in groups:
                add("error", "simdata_group", s, "grupo de SimData distinto al del tipo de tuning",
                    expected=[f"{g:08X}" for g in groups])
        for g, k in groups.items():
            if not have and types.name(k.type) in SIMDATA_TYPES:
                add("warning", "simdata_missing", k, "este tipo de tuning suele necesitar un SimData",
                    expected_group=f"{g:08X}")
    for inst, keys in sims.items():
        if inst not in tunings:
            for s in keys:
                add("info", "simdata_orphan", s, "SimData sin tuning en el paquete")
    for key, k in wanted.items():
        if key and key not in strings:
            add("info", "string_missing", k, f"texto 0x{key:08X} referenciado y no incluido",
                string_key=f"0x{key:08X}")
    return issues


def _check_tuning(add, k, root):
    h = tuning.header(root)
    if h["instance"] is None:
        add("error", "tuning_no_id", k, "la raíz no tiene un atributo s numérico")
    elif int(h["instance"], 16) != k.instance:
        add("error", "tuning_id_mismatch", k, f"s={h['s']} no coincide con la instancia {k.instance}")
    itype = h["type"] if h["tag"] == "I" else "tuning" if h["tag"] == "M" else None
    if itype is None:
        add("warning", "tuning_root", k, f"raíz inesperada <{h['tag']}>")
    elif types.TUNING_IDS.get(itype) != k.type:
        add("warning", "tuning_type_mismatch", k, f"i='{itype}' no corresponde al tipo {types.name(k.type)}")


def validate(args, ctx):
    with Package.open(args.package) as p:
        issues = check(p)
    order = {"error": 0, "warning": 1, "info": 2}
    issues.sort(key=lambda i: order[i["severity"]])
    counts = collections.Counter(i["severity"] for i in issues)
    return {"valid": not counts["error"], "errors": counts["error"], "warnings": counts["warning"],
            "infos": counts["info"], **page(issues, args, "issues")}


def unpack(args, ctx):
    folder = _out_dir(args, ctx)
    if os.path.isdir(folder) and os.listdir(folder) and not args.force:
        raise S4Error("EXISTS", f"la carpeta no está vacía: {folder}", path=folder)
    rows, files, used = [], [], set()
    with Package.open(args.package) as p:
        for e in p.entries:
            row = {"key": str(e.key), "compression": COMP_NAMES.get(e.comp, f"0x{e.comp:04X}")}
            if e.deleted:
                row.update(deleted=True, committed=e.committed)
            else:
                ext = types.ext(e.key.type)
                name, n = file_name(e.key, ext), 1
                while name in used:
                    n += 1
                    name = file_name(e.key, f"{n}.{ext}")
                used.add(name)
                row.update(file=name, committed=e.committed)
                files.append((name, p.data(e)))
            rows.append(row)
        header = p.header.hex()
    files.append(("manifest.json", to_json_bytes(
        {"format": "s4aimod-unpacked", "version": 1, "header": header, "resources": rows})))
    res = _write_files(args, ctx, folder, files)
    res["resources"] = len(rows)
    return res


def _member(folder, name):
    """Manifest file: it can never escape the folder."""
    if not isinstance(name, str) or not name:
        raise S4Error("BAD_FORMAT", "manifiesto: nombre de fichero no válido")
    path = realpath(os.path.join(folder, name))
    root = realpath(folder)
    if os.path.isabs(name) or ".." in re.split(r"[\\/]", name) or not path.startswith(os.path.join(root, "")):
        raise S4Error("BAD_FORMAT", f"manifiesto: ruta fuera de la carpeta: {name}", file=name)
    return path


def read_folder(folder):
    """Unpacked folder -> Package in memory."""
    mpath = os.path.join(folder, "manifest.json")
    m = parse_json(read_file(mpath).decode("utf-8-sig", "replace"))
    if not isinstance(m, dict) or m.get("format") != "s4aimod-unpacked" or not isinstance(m.get("resources"), list):
        raise S4Error("BAD_FORMAT", "manifest.json no es de s4aimod-cli", path=mpath)
    p = Package()
    with guard(mpath):
        header = bytes.fromhex(m["header"]) if "header" in m else p.header
        if len(header) != len(p.header) or header[:4] != b"DBPF":
            raise S4Error("BAD_FORMAT", "manifiesto: cabecera no válida")
        p.header = header
        for row in m["resources"]:
            key = Key.parse(row["key"])
            com = int(row.get("committed", 1)) & 0xFFFF
            if row.get("deleted"):
                p.entries.append(Entry(key, comp=DELETED, committed=com, new=b""))
                continue
            data = read_file(_member(folder, row["file"]))
            tmp = Package()
            tmp.put(key, data)
            e = tmp.entries[0]
            if row.get("compression") == "none":
                e = Entry(key, size=len(data), memsize=len(data), comp=NONE, new=data)
            e.committed = com
            p.entries.append(e)
    return p


def build(args, ctx):
    path = target(args, ctx)
    p = read_folder(args.folder)
    return finish(args, ctx, path, [{"action": "packed", "resources": len(p.entries)}], p.save)


def comment(args, ctx):
    """Copy of the package with the XML commented; the rest of the resources stay the same."""
    if args.out and not args.out.lower().endswith(".package"):
        raise S4Error("BAD_VALUE", "--out debe ser un fichero .package", path=args.out)
    path = target(args, ctx)
    if same_file(args.package, path):
        raise S4Error("USAGE", "--out no puede ser el paquete de entrada")
    changes = []
    with Package.open(args.package) as p:
        own = comments.Names(stbl.parse_locale(args.locale)).add_package(p)
        with commenter(args, ctx, own) as annotate:
            for e in live(p):
                if e.key.type not in types.TUNING:
                    continue
                try:
                    data = p.data(e)
                except S4Error as ex:       # a damaged resource does not prevent commenting the rest
                    ctx.warn(f"{e.key}: sin comentar ({ex.message})")
                    continue
                new = annotate(data)
                if new != data:
                    changes.append(put_change(p, e.key, new))
        return finish(args, ctx, path, changes, p.save)


def register(sub):
    g = group(sub, "package", "paquetes .package")

    def cmd(name, func, help, pkg=True):
        p = command(g, name, func, help)
        if pkg:
            p.add_argument("package")
        return p

    cmd("info", info, "resumen del paquete")
    p = cmd("list", list_, "lista de recursos")
    add_filters(p)
    add_page(p)
    p = cmd("get", get, "un recurso decodificado a JSON")
    p.add_argument("selector", help="T:G:I o instancia")
    add_page(p)
    p = cmd("extract", extract, "extrae recursos a una carpeta (--out)")
    p.add_argument("selector", nargs="?")
    p.add_argument("--all", action="store_true", help="todos los recursos")
    p.add_argument("--decoded", action="store_true", help="XML/JSON/PNG en vez del binario")
    add_filters(p)
    add_write(p, in_place=False,
              out_help="carpeta de salida; con un solo selector y una ruta con extensión que no sea "
                       "una carpeta existente, el fichero a escribir")
    p = cmd("put", put, "pone un fichero en una clave (--package opcional: crea el paquete)", pkg=False)
    p.add_argument("key", help="T:G:I")
    p.add_argument("file", help="fichero o - (stdin)")
    p.add_argument("--package", help="paquete de entrada")
    add_write(p)
    p = cmd("remove", remove, "borra recursos")
    p.add_argument("selectors", nargs="*")
    add_filters(p)
    add_write(p)
    p = cmd("merge", merge, "une paquetes", pkg=False)
    p.add_argument("packages", nargs="+")
    p.add_argument("--on-conflict", choices=["error", "first", "last"], default="error")
    add_write(p, in_place=False)
    p = cmd("diff", diff, "diferencias entre dos paquetes", pkg=False)
    p.add_argument("a")
    p.add_argument("b")
    add_page(p, 200)
    add_page(cmd("validate", validate, "comprueba la coherencia del paquete"), 200)
    add_write(cmd("unpack", unpack, "paquete -> carpeta con manifest.json (--out)"), in_place=False)
    p = cmd("comment", comment, "copia del paquete con el XML comentado (--out x.package)")
    p.add_argument("--locale", default="en-US", help="idioma de los textos citados")
    add_comment_flags(p)
    add_write(p, in_place=False, out_help="paquete de salida (.package)")
    p = cmd("build", build, "carpeta con manifest.json -> paquete", pkg=False)
    p.add_argument("folder")
    add_write(p, in_place=False)
