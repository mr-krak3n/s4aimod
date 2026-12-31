"""capabilities, schema, batch, hash and types."""

import argparse
import importlib.util
import os

from .. import __version__, config
from ..core import hashing, types
from ..core.compat import removeprefix
from ..core.errors import CODES, EXIT, S4Error
from .common import add_page, command, json_input, page

FORMATS = [  # (format, read, write, notes)
    ("package (DBPF 2.x)", True, True, "recursos no tocados byte a byte"),
    ("tuning XML", True, True, ""), ("stbl v5", True, True, ""), ("simdata 0x100/0x101", True, True, ""),
    ("cas_part 27-52", True, True, "solo campos editables"), ("object_definition", True, True, ""),
    ("object_catalog", True, True, "name_key, description_key y price"),
    ("name_map", True, True, "vía merge/put"), ("combined_tuning", True, False, "extracción con `override`"),
    ("dst/dds/rle2/rles image", True, True, "exportar/importar PNG necesita Pillow"),
    ("lrle/jpeg image", True, False, ""), ("snr/sns audio", True, True, "exportar a WAV necesita ffmpeg"),
    ("modl/mlod/geom mesh", True, True, "editar una malla existente; .blend necesita Blender"),
    ("ts4script (Python 3.7)", True, True, "compile/decompile necesitan Python 3.7"),
]


def leaves(parser, prefix=()):
    """(name, parser) of each executable command."""
    subs = [a for a in parser._actions if isinstance(a, argparse._SubParsersAction)]
    if not subs:
        yield " ".join(prefix), parser
        return
    for name, p in subs[0].choices.items():
        yield from leaves(p, (*prefix, name))


def _arg(a):
    o = {"name": a.dest, "flags": a.option_strings, "help": a.help}
    if isinstance(a, (argparse._StoreTrueAction, argparse._StoreFalseAction)):
        o["kind"] = "flag"
    else:
        o["kind"] = "option" if a.option_strings else "positional"
        o["type"] = a.type.__name__ if a.type else "str"
        if a.nargs is not None:
            o["nargs"] = a.nargs
        if isinstance(a, argparse._AppendAction):
            o["repeatable"] = True
        if a.choices:
            o["choices"] = list(a.choices)
    o["required"] = a.required if a.option_strings else a.nargs not in ("?", "*")
    if a.default not in (None, False, argparse.SUPPRESS):
        o["default"] = a.default
    return o


def describe_parser(name, p):
    return {"command": name, "help": p.description,
            "args": [_arg(a) for a in p._actions if not isinstance(a, argparse._HelpAction)]}


def capabilities(args, ctx):
    from ..cli import build_parser
    tools = {}
    for k in ("python37", "python37_stdlib", "unpyc3", "ffmpeg", "blender"):
        v = ctx.config.get(k)
        tools[k] = {"configured": v, "found": bool(v and os.path.exists(v))}
    for k in ("python37", "unpyc3", "ffmpeg", "blender"):  # the interpreter itself, the bundled one and the one on the PATH
        path = config.tool(ctx.config, k)
        if path and not ctx.config.get(k):
            tools[k].update(found=os.path.exists(path), path=path)
    tools["pillow"] = {"found": importlib.util.find_spec("PIL") is not None}
    return {"name": "s4aimod-cli", "version": __version__,
            "commands": [{"command": n, "help": p.description} for n, p in leaves(build_parser())],
            "global_flags": ["--pretty", "--debug", "--config"],
            "formats": [dict(zip(("format", "read", "write", "notes"), f)) for f in FORMATS],
            "tools": tools, "config_path": ctx.config_path, "workspace": ctx.workspace_root,
            "exit_codes": EXIT,
            "error_codes": {c: {"exit_code": EXIT[k], "meaning": m} for c, (k, m) in CODES.items()}}


def schema(args, ctx):
    from ..cli import build_parser
    want = " ".join(args.command)
    hits = [describe_parser(n, p) for n, p in leaves(build_parser())
            if not want or n == want or n.startswith(want + " ")]
    if not hits:
        raise S4Error("ITEM_NOT_FOUND", f"no existe el comando: {want}")
    return {"commands": hits}


def batch(args, ctx):
    from ..cli import run
    if ctx.depth:
        raise S4Error("USAGE", "batch no se puede anidar")
    jobs = json_input(args.file if args.file == "-" else "@" + removeprefix(args.file, "@"))
    if not isinstance(jobs, list) or not all(
            isinstance(j, list) and all(isinstance(x, str) for x in j) for j in jobs):
        raise S4Error("BAD_VALUE", "se esperaba una lista JSON de listas de argumentos")
    results, failed, code = [], None, 0
    for i, argv in enumerate(jobs):
        env, rc = run(argv, config_path=ctx.config_path if ctx.explicit else None, debug=ctx.debug, depth=1)
        if env is None:                      # --help / --version
            env = {"ok": True, "command": None, "data": None, "warnings": []}
        results.append(env)
        if rc:
            if failed is None:
                failed, code = (i, env["error"]), rc
            if not args.keep_going:
                break
    data = {"total": len(jobs), "run": len(results), "failed": sum(not r["ok"] for r in results), "results": results}
    if failed:
        e = S4Error(failed[1]["code"], f"falló el comando {failed[0]} del lote: {failed[1]['message']}",
                    index=failed[0])
        e.data = data
        raise e
    return data


def hash_(args, ctx):
    out = {"text": args.text}
    for name, bits in (("fnv32", 32), ("fnv24", 24), ("fnv56", 56), ("fnv64", 64),
                       ("high_bit32", 32), ("high_bit64", 64)):
        v = getattr(hashing, name)(args.text)
        out[name] = {"hex": f"{v:0{bits // 4}X}", "dec": str(v)}
    return out


def types_(args, ctx):
    rows = types.table()
    if args.filter:
        f = args.filter.lower()
        rows = [r for r in rows if f in r["name"] or f in r["id"].lower()]
    if args.kind:
        rows = [r for r in rows if r["kind"] == args.kind]
    return page(rows, args)


def register(sub):
    command(sub, "capabilities", capabilities, "versión, comandos, formatos, herramientas y códigos de error")
    p = command(sub, "schema", schema, "argumentos de los comandos en JSON")
    p.add_argument("command", nargs="*", help="comando o grupo (vacío = todos)")
    p = command(sub, "batch", batch, "ejecuta una lista JSON de argv")
    p.add_argument("file", help="fichero JSON o - (stdin)")
    p.add_argument("--keep-going", action="store_true", help="no parar en el primer fallo")
    p = command(sub, "hash", hash_, "hashes FNV de un texto")
    p.add_argument("text")
    p = command(sub, "types", types_, "tabla de tipos de recurso")
    p.add_argument("filter", nargs="?", help="texto en nombre o id")
    p.add_argument("--kind", choices=types.KINDS)
    add_page(p, 0)
