"""sim: get, create, preview, export, sliders. Tray sims as JSON; a changed sim is always saved as a new
household. `get`, `preview` and `export` also read the sims of a saved game, without touching it."""

import os
import struct

from ..core.errors import S4Error
from ..game import tray
from ..game.save import Save
from ..sims import preview as drawing, sim, sliders as catalogue
from .common import add_page, atomic_write, command, group, json_input, page, parse_int, same_file, to_json_bytes
from .index import open_index
from .save import load_schema, save_path
from .tray import save_copy, tray_folder

# outfit categories, in the order of their number
OUTFITS = ("daily", "formal", "athletic", "sleep", "party", "bathing", "career", "situation", "special", "swimwear",
           "hot_weather", "cold_weather", "batuu")


def _home(args, ctx):
    return tray.Household(tray_folder(args, ctx), parse_int(args.household, 64, "hogar"), load_schema(ctx))


def _sims(args, home):
    sims = [sim.read(s, home.schema) for s in home.family.get("sim")]
    if args.sim:
        wanted = f"0x{parse_int(args.sim, 64, 'sim'):016X}"
        sims = [s for s in sims if s["id"] == wanted]
        if not sims:
            raise S4Error("ITEM_NOT_FOUND", f"el hogar no tiene ese sim: {wanted}", id=wanted)
    return sims


def _only(docs):
    if len(docs) > 1:
        raise S4Error("AMBIGUOUS", "el hogar tiene varios sims; indica --sim",
                      candidates=[{"id": d["id"], "name": _full_name(d)} for d in docs])
    return docs[0]


def _origin(args):
    """Read from a Tray household or from a saved game: one of the two."""
    if bool(args.household) == bool(args.save):
        raise S4Error("USAGE", "indica HOUSEHOLD (hogar de la Tray) o --save PARTIDA (uno de los dos)")
    if args.save and not args.sim:
        raise S4Error("USAGE", "con --save hay que indicar --sim")


def _source(args, ctx):
    """(sims, {"household", "name"}, Tray household or None) of the requested source."""
    if not args.save:
        home = _home(args, ctx)
        return _sims(args, home), {"household": f"0x{home.id:016X}", "name": home.family.get("familyname")}, home
    ident = parse_int(args.sim, 64, "sim")
    path, schema = save_path(args.save, ctx), load_schema(ctx)
    with Save.open(path, schema) as save:
        message = save.message("sim", ident)                    # only that one: a saved game has hundreds
        household, name = message.get("household_id"), None
        if household:
            try:
                name = save.message("household", household).get("name")
            except S4Error as e:
                if e.code != "ITEM_NOT_FOUND":
                    raise
        docs = [sim.read(message, schema)]
    return docs, {"household": f"0x{household:016X}" if household else None, "name": name}, None


def _new_path(args, ctx):
    path = os.path.abspath(args.out)
    if args.save and same_file(path, save_path(args.save, ctx)):
        raise S4Error("USAGE", "--out es la propia partida", path=path)
    if os.path.isdir(path):
        raise S4Error("BAD_VALUE", "--out es una carpeta", path=path)
    if os.path.exists(path) and not args.force:
        raise S4Error("EXISTS", f"ya existe: {path}", path=path)
    ctx.guard_write(path)
    return path


def _wanted_outfit(value):
    """--outfit `CAT[:N]` → (category, N from 1); None if not requested."""
    if value is None:
        return None
    name, colon, number = value.lower().partition(":")
    if name not in OUTFITS or colon and not (number.isdecimal() and int(number)):
        raise S4Error("BAD_VALUE", f"--outfit no válido: {value}", expected="CATEGORÍA[:N]", categories=list(OUTFITS))
    return OUTFITS.index(name), int(number) if colon else 1


def _dress(doc, wanted):
    """(the sim with only the requested outfit (or the first), its name as --outfit accepts it)."""
    outfits = doc["outfits"]
    categories = [o["category"] for o in outfits]
    labels = []
    for i, c in enumerate(categories):
        label = OUTFITS[c] if c < len(OUTFITS) else str(c)
        labels.append(f"{label}:{categories[:i + 1].count(c)}" if categories.count(c) > 1 else label)
    at = 0
    if wanted:
        found = [i for i, c in enumerate(categories) if c == wanted[0]]
        if wanted[1] > len(found):
            raise S4Error("ITEM_NOT_FOUND", "el sim no tiene ese conjunto", outfits=labels)
        at = found[wanted[1] - 1]
    return {**doc, "outfits": outfits[at:at + 1]}, labels[at] if labels else None


def _full_name(doc):
    return f"{doc['first_name']} {doc['last_name']}"


def _changes(value):
    doc = json_input(value)
    if not isinstance(doc, dict):
        raise S4Error("BAD_VALUE", "--doc debe ser un objeto JSON")
    return doc["sims"] if "sims" in doc else [doc]


def get(args, ctx):
    _origin(args)
    path = _new_path(args, ctx) if args.out else None
    sims, household, _ = _source(args, ctx)
    doc = {**household, "sims": sims}
    if not path:
        return doc
    atomic_write(path, to_json_bytes(doc))
    return {"path": path, "household": doc["household"], "sims": [s["id"] for s in sims]}


def create(args, ctx):
    docs = _changes(args.doc)
    home = _home(args, ctx)
    edit, changes = sim.editor(home.family, home.schema, docs)
    out = save_copy(args, home, edit)
    if not any(changes.values()):
        ctx.warn("el documento no cambia nada: el hogar nuevo es igual que el original")
    return {**out, "changes": changes}


def _figures(args, ctx, docs, body, details=False):
    """[`preview.Figure`] of each document, with warnings about what could not be seen."""
    with open_index(args, ctx) as ix:
        def read(type_, instances):
            mods, game = (ix.read_all(type_, source, instances) for source in ("mods", "game"))
            # animation mods add bones to the skeleton, and their parts use them
            return {**game, **mods} if type_ == drawing.RIG else {**mods, **game}
        tunings = ix.tunings(catalogue.TUNING)
        loader, figures, notes = drawing.Loader(read), [], {}
        for d in docs:
            limits = catalogue.limits(tunings, d["age"], d["gender"], d["species"], "human")
            scales = {k: v["scale"] for k, v in limits.items() if "scale" in v}
            figure = loader.figure(d, scales, body, details)
            figures.append(figure)
            for kind, keys in figure.notes.items():
                notes.setdefault(kind, {}).update(dict.fromkeys(keys))
    for kind, text in (("missing", "rasgos no están en el índice y no se ven"),
                       ("maps", "mapas de deformación faltan o no se pueden leer"),
                       ("looks", "texturas o piezas de la piel, el pelo o la ropa faltan o no se pueden leer")):
        if notes[kind]:
            ctx.warn(f"{len(notes[kind])} {text}: {', '.join(notes[kind])}")
    return figures


def preview(args, ctx):
    if not 64 <= args.size <= 2048:
        raise S4Error("BAD_VALUE", "--size debe estar entre 64 y 2048", size=args.size)
    _origin(args)
    if args.save and args.doc:
        raise S4Error("USAGE", "--doc solo se puede usar con un hogar de la Tray")
    outfit = _wanted_outfit(args.outfit)
    path = _new_path(args, ctx)
    wanted = _changes(args.doc) if args.doc else []
    if not args.sim and len(wanted) == 1 and isinstance(wanted[0], dict) and wanted[0].get("id"):
        args.sim = wanted[0]["id"]
    sims, _, home = _source(args, ctx)
    docs = [_only(sims)]
    if args.doc:
        edit, changes = sim.editor(home.family, home.schema, wanted)
        after = home.edited(edit)
        docs += [d for d in (sim.read(s, home.schema) for s in after.get("sim")) if d["id"] == docs[0]["id"]]
        if not any(changes.values()):
            ctx.warn("el documento no cambia nada: las dos filas son iguales")
    dressed = [_dress(d, outfit) for d in docs]
    figures = [f.surfaces for f in _figures(args, ctx, [d for d, _ in dressed], args.view == "body")]
    views = drawing.VIEWS[args.view]
    image, width, height = drawing.render(figures, args.size, tuple(views.values()), args.view == "head")
    atomic_write(path, image)
    return {"path": path, "sim": docs[0]["id"], "name": _full_name(docs[0]), "outfit": dressed[0][1],
            "view": args.view, "columns": list(views),
            "rows": ["before", "after"][:len(docs)] if args.doc else ["current"],
            "width": width, "height": height}


def export(args, ctx):
    _origin(args)
    outfit = _wanted_outfit(args.outfit)
    if not args.out.lower().endswith(".fbx"):
        raise S4Error("BAD_VALUE", "--out debe acabar en .fbx", path=args.out)
    path = _new_path(args, ctx)
    exe = ctx.need("blender")
    from .. import blender                  # as in `mesh`: the rest of the CLI does not depend on them
    from ..sims import figure
    doc, label = _dress(_only(_source(args, ctx)[0]), outfit)
    name = _full_name(doc)
    scene, images = figure.build(name, _figures(args, ctx, [doc], True, True)[0])
    blender.fbx(exe, scene, images, path)
    return {"path": path, "sim": doc["id"], "name": name, "outfit": label, "meshes": len(scene["meshes"]),
            "vertices": sum(len(m["positions"]) for m in scene["meshes"]) // 3,
            "triangles": sum(len(m["triangles"]) for m in scene["meshes"]) // 3, "bones": len(scene["bones"]),
            "textures": [{"name": n, **dict(zip(("width", "height"), struct.unpack_from(">2I", data, 16)))}
                         for n, data in images.items()],          # width and height, from the PNG header
            "size": os.path.getsize(path)}


def sliders(args, ctx):
    who = {"age": args.age, "gender": args.gender, "species": args.species}
    amounts = None
    if args.household:
        doc = _only(_sims(args, _home(args, ctx)))
        if any(who.values()):
            raise S4Error("USAGE", "con un hogar, la edad, el sexo y la especie son los del sim")
        who = {k: doc[k] for k in who}
        amounts = {**doc["face"]["modifiers"], **doc["body"]["modifiers"]}
    elif args.sim or args.used:
        raise S4Error("USAGE", "--sim y --used necesitan un hogar")
    who = {k: v or default for (k, v), default in zip(who.items(), (
        "young_adult" if (who["species"] or "human") == "human" else "adult", "female", "human"))}
    who["occult"] = args.occult
    for field, known in (("age", sim.AGES), ("gender", sim.GENDERS), ("species", sim.SPECIES)):
        if who[field] not in known.values():
            raise S4Error("UNSUPPORTED", f"{field} desconocido: {who[field]}", field=field)
    regions = [r.strip() for r in (args.region or "").split(",") if r.strip()]
    for r in regions:
        if r not in catalogue.REGIONS.values():
            raise S4Error("BAD_VALUE", f"región desconocida: {r}", regions=list(catalogue.REGIONS.values()))
    with open_index(args, ctx) as ix:
        spots = ix.read_all(catalogue.HOTSPOT)
        tunings = ix.tunings(catalogue.TUNING)
        extra = {k.instance: v for k, v in ix.read_all(catalogue.MODIFIER).items()} if args.all or amounts else {}
    if not spots or not tunings:
        raise S4Error("ITEM_NOT_FOUND", "el índice no tiene los deslizadores del juego",
                      hint="ejecuta `s4aimod-cli index build` con game_folder configurado")
    worn = {int(k, 16) for k in amounts or ()}
    if not args.all:
        extra = {k: v for k, v in extra.items() if k in worn}
    rows = catalogue.catalogue(spots.values(), tunings, **who, modifiers=extra, worn=worn)
    if not rows:
        ctx.warn("el editor del juego no ofrece deslizadores para esa edad y especie")
    if amounts is not None:
        rows = [{**r, "amount": amounts.get(r["key"], 0.0)} for r in rows]
        lost = len(set(amounts) - {r["key"] for r in rows})
        if lost:
            ctx.warn(f"el sim lleva {lost} modificadores que no son del juego")
    name = (args.name or "").lower()
    rows = [r for r in rows if (not regions or r["region"] in regions) and (not args.used or r["amount"])
            and (name in (r["name"] or "").lower() or r["opposite"] and name in (r["opposite"]["name"] or "").lower())]
    return {"for": who, **page(rows, args)}


def register(sub):
    g = group(sub, "sim", "sims de la biblioteca del juego (carpeta Tray)")

    def cmd(name, func, help, saves=True):
        p = command(g, name, func, help)
        p.add_argument("household", metavar="HOUSEHOLD", nargs="?" if saves else None,
                       help="ID del hogar (hex o d:decimal); ver `tray list`")
        p.add_argument("--folder", help="carpeta de la Tray (por defecto `Tray` junto a mods_folder)")
        if saves:
            p.add_argument("--save", metavar="PARTIDA",
                           help="en vez de HOUSEHOLD: partida (nombre o ruta) de la que leer el sim de --sim")
        return p

    def shot(p):
        """Options of `preview` and `export`."""
        p.add_argument("--sim", metavar="ID", help="qué sim, si el hogar tiene varios")
        p.add_argument("--outfit", metavar="CAT[:N]",
                       help=f"conjunto: {' '.join(OUTFITS)}, y su número si hay varios (por defecto el primero)")
        p.add_argument("--force", action="store_true", help="sobrescribe --out si existe")
        p.add_argument("--db", help="fichero del índice")

    p = cmd("get", get, "cara, cuerpo, piel, voz y ropa de los sims de un hogar, o de un sim de una partida")
    p.add_argument("--sim", metavar="ID", help="solo ese sim")
    p.add_argument("--out", help="guarda el documento en un fichero JSON")
    p.add_argument("--force", action="store_true", help="sobrescribe --out si existe")
    p = cmd("create", create, "hogar nuevo a partir de otro, con los cambios de un documento; el original no se toca",
            saves=False)
    p.add_argument("--doc", required=True, help="JSON con los cambios: literal, @fichero o - (stdin)")
    p.add_argument("--name", required=True, help="nombre del hogar nuevo")
    p.add_argument("--dry-run", action="store_true", help="informa sin escribir nada")
    p = cmd("preview", preview, "imagen PNG de la cabeza o del cuerpo entero, con piel, pelo y ropa")
    shot(p)
    p.add_argument("--doc", help="cambios, como en `sim create`: añade debajo una fila con el resultado")
    p.add_argument("--view", choices=list(drawing.VIEWS), default="head",
                   help="head: la cabeza; body: el sim entero (por defecto head)")
    p.add_argument("--out", required=True, help="fichero PNG")
    p.add_argument("--size", type=int, default=420, help="alto de cada vista en píxeles, de 64 a 2048; por defecto 420")
    p = cmd("export", export, "FBX del sim entero, con texturas incrustadas y esqueleto (necesita Blender)")
    shot(p)
    p.add_argument("--out", required=True, help="fichero .fbx")
    p = command(g, "sliders", sliders, "deslizadores del editor del juego para un tipo de sim, o con los valores de uno")
    p.add_argument("household", metavar="HOUSEHOLD", nargs="?", help="hogar de la Tray: muestra los valores de su sim")
    p.add_argument("--sim", metavar="ID", help="qué sim, si el hogar tiene varios")
    p.add_argument("--used", action="store_true", help="solo los que el sim tiene puestos")
    p.add_argument("--age", choices=list(sim.AGES.values()), help="edad (por defecto young_adult; adult en animales)")
    p.add_argument("--gender", choices=list(sim.GENDERS.values()), help="sexo (por defecto female)")
    p.add_argument("--species", choices=list(sim.SPECIES.values()), help="especie (por defecto human)")
    p.add_argument("--occult", choices=catalogue.OCCULTS, default="human", help="forma (por defecto human)")
    p.add_argument("--region", metavar="R[,R]", help="regiones: nose, eyes, mouth, jaw, waist…")
    p.add_argument("--name", help="texto que debe estar en el nombre o en el de su opuesto")
    p.add_argument("--all", action="store_true", help="también los que el editor del juego no ofrece")
    p.add_argument("--db", help="fichero del índice")
    p.add_argument("--folder", help="carpeta de la Tray (por defecto `Tray` junto a mods_folder)")
    add_page(p, 0)
