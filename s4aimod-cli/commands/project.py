"""project: init, build, install, deploy."""

import os
import re

from ..core import types
from ..core.dbpf import Key, Package
from ..core.errors import S4Error
from ..core.hashing import fnv56, high_bit64
from ..res import images, scripts, stbl, tuning
from .annotate import add_comment_flags, comment_sources
from .common import atomic_write, command, group, guard, parse_json, read_file, to_json_bytes
from .package import check
from .stbl import entries_of
from .tuning import load_simdata

MANIFEST = "s4aimod.json"
FOLDERS = ("tuning", "strings", "images", "resources", "scripts")
NOTES = "README.md"          # what was learned while making the mod, so as not to investigate it again
NOTES_TEMPLATE = """# {name}

## Design

What the mod does.

## Research notes

What has already been found out: the game resources it touches (name and key), the classes and options used and
why, and what was tried and did not work. Read it before investigating again.

## Pending tests

What is still to be checked in the game.
"""


def _slug(text):
    return re.sub(r"[^A-Za-z0-9]+", "_", text).strip("_") or "mod"


def _manifest(folder):
    path = os.path.join(folder, MANIFEST)
    if not os.path.isfile(path):
        raise S4Error("FILE_NOT_FOUND", f"not a project ({MANIFEST} is missing): {folder}", path=path)
    m = parse_json(read_file(path).decode("utf-8-sig", "replace"))
    if not isinstance(m, dict) or not all(isinstance(m.get(k), str) and m[k] for k in ("name", "creator")):
        raise S4Error("BAD_FORMAT", f"{MANIFEST} needs 'name' and 'creator'", path=path)
    return m, f"{_slug(m['creator'])}_{_slug(m['name'])}"


def _report(args, path, changes, size=None, **extra):
    res = {"path": os.path.abspath(path), "size": size, "changes": changes, "written": not args.dry_run, **extra}
    if args.dry_run:
        res["dry_run"] = True
    return res


def init(args, ctx):
    folder = os.path.abspath(args.folder)
    ctx.guard_write(folder)
    if os.path.exists(os.path.join(folder, MANIFEST)) and not args.force:
        raise S4Error("EXISTS", f"it is already a project: {folder}", path=folder)
    creator = args.creator or ctx.config.get("creator_name") or "Creator"
    script = scripts.template(args.name, creator)
    files = {MANIFEST: to_json_bytes({"name": args.name, "creator": creator}),
             f"scripts/{_slug(creator + '_' + args.name).lower()}.py": script.encode("utf-8")}
    for rel in files:
        if os.path.exists(os.path.join(folder, rel)) and not args.force:
            raise S4Error("EXISTS", f"already exists: {rel}", path=os.path.join(folder, rel))
    if not os.path.exists(os.path.join(folder, NOTES)):          # never overwritten, not even with --force
        files[NOTES] = NOTES_TEMPLATE.format(name=args.name).encode("utf-8")
    if not args.dry_run:
        for d in FOLDERS:
            os.makedirs(os.path.join(folder, d), exist_ok=True)
        for rel, data in files.items():
            atomic_write(os.path.join(folder, rel), data)
    return _report(args, folder, [{"action": "create", "file": f} for f in [*files, *(d + "/" for d in FOLDERS)]],
                   sum(map(len, files.values())))


def _files(folder):
    if not os.path.isdir(folder):
        return []
    return sorted(os.path.join(root, f) for root, _, names in os.walk(folder) for f in names
                  if not f.startswith("."))


def _add(pkg, key, data, origin):
    if pkg.find(key):
        raise S4Error("EXISTS", f"two files produce the key {key}", key=str(key), file=origin)
    pkg.add(key, data)


def _tuning(pkg, folder):
    for path in _files(os.path.join(folder, "tuning")):
        if not path.lower().endswith(".xml"):
            continue
        with guard(path):
            root = tuning.parse(read_file(path))
            name = root.get("n")
            itype = root.get("i") if root.tag == "I" else "tuning"
            tid = types.TUNING_IDS.get(itype)
            if not name or tid is None:
                raise S4Error("BAD_VALUE", f"{path}: the root needs n and a known type i")
            if root.get("s") is None:
                root.set("s", str(high_bit64(name)))
            inst = int(root.get("s"))
            data = tuning.dump(root)
        _add(pkg, Key(tid, 0, inst), data, path)
        base = path[:-4]
        for extra in (base + ".simdata", base + ".simdata.json"):
            if os.path.isfile(extra):
                _add(pkg, Key(types.SIMDATA, types.simdata_group(tid), inst), load_simdata(extra, name), extra)
                break


def _strings(pkg, folder, manifest):
    tables = {}
    for path in _files(os.path.join(folder, "strings")):
        if not path.lower().endswith(".json"):
            continue
        doc = parse_json(read_file(path).decode("utf-8-sig", "replace"))
        if not isinstance(doc, dict) or "strings" not in doc:
            raise S4Error("BAD_VALUE", f"{path}: {{locale, strings}} was expected", file=path)
        name = str(doc.get("name") or "strings")        # without name, all into the same table
        code = stbl.parse_locale(doc.get("locale") or "en-US")
        t = tables.setdefault(name, {"by": {}, "fill": False})
        rows = entries_of(doc["strings"])
        before = t["by"].setdefault(code, [])
        texts = {k: text for k, _, text in before}
        clash = [k for k, _, text in rows if texts.get(k, text) != text]
        if clash:
            raise S4Error("EXISTS", f"{path}: text 0x{clash[0]:08X} already has another value in that language", file=path)
        before += [r for r in rows if r[0] not in texts]
        t["fill"] = t["fill"] or bool(doc.get("fill_locales", True))
    for name, t in tables.items():
        inst = fnv56(f"{manifest['creator']}:{manifest['name']}:{name}")
        by = dict(t["by"])
        if t["fill"]:
            # to each language, the texts it is missing: en-US or, if absent, the first that has it
            default = {}
            for code in sorted(by, key=lambda c: c != stbl.parse_locale("en-US")):
                for row in by[code]:
                    default.setdefault(row[0], row)
            for code in stbl.LOCALES:
                own = by.get(code, [])
                have = {r[0] for r in own}
                by[code] = own + [r for k, r in default.items() if k not in have]
        for code, rows in sorted(by.items()):
            _add(pkg, Key(types.STBL, 0, stbl.with_locale(inst, code)), stbl.encode(rows), name)


def _images(ctx, folder):
    """[(key, data, file)] of images/."""
    out = []
    for path in _files(os.path.join(folder, "images")):
        ext = os.path.splitext(path)[1]
        key = _image_key(path)
        if key is None:
            ctx.warn(f"image ignored (neither T_G_I nor .png/.dds): {path}")
            continue
        data = read_file(path)
        if ext.lower() in (".png", ".dds") and types.kind(key.type) == "image":
            with guard(path):
                data = images.import_as(data, key.type)
        out.append((key, data, path))
    return out


def _resources(pkg, folder):
    for path in _files(os.path.join(folder, "resources")):
        try:
            key = Key.parse(os.path.splitext(os.path.basename(path))[0])
        except S4Error as e:
            raise S4Error("BAD_VALUE", f"{path}: {e.message}", file=path, expected="T_G_I.ext") from None
        _add(pkg, key, read_file(path), path)


def _assemble(folder, manifest, pictures):
    pkg = Package()
    _tuning(pkg, folder)
    _strings(pkg, folder, manifest)
    for key, data, path in pictures:
        _add(pkg, key, data, path)
    _resources(pkg, folder)
    return pkg


def _image_key(path):
    """Key that a file of images/ produces; None if it is ignored."""
    stem, ext = os.path.splitext(os.path.basename(path))
    try:
        return Key.parse(stem)
    except S4Error:
        return Key(types.DST, 0, high_bit64(stem)) if ext.lower() in (".png", ".dds") else None


def _produces(folder):
    """{extension: whether the current sources generate that output}."""
    def any_file(sub, wanted):
        return any(wanted(f) for f in _files(os.path.join(folder, sub)))

    package = (any_file("tuning", lambda f: f.lower().endswith(".xml"))
               or any_file("strings", lambda f: f.lower().endswith(".json"))
               or any_file("images", _image_key) or any_file("resources", bool))
    return {".package": package, ".ts4script": any_file("scripts", lambda f: f.lower().endswith(".py"))}


def build(args, ctx):
    folder = os.path.abspath(args.folder)
    manifest, stem = _manifest(folder)
    out = os.path.abspath(args.out or os.path.join(folder, "build", stem + ".package"))
    script_out = os.path.splitext(out)[0] + ".ts4script"
    if os.path.splitext(out)[1].lower() != ".package":
        raise S4Error("BAD_VALUE", "--out must end in .package")
    src = os.path.join(folder, "scripts")
    has_scripts = any(f.lower().endswith(".py") for f in _files(src))
    pictures = _images(ctx, folder)
    pkg = _assemble(folder, manifest, pictures)
    if not pkg.entries and not has_scripts:
        raise S4Error("BAD_VALUE", "the project has nothing to build", path=folder)
    outputs = ([out] if pkg.entries else []) + ([script_out] if has_scripts else [])
    for path in outputs:
        ctx.guard_write(path)
        if os.path.exists(path) and not args.force:
            raise S4Error("EXISTS", f"already exists: {path}", path=path)
    # outputs of a previous build that the project no longer produces
    stale = [p for p, made in ((out, pkg.entries), (script_out, has_scripts))
             if not args.out and not made and os.path.isfile(p)]
    for path in stale if args.force else ():
        ctx.guard_write(path)
    if stale and not args.force:
        ctx.warn("old outputs remain that are not installed (--force deletes them): " + ", ".join(stale))
    # first what can fail (python37, compiling), so as not to leave anything half done
    if not args.dry_run:
        python37 = ctx.need("python37") if has_scripts else None
        os.makedirs(os.path.dirname(out), exist_ok=True)
        if has_scripts:
            r = scripts.compile_dir(src, script_out, python37, stdlib=ctx.config.get("python37_stdlib"))
            if r["skipped"]:
                ctx.warn("files that are not packaged: " + ", ".join(map(str, r["skipped"][:20])))
    commented = comment_sources(args, ctx, folder)
    if commented and not args.dry_run:
        pkg = _assemble(folder, manifest, pictures)       # the package carries the already commented XML
    issues = check(pkg)
    for i in issues:
        if i["severity"] != "info":
            ctx.warn(f"{i['code']} {i['key']}: {i['message']}")
    changes = [{"action": "comment", "file": os.path.relpath(p, folder).replace(os.sep, "/")} for p in commented]
    changes += [{"action": "add", "key": str(e.key), "size": e.memsize} for e in pkg.entries]
    if not args.dry_run:
        if pkg.entries:
            pkg.save(out)
        for path in stale if args.force else ():
            os.remove(path)
    if args.force:
        changes += [{"action": "remove", "path": p} for p in stale]
    if has_scripts:
        changes.append({"action": "compile", "path": script_out})
    files = [] if args.dry_run else [{"path": p, "size": os.path.getsize(p)} for p in outputs]
    return _report(args, outputs[0], changes, sum(f["size"] for f in files) if files else None,
                   files=files or [{"path": p} for p in outputs], resources=len(pkg.entries))


def install(args, ctx):
    folder = os.path.abspath(args.folder)
    _, stem = _manifest(folder)
    build_dir = os.path.join(folder, "build")
    produces = _produces(folder)
    built = []
    for ext, made in produces.items():
        path = os.path.join(build_dir, stem + ext)
        if made and os.path.isfile(path):
            built.append(path)
        elif made:
            ctx.warn(f"{stem + ext} still has to be built: run `s4aimod-cli project build`")
    if not built:
        raise S4Error("FILE_NOT_FOUND", "nothing has been built: run `s4aimod-cli project build`", path=build_dir)
    mods = ctx.need("mods_folder")
    if not os.path.isdir(mods):
        raise S4Error("FILE_NOT_FOUND", f"the mods folder does not exist: {mods}", path=mods)
    dest = os.path.join(os.path.abspath(mods), stem)
    pairs = [(p, os.path.join(dest, os.path.basename(p))) for p in built]
    for ext, made in produces.items():
        old = os.path.join(dest, stem + ext)
        if not made and os.path.isfile(old):
            ctx.warn(f"Mods still has an old copy that this project no longer produces; delete it if not needed: {old}")
    for _, to in pairs:
        ctx.guard_write(to)
        if os.path.exists(to) and not args.force:
            raise S4Error("EXISTS", f"already exists: {to}", path=to)
    if not args.dry_run:
        os.makedirs(dest, exist_ok=True)
        for source, to in pairs:
            with open(source, "rb") as f:
                atomic_write(to, f.read())
    return _report(args, dest, [{"action": "copy", "from": a, "to": b} for a, b in pairs],
                   sum(os.path.getsize(a) for a, _ in pairs))


def deploy(args, ctx):
    """build + install. It overwrites what the project itself had built and installed: that is what repeating it
    is for. Nothing else in Mods is touched."""
    folder = os.path.abspath(args.folder)
    _, stem = _manifest(folder)
    mods = ctx.need("mods_folder")          # before building, so as not to stop halfway
    args.out, args.force = None, True
    built = build(args, ctx)
    if args.dry_run:          # there is nothing built to copy yet
        dest = os.path.join(os.path.abspath(mods), stem)
        copies = [{"action": "copy", "from": f["path"], "to": os.path.join(dest, os.path.basename(f["path"]))}
                  for f in built["files"]]
    else:
        installed = install(args, ctx)
        dest, copies = installed["path"], installed["changes"]
    return _report(args, dest, built["changes"] + copies, built["size"], resources=built["resources"])


def register(sub):
    g = group(sub, "project", "mod projects")

    def cmd(name, func, help):
        p = command(g, name, func, help)
        p.add_argument("folder")
        p.add_argument("--force", action="store_true")
        p.add_argument("--dry-run", action="store_true")
        return p

    p = cmd("init", init, "new project folder")
    p.add_argument("--name", required=True)
    p.add_argument("--creator")
    p = cmd("build", build, "project -> .package and .ts4script")
    p.add_argument("--out", help="path of the .package")
    add_comment_flags(p)
    cmd("install", install, "copy what was built to mods_folder")
    p = command(g, "deploy", deploy, "build and copy to mods_folder, replacing the previous version of the project")
    p.add_argument("folder")
    p.add_argument("--dry-run", action="store_true")
    add_comment_flags(p)
