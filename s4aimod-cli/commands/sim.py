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
    return tray.Household(tray_folder(args, ctx), parse_int(args.household, 64, "household"), load_schema(ctx))


def _sims(args, home):
    sims = [sim.read(s, home.schema) for s in home.family.get("sim")]
    if args.sim:
        wanted = f"0x{parse_int(args.sim, 64, 'sim'):016X}"
        sims = [s for s in sims if s["id"] == wanted]
        if not sims:
            raise S4Error("ITEM_NOT_FOUND", f"the household does not have that sim: {wanted}", id=wanted)
    return sims


def _only(docs):
    if len(docs) > 1:
        raise S4Error("AMBIGUOUS", "the household has several sims; give --sim",
                      candidates=[{"id": d["id"], "name": _full_name(d)} for d in docs])
    return docs[0]


def _origin(args):
    """Read from a Tray household or from a saved game: one of the two."""
    if bool(args.household) == bool(args.save):
        raise S4Error("USAGE", "give HOUSEHOLD (Tray household) or --save SAVE (one of the two)")
    if args.save and not args.sim:
        raise S4Error("USAGE", "--sim is required with --save")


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
        raise S4Error("USAGE", "--out is the save itself", path=path)
    if os.path.isdir(path):
        raise S4Error("BAD_VALUE", "--out is a folder", path=path)
    if os.path.exists(path) and not args.force:
        raise S4Error("EXISTS", f"already exists: {path}", path=path)
    ctx.guard_write(path)
    return path


def _wanted_outfit(value):
    """--outfit `CAT[:N]` → (category, N from 1); None if not requested."""
    if value is None:
        return None
    name, colon, number = value.lower().partition(":")
    if name not in OUTFITS or colon and not (number.isdecimal() and int(number)):
        raise S4Error("BAD_VALUE", f"invalid --outfit: {value}", expected="CATEGORY[:N]", categories=list(OUTFITS))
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
            raise S4Error("ITEM_NOT_FOUND", "the sim does not have that outfit", outfits=labels)
        at = found[wanted[1] - 1]
    return {**doc, "outfits": outfits[at:at + 1]}, labels[at] if labels else None


def _full_name(doc):
    return f"{doc['first_name']} {doc['last_name']}"


def _changes(value):
    doc = json_input(value)
    if not isinstance(doc, dict):
        raise S4Error("BAD_VALUE", "--doc must be a JSON object")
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
        ctx.warn("the document changes nothing: the new household is the same as the original")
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
    for kind, text in (("missing", "traits are not in the index and are not seen"),
                       ("maps", "deformation maps are missing or cannot be read"),
                       ("looks", "textures or parts of skin, hair or clothing are missing or cannot be read")):
        if notes[kind]:
            ctx.warn(f"{len(notes[kind])} {text}: {', '.join(notes[kind])}")
    return figures


def preview(args, ctx):
    if not 64 <= args.size <= 2048:
        raise S4Error("BAD_VALUE", "--size must be between 64 and 2048", size=args.size)
    _origin(args)
    if args.save and args.doc:
        raise S4Error("USAGE", "--doc can only be used with a Tray household")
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
            ctx.warn("the document changes nothing: both rows are identical")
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
        raise S4Error("BAD_VALUE", "--out must end in .fbx", path=args.out)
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
            raise S4Error("USAGE", "with a household, age, sex and species are those of the sim")
        who = {k: doc[k] for k in who}
        amounts = {**doc["face"]["modifiers"], **doc["body"]["modifiers"]}
    elif args.sim or args.used:
        raise S4Error("USAGE", "--sim and --used need a household")
    who = {k: v or default for (k, v), default in zip(who.items(), (
        "young_adult" if (who["species"] or "human") == "human" else "adult", "female", "human"))}
    who["occult"] = args.occult
    for field, known in (("age", sim.AGES), ("gender", sim.GENDERS), ("species", sim.SPECIES)):
        if who[field] not in known.values():
            raise S4Error("UNSUPPORTED", f"unknown {field}: {who[field]}", field=field)
    regions = [r.strip() for r in (args.region or "").split(",") if r.strip()]
    for r in regions:
        if r not in catalogue.REGIONS.values():
            raise S4Error("BAD_VALUE", f"unknown region: {r}", regions=list(catalogue.REGIONS.values()))
    with open_index(args, ctx) as ix:
        spots = ix.read_all(catalogue.HOTSPOT)
        tunings = ix.tunings(catalogue.TUNING)
        extra = {k.instance: v for k, v in ix.read_all(catalogue.MODIFIER).items()} if args.all or amounts else {}
    if not spots or not tunings:
        raise S4Error("ITEM_NOT_FOUND", "the index does not have the game's sliders",
                      hint="run `s4aimod-cli index build` with game_folder configured")
    worn = {int(k, 16) for k in amounts or ()}
    if not args.all:
        extra = {k: v for k, v in extra.items() if k in worn}
    rows = catalogue.catalogue(spots.values(), tunings, **who, modifiers=extra, worn=worn)
    if not rows:
        ctx.warn("the game editor offers no sliders for that age and species")
    if amounts is not None:
        rows = [{**r, "amount": amounts.get(r["key"], 0.0)} for r in rows]
        lost = len(set(amounts) - {r["key"] for r in rows})
        if lost:
            ctx.warn(f"the sim has {lost} modifiers that are not from the game")
    name = (args.name or "").lower()
    rows = [r for r in rows if (not regions or r["region"] in regions) and (not args.used or r["amount"])
            and (name in (r["name"] or "").lower() or r["opposite"] and name in (r["opposite"]["name"] or "").lower())]
    return {"for": who, **page(rows, args)}


def register(sub):
    g = group(sub, "sim", "sims of the game library (Tray folder)")

    def cmd(name, func, help, saves=True):
        p = command(g, name, func, help)
        p.add_argument("household", metavar="HOUSEHOLD", nargs="?" if saves else None,
                       help="household ID (hex or d:decimal); see `tray list`")
        p.add_argument("--folder", help="Tray folder (default: `Tray` next to mods_folder)")
        if saves:
            p.add_argument("--save", metavar="SAVE",
                           help="instead of HOUSEHOLD: save (name or path) to read the --sim sim from")
        return p

    def shot(p):
        """Options of `preview` and `export`."""
        p.add_argument("--sim", metavar="ID", help="which sim, if the household has several")
        p.add_argument("--outfit", metavar="CAT[:N]",
                       help=f"outfit: {' '.join(OUTFITS)}, and its number if there are several (default: the first)")
        p.add_argument("--force", action="store_true", help="overwrite --out if it exists")
        p.add_argument("--db", help="index file")

    p = cmd("get", get, "face, body, skin, voice and clothing of the sims of a household, or of a sim of a save")
    p.add_argument("--sim", metavar="ID", help="only that sim")
    p.add_argument("--out", help="save the document to a JSON file")
    p.add_argument("--force", action="store_true", help="overwrite --out if it exists")
    p = cmd("create", create, "new household from another, with the changes of a document; the original is not touched",
            saves=False)
    p.add_argument("--doc", required=True, help="JSON with the changes: literal, @file or - (stdin)")
    p.add_argument("--name", required=True, help="name of the new household")
    p.add_argument("--dry-run", action="store_true", help="report without writing anything")
    p = cmd("preview", preview, "PNG image of the head or the whole body, with skin, hair and clothing")
    shot(p)
    p.add_argument("--doc", help="changes, as in `sim create`: adds a row below with the result")
    p.add_argument("--view", choices=list(drawing.VIEWS), default="head",
                   help="head: the head; body: the whole sim (default: head)")
    p.add_argument("--out", required=True, help="PNG file")
    p.add_argument("--size", type=int, default=420, help="height of each view in pixels, from 64 to 2048; default 420")
    p = cmd("export", export, "FBX of the whole sim, with embedded textures and skeleton (needs Blender)")
    shot(p)
    p.add_argument("--out", required=True, help=".fbx file")
    p = command(g, "sliders", sliders, "game editor sliders for a kind of sim, or with the values of one")
    p.add_argument("household", metavar="HOUSEHOLD", nargs="?", help="Tray household: show the values of its sim")
    p.add_argument("--sim", metavar="ID", help="which sim, if the household has several")
    p.add_argument("--used", action="store_true", help="only those the sim has set")
    p.add_argument("--age", choices=list(sim.AGES.values()), help="age (default: young_adult; adult for animals)")
    p.add_argument("--gender", choices=list(sim.GENDERS.values()), help="sex (default: female)")
    p.add_argument("--species", choices=list(sim.SPECIES.values()), help="species (default: human)")
    p.add_argument("--occult", choices=catalogue.OCCULTS, default="human", help="form (default: human)")
    p.add_argument("--region", metavar="R[,R]", help="regions: nose, eyes, mouth, jaw, waist…")
    p.add_argument("--name", help="text that must be in the name or in that of its opposite")
    p.add_argument("--all", action="store_true", help="also those the game editor does not offer")
    p.add_argument("--db", help="index file")
    p.add_argument("--folder", help="Tray folder (default: `Tray` next to mods_folder)")
    add_page(p, 0)
