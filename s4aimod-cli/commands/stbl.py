"""stbl: list, get, set, remove, create, export, import, locales, translate."""

import os
import re
from concurrent.futures import ThreadPoolExecutor

from .. import translator
from ..core import types
from ..core.dbpf import Key, Package
from ..core.errors import S4Error
from ..core.hashing import fnv32, fnv56
from ..res import stbl
from .common import (add_page, add_write, atomic_write, command, edit_package, finish, group, guard, json_input,
                     live, page, parse_int, put_change, real_changes, resolve, same_file, stbl_rows, target,
                     to_json_bytes)


def rows_of(p, e):
    with guard(str(e.key)):
        return stbl.decode(p.data(e))


def base_of(key):
    """Identifies a table regardless of language."""
    return key.group, key.instance & 0x00FFFFFFFFFFFFFF


def tables(p, args, one=False, default_single=True):
    """Tables chosen by selector, --locale and --all-locales."""
    all_ = [e for e in live(p) if e.key.type == types.STBL]
    if not all_:
        raise S4Error("RESOURCE_NOT_FOUND", "el paquete no tiene tablas de texto")
    out = all_
    if args.selector:
        sel = resolve(p, args.selector, ("stbl",))
        out = [e for e in all_ if base_of(e.key) == base_of(sel.key)] \
            if getattr(args, "all_locales", False) else [sel]
    if args.locale is not None:
        code = stbl.parse_locale(args.locale)
        out = [e for e in out if e.key.instance >> 56 == code]
        if not out:
            raise S4Error("RESOURCE_NOT_FOUND", f"no hay tabla en {args.locale}")
    if one or (default_single and not getattr(args, "all_locales", False)):
        if len(out) > 1:
            raise S4Error("AMBIGUOUS", "varias tablas: indica un selector, --locale o --all-locales",
                          candidates=[{"key": str(e.key), "locale": stbl.locale(e.key.instance)}
                                      for e in out[:50]])
    elif default_single and len({base_of(e.key) for e in out}) > 1:
        raise S4Error("AMBIGUOUS", "hay varias tablas distintas: indica un selector",
                      candidates=[{"key": str(e.key)} for e in out[:50]])
    return out


def string_key(text):
    """0xXXXXXXXX as is; any other text is a name that gets hashed."""
    if re.fullmatch(r"0[xX][0-9a-fA-F]{1,8}", text):
        return int(text, 16)
    return fnv32(text)


def hex_key(text):
    """--key: only 32-bit hexadecimal (with or without 0x); names go in --name."""
    m = re.fullmatch(r"(?:0[xX])?([0-9a-fA-F]+)", text.strip())
    if not m or int(m[1], 16) >> 32:
        raise S4Error("BAD_VALUE", f"--key no válida: {text}", expected="hex de 32 bits (para nombres usa --name)")
    return int(m[1], 16)


def entries_of(value):
    """{"name|0x…": text} or [{key|name, text, flags?}] -> [(key, flags, text)]."""
    if isinstance(value, dict):
        value = [{"name": k, "text": v} for k, v in value.items()]
    if not isinstance(value, list):
        raise S4Error("BAD_VALUE", "se esperaba un objeto {nombre: texto} o una lista de {key|name, text}")
    out = []
    for r in value:
        if not isinstance(r, dict) or not isinstance(r.get("text"), str):
            raise S4Error("BAD_VALUE", "cada entrada necesita un texto 'text'", entry=repr(r)[:200])
        k = r.get("key", r.get("name"))
        if isinstance(k, str):
            k = string_key(k)
        flags = r.get("flags", 0)
        if not isinstance(k, int) or not 0 <= k < 1 << 32 or not isinstance(flags, int) or not 0 <= flags < 256:
            raise S4Error("BAD_VALUE", "clave o flags no válidos", entry=repr(r)[:200])
        out.append((k, flags, r["text"]))
    return out


def merge_rows(rows, new):
    out = list(rows)
    at = {r[0]: i for i, r in enumerate(out)}
    for k, f, t in new:
        if k in at:
            out[at[k]] = (k, out[at[k]][1], t)
        else:
            at[k] = len(out)
            out.append((k, f, t))
    return out


def _wanted_keys(args):
    keys = [hex_key(k) for k in args.key or []]
    keys += [fnv32(n) for n in args.name or []]
    return keys


def list_(args, ctx):
    with Package.open(args.package) as p:
        es = [e for e in live(p) if e.key.type == types.STBL]
        res = page(es, args)
        res["items"] = [{"key": str(e.key), "locale": stbl.locale(e.key.instance), "count": len(rows_of(p, e))}
                        for e in res["items"]]
        return res


def get(args, ctx):
    keys = set(_wanted_keys(args))
    out, found = [], set()
    with Package.open(args.package) as p:
        for e in tables(p, args, default_single=False):
            for row in stbl_rows(rows_of(p, e)):
                k = int(row["key"], 16)
                if keys and k not in keys:
                    continue
                if args.contains and args.contains.lower() not in row["text"].lower():
                    continue
                found.add(k)
                out.append({"table": str(e.key), "locale": stbl.locale(e.key.instance), **row})
    if keys - found:
        if not found:
            raise S4Error("ITEM_NOT_FOUND", "no están esas claves", keys=[f"0x{k:08X}" for k in keys])
        ctx.warn("claves no encontradas: " + ", ".join(f"0x{k:08X}" for k in keys - found))
    return page(out, args)


def set_(args, ctx):
    if args.entries is not None:
        new = entries_of(json_input(args.entries))
        if args.text is not None or args.key or args.name:
            raise S4Error("USAGE", "--entries no se combina con --key/--name/--text")
    else:
        if args.text is None or len(args.key or []) + len(args.name or []) != 1:
            raise S4Error("USAGE", "indica --text y una --key o --name (o --entries)")
        from .common import text_input
        new = [(_wanted_keys(args)[0], 0, text_input(args.text))]

    def run(p):
        changes = []
        for e in tables(p, args):
            rows = rows_of(p, e)
            old = {r[0]: r[2] for r in rows}
            c = put_change(p, e.key, stbl.encode(merge_rows(rows, new)))
            c["strings"] = [{"key": f"0x{k:08X}", "old": old.get(k), "new": t}
                            for k, _, t in new if old.get(k) != t]
            changes.append(c)
        return real_changes(changes)
    return edit_package(args, ctx, args.package, run)


def remove(args, ctx):
    keys = set(_wanted_keys(args))
    if not keys:
        raise S4Error("USAGE", "indica --key o --name")

    def run(p):
        changes = []
        for e in tables(p, args):
            rows = rows_of(p, e)
            keep = [r for r in rows if r[0] not in keys]
            if len(keep) != len(rows):
                c = put_change(p, e.key, stbl.encode(keep))
                c["removed"] = [f"0x{r[0]:08X}" for r in rows if r[0] in keys]
                changes.append(c)
        if not changes:
            raise S4Error("ITEM_NOT_FOUND", "no están esas claves", keys=[f"0x{k:08X}" for k in keys])
        return changes
    return edit_package(args, ctx, args.package, run)


def table_key(args, name=None):
    """Key of a new table: --instance (or fnv56 of the name) with the language in the high byte."""
    if args.instance is not None:
        inst = parse_int(args.instance, 64, "instancia")
    elif name:
        inst = fnv56(name)
    else:
        raise S4Error("USAGE", "indica --name o --instance")
    code = stbl.parse_locale(args.locale) if args.locale else inst >> 56 if args.instance is not None else 0
    return Key(types.STBL, parse_int(args.group, 32, "grupo"), stbl.with_locale(inst, code))


def _locale_codes(args, key):
    return list(stbl.LOCALES) if args.all_locales else [key.instance >> 56]


def create(args, ctx):
    key = table_key(args, args.name)
    new = entries_of(json_input(args.strings)) if args.strings else []
    if len({r[0] for r in new}) != len(new):
        raise S4Error("BAD_VALUE", "claves de texto repetidas")

    def run(p):
        changes = []
        for code in _locale_codes(args, key):
            k = key._replace(instance=stbl.with_locale(key.instance, code))
            if p.find(k):
                raise S4Error("EXISTS", f"ya existe la tabla {k}", key=str(k))
            changes.append(put_change(p, k, stbl.encode(new)))
        return changes, {"table": str(key), "strings": [{"key": f"0x{k:08X}", "text": t} for k, _, t in new]}
    return edit_package(args, ctx, args.package, run)


def export(args, ctx):
    with Package.open(args.package) as p:
        e = tables(p, args, one=True)[0]
        doc = {"table": str(e.key), "locale": stbl.locale(e.key.instance), "strings": stbl_rows(rows_of(p, e))}
    if args.out is None:
        return doc
    path = target(args, ctx, args.package)
    data = to_json_bytes(doc)
    return finish(args, ctx, path, [{"action": "export", "table": doc["table"], "strings": len(doc["strings"])}],
                  lambda x: atomic_write(x, data))


def import_(args, ctx):
    doc = json_input(args.json)
    if isinstance(doc, dict) and isinstance(doc.get("tables"), list):
        return _import_tables(args, ctx, doc["tables"])
    if not isinstance(doc, dict) or "strings" not in doc:
        doc = {"strings": doc}
    new = entries_of(doc["strings"])
    if args.table or (doc.get("table") and args.instance is None and args.name is None):
        key = Key.parse(args.table or str(doc["table"]))
        if key.type != types.STBL:
            raise S4Error("BAD_VALUE", "la clave de tabla no es de tipo stbl")
        if args.locale:
            key = key._replace(instance=stbl.with_locale(key.instance, stbl.parse_locale(args.locale)))
    else:
        args.locale = args.locale or doc.get("locale")
        key = table_key(args, args.name)

    def run(p):
        changes = []
        for code in _locale_codes(args, key):
            k = key._replace(instance=stbl.with_locale(key.instance, code))
            e = p.find(k)
            rows = rows_of(p, e) if e and args.mode == "merge" else []
            changes.append(put_change(p, k, stbl.encode(merge_rows(rows, new))))
        return real_changes(changes), {"table": str(key)}
    return edit_package(args, ctx, args.package, run)


def _import_tables(args, ctx, docs):
    """The multi-table JSON that `translate --external` writes."""
    if args.table or args.name or args.instance or args.locale or args.all_locales:
        raise S4Error("USAGE", "un JSON con varias tablas no admite --table/--name/--instance/--locale/--all-locales")
    new = []
    for t in docs:
        if not isinstance(t, dict) or "table" not in t or "strings" not in t:
            raise S4Error("BAD_VALUE", "cada tabla necesita 'table' y 'strings'")
        key = Key.parse(str(t["table"]))
        if key.type != types.STBL:
            raise S4Error("BAD_VALUE", "la clave de tabla no es de tipo stbl")
        new.append((key, entries_of(t["strings"])))

    def run(p):
        changes = []
        for key, entries in new:
            e = p.find(key)
            rows = rows_of(p, e) if e and args.mode == "merge" else []
            changes.append(put_change(p, key, stbl.encode(merge_rows(rows, entries))))
        return real_changes(changes)
    return edit_package(args, ctx, args.package, run)


def by_base(p, selector):
    """{table without language: {language code: entry}}; `selector` limits it to one."""
    groups = {}
    for e in live(p):
        if e.key.type == types.STBL:
            groups.setdefault(base_of(e.key), {})[e.key.instance >> 56] = e
    if selector:
        b = base_of(resolve(p, selector, ("stbl",)).key)
        groups = {b: groups[b]}
    if not groups:
        raise S4Error("RESOURCE_NOT_FOUND", "el paquete no tiene tablas de texto")
    return groups


def _external_path(args, ctx):
    """Validates the --out of `translate --external`: a .json or a separate .package."""
    path = args.out
    if args.in_place or not path:
        raise S4Error("USAGE", "--external escribe un fichero aparte: indica --out (sin --in-place)")
    if os.path.splitext(path)[1].lower() not in (".json", ".package"):
        raise S4Error("BAD_VALUE", "con --external, --out debe acabar en .json o .package", path=path)
    if same_file(path, args.package):
        raise S4Error("USAGE", "--out es la propia entrada")
    if os.path.isdir(path):
        raise S4Error("BAD_VALUE", "--out es una carpeta", path=path)
    if os.path.exists(path) and not (args.force or args.delta):
        raise S4Error("EXISTS", f"ya existe: {path}", path=path)
    ctx.guard_write(path)
    return path


def _external_rows(path):
    """{table key: rows} of a previous translation file."""
    if path.lower().endswith(".package"):
        with Package.open(path) as p:
            return {e.key: rows_of(p, e) for e in live(p) if e.key.type == types.STBL}
    doc = json_input("@" + path)
    if not isinstance(doc, dict) or not isinstance(doc.get("tables"), list):
        raise S4Error("BAD_FORMAT", "no es un JSON de traducciones", path=path)
    with guard(path):
        return {Key.parse(t["table"]): entries_of(t["strings"]) for t in doc["tables"]}


def _source_code(by, wanted, key, ctx):
    """Language of the table translated from: --from, else en-US, else the only one there is."""
    if wanted in by:
        return wanted
    if 0 in by:
        code = 0
    elif len(by) == 1:
        code = next(iter(by))
    else:
        raise S4Error("AMBIGUOUS", "la tabla no tiene en-US: indica el idioma de origen con --from",
                      candidates=[{"key": str(e.key), "locale": stbl.locale(e.key.instance)} for e in by.values()])
    if wanted is not None:
        ctx.warn(f"la tabla {key} no tiene {stbl.LOCALES[wanted]}; se traduce la de "
                 f"{stbl.locale(code << 56)}")
    return code


def _translate_all(texts, source, to, ctx):
    """{text: translation}. If the translator fails halfway, returns what there is and warns."""
    out, errors = {}, []

    def one(text):
        if errors:
            return
        try:
            out[text] = translator.translate(text, source, to)
        except S4Error as e:
            errors.append(e)

    with ThreadPoolExecutor(4) as pool:
        list(pool.map(one, texts))
    if errors:
        if not out:
            raise errors[0]
        ctx.warn(f"{len(texts) - len(out)} textos sin traducir ({errors[0].message}); repite con --delta")
    return out


def translate(args, ctx):
    dest = translator.locale_code(args.to)
    wanted = None if args.source == "auto" else translator.locale_code(args.source)
    if wanted == dest:
        raise S4Error("USAGE", "el idioma de origen y el de destino son el mismo")
    path = _external_path(args, ctx) if args.external else target(args, ctx, args.package)

    with Package.open(args.package) as p:
        previous = _external_rows(path) if args.external and args.delta and os.path.exists(path) else {}
        plan, texts, shadowed = [], {}, False
        for (grp, inst), by in by_base(p, args.selector).items():
            key = Key(types.STBL, grp, stbl.with_locale(inst, dest))
            source = _source_code(by, wanted, key, ctx)
            rows = rows_of(p, by[source])
            original = {k: t for k, _, t in rows}
            inside = rows_of(p, by[dest]) if dest in by else []
            shadowed = shadowed or dest in by
            old = {k: (f, t) for k, f, t in inside}
            done = {}           # already translated: there is a text in the destination different from the source one
            if args.delta:
                for k, _, t in list(inside) + list(previous.get(key, [])):
                    if t and t != original.get(k):
                        done[k] = t
            todo = [(k, t) for k, _, t in rows if k not in done and translator.needed(t)]
            texts.update((t, None) for _, t in todo)
            plan.append((key, source, rows, old, done, {k for k, _ in todo}))

        dry = args.dry_run
        source_lang = "auto" if wanted is None else translator.google_code(wanted)
        new = {} if dry else _translate_all(list(texts), source_lang, translator.google_code(dest), ctx)

        tables_, report, gendered = [], [], 0
        for key, source, rows, old, done, todo in plan:
            out, count, failed = [], 0, 0
            for k, flags, text in rows:
                if k in done:
                    result = done[k]
                elif k in todo and text in new:
                    result, count = new[text], count + 1
                    gendered += "{M0." in text or "{F0." in text
                elif k in todo:         # untranslated: whatever was in the destination or the original
                    result, failed = old.get(k, (0, text))[1], failed + 1
                else:
                    result = text
                out.append((k, flags, result))
            keys = {k for k, _, _ in rows}
            out += [(k, f, t) for k, (f, t) in old.items() if k not in keys]
            tables_.append((key, out))
            report.append({"key": str(key), "from": stbl.locale(source << 56),
                           "to": stbl.locale(key.instance), "strings": len(rows),
                           "pending" if dry else "translated": len(todo) if dry else count,
                           "skipped": len(done), **({} if dry else {"failed": failed})})
        if gendered:
            ctx.warn(f"{gendered} textos llevan tokens de género ({{M0.…}}{{F0.…}}): su contenido "
                     "no se ha traducido; revísalos")

        extra = {"to": stbl.LOCALES[dest], "external": args.external}
        if not args.external:
            for entry, (key, out) in zip(report, tables_):
                entry["action"] = "dry_run" if dry else p.put(key, stbl.encode(out))
            return finish(args, ctx, path, report, p.save, **extra)

        if path.lower().endswith(".json"):
            data = to_json_bytes({"tables": [{"table": str(k), "locale": stbl.locale(k.instance),
                                              "strings": stbl_rows(out)} for k, out in tables_]})
            return finish(args, ctx, path, report, lambda x: atomic_write(x, data), **extra)
        if shadowed:
            ctx.warn(f"el paquete original ya tiene tablas en {stbl.LOCALES[dest]}: instalados los dos, el juego "
                     "solo usará una; para asegurarte, reconstruye sin --external")
        with Package() as separate:
            for key, out in tables_:
                separate.put(key, stbl.encode(out))
            return finish(args, ctx, path, report, separate.save, **extra)


def locales(args, ctx):
    def analyse(p):
        return by_base(p, args.selector)

    if not args.fill:
        with Package.open(args.package) as p:
            return {"tables": [{"group": f"{g:08X}", "base": f"{i:016X}",
                                "present": [stbl.locale(c << 56) for c in sorted(by)],
                                "missing": [n for c, n in stbl.LOCALES.items() if c not in by]}
                               for (g, i), by in analyse(p).items()]}
    source = stbl.parse_locale(args.source)

    def run(p):
        changes = []
        for (grp, inst), by in analyse(p).items():
            if source not in by:
                ctx.warn(f"la tabla {inst:014X} no tiene {args.source}; se omite")
                continue
            data = p.data(by[source])
            for code in stbl.LOCALES:
                if code != source and (code not in by or args.overwrite):
                    changes.append(put_change(p, Key(types.STBL, grp, stbl.with_locale(inst, code)), data))
        return real_changes(changes)
    return edit_package(args, ctx, args.package, run)


def register(sub):
    g = group(sub, "stbl", "tablas de texto")

    def cmd(name, func, help, pkg=True, selector=True, locale=True):
        p = command(g, name, func, help)
        if pkg:
            p.add_argument("package")
        if selector:
            p.add_argument("selector", nargs="?", help="tabla (T:G:I o instancia)")
        if locale:
            p.add_argument("--locale", help="idioma, p. ej. es-ES")
        return p

    def keys(p):
        p.add_argument("--key", action="append", help="clave hex de 32 bits, con o sin 0x (repetible)")
        p.add_argument("--name", action="append", help="nombre cuyo fnv32 es la clave (repetible)")

    add_page(cmd("list", list_, "tablas del paquete", selector=False, locale=False))
    p = cmd("get", get, "textos")
    keys(p)
    p.add_argument("--contains", help="filtra por texto")
    add_page(p)
    p = cmd("set", set_, "cambia o añade textos")
    keys(p)
    p.add_argument("--text", help="texto, @fichero o -")
    p.add_argument("--entries", help='JSON {"nombre|0x…": texto}, @fichero o -')
    p.add_argument("--all-locales", action="store_true")
    add_write(p)
    p = cmd("remove", remove, "borra textos")
    keys(p)
    p.add_argument("--all-locales", action="store_true")
    add_write(p)

    def new_table(p):
        p.add_argument("--instance", help="instancia de la tabla (hex o d:)")
        p.add_argument("--group", default="0")
        p.add_argument("--package", help="paquete de entrada (sin él se crea)")
        p.add_argument("--all-locales", action="store_true", help="la tabla en todos los idiomas")
        add_write(p)

    p = cmd("create", create, "tabla nueva", pkg=False, selector=False)
    p.add_argument("--name", help="nombre: instancia = fnv56(nombre)")
    p.add_argument("--strings", help='JSON {"nombre|0x…": texto}, @fichero o -')
    new_table(p)
    p = cmd("export", export, "tabla a JSON (sin --out la devuelve)")
    add_write(p, in_place=False)
    p = cmd("import", import_, "JSON a tabla", pkg=False, selector=False)
    p.add_argument("json", help="JSON, @fichero o -")
    p.add_argument("--table", help="clave T:G:I de la tabla destino")
    p.add_argument("--name", help="nombre: instancia = fnv56(nombre)")
    p.add_argument("--mode", choices=["replace", "merge"], default="merge")
    new_table(p)
    p = cmd("locales", locales, "idiomas presentes; --fill replica a todos", locale=False)
    p.add_argument("--fill", action="store_true")
    p.add_argument("--from", dest="source", default="en-US", help="idioma de origen")
    p.add_argument("--overwrite", action="store_true", help="también las que ya existen")
    add_write(p)
    p = cmd("translate", translate, "traduce los textos (se envían a Google Translate)", locale=False)
    p.add_argument("--to", required=True, help="idioma de destino, p. ej. es-ES, es o spanish")
    p.add_argument("--from", dest="source", default="auto", help="idioma de origen (por defecto: auto)")
    p.add_argument("--delta", action="store_true", help="salta lo que ya está traducido")
    p.add_argument("--external", action="store_true",
                   help="no reconstruye el paquete: --out .json o .package solo con las traducciones")
    add_write(p)
