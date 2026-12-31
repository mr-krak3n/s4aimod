"""index: build, search, conflicts, where (SQLite index of package folders)."""

import functools
import os
import sys

from .. import config
from ..core import types
from ..core.dbpf import Key
from ..core.errors import S4Error
from ..game.index import Index
from .common import add_page, add_text, command, group, parse_int

ALL = (1 << 62) - 1


def index_path(values):
    return os.path.abspath(values.get("index_path") or os.path.join(config.default_dir(), "index.sqlite"))


def db_path(args, ctx):
    db = getattr(args, "db", None)
    return os.path.abspath(db) if db else index_path(ctx.config)


def open_index(args, ctx):
    path = db_path(args, ctx)
    if not os.path.isfile(path):
        raise S4Error("FILE_NOT_FOUND", f"no hay índice en {path}; ejecuta `s4aimod-cli index build`", path=path)
    return Index(path)


def _limits(args):
    if args.limit < 0 or args.offset < 0:
        raise S4Error("BAD_VALUE", "--limit y --offset no pueden ser negativos")
    return {"limit": args.limit or ALL, "offset": args.offset}


def _page(res, args):
    end = args.offset + len(res["items"])
    return {"total": res["total"], "offset": args.offset, "items": res["items"],
            "next_offset": end if end < res["total"] else None}


def _progress_bar():
    try:
        from tqdm import tqdm
    except ImportError:
        raise S4Error("TOOL_MISSING", f'--display necesita tqdm: "{sys.executable}" -m pip install tqdm') from None
    # stderr: stdout stays only for the JSON
    return functools.partial(tqdm, file=sys.stderr, desc="Indexando", unit="B", unit_scale=True,
                             unit_divisor=1024, dynamic_ncols=True)


def build(args, ctx):
    folders = {}
    for item in args.folder or []:
        label, sep, folder = item.partition("=")
        if not sep or not label or not folder:
            raise S4Error("BAD_VALUE", f"--folder espera etiqueta=carpeta: {item}")
        folders[label] = os.path.abspath(folder)
    if not folders:
        folders = {label: ctx.config[key] for label, key in (("game", "game_folder"), ("mods", "mods_folder"))
                   if ctx.config.get(key)}
    if not folders:
        raise S4Error("USAGE", "indica --folder etiqueta=carpeta o configura game_folder/mods_folder")
    progress = _progress_bar() if args.display else None
    path = db_path(args, ctx)
    ctx.guard_write(path)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with Index(path) as ix:
        res = ix.build(folders, force=args.force, progress=progress)
    for w in res.pop("warnings", []):
        ctx.warn(w)
    return {"db": path, "folders": folders, **res}


def search(args, ctx):
    kw = _limits(args)
    if args.type is not None:
        kw["type"] = types.parse(args.type)
    if args.instance is not None:
        kw["instance"] = parse_int(args.instance, 64, "instancia")
    if args.query and args.name is not None:
        raise S4Error("USAGE", "usa --name o nombres sueltos, no los dos")
    kw.update(text=args.text, source=args.source, unique=not args.full)
    with open_index(args, ctx) as ix:
        if not args.query:
            return _page(ix.search(name=args.name, **kw), args)
        out = []
        for q in args.query:
            head, sep, name = q.partition(":")
            typed = {"type": types.BY_NAME[head.lower()]} if sep and head.lower() in types.BY_NAME else {}
            out.append({"query": q, **_page(ix.search(name=name if typed else q, **{**kw, **typed}), args)})
        return {"queries": out}


def short_key(key):
    k = Key.parse(key)
    return f"{types.name(k.type) or f'{k.type:08X}'}:{k.group:X}:{k.instance:X}"


def _line(i):
    if "text" in i:
        text = i["text"].replace("\n", "\\n")
        text = text if len(text) <= 200 else text[:200] + "… (entero con --full)"
        return f"{i['string_key']} {i['locale']} {text}"
    # the decimal id is what is written in the tuning XML
    parts = [short_key(i["key"]), i.get("s"), i["name"], i.get("class"), None if i["source"] == "game" else f"[{i['source']}]"]
    return " ".join(p for p in parts if p)


def _search_text(d, args):
    if args.full:
        return None
    out = []
    for r in d.get("queries", [d]):
        out.append(f"# {r['query']}: {r['total']}" if "query" in r else f"# {r['total']}")
        out += map(_line, r["items"])
        if r["next_offset"] is not None:
            out.append(f"… siguen más: --offset {r['next_offset']}")
    return "\n".join(out)


def conflicts(args, ctx):
    with open_index(args, ctx) as ix:
        return _page(ix.conflicts(source=args.source, **_limits(args)), args)


def where(args, ctx):
    key = Key.parse(args.key)
    with open_index(args, ctx) as ix:
        items = ix.where(key)
    if not items:
        raise S4Error("RESOURCE_NOT_FOUND", f"{key} no está en el índice", key=str(key))
    return {"key": str(key), "items": items}


def register(sub):
    g = group(sub, "index", "índice de paquetes del juego y de mods")

    def cmd(name, func, help):
        p = command(g, name, func, help)
        p.add_argument("--db", help="fichero del índice (config index_path)")
        return p

    p = cmd("build", build, "indexa carpetas (incremental)")
    p.add_argument("--folder", action="append", help="etiqueta=carpeta (por defecto game y mods de la config)")
    p.add_argument("--force", action="store_true", help="reindexa todo")
    p.add_argument("--display", action="store_true", help="muestra una barra de progreso en stderr (necesita tqdm)")
    p = cmd("search", search, "busca recursos (una línea por recurso, sin repetir)")
    p.add_argument("query", nargs="*", help="nombres que buscar, cada uno como nombre o tipo:nombre")
    p.add_argument("--full", action="store_true", help="JSON con todos los campos y cada paquete donde está")
    add_text(p, _search_text)
    p.add_argument("--name")
    p.add_argument("--type")
    p.add_argument("--instance", help="hex o d:decimal")
    p.add_argument("--text", help="texto de las tablas STBL")
    p.add_argument("--source")
    add_page(p)
    p = cmd("conflicts", conflicts, "claves presentes en varios paquetes")
    p.add_argument("--source")
    add_page(p)
    cmd("where", where, "en qué paquetes está una clave").add_argument("key")
