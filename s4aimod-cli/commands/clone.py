"""object clone: copies a game object, with new keys, into the folders of a project."""

import os

from .. import comments
from ..core import types
from ..core.dbpf import Key, Package
from ..core.errors import S4Error
from ..core.hashing import fnv32, high_bit64
from ..res import objects, simdata, stbl, tuning
from .annotate import add_comment_flags, commenter
from .common import atomic_write, command, guard, is_instance, parse_int, read_file, to_json_bytes
from .index import ALL, open_index
from .project import _files, _image_key, _manifest, _slug


def _find(ix, sel):
    """Key of the only game OBJD that matches T:G:I, instance or exact Name."""
    def search(**kw):
        return ix.search(type=types.OBJD, source="game", limit=ALL, **kw)["items"]

    try:
        key = Key.parse(sel)
    except S4Error:
        key = None
    if key:
        if key.type != types.OBJD:
            raise S4Error("BAD_VALUE", f"{key} no es una definición de objeto", key=str(key))
        hits = [i for i in search(instance=key.instance) if Key.parse(i["key"]) == key]
    else:
        hits = search(instance=parse_int(sel, 64, "instancia")) if is_instance(sel) else []
        hits = hits or [i for i in search(name=sel) if i["name"] == sel]       # a Name can look like hex
    found = {i["key"]: i for i in hits}
    if not found:
        raise S4Error("RESOURCE_NOT_FOUND", f"no hay ningún objeto del juego que sea: {sel}", selector=sel)
    if len(found) > 1:
        raise S4Error("AMBIGUOUS", f"varios objetos coinciden con: {sel}",
                      candidates=[{"key": k, "type": i["type"], "name": i["name"], "package": i["package"]}
                                  for k, i in list(found.items())[:50]])
    return Key.parse(next(iter(found)))


def _reader(ix, packages):
    """read(key) over the game resources: the «delta» package takes precedence and empty copies do not count."""
    def read(key):
        rows = [r for r in ix.where(key) if r["source"] == "game" and not r["combined"]]
        for row in sorted(rows, key=lambda r: "delta" not in r["package"].lower()):
            path = row["package"]
            if path not in packages:
                packages[path] = Package.open(path)
            entry = packages[path].find(key)        # None if it is deleted
            if entry is not None and entry.memsize:
                return packages[path].data(entry)
        return None
    return read


def _own_tuning(ix, ctx, read, source, name):
    """(s, XML with the new name, SimData or None) from the tuning of the original object."""
    data = read(source)
    if data is None:
        raise S4Error("RESOURCE_NOT_FOUND", f"{source} no se puede leer del juego", key=str(source))
    with guard(str(source)):
        old = objects.Objd(data).as_dict().get("TuningId", 0) & 0xFFFFFFFFFFFFFFFF
    if not old:
        raise S4Error("RESOURCE_NOT_FOUND", f"{source} no cita ningún tuning", key=str(source))
    xml, info = ix.tuning_xml(old, "object")
    if info["source"] != "game":
        raise S4Error("RESOURCE_NOT_FOUND", f"el tuning {old} no está en el juego", s=str(old))
    if info.get("superseded_by"):
        ctx.warn("el tuning solo está en un combined tuning que una actualización del juego sustituye sin él "
                 f"({info['superseded_by']}): es probable que el juego ya no lo use")
    s = high_bit64(name)
    with guard(f"tuning {old}"):
        root = tuning.parse(xml)
        root.set("n", name)
        root.set("s", str(s))
        xml = tuning.dump(root)
    tid = types.TUNING_IDS["object"]
    sim = read(Key(types.SIMDATA, types.simdata_group(tid), old))
    if sim is not None:
        with guard(f"SimData de {old}"):
            doc = simdata.decode(sim)
            if len(doc["instances"]) == 1:
                doc["instances"][0]["name"] = name
            sim = simdata.encode(doc)
    return s, xml, sim


def _file_slug(folder, name, seed):
    """Name of the text and tuning files: the slug, or with a suffix if another already uses it (e.g. another clone)."""
    slug = _slug(name)[:60]
    path = os.path.join(folder, "strings", slug + ".json")
    if os.path.exists(path) and f"0x{fnv32(seed + ':name'):08X}".encode() not in read_file(path):
        slug += f"_{fnv32(seed):08X}"
    return slug


def _leftovers(folder, files, instance, slug):
    """Leftovers of another clone with the same name: the game would apply them to the new one, as they share the instance."""
    found = []
    for path in _files(os.path.join(folder, "resources")):
        parts = os.path.basename(path).split(".")[0].split("_")
        if len(parts) == 3 and parts[2].upper() == f"{instance:016X}":
            found.append(os.path.relpath(path, folder).replace(os.sep, "/"))
    if f"tuning/{slug}.xml" in files and os.path.exists(os.path.join(folder, "tuning", slug + ".simdata")):
        found.append(f"tuning/{slug}.simdata")
    new = {f.lower() for f in files}
    return [f for f in found if f.lower() not in new]


def _commented(args, ctx, folder, xml, instance, strings):
    """The copied tuning, with comments; `strings`: the new texts. If something fails it is left as it was."""
    if args.no_comments:
        return xml
    try:
        own = comments.Names(stbl.parse_locale(args.locale))
        own.add_strings(own.locale, strings)    # first: they take precedence over those the project already has
        own.add_project(folder)
        own.add_tuning(xml, instance)
        with commenter(args, ctx, own) as annotate:
            return annotate(xml)
    except Exception as e:                      # a comment never prevents cloning
        ctx.warn(f"sin comentarios: {e}")
        return xml


def clone(args, ctx):
    from .. import objclone
    folder = os.path.abspath(args.project)
    manifest, _ = _manifest(folder)
    if not args.name.strip() or not args.name.isprintable():
        raise S4Error("BAD_VALUE", "--name no puede estar vacío ni llevar caracteres de control")
    if args.price is not None and not 0 <= args.price < 1 << 32:
        raise S4Error("BAD_VALUE", f"--price fuera de rango: {args.price}")
    stbl.parse_locale(args.locale)
    seed = f"{manifest['creator']}:{args.name}"
    slug = _file_slug(folder, args.name, seed)
    files, packages = {}, {}                    # files: relative path -> bytes
    with open_index(args, ctx) as ix:
        try:
            source = _find(ix, args.object)
            read = _reader(ix, packages)

            def siblings(instance):
                items = ix.search(instance=instance, source="game", limit=ALL)["items"]
                return list(dict.fromkeys(Key.parse(i["key"]) for i in items if not i["combined"] and i["size"]))

            new_tuning = None
            if args.own_tuning:
                s, xml, sim = _own_tuning(ix, ctx, read, source, seed)
                new_tuning = seed, s
                files[f"tuning/{slug}.xml"] = xml
                if sim is not None:
                    files[f"tuning/{slug}.simdata"] = sim
            with guard(str(source)):
                made = objclone.clone(source, read, siblings, seed, price=args.price, tuning=new_tuning,
                                      textures=not args.no_textures)
        finally:
            for p in packages.values():
                p.close()

    for key, data in made.resources.items():
        files[f"resources/{str(key).replace(':', '_')}.{types.ext(key.type)}"] = data
    own = {_image_key(p): p for p in _files(os.path.join(folder, "images"))
           if os.path.splitext(p)[1].lower() in (".png", ".dds")}
    for key, data in made.images.items():
        if key in own and args.force:       # two files with the same key would break the build
            ctx.warn(f"se conserva tu textura y no se escribe la copia: {own[key]}")
            continue
        if key in own:
            raise S4Error("EXISTS", f"ya existe: {own[key]}", path=own[key])
        files[f"images/{str(key).replace(':', '_')}.dst"] = data
    title = args.name if args.title is None else args.title
    strings = [(made.name_key, title), (made.description_key, args.description)]
    files[f"strings/{slug}.json"] = to_json_bytes({"locale": args.locale, "strings": [
        {"key": f"0x{k:08X}", "text": text} for k, text in strings]})
    if new_tuning:
        rel = f"tuning/{slug}.xml"
        files[rel] = _commented(args, ctx, folder, files[rel], new_tuning[1], [(k, 0, text) for k, text in strings])

    changes = []
    for rel, data in files.items():
        path = os.path.join(folder, rel)
        ctx.guard_write(path)
        exists = os.path.exists(path)
        if exists and not args.force:
            raise S4Error("EXISTS", f"ya existe: {path}", path=path)
        changes.append({"action": "replace" if exists else "create", "file": rel, "size": len(data)})
    stale = _leftovers(folder, files, made.key.instance, slug)
    if stale and not args.force:
        raise S4Error("EXISTS", f"ya hay recursos de otro clon con ese nombre: {stale[0]}", path=stale[0])
    for rel in stale:
        ctx.guard_write(os.path.join(folder, rel))
        changes.append({"action": "delete", "file": rel})
    if not args.dry_run:
        for rel in stale:
            os.remove(os.path.join(folder, rel))
        for rel, data in files.items():
            atomic_write(os.path.join(folder, rel), data)
    for w in made.warnings:
        ctx.warn(w)
    original = dict(made.original)
    for k in ("name_key", "description_key"):
        original[k] = f"0x{original[k]:08X}"
    if original["tuning_id"] is not None:
        original["tuning_id"] = str(original["tuning_id"])    # u64: does not fit in a JSON number
    res = {"path": folder, "size": sum(map(len, files.values())), "changes": changes, "written": not args.dry_run,
           "key": str(made.key), "original": original}
    if args.dry_run:
        res["dry_run"] = True
    return res


def register(sub):
    p = command(sub, "clone", clone, "copia un objeto del juego a un proyecto, con claves nuevas")
    p.add_argument("object", help="T:G:I, instancia o Name exacto del OBJD")
    p.add_argument("--project", required=True, help="carpeta del proyecto")
    p.add_argument("--name", required=True, help="nombre del objeto nuevo")
    p.add_argument("--price", type=int)
    p.add_argument("--title", help="nombre en el catálogo (por defecto, --name)")
    p.add_argument("--description", default="")
    p.add_argument("--locale", default="en-US")
    p.add_argument("--own-tuning", action="store_true", help="copia también el tuning (y su SimData)")
    p.add_argument("--no-textures", action="store_true", help="sigue citando las texturas originales")
    p.add_argument("--db", help="fichero del índice")
    add_comment_flags(p, db=False)
    p.add_argument("--force", action="store_true")
    p.add_argument("--dry-run", action="store_true")
