"""Common pieces: context, parser, inputs, selectors, writing and views."""

import argparse
import contextlib
import hashlib
import html
import json
import os
import re
import shutil
import struct
import sys
import tempfile
import xml.etree.ElementTree as ET

from .. import config, workspace
from ..core import types
from ..core.compat import realpath
from ..core.dbpf import Key, Package
from ..core.errors import S4Error
from ..core.hashing import fnv32, fnv64, high_bit64
from ..res import casp, namemap, objects, simdata, stbl, tuning


# ---------------------------------------------------------------- context
class Ctx:
    def __init__(self, config_path=None, debug=False, depth=0):
        self.warnings, self.config_path, self.debug, self.depth = [], config.resolve_path(config_path), debug, depth
        self.explicit = config_path is not None         # --config: inherited in `batch`
        self.reload()

    def warn(self, msg):
        self.warnings.append(msg)

    def reload(self):
        self._user = None

    @property
    def user_config(self):
        if self._user is None:
            self._user = config.load(self.config_path)
        return self._user

    @property
    def workspace_root(self):
        return workspace.find()

    @property
    def config(self):
        """Effective values."""
        return dict(self.user_config)

    def need(self, key):
        """Path of a configured external tool."""
        v = config.tool(self.config, key)
        if not v or not os.path.exists(v):
            raise S4Error("TOOL_MISSING", f"falta '{key}' ({config.tool_fix(key)})",
                          config_key=key, value=v, config=self.config_path)
        return v

    def guard_write(self, path, games=()):
        """Nothing is ever written inside the game folder (the configured one and those in `games`)."""
        real = lambda p: os.path.normcase(realpath(p))
        for game in (self.user_config.get("game_folder"), *games):
            if not game:
                continue
            p, g = real(path), real(game)
            try:
                inside = os.path.commonpath([p, g]) == g
            except ValueError:          # another drive
                inside = False
            if inside:
                raise S4Error("PROTECTED_PATH", "la ruta está dentro de la carpeta del juego", path=str(path),
                              game_folder=game)


# ---------------------------------------------------------------- parser
class Parser(argparse.ArgumentParser):
    def __init__(self, *a, **kw):
        kw.setdefault("allow_abbrev", False)
        super().__init__(*a, **kw)

    def error(self, message):
        raise S4Error("USAGE", message, usage=self.format_usage().strip())


def global_flags():
    p = argparse.ArgumentParser(add_help=False)
    p.add_argument("--pretty", action="store_true", default=argparse.SUPPRESS, help="JSON indentado")
    p.add_argument("--debug", action="store_true", default=argparse.SUPPRESS, help="traza en stderr")
    p.add_argument("--config", default=argparse.SUPPRESS, help="fichero de configuración")
    return p


def command(sub, name, func, help):
    p = sub.add_parser(name, help=help, description=help, parents=[global_flags()])
    p.set_defaults(_func=func, _cmd=p.prog.split(" ", 1)[1])
    return p


def group(sub, name, help):
    p = sub.add_parser(name, help=help, description=help, parents=[global_flags()])
    return p.add_subparsers(dest=f"_{name}", metavar="SUBCOMANDO", required=True)


def add_page(p, limit=100):
    p.add_argument("--limit", type=int, default=limit, help=f"máximo de elementos (0 = todos; por defecto {limit})")
    p.add_argument("--offset", type=int, default=0, help="primer elemento")


def add_write(p, in_place=True, out_help="fichero o carpeta de salida"):
    p.add_argument("--out", help=out_help)
    if in_place:
        p.add_argument("--in-place", action="store_true", help="modifica la entrada (deja un .bak)")
    p.add_argument("--force", action="store_true", help="sobrescribe --out si existe")
    p.add_argument("--dry-run", action="store_true", help="informa sin escribir nada")


def add_text(p, render):
    """The command writes readable text, `render(data, args)`, except with --json or --pretty. If it returns None, JSON."""
    p.add_argument("--json", action="store_true", help="JSON en vez de texto")
    p.set_defaults(_text=render)


def cut(text, limit):
    """(first `limit` lines, how many are left out); 0 = all."""
    if limit < 0:
        raise S4Error("BAD_VALUE", "--limit no puede ser negativo")
    lines = text.split("\n")
    if not limit or len(lines) <= limit:
        return text, 0
    return "\n".join(lines[:limit]), len(lines) - limit


def page(items, args, key="items"):
    if args.limit < 0 or args.offset < 0:
        raise S4Error("BAD_VALUE", "--limit y --offset no pueden ser negativos")
    end = len(items) if not args.limit else args.offset + args.limit
    return {"total": len(items), "offset": args.offset, key: items[args.offset:end],
            "next_offset": end if end < len(items) else None}


# ---------------------------------------------------------------- inputs
def read_file(path, limit=1 << 29):
    if not os.path.isfile(path):
        raise S4Error("FILE_NOT_FOUND", f"no existe el fichero: {path}", path=str(path))
    if os.path.getsize(path) > limit:
        raise S4Error("BAD_VALUE", "fichero demasiado grande", path=str(path), limit=limit)
    with open(path, "rb") as f:
        return f.read()


def read_stdin():
    return sys.stdin.buffer.read()


def decode_text(data, what):
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError as e:
        raise S4Error("BAD_FORMAT", f"{what} no es UTF-8: {e}") from None


def text_input(value):
    """Literal, @file or - (stdin)."""
    if value == "-":
        return decode_text(read_stdin(), "stdin")
    if value.startswith("@"):
        return decode_text(read_file(value[1:]), value[1:])
    return value


def parse_json(text):
    try:
        return json.loads(text)
    except (ValueError, RecursionError) as e:
        raise S4Error("BAD_VALUE", f"JSON no válido: {e}") from None


def json_input(value):
    return parse_json(text_input(value))


def parse_int(text, bits=64, what="número"):
    """Decimal with d: prefix, otherwise hexadecimal (with or without 0x)."""
    t = str(text).strip().lower()
    try:
        v = int(t[2:], 10) if t.startswith("d:") else int(t, 16)
    except ValueError:
        raise S4Error("BAD_VALUE", f"{what} no válido: {text}", expected="hex o d:decimal") from None
    if not 0 <= v < 1 << bits:
        raise S4Error("BAD_VALUE", f"{what} fuera de rango: {text}")
    return v


# ---------------------------------------------------------------- resources
@contextlib.contextmanager
def guard(what):
    """Any failure interpreting foreign data is BAD_FORMAT, never a traceback."""
    try:
        yield
    except S4Error:
        raise
    except (struct.error, ET.ParseError, ArithmeticError, LookupError, ValueError, TypeError, AttributeError,
            RecursionError, MemoryError, StopIteration) as e:
        raise S4Error("BAD_FORMAT", f"{what}: datos no válidos ({type(e).__name__}: {e})") from None


def live(pkg):
    return [e for e in pkg.entries if not e.deleted]


def candidates(entries):
    return [{"key": str(e.key), "type": types.name(e.key.type)} for e in entries[:50]]


def is_instance(sel):
    s = sel.strip().lower()
    return bool(re.fullmatch(r"d:\d+|(0x)?[0-9a-f]{1,16}", s))


def resolve(pkg, sel, kinds=None):
    """Selector -> Entry. `kinds` limits the accepted types."""
    if is_instance(sel):
        inst = parse_int(sel, 64, "instancia")
        hits = [e for e in live(pkg) if e.key.instance == inst
                and (not kinds or types.kind(e.key.type) in kinds)]
    else:
        key = Key.parse(sel)
        hits = [e for e in live(pkg) if e.key == key][:1]
        if hits and kinds and types.kind(key.type) not in kinds:
            raise S4Error("BAD_VALUE", f"{key} no es un recurso de clase {'/'.join(kinds)}", key=str(key))
    if not hits:
        raise S4Error("RESOURCE_NOT_FOUND", f"ningún recurso coincide con: {sel}", selector=sel)
    if len(hits) > 1:
        raise S4Error("AMBIGUOUS", f"varios recursos coinciden con: {sel}", candidates=candidates(hits))
    return hits[0]


def add_filters(p):
    p.add_argument("--type", help="nombre o id de tipo")
    p.add_argument("--group", help="grupo (hex)")
    p.add_argument("--instance", help="instancia (hex o d:decimal)")
    p.add_argument("--kind", choices=types.KINDS, help="clase de recurso")
    p.add_argument("--name", help="texto contenido en el nombre")


def has_filters(args):
    return any(getattr(args, n) is not None for n in ("type", "group", "instance", "kind", "name"))


def filtered(pkg, args, names=None):
    out = live(pkg)
    if args.type is not None:
        t = types.parse(args.type)
        out = [e for e in out if e.key.type == t]
    if args.group is not None:
        g = parse_int(args.group, 32, "grupo")
        out = [e for e in out if e.key.group == g]
    if args.instance is not None:
        i = parse_int(args.instance, 64, "instancia")
        out = [e for e in out if e.key.instance == i]
    if args.kind is not None:
        out = [e for e in out if types.kind(e.key.type) == args.kind]
    if args.name is not None:
        names = names_of(pkg) if names is None else names
        out = [e for e in out if args.name.lower() in names.get(e.key.instance, "").lower()]
    return out


_N = re.compile(rb'<[IM]\s[^>]*?(?<![\w.])n="([^"]*)"')


def names_of(pkg, instances=None):
    """instance -> name, from the name maps and the `n` of the tunings."""
    out = {}
    for e in live(pkg):
        k = types.kind(e.key.type)
        if k != "namemap" and not (k == "tuning" and (instances is None or e.key.instance in instances)):
            continue
        try:
            with guard(str(e.key)):
                d = pkg.data(e)
                if k == "namemap":
                    for i, n in namemap.decode(d).items():
                        out.setdefault(int(i, 16), n)
                else:
                    m = _N.search(d[:4000])
                    if m:
                        out[e.key.instance] = html.unescape(m.group(1).decode("utf-8", "replace"))
        except S4Error:
            continue
    return out


def describe(e, names):
    return {"key": str(e.key), **types.fields(e.key.type),
            "size": e.memsize, "stored_size": e.size if e._new is None else len(e._new),
            "name": names.get(e.key.instance)}


def resource_json(key, data):
    """JSON view of a resource according to its class; None if there is no decoder."""
    k = types.kind(key.type)
    with guard(str(key)):
        if k in ("tuning", "xml"):
            root = tuning.parse(data)
            return {"header": tuning.header(root), "xml": decode_text(data, str(key))}
        if k == "stbl":
            rows = stbl.decode(data)
            return {"locale": stbl.locale(key.instance), "count": len(rows), "strings": stbl_rows(rows)}
        if k == "simdata":
            return simdata.decode(data)
        if k == "casp":
            return casp.Casp(data).as_dict()
        if k == "objd":
            return objects.Objd(data).as_dict()
        if k == "cobj":
            return objects.cobj_read(data)
        if k == "namemap":
            return namemap.decode(data)
    return None


def stbl_rows(rows):
    return [{"key": f"0x{k:08X}", "text": t, "flags": f} for k, f, t in rows]


def raw_meta(data):
    return {"size": len(data), "sha1": hashlib.sha1(data).hexdigest(), "head": data[:32].hex()}


def to_json_bytes(obj):
    return (json.dumps(obj, ensure_ascii=False, indent=2) + "\n").encode("utf-8", "backslashreplace")


def name_instance(name, bits=64):
    """Instance of custom content: hash of the name with the high bit."""
    return high_bit64(name) if bits == 64 else fnv32(name) | 0x80000000


# ---------------------------------------------------------------- writing
def atomic_write(path, data):
    folder = os.path.dirname(os.path.abspath(path))
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".s4aimod-", suffix=".tmp", dir=folder)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def same_file(a, b):
    n = lambda p: os.path.normcase(realpath(p))
    return n(a) == n(b)


def target(args, ctx, source=None):
    """Validates --out/--in-place and returns the path to write."""
    in_place = getattr(args, "in_place", False)
    if bool(args.out) == bool(in_place):
        raise S4Error("USAGE", "indica --out RUTA o --in-place (uno de los dos)"
                      if hasattr(args, "in_place") else "indica --out RUTA")
    if in_place:
        if not source:
            raise S4Error("USAGE", "--in-place necesita un paquete de entrada")
        path = source
    else:
        path = args.out
        if source and same_file(path, source):
            raise S4Error("USAGE", "--out es la propia entrada; usa --in-place")
        if os.path.isdir(path):
            raise S4Error("BAD_VALUE", "--out es una carpeta", path=path)
        if os.path.exists(path) and not args.force:
            raise S4Error("EXISTS", f"ya existe: {path}", path=path)
    ctx.guard_write(path)
    return path


def backup(ctx, path, folder=None):
    """Copies `path` to a free .bak, beside it or in `folder`."""
    base = os.path.join(folder, os.path.basename(path)) if folder else path
    n, bak = 0, base + ".bak"
    while os.path.exists(bak):
        n += 1
        bak = f"{base}.bak{n}"
    ctx.guard_write(bak)
    if folder:
        os.makedirs(folder, exist_ok=True)
    shutil.copy2(path, bak)
    return bak


def finish(args, ctx, path, changes, writer, **extra):
    """Runs (or simulates) the write and returns the report."""
    in_place = getattr(args, "in_place", False)
    res = {"path": os.path.abspath(path), "size": None, "changes": changes, "written": False, **extra}
    if args.dry_run:
        res["dry_run"] = True
        return res
    if in_place and not changes:
        return res
    if in_place:
        res["backup"] = backup(ctx, path)
    writer(path)
    res.update(size=os.path.getsize(path), written=True)
    return res


def write_bytes(args, ctx, data, source=None, changes=None, **extra):
    path = target(args, ctx, source)
    return finish(args, ctx, path, changes if changes is not None else [f"escribe {len(data)} bytes"],
                  lambda p: atomic_write(p, data), **extra)


def edit_package(args, ctx, source, fn):
    """Opens (or creates) a package, applies fn(pkg) -> changes[, extra] and saves it."""
    path = target(args, ctx, source)
    pkg = Package.open(source) if source else Package()
    try:
        r = fn(pkg)
        changes, extra = r if isinstance(r, tuple) else (r, {})
        return finish(args, ctx, path, changes, pkg.save, **extra)
    finally:
        pkg.close()


def put_change(pkg, key, data):
    return {"action": pkg.put(key, data), "key": str(key), "size": len(data)}


def real_changes(changes):
    return [c for c in changes if c.get("action") != "unchanged"]


def edit_resource(args, ctx, sel, kinds, fn):
    """Edits a resource: fn(data, entry, pkg) -> new bytes."""
    def run(pkg):
        e = resolve(pkg, sel, kinds)
        data = pkg.data(e)
        with guard(str(e.key)):
            new = fn(data, e, pkg)
        return real_changes([put_change(pkg, e.key, new)])
    return edit_package(args, ctx, args.package, run)
