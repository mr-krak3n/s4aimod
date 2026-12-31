"""tray: list, copy. Households of the game library; never modifies the existing ones."""

import os

from ..core.errors import S4Error
from ..game import tray
from .common import add_page, atomic_write, command, group, page, parse_int
from .save import load_schema


def tray_folder(args, ctx):
    folder = os.path.abspath(args.folder or os.path.join(
        os.path.dirname(os.path.normpath(ctx.need("mods_folder"))), "Tray"))
    if not os.path.isdir(folder):
        raise S4Error("FILE_NOT_FOUND", f"no existe la carpeta de la Tray: {folder}", path=folder)
    return folder


def list_(args, ctx):
    folder, schema = tray_folder(args, ctx), load_schema(ctx)
    found, items = tray.files(folder), []
    for ident, kinds in found.items():
        if "householdbinary" not in kinds:
            continue
        try:
            items.append(tray.Household(folder, ident, schema, found).summary())
        except S4Error as e:
            ctx.warn(f"0x{ident:016X}: {e}")
    if args.name:
        items = [r for r in items if args.name.lower() in " ".join(
            [r["name"] or ""] + [f"{s['first_name'] or ''} {s['last_name'] or ''}" for s in r["sims"]]).lower()]
    return {"folder": folder, **page(items, args)}


def copy(args, ctx):
    return save_copy(args, tray.Household(tray_folder(args, ctx), parse_int(args.household, 64, "hogar"),
                                          load_schema(ctx)))


def save_copy(args, home, edit=None):
    """Writes the copy of a household with --name and --dry-run."""
    name, folder = args.name.strip(), home.folder
    if not name:
        raise S4Error("BAD_VALUE", "--name no puede estar vacío")
    ident, out, changed = home.copy(name, edit=edit)
    if not args.dry_run:
        clash = [f for f in out if os.path.exists(os.path.join(folder, f))]
        if clash:
            raise S4Error("EXISTS", f"ya existe {clash[0]}", path=os.path.join(folder, clash[0]))
        done = []
        try:
            for file, data in out.items():
                atomic_write(os.path.join(folder, file), data)
                done.append(file)
        except BaseException:
            for file in done:
                os.unlink(os.path.join(folder, file))
            raise
    return {"source": home.summary(), "id": f"0x{ident:016X}", "name": name, "folder": folder,
            "files": [{"file": f, "size": len(d)} for f, d in out.items()], "ids_changed": changed,
            "written": not args.dry_run}


def register(sub):
    g = group(sub, "tray", "hogares de la biblioteca del juego (carpeta Tray)")
    p = command(g, "list", list_, "hogares guardados y sus sims")
    p.add_argument("--name", help="texto contenido en el nombre del hogar o de un sim")
    p.add_argument("--folder", help="carpeta de la Tray (por defecto `Tray` junto a mods_folder)")
    add_page(p)
    p = command(g, "copy", copy, "copia un hogar como otro nuevo; el original no se toca")
    p.add_argument("household", metavar="HOUSEHOLD", help="ID del hogar (hex o d:decimal)")
    p.add_argument("--name", required=True, help="nombre del hogar nuevo")
    p.add_argument("--folder", help="carpeta de la Tray (por defecto `Tray` junto a mods_folder)")
    p.add_argument("--dry-run", action="store_true", help="informa sin escribir nada")
