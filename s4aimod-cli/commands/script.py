"""script: find, show, info, strings, disasm, decompile, compile, new (.ts4script files and game scripts)."""

import os

from ..core.errors import S4Error
from ..res import scripts, scriptview
from .common import add_page, add_text, add_write, atomic_write, command, cut, finish, group, page, target
from .index import index_path


def _warn_modules(ctx, modules):
    for m in modules:
        if m.get("error"):
            ctx.warn(f"{m['module']}: {m['error'].get('message')}")


def info(args, ctx):
    out = scripts.inspect(args.script)
    _warn_modules(ctx, out["modules"])
    return out


def strings(args, ctx):
    return page(scripts.strings(args.script, args.module), args)


def _archives(args, ctx):
    """Zips to search in: those of --script or, failing that, the game's."""
    if args.script:
        return args.script
    game = ctx.config.get("game_folder")
    if not game:
        raise S4Error("USAGE", "indica --script FICHERO o configura game_folder")
    folder = os.path.join(game, "Data", "Simulation", "Gameplay")
    found = [p for p in (os.path.join(folder, n + ".zip") for n in ("simulation", "core", "base"))
             if os.path.isfile(p)]
    if not found:
        raise S4Error("FILE_NOT_FOUND", f"no hay scripts del juego en {folder}", path=folder)
    return found


def find(args, ctx):
    res = scriptview.find(_archives(args, ctx), args.name, args.partial)
    if not res["defined"] and not res["used"]:
        raise S4Error("ITEM_NOT_FOUND", f"ningún script nombra: {args.name}",
                      hint=None if args.partial else "prueba con --partial")
    return {"name": args.name, "defined": page(res["defined"], args), "used": page(res["used"], args)}


def _find_text(d, args):
    out = []
    for title, key in (("DEFINE", "defined"), ("USA", "used")):
        part = d[key]
        if not part["total"]:
            continue
        out.append(f"{title} ({part['total']})")
        for i in part["items"]:
            if key == "defined":
                sign = f"({', '.join(i['args'])})" if i["args"] is not None else ""
                out.append(f"{i['kind']} {i['module']}.{i['name']}{sign}")
            else:
                rest = len(i["in"]) - 8
                out.append(f"{i['module']}: {', '.join(i['in'][:8])}{f' (+{rest})' if rest > 0 else ''}")
        if part["next_offset"] is not None:
            out.append(f"… siguen más: --offset {part['next_offset']}")
    return "\n".join(out)


def show(args, ctx):
    cache = None if args.script else os.path.join(os.path.dirname(index_path(ctx.config)), "scripts")
    tools = {}
    try:
        tools = {"python37": ctx.need("python37"), "unpyc3": ctx.need("unpyc3"),
                 "stdlib": ctx.config.get("python37_stdlib")}
    except S4Error as e:
        ctx.warn(f"{e.message}: se enseña el bytecode")
    items, errors = scriptview.show(_archives(args, ctx), args.target, tools, cache, args.full)
    if not items:
        raise errors[0]
    for e in errors:
        ctx.warn(e.message)
    for i in items:
        i["text"], i["more_lines"] = cut(i["text"], args.limit)
    return {"items": items}


def _show_text(d, args):
    out = []
    for i in d["items"]:
        note = {"disasm": " (bytecode: no se pudo descompilar)", "outline": " (esquema)"}.get(i["form"], "")
        out.append(f"# {i['target']}{note}\n{i['text']}")
        if i["more_lines"]:
            out.append(f"… {i['more_lines']} líneas más (--limit 0 las enseña todas)")
    return "\n".join(out)


def disasm(args, ctx):
    return page(scripts.disasm(args.script, args.module, args.function), args)


def decompile(args, ctx):
    if not args.out:
        raise S4Error("USAGE", "indica --out CARPETA")
    if os.path.exists(args.out) and not os.path.isdir(args.out):
        raise S4Error("BAD_VALUE", "--out debe ser una carpeta", path=args.out)
    if os.path.isdir(args.out) and os.listdir(args.out) and not args.force:
        raise S4Error("EXISTS", f"la carpeta no está vacía: {args.out}", path=args.out)
    ctx.guard_write(args.out)
    modules = scripts.inspect(args.script)["modules"]
    for m in modules:
        ctx.guard_write(os.path.join(args.out, m["path"]))
    if args.dry_run:
        wanted = args.module or [m["module"] for m in modules]
        return {"path": os.path.abspath(args.out), "written": False, "dry_run": True,
                "changes": [{"action": "decompile", "module": n} for n in wanted]}
    res = scripts.decompile(args.script, args.out, ctx.need("python37"), ctx.need("unpyc3"),
                            stdlib=ctx.config.get("python37_stdlib"), modules=args.module)
    for m in res["modules"]:
        if not m["ok"]:
            ctx.warn(f"{m['module']}: {(m.get('error') or {}).get('message', 'no decompilado')}")
        elif m.get("valid_syntax") is False:
            ctx.warn(f"{m['module']}: el código decompilado no compila; revísalo")
        if m.get("failed_functions"):
            ctx.warn(f"{m['module']}: funciones sin descompilar: " + ", ".join(m["failed_functions"][:20]))
    if res["failed_count"] and not res["ok_count"]:
        raise S4Error("TOOL_FAILED", "no se pudo decompilar ningún módulo", modules=res["modules"][:20])
    return {"path": res["out"], "size": sum(os.path.getsize(m["output"]) for m in res["modules"] if m["ok"]),
            "written": True,
            "changes": [{"action": "write", "file": m["output"]} for m in res["modules"] if m["ok"]], **res}


def compile_(args, ctx):
    path = target(args, ctx)
    if not os.path.isdir(args.src):
        raise S4Error("FILE_NOT_FOUND", f"no existe la carpeta: {args.src}", path=args.src)
    changes = [{"action": "compile", "source": os.path.abspath(args.src)}]
    if args.dry_run:
        return finish(args, ctx, path, changes, None)
    extra = {}

    def write(out):
        r = scripts.compile_dir(args.src, out, ctx.need("python37"), stdlib=ctx.config.get("python37_stdlib"),
                                include_sources=args.include_sources)
        extra.update(modules=r["modules"], members=r["members"], skipped=r["skipped"])
        if r["skipped"]:
            ctx.warn("ficheros que no son .py y no se empaquetan: " + ", ".join(map(str, r["skipped"][:20])))
    res = finish(args, ctx, path, changes, write)
    res.update(extra)
    return res


def new(args, ctx):
    creator = args.creator or ctx.config.get("creator_name") or "Creator"
    path = target(args, ctx)
    data = scripts.template(args.name, creator).encode("utf-8")
    return finish(args, ctx, path, [{"action": "create", "name": args.name, "creator": creator}],
                  lambda p: atomic_write(p, data))


def register(sub):
    g = group(sub, "script", "scripts .ts4script (Python 3.7)")

    def cmd(name, func, help):
        p = command(g, name, func, help)
        p.add_argument("script", help="fichero .ts4script")
        return p

    def reader(name, func, help, render):
        p = command(g, name, func, help)
        p.add_argument("--script", action="append", help="otro .ts4script o zip (por defecto, los del juego)")
        add_text(p, render)
        return p

    p = reader("find", find, "qué módulos definen y usan un nombre", _find_text)
    p.add_argument("name", help="nombre exacto de clase, función, atributo o texto")
    p.add_argument("--partial", action="store_true", help="también nombres que lo contengan")
    add_page(p, 40)
    p = reader("show", show, "código de una función, o esquema de una clase o módulo", _show_text)
    p.add_argument("target", nargs="+", help="módulo[.Clase[.método]]")
    p.add_argument("--full", action="store_true", help="código completo también de clases y módulos")
    p.add_argument("--limit", type=int, default=400, help="máximo de líneas de cada uno (0 = todas)")

    cmd("info", info, "módulos, imports, funciones, inyecciones y comandos")
    p = cmd("strings", strings, "constantes de texto")
    p.add_argument("--module")
    add_page(p, 200)
    p = cmd("disasm", disasm, "bytecode de un módulo")
    p.add_argument("--module", required=True)
    p.add_argument("--function")
    add_page(p, 500)
    p = cmd("decompile", decompile, "a .py (necesita Python 3.7 y unpyc3; --out carpeta)")
    p.add_argument("--module", action="append", help="solo estos módulos")
    add_write(p, in_place=False)
    p = command(g, "compile", compile_, "carpeta de fuentes -> .ts4script (--out)")
    p.add_argument("src")
    p.add_argument("--include-sources", action="store_true")
    add_write(p, in_place=False)
    p = command(g, "new", new, "script de partida con inject_to")
    p.add_argument("name")
    p.add_argument("--creator")
    add_write(p, in_place=False)
