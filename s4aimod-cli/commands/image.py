"""image: info, export, import."""

from ..core import types
from ..core.compat import removeprefix
from ..core.dbpf import Key, Package
from ..core.errors import S4Error
from ..res import images
from .common import (add_write, atomic_write, command, edit_package, finish, group, guard, put_change, read_file,
                     real_changes, resolve, target)


def info(args, ctx):
    with Package.open(args.package) as p:
        e = resolve(p, args.selector, ("image",))
        data = p.data(e)
    with guard(str(e.key)):
        return {"key": str(e.key), "type": types.name(e.key.type), "size": len(data), **images.info(data)}


def export(args, ctx):
    if not args.out:
        raise S4Error("USAGE", "indica --out FICHERO.png|.dds")
    ext = args.out.lower().rsplit(".", 1)[-1]
    if ext not in ("png", "dds"):
        raise S4Error("BAD_VALUE", "--out debe terminar en .png o .dds")
    path = target(args, ctx, args.package)
    with Package.open(args.package) as p:
        e = resolve(p, args.selector, ("image",))
        data = p.data(e)
    with guard(str(e.key)):
        out = images.to_png(data) if ext == "png" else images.to_dds(data)
    return finish(args, ctx, path, [{"action": "export", "key": str(e.key), "format": ext}],
                  lambda x: atomic_write(x, out))


def import_(args, ctx):
    key = Key.parse(args.key)
    raw = read_file(removeprefix(args.file, "@"))
    with guard(args.file):
        data = images.import_as(raw, key.type, args.format, not args.no_mips)
    return edit_package(args, ctx, args.package, lambda p: real_changes([put_change(p, key, data)]))


def register(sub):
    g = group(sub, "image", "imágenes")

    def cmd(name, func, help):
        p = command(g, name, func, help)
        p.add_argument("package")
        p.add_argument("selector", help="T:G:I o instancia")
        return p

    cmd("info", info, "formato y tamaño")
    add_write(cmd("export", export, "a PNG o DDS (--out)"), in_place=False)
    p = command(g, "import", import_, "PNG/DDS -> recurso")
    p.add_argument("file")
    p.add_argument("--key", required=True, help="T:G:I (dst_image, rle2_image, …)")
    p.add_argument("--format", choices=["DXT1", "DXT5"], default="DXT5")
    p.add_argument("--no-mips", action="store_true")
    p.add_argument("--package", help="paquete de entrada (sin él se crea)")
    add_write(p)
