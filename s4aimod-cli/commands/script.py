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
        raise S4Error("USAGE", "give --script FILE or configure game_folder")
    folder = os.path.join(game, "Data", "Simulation", "Gameplay")
    found = [p for p in (os.path.join(folder, n + ".zip") for n in ("simulation", "core", "base"))
             if os.path.isfile(p)]
    if not found:
        raise S4Error("FILE_NOT_FOUND", f"there are no game scripts in {folder}", path=folder)
    return found


def find(args, ctx):
    res = scriptview.find(_archives(args, ctx), args.name, args.partial)
    if not res["defined"] and not res["used"]:
        raise S4Error("ITEM_NOT_FOUND", f"no script names: {args.name}",
                      hint=None if args.partial else "try --partial")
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
            out.append(f"… there are more: --offset {part['next_offset']}")
    return "\n".join(out)


def show(args, ctx):
    cache = None if args.script else os.path.join(os.path.dirname(index_path(ctx.config)), "scripts")
    tools = {}
    try:
        tools = {"python37": ctx.need("python37"), "unpyc3": ctx.need("unpyc3"),
                 "stdlib": ctx.config.get("python37_stdlib")}
    except S4Error as e:
        ctx.warn(f"{e.message}: the bytecode is shown")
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
        note = {"disasm": " (bytecode: could not decompile)", "outline": " (outline)"}.get(i["form"], "")
        out.append(f"# {i['target']}{note}\n{i['text']}")
        if i["more_lines"]:
            out.append(f"… {i['more_lines']} more lines (--limit 0 shows them all)")
    return "\n".join(out)


def disasm(args, ctx):
    return page(scripts.disasm(args.script, args.module, args.function), args)


def decompile(args, ctx):
    if not args.out:
        raise S4Error("USAGE", "give --out FOLDER")
    if os.path.exists(args.out) and not os.path.isdir(args.out):
        raise S4Error("BAD_VALUE", "--out must be a folder", path=args.out)
    if os.path.isdir(args.out) and os.listdir(args.out) and not args.force:
        raise S4Error("EXISTS", f"the folder is not empty: {args.out}", path=args.out)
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
            ctx.warn(f"{m['module']}: {(m.get('error') or {}).get('message', 'not decompiled')}")
        elif m.get("valid_syntax") is False:
            ctx.warn(f"{m['module']}: the decompiled code does not compile; check it")
        if m.get("failed_functions"):
            ctx.warn(f"{m['module']}: functions not decompiled: " + ", ".join(m["failed_functions"][:20]))
    if res["failed_count"] and not res["ok_count"]:
        raise S4Error("TOOL_FAILED", "no module could be decompiled", modules=res["modules"][:20])
    return {"path": res["out"], "size": sum(os.path.getsize(m["output"]) for m in res["modules"] if m["ok"]),
            "written": True,
            "changes": [{"action": "write", "file": m["output"]} for m in res["modules"] if m["ok"]], **res}


def compile_(args, ctx):
    path = target(args, ctx)
    if not os.path.isdir(args.src):
        raise S4Error("FILE_NOT_FOUND", f"the folder does not exist: {args.src}", path=args.src)
    changes = [{"action": "compile", "source": os.path.abspath(args.src)}]
    if args.dry_run:
        return finish(args, ctx, path, changes, None)
    extra = {}

    def write(out):
        r = scripts.compile_dir(args.src, out, ctx.need("python37"), stdlib=ctx.config.get("python37_stdlib"),
                                include_sources=args.include_sources)
        extra.update(modules=r["modules"], members=r["members"], skipped=r["skipped"])
        if r["skipped"]:
            ctx.warn("files that are not .py and are not packaged: " + ", ".join(map(str, r["skipped"][:20])))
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
        p.add_argument("script", help=".ts4script file")
        return p

    def reader(name, func, help, render):
        p = command(g, name, func, help)
        p.add_argument("--script", action="append", help="another .ts4script or zip (default: the game's)")
        add_text(p, render)
        return p

    p = reader("find", find, "which modules define and use a name", _find_text)
    p.add_argument("name", help="exact name of a class, function, attribute or text")
    p.add_argument("--partial", action="store_true", help="also names that contain it")
    add_page(p, 40)
    p = reader("show", show, "code of a function, or outline of a class or module", _show_text)
    p.add_argument("target", nargs="+", help="module[.Class[.method]]")
    p.add_argument("--full", action="store_true", help="full code of classes and modules too")
    p.add_argument("--limit", type=int, default=400, help="maximum lines of each one (0 = all)")

    cmd("info", info, "modules, imports, functions, injections and commands")
    p = cmd("strings", strings, "string constants")
    p.add_argument("--module")
    add_page(p, 200)
    p = cmd("disasm", disasm, "bytecode of a module")
    p.add_argument("--module", required=True)
    p.add_argument("--function")
    add_page(p, 500)
    p = cmd("decompile", decompile, "to .py (needs Python 3.7 and unpyc3; --out folder)")
    p.add_argument("--module", action="append", help="only these modules")
    add_write(p, in_place=False)
    p = command(g, "compile", compile_, "source folder -> .ts4script (--out)")
    p.add_argument("src")
    p.add_argument("--include-sources", action="store_true")
    add_write(p, in_place=False)
    p = command(g, "new", new, "starter script with inject_to")
    p.add_argument("name")
    p.add_argument("--creator")
    add_write(p, in_place=False)
