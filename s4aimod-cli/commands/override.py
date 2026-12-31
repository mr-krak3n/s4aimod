"""override: copies a game resource (or one from any package) into a new mod to modify it."""

import os

from .. import comments
from ..core import types
from ..core.dbpf import Key, Package
from ..core.errors import S4Error
from ..res import combined, tuning
from .annotate import add_comment_flags, commenter
from .common import add_write, command, edit_package, guard, is_instance, live, parse_int, put_change
from .index import open_index


def _selector(sel):
    """(type|None, group|None, instance)."""
    if is_instance(sel):
        return None, None, parse_int(sel, 64, "instancia")
    k = Key.parse(sel)
    return k.type, k.group, k.instance


def _matches(key, want):
    t, g, i = want
    # a group 0 in the selector accepts any (it is the one that is not known)
    return key.instance == i and (t is None or key.type == t) and (not g or key.group == g)


def _from_package(path, want):
    """Loose resources that match and, if none, those of the combined tuning: [(key, bytes, origin)]."""
    t, g, inst = want
    out = []
    with Package.open(path) as p:
        for e in live(p):
            if e.key.type != types.COMBINED_TUNING and _matches(e.key, want):
                out.append((e.key, p.data(e), "standalone"))
        if out or (t is not None and t not in types.TUNING):
            return out
        itype = types.TUNING[t] if t is not None else None
        for e in live(p):
            if e.key.type != types.COMBINED_TUNING:
                continue
            with guard(str(e.key)):
                root = combined.read(p.data(e)).find(inst, itype)
                if root is None:
                    continue
                found = root.get("i", "tuning")
                tid = types.TUNING_IDS.get(found)
                if tid is None:
                    raise S4Error("UNSUPPORTED", f"tipo de tuning desconocido en el combined: {found}")
                key = Key(tid, g or 0, inst)
                if not any(k == key for k, _, _ in out):
                    out.append((key, tuning.dump(root), "combined"))
    return out


def _simdata_in(path, key):
    with Package.open(path) as p:
        e = p.find(Key(types.SIMDATA, types.simdata_group(key.type), key.instance))
        return (e.key, p.data(e)) if e else None


def _pick(hits, sel):
    if not hits:
        raise S4Error("RESOURCE_NOT_FOUND", f"no se encuentra el recurso: {sel}", selector=sel)
    keys = list(dict.fromkeys(h[0] for h in hits))
    if len(keys) > 1 and not is_instance(sel):  # group 0 accepts any, but the exact key takes precedence
        exact = Key.parse(sel)
        if exact in keys:
            return next(h for h in hits if h[0] == exact)
    if len(keys) > 1:
        raise S4Error("AMBIGUOUS", f"varios recursos coinciden con: {sel}",
                      candidates=[{"key": str(k), "type": types.name(k.type)} for k in keys[:50]])
    return hits[0]


def _locate_in_files(args, ctx, want, tuning_only=False):
    found = []                                  # (package, key, bytes, origin)
    for src in args.source:
        if not os.path.isfile(src):
            raise S4Error("FILE_NOT_FOUND", f"no existe el fichero: {src}", path=src)
        hits = _from_package(src, want)
        if tuning_only:          # a SimData shares the instance of its tuning
            hits = [h for h in hits if h[0].type in types.TUNING]
        if hits:
            key, data, origin = _pick(hits, args.selector)
            found.append((src, key, data, origin))
    if not found:
        raise S4Error("RESOURCE_NOT_FOUND", f"no se encuentra el recurso: {args.selector}", selector=args.selector)
    if len(found) > 1:
        ctx.warn(f"está en {len(found)} paquetes; se usa {found[0][0]}")
    src, key, data, origin = found[0]
    sim = None
    if not args.no_simdata and types.kind(key.type) == "tuning":
        for path in [src, *(s for s in args.source if s != src)]:
            sim = _simdata_in(path, key)
            if sim:
                break
    return src, key, data, origin, sim


def _locate_in_index(args, ctx, want, keep_group=True):
    t, g, inst = want
    with open_index(args, ctx) as ix:
        if t is None:
            keys = list(dict.fromkeys(Key.parse(i["key"]) for i in ix.search(instance=inst, limit=1000)["items"]))
            pref = [k for k in keys if k.type in types.TUNING] or keys
            key, _, _ = _pick([(k, None, None) for k in pref], args.selector)
            t = key.type
        if t in types.TUNING:
            data, info = ix.tuning_xml(inst, types.TUNING[t])
            src, origin = info["package"], info["origin"]
            key = Key(t, g or info["group"], inst)
            if info.get("assumption") and keep_group:          # it is about the group of the key
                ctx.warn(info["assumption"])
            if info.get("superseded_by"):
                ctx.warn("este tuning solo está en un combined tuning que una actualización del juego sustituye "
                         f"sin él ({info['superseded_by']}): es probable que el juego ya no lo use")
            if info["other_locations"]:
                ctx.warn(f"está en {len(info['other_locations']) + 1} sitios; se usa {src}")
        else:
            key = Key(t, g, inst)
            rows = [r for r in ix.where(key) if not r["combined"]]
            if not rows:
                raise S4Error("RESOURCE_NOT_FOUND", f"{key} no está en el índice", key=str(key))
            rows.sort(key=lambda r: r["source"] != "game")
            src, origin = rows[0]["package"], "standalone"
            with Package.open(src) as p:
                data = p.get(key)
        sim = None
        if not args.no_simdata and t in types.TUNING:
            sk = Key(types.SIMDATA, types.simdata_group(t), inst)
            rows = sorted(ix.where(sk), key=lambda r: (r["source"] != "game", r["package"] != src))
            if rows:
                with Package.open(rows[0]["package"]) as p:
                    sim = sk, p.get(sk)
    return src, key, data, origin, sim


def _commented(args, ctx, pkg, key, data):
    """The copied tuning, with comments; if something fails it is left as it was."""
    if args.no_comments or key.type not in types.TUNING:
        return data
    try:
        own = comments.Names().add_package(pkg)
        for src in args.source or []:           # the names of a third-party mod are not in the index
            with Package.open(src) as p:
                own.add_package(p)
        own.add_tuning(data, key.instance)
        with commenter(args, ctx, own) as annotate:
            return annotate(data)
    except Exception as e:                      # a comment never prevents copying
        ctx.warn(f"sin comentarios: {e}")
        return data


def override(args, ctx):
    want = _selector(args.selector)
    src, key, data, origin, sim = (_locate_in_files if args.source else _locate_in_index)(args, ctx, want)
    if origin == "combined" and args.source:
        ctx.warn("XML reconstruido desde combined tuning: revisa el resultado")

    def run(p):
        changes = [put_change(p, key, _commented(args, ctx, p, key, data))]
        if sim:
            changes.append(put_change(p, *sim))
        out = {"key": str(key), "type": types.name(key.type), "source": os.path.abspath(src), "origin": origin,
               "simdata": str(sim[0]) if sim else None}
        return changes, out
    return edit_package(args, ctx, args.package, run)


def register(sub):
    p = command(sub, "override", override, "mod que sustituye un recurso existente")
    p.add_argument("selector", help="T:G:I, tipo:0:instancia o instancia")
    p.add_argument("--from", dest="source", action="append", help="paquete de origen (repetible); sin él, el índice")
    p.add_argument("--db", help="fichero del índice")
    p.add_argument("--no-simdata", action="store_true")
    p.add_argument("--package", help="mod al que añadirlo (sin él se crea)")
    add_comment_flags(p, db=False)
    add_write(p)
