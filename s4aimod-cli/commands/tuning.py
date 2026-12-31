"""tuning: show, explain, get, set, insert, replace, delete, refs, create, find, clone, comment."""

import os
import re
import xml.etree.ElementTree as ET

from .. import comments
from ..core import types
from ..core.compat import removeprefix, tostring
from ..core.dbpf import Key, Package
from ..core.errors import S4Error
from ..core.hashing import fnv32, high_bit64
from ..res import scriptview, simdata, stbl, tunables, tuning
from . import override
from .annotate import add_comment_flags, comment_sources, commenter
from .common import (add_page, add_text, add_write, command, cut, edit_package, group, guard, is_instance, live,
                     names_of, page, parse_int, parse_json, put_change, read_file, real_changes, resolve, resource_json, text_input)
from .index import db_path, index_path, open_index, short_key
from .script import _archives

KINDS = ("tuning", "xml")


def _load(p, sel):
    e = resolve(p, sel, KINDS)
    data = p.data(e)
    with guard(str(e.key)):
        return e, data, tuning.parse(data)


def _element(root, path):
    with guard(path):
        return tuning.find(root, path or "")


def get(args, ctx):
    with Package.open(args.package) as p:
        e, data, root = _load(p, args.selector)
    el = _element(root, args.path)
    out = {"key": str(e.key), "header": tuning.header(root)}
    if args.path:
        out["path"] = args.path
    with guard(str(e.key)):
        if args.xml:
            out["xml"] = data.decode("utf-8-sig", "replace") if el is root else tostring(el).strip()
        else:
            out["tree"] = tuning.tree(el, args.depth)
    return out


def _lookup(ix, sel, ctx):
    """(instance, type|None) of an index tuning: key, instance, name or type:name."""
    if re.fullmatch(r"[^:]+:[0-9A-Fa-fx]+:[0-9A-Fa-fx]+", sel):
        k = Key.parse(sel)
        return k.instance, k.type
    if is_instance(sel):
        inst = parse_int(sel, 64, "instancia")
        if ix.search(instance=inst, limit=1)["total"]:
            return inst, None
        if sel.isdecimal() and ix.search(instance=int(sel), limit=1)["total"]:
            ctx.warn(f"{sel} no existe en hexadecimal: se toma como decimal (d:{sel})")
            return int(sel), None
    head, sep, name = sel.partition(":")
    tid = types.TUNING_IDS.get(head.lower()) if sep else None
    name = name if tid is not None else sel
    hits = ix.named(name, tid) or ix.named(name, tid, partial=True)
    if not hits:
        raise S4Error("ITEM_NOT_FOUND", f"no hay ningún tuning que se llame: {sel}", selector=sel)
    if len(hits) > 1:
        raise S4Error("AMBIGUOUS", f"varios tuning coinciden con: {sel}",
                      candidates=[f"{types.name(t) or f'{t:08X}'}:0:{i:X} {n}" for t, i, n in hits])
    return hits[0][1], hits[0][0]


def _compact(el, notes, depth=None, level=0):
    """One line per element: tag, name, attributes, value and, after #, what it refers to."""
    kids = tuning.kids(el)
    line = " " * level + el.tag
    if el.get("n"):
        line += " " + el.get("n")
    line += "".join(f" {k}={v}" for k, v in el.attrib.items() if k != "n")
    v = tuning.value(el)
    if v:
        line += ": " + v.replace("\r", "").replace("\n", "\\n")
    note = notes.get(v) or tuning.note(el)
    if note:
        line += "  # " + note.replace("\n", "\\n")
    if kids and depth is not None and level >= depth:
        return [f"{line} … ({len(kids)})"]
    out = [line]
    for k in kids:
        out += _compact(k, notes, depth, level + 1)
    return out


def _notes(ix, roots, locale):
    """{XML value: name of the resource or text it refers to}."""
    rows = [r for root in roots for r in tuning.refs(root)]
    ids = {r["s"]: int(r["s"]) for r in rows if r["kind"] == "tuning" and not int(r["s"]) >> 64}
    ids.update((r["key"], int(r["key"][-16:], 16)) for r in rows if r["kind"] == "resource")
    names = ix.names(ids.values())
    out = {v: names[i] for v, i in ids.items() if i in names}
    texts = ix.texts([int(r["key"], 16) for r in rows if r["kind"] == "string"], locale)
    return out, texts


def show(args, ctx):
    if args.depth is not None and args.depth < 0:
        raise S4Error("BAD_VALUE", "--depth no puede ser negativo")
    locale = stbl.parse_locale(args.locale)
    found, errors = [], []
    with open_index(args, ctx) as ix:
        for sel in dict.fromkeys(args.selector):
            try:
                xml, info = ix.tuning_xml(*_lookup(ix, sel, ctx))
                with guard(info["key"]):
                    root = tuning.parse(xml)
                found.append((info, root, _element(root, args.path)))
            except S4Error as e:
                errors.append(e)
                continue
            if info.get("superseded_by"):
                ctx.warn(f"{info['name']}: solo está en un combined tuning que una actualización del juego sustituye "
                         "sin él; es probable que el juego ya no lo use")
        if not found:
            raise errors[0]
        names, texts = ({}, {}) if args.xml else _notes(ix, [el for _, _, el in found], locale)
    for e in errors:
        cands = e.details.get("candidates")
        ctx.warn(e.message + (": " + "; ".join(map(str, cands[:10])) if cands else ""))
    items = []
    for info, root, el in found:
        if args.xml:
            body = tostring(el).strip()
        else:
            notes = {**names, **{tuning.value(x): repr(texts[int(tuning.value(x), 16)]) for x in el.iter()
                                 if x.tag is not tuning.COMMENT
                                 and re.fullmatch(r"0x[0-9A-Fa-f]{1,8}", tuning.value(x))
                                 and int(tuning.value(x), 16) in texts}}
            body = "\n".join(_compact(el, notes, args.depth))
        body, more = cut(body, args.limit)
        items.append({"key": info["key"], "name": info["name"], "source": info["source"], "package": info["package"],
                      "path": args.path, "text": body, "more_lines": more})
    return {"items": items}


def _show_text(d, args):
    out = []
    for i in d["items"]:
        mod = "" if i["source"] == "game" else f" [{i['source']}]"
        out.append(f"## {short_key(i['key'])} {i['name']}{' ' + i['path'] if i['path'] else ''}{mod}\n{i['text']}")
        if i["more_lines"]:
            out.append(f"… {i['more_lines']} líneas más (--path RUTA para una parte, --limit 0 para todo)")
    return "\n".join(out)


def _edit(args, ctx, fn):
    """fn(root) -> detail of the change."""
    def run(p):
        e, data, root = _load(p, args.selector)
        with guard(str(e.key)):
            detail = fn(root)
            new = tuning.dump(root, data)
            tuning.parse(new)       # an XML that cannot be read back is never saved
            if tuning.tree(tuning.parse(data)) == tuning.tree(tuning.parse(new)):
                return []
        own = comments.Names().add_package(p)
        own.add_tuning(new, e.key.instance)
        with commenter(args, ctx, own) as annotate:
            new = annotate(new)
        # `replace` can remove a comment that has just been restored: that is not a change
        if tuning.tree(tuning.parse(data)) == tuning.tree(tuning.parse(new)):
            return []
        return [{**put_change(p, e.key, new), **detail}]
    return edit_package(args, ctx, args.package, run)


def _attrs(items):
    out = {}
    for a in items or []:
        k, sep, v = a.partition("=")
        if not sep or not k:
            raise S4Error("BAD_VALUE", f"--attr espera nombre=valor: {a}")
        out[k] = v or None          # "name=" removes the attribute
    return out


def set_(args, ctx):
    value = None if args.value is None else text_input(args.value)
    attrs = _attrs(args.attr)
    if value is None and not attrs:
        raise S4Error("USAGE", "indica --value o --attr")

    def fn(root):
        el = tuning.find(root, args.path)
        old = tuning.value(el)
        # setting the same value must not take away the comment that names it
        same = value == old and not tuning.kids(el)
        tuning.set_value(root, args.path, None if same else value, attrs)
        d = {"path": args.path}
        if value is not None:
            d.update(old=old, new=value)
        if attrs:
            d["attrs"] = attrs
        return d
    return _edit(args, ctx, fn)


def insert(args, ctx):
    xml = text_input(args.xml)
    return _edit(args, ctx, lambda r: {"path": args.path, "inserted": tuning.insert(r, args.path, xml, args.at)})


def replace(args, ctx):
    xml = text_input(args.xml)

    def fn(root):
        tuning.replace(root, args.path, xml)
        return {"path": args.path, "op": "replace"}
    return _edit(args, ctx, fn)


def delete(args, ctx):
    def fn(root):
        tuning.delete(root, args.path)
        return {"path": args.path, "op": "delete"}
    return _edit(args, ctx, fn)


def refs(args, ctx):
    with Package.open(args.package) as p:
        e, _, root = _load(p, args.selector)
        tunings, strings = {x.key.instance for x in live(p) if types.kind(x.key.type) == "tuning"}, set()
        keys = {str(x.key) for x in live(p)}
        for x in live(p):
            if x.key.type == types.STBL:
                strings.update(r["key"] for r in resource_json(x.key, p.data(x))["strings"])
        names = names_of(p)
    rows = tuning.refs(root)
    for r in rows:
        if r["kind"] == "tuning":
            r["present"] = int(r["instance"], 16) in tunings
            if r["present"]:
                r["name"] = names.get(int(r["instance"], 16))
        elif r["kind"] == "string":
            r["present"] = r["key"] in strings
        else:
            r["present"] = r["key"] in keys
    return {"key": str(e.key), **page(rows, args, "refs")}


def _script_loader(args, ctx):
    """load(module) -> source of the game's scripts (or of --script), or None; it warns once if it cannot."""
    try:
        paths = _archives(args, ctx)
        tools = {"python37": ctx.need("python37"), "unpyc3": ctx.need("unpyc3"),
                 "stdlib": ctx.config.get("python37_stdlib")}
    except S4Error as e:
        ctx.warn(f"{e.message}: no se puede leer la clase; las opciones salen solo de los ejemplos del juego")
        return None
    cache = None if args.script else os.path.join(os.path.dirname(index_path(ctx.config)), "scripts")
    return lambda module: scriptview.source(paths, module, tools, cache)


def _short(el, notes, limit=160):
    """Value of an option in one line."""
    if not tuning.kids(el):
        v = tuning.value(el)
        if not v:          # a variant or an optional left without content says it all in its attributes
            return " ".join(f"{k}={x}" for k, x in el.attrib.items() if k != "n")
        note = notes.get(v) or tuning.note(el)
        text = f"{v}  # {note}" if note else v
    else:
        text = " | ".join(x.strip() for x in _compact(el, notes)[1:])
    text = text.replace("\n", " ")
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _children(root):
    return {el.get("n"): el for el in tuning.kids(root) if el.get("n")}


def explain(args, ctx):
    locale = stbl.parse_locale(args.locale)
    if args.examples < 0 or args.sample < 1:
        raise S4Error("BAD_VALUE", "--examples no puede ser negativo y --sample debe ser 1 o más")
    with open_index(args, ctx) as ix:
        xml, info = ix.tuning_xml(*_lookup(ix, args.selector, ctx))
        with guard(info["key"]):
            root = tuning.parse(xml)
        cls, module = root.get("c"), root.get("m")
        if not cls or not module:
            raise S4Error("UNSUPPORTED", f"{info['name']} no tiene clase de Python: no es un tuning <I>")
        tid = Key.parse(info["key"]).type
        load = _script_loader(args, ctx)
        found = {"options": [], "bases": [], "missing": []}
        if load is not None:
            found = tunables.class_options(load, module, cls)
        for m in found["missing"]:
            ctx.warn(f"{m}: no se pudo leer; faltan las opciones que declare")
        others = [r for r in ix.tunings(tid, cls=cls, limit=args.sample) if r.get("s") != root.get("s")]
        mine, theirs = _children(root), [(r, _children(r)) for r in others]
        options = {o["name"]: o for o in found["options"]}
        for name in list(mine) + [n for _, kids in theirs for n in kids]:
            options.setdefault(name, {"name": name, "kind": None, "declared_in": None, "description": None,
                                      "declaration": None})
        if args.option:
            if args.option not in options:
                raise S4Error("ITEM_NOT_FOUND", f"{cls} no tiene la opción {args.option}",
                              options=sorted(options)[:200])
            options = {args.option: options[args.option]}
        picked = {}
        for name in options:
            uses = [(r.get("n"), kids[name]) for r, kids in theirs if name in kids]
            distinct = {}
            for owner, el in sorted(uses, key=lambda u: sum(1 for _ in u[1].iter())):          # simplest first
                distinct.setdefault(ET.tostring(el).strip(), (owner, el))
            if name in mine and not args.option:          # the value this one already has teaches nothing new
                distinct.pop(ET.tostring(mine[name]).strip(), None)
            picked[name] = len(uses), list(distinct.values())[:args.examples]
        shown = [el for _, ex in picked.values() for _, el in ex] + [mine[n] for n in options if n in mine]
        holder = ET.Element("I")          # refs() looks below the root it is given
        holder.extend(shown)
        names, texts = _notes(ix, [holder], locale)
    notes = {**texts, **names}
    rows = []
    for name, o in options.items():
        used, examples = picked[name]
        row = {"name": name, "kind": o["kind"], "used": used, "value": None, "declared_in": o["declared_in"],
               "description": o["description"],
               "examples": [{"from": owner, "value": _short(el, notes)} for owner, el in examples]}
        if name in mine:
            row["value"] = _short(mine[name], notes)
        if args.option:
            row["declaration"] = o["declaration"]
            for x, (_, el) in zip(row["examples"], examples):
                x["value"] = "\n".join(_compact(el, notes))
        rows.append(row)
    rows.sort(key=lambda r: (r["value"] is None, -r["used"], r["name"]))
    res = {"name": info["name"], "key": info["key"], "type": root.get("i"), "class": f"{module}.{cls}",
           "bases": found["bases"], "sampled": len(others)}
    res.update(page(rows, args, "options"))
    return res


def _explain_text(d, args):
    out = [f"# {d['name']}  {d['key']}", f"clase: {d['class']}"]
    if d["bases"]:
        out.append("hereda de: " + ", ".join(b.rsplit(".", 1)[-1] for b in d["bases"]))
    out.append(f"ejemplos sacados de {d['sampled']} tuning del juego de la misma clase")
    for o in d["options"]:
        out.append("")
        out.append(f"{o['name']}{' : ' + o['kind'] if o['kind'] else ''}  (lo usan {o['used']})")
        if o["description"]:
            text = o["description"]
            out.append("  " + (text if args.option or len(text) <= 200 else text[:199] + "…"))
        if o.get("declaration"):
            out.append(f"  declaración: {o['declaration']}")
        if o["value"] is not None and not args.option:
            out.append(f"  aquí: {o['value']}")
        for x in o["examples"]:
            if args.option:
                out.append(f"  ejemplo de {x['from']}:")
                out += ["    " + line for line in x["value"].split("\n")]
            else:
                out.append(f"  p. ej. {x['value']}  [{x['from']}]")
    if d["next_offset"] is not None:
        out.append(f"\n… {d['total'] - d['next_offset']} opciones más: --offset {d['next_offset']}, "
                   "o --option NOMBRE para una sola")
    return "\n".join(out)


def _check_instance(root, instance):
    h = tuning.header(root)
    if h["instance"] is None or int(h["instance"], 16) != instance:
        raise S4Error("BAD_VALUE", f"el atributo s del XML ({root.get('s')}) no coincide con la instancia {instance}")


def load_simdata(path, name=None):
    """SimData from binary (DATA) or JSON; if it has a single instance it is renamed."""
    data = read_file(removeprefix(path, "@"))
    with guard(path):
        doc = simdata.decode(data) if data[:4] == b"DATA" else parse_json(data.decode("utf-8-sig"))
        if not isinstance(doc, dict) or not isinstance(doc.get("instances"), list):
            raise S4Error("BAD_VALUE", "no es un SimData (binario ni JSON)", path=path)
        if name and len(doc["instances"]) == 1:
            doc["instances"][0]["name"] = name
        return simdata.encode(doc)


def create(args, ctx):
    itype = args.type.lower()
    tid = types.TUNING_IDS.get(itype)
    if tid is None:
        raise S4Error("BAD_VALUE", f"tipo de tuning desconocido: {args.type}", hint="s4aimod-cli types --kind tuning")
    if args.body is not None and args.xml is not None:
        raise S4Error("USAGE", "usa --body o --xml, no los dos")
    bits = args.bits
    if args.instance is not None:
        inst = parse_int(args.instance, 64, "instancia")
    elif bits == 32:
        inst = fnv32(args.name) | 0x80000000
    else:
        inst = high_bit64(args.name)
    with guard("XML"):
        if args.xml is not None:
            root = tuning.parse(text_input(args.xml).encode("utf-8"))
            if root.get("n") != args.name:
                raise S4Error("BAD_VALUE", f"el atributo n del XML ({root.get('n')}) no coincide con --name")
            if root.get("s") is None:
                root.set("s", str(inst))
            elif args.instance is None and root.get("s").isdigit():
                inst = int(root.get("s"))
            _check_instance(root, inst)
            got = root.get("i") if root.tag == "I" else "tuning"
            if got != itype:
                raise S4Error("BAD_VALUE", f"el XML es de tipo '{got}', no '{itype}'")
        else:
            if itype != "tuning" and not (args.cls and args.module):
                raise S4Error("USAGE", "--class y --module son obligatorios sin --xml")
            body = text_input(args.body) if args.body is not None else None
            root = tuning.create(itype, args.cls, args.module, args.name, inst, body)
        xml = tuning.dump(root)
    key = Key(tid, parse_int(args.group, 32, "grupo"), inst)
    sim = load_simdata(args.with_simdata, args.name) if args.with_simdata else None

    def run(p):
        if p.find(key):
            raise S4Error("EXISTS", f"ya existe {key}", key=str(key))
        own = comments.Names().add_package(p)
        own.add_tuning(xml, inst)
        with commenter(args, ctx, own) as annotate:
            changes = [put_change(p, key, annotate(xml))]
        if sim is not None:
            changes.append(put_change(p, Key(types.SIMDATA, types.simdata_group(tid), inst), sim))
        return changes, {"key": str(key), "s": str(inst), "name": args.name}
    return edit_package(args, ctx, args.package, run)


def _renamed_simdata(data, old, new):
    """The SimData of a tuning with the name of its clone."""
    doc = simdata.decode(data)
    rows = doc["instances"]
    for i in [x for x in rows if x.get("name") == old] or rows[:1 if len(rows) == 1 else 0]:
        i["name"] = new
    return simdata.encode(doc)


def clone(args, ctx):
    if args.source:
        want = override._selector(args.selector)
        _, key, data, origin, sim = override._locate_in_files(args, ctx, want, tuning_only=True)
    else:
        with open_index(args, ctx) as ix:
            inst, tid = _lookup(ix, args.selector, ctx)
        _, key, data, origin, sim = override._locate_in_index(args, ctx, (tid, None, inst), keep_group=False)
    with guard(str(key)):
        root = tuning.parse(data)
    if root.tag != "I" or types.kind(key.type) != "tuning":
        raise S4Error("UNSUPPORTED", "solo se clonan tuning <I>; para sustituir otro recurso usa `override`")
    if args.instance is not None:
        inst = parse_int(args.instance, 64, "instancia")
    else:
        inst = fnv32(args.name) | 0x80000000 if args.bits == 32 else high_bit64(args.name)
    old_name, old = root.get("n"), key.instance
    if inst == old:
        raise S4Error("BAD_VALUE", "el clon necesita un nombre o una instancia distintos de los del original")
    new_key = Key(key.type, parse_int(args.group, 32, "grupo"), inst)
    if os.path.isfile(db_path(args, ctx)):
        with open_index(args, ctx) as ix:
            if any(r["source"] == "game" for r in ix.where(new_key)):
                raise S4Error("EXISTS", f"el juego ya tiene un recurso {new_key}: el clon lo sustituiría",
                              key=str(new_key))
    own_refs = [path for path, el in tuning.paths(root) if tuning.value(el) == str(old)]
    if own_refs:
        ctx.warn(f"el XML cita el ID del original ({old}) y se deja igual: {', '.join(own_refs[:10])}")
    root.set("n", args.name)
    root.set("s", str(inst))
    with guard("XML"):
        xml = tuning.dump(root, data)
    if sim is not None:
        with guard(str(sim[0])):
            sim = Key(types.SIMDATA, types.simdata_group(key.type), inst), _renamed_simdata(sim[1], old_name, args.name)

    def run(p):
        for k in [new_key] + ([sim[0]] if sim else []):
            if p.find(k):
                raise S4Error("EXISTS", f"ya existe {k}", key=str(k))
        changes = [put_change(p, new_key, override._commented(args, ctx, p, new_key, xml))]
        if sim:
            changes.append(put_change(p, *sim))
        return changes, {"key": str(new_key), "s": str(inst), "name": args.name,
                         "from": {"key": str(key), "name": old_name, "origin": origin},
                         "simdata": str(sim[0]) if sim else None}
    return edit_package(args, ctx, args.package, run)


def comment(args, ctx):
    from .project import _manifest
    folder = os.path.abspath(args.folder)
    _manifest(folder)
    paths = comment_sources(args, ctx, folder, stbl.parse_locale(args.locale))
    res = {"path": folder, "changes": [{"action": "comment", "file": os.path.relpath(p, folder).replace(os.sep, "/")}
                                       for p in paths], "written": bool(paths) and not args.dry_run}
    if args.dry_run:
        res["dry_run"] = True
    return res


def find(args, ctx):
    if not (args.text or args.path or args.type):
        raise S4Error("USAGE", "indica --text, --path o --type")
    needle = args.text.lower() if args.text else None
    wanted = types.parse(args.type) if args.type else None
    out = []
    for src in args.packages:
        if not os.path.isfile(src):
            raise S4Error("FILE_NOT_FOUND", f"no existe el fichero: {src}", path=src)
        try:
            with Package.open(src) as p:
                for e in live(p):
                    if types.kind(e.key.type) != "tuning" or (wanted is not None and e.key.type != wanted):
                        continue
                    try:
                        with guard(str(e.key)):
                            root = tuning.parse(p.data(e))
                            out.extend(_hits(src, e.key, root, args.path, needle))
                    except S4Error as ex:
                        ctx.warn(f"{src} {e.key}: {ex.message}")
        except S4Error as ex:
            ctx.warn(f"{src}: {ex.message}")
    return page(out, args)


def _hits(src, key, root, path, needle):
    base = {"package": src, "key": str(key), "name": root.get("n"), "type": root.get("i")}
    if not path and needle is None:
        yield base
        return
    for p, el in tuning.paths(root):
        if path and not (p == path or p.endswith("/" + path)):
            continue
        hay = [tuning.value(el), tuning.note(el) or "", el.get("n") or ""] + ([root.get("n") or ""] if el is root else [])
        if needle is not None and not any(needle in h.lower() for h in hay):
            continue
        yield {**base, "path": p, "value": tuning.value(el) or None, "comment": tuning.note(el)}


def register(sub):
    g = group(sub, "tuning", "tuning XML")

    def cmd(name, func, help, path=None):
        p = command(g, name, func, help)
        p.add_argument("package")
        p.add_argument("selector", help="T:G:I o instancia")
        if path is not None:
            p.add_argument("--path", required=path, help="ruta: n o posición separados por /")
        return p

    p = command(g, "show", show, "tuning del juego leído del índice: uno o varios, compacto y con nombres")
    p.add_argument("selector", nargs="+", help="nombre, tipo:nombre, T:G:I o instancia (hex o d:decimal)")
    p.add_argument("--path", help="solo una parte: n o posición separados por /")
    p.add_argument("--depth", type=int, help="niveles que se enseñan")
    p.add_argument("--xml", action="store_true", help="el XML tal cual, para copiarlo")
    p.add_argument("--locale", default="en-US", help="idioma de los textos (por defecto en-US)")
    p.add_argument("--limit", type=int, default=400, help="máximo de líneas de cada uno (0 = todas)")
    p.add_argument("--db", help="fichero del índice")
    add_text(p, _show_text)

    p = command(g, "explain", explain, "clase de Python de un tuning, opciones que admite y ejemplos del juego")
    p.add_argument("selector", help="nombre, tipo:nombre, T:G:I o instancia (hex o d:decimal)")
    p.add_argument("--option", help="una sola opción, con su declaración y ejemplos enteros")
    p.add_argument("--examples", type=int, default=2, help="ejemplos distintos de cada opción (por defecto 2)")
    p.add_argument("--sample", type=int, default=400, help="cuántos tuning de la misma clase se miran (400)")
    p.add_argument("--script", action="append", help="otro .ts4script o zip (por defecto, los del juego)")
    p.add_argument("--locale", default="en-US", help="idioma de los textos (por defecto en-US)")
    p.add_argument("--db", help="fichero del índice")
    add_page(p, 60)
    add_text(p, _explain_text)

    p = cmd("get", get, "árbol o XML de un tuning", path=False)
    p.add_argument("--depth", type=int)
    p.add_argument("--xml", action="store_true")
    p = cmd("set", set_, "cambia un valor o atributos", path=True)
    p.add_argument("--value", help="texto, @fichero o -")
    p.add_argument("--attr", action="append", help="nombre=valor (vacío lo quita)")
    add_write(p)
    add_comment_flags(p)
    p = cmd("insert", insert, "añade elementos hijos", path=True)
    p.add_argument("--xml", required=True)
    p.add_argument("--at", type=int, help="posición (por defecto al final)")
    add_write(p)
    add_comment_flags(p)
    p = cmd("replace", replace, "sustituye un elemento", path=True)
    p.add_argument("--xml", required=True)
    add_write(p)
    add_comment_flags(p)
    add_write(cmd("delete", delete, "borra un elemento", path=True))
    add_page(cmd("refs", refs, "referencias a otros recursos"), 200)

    p = command(g, "create", create, "tuning nuevo (instancia = hash del nombre)")
    p.add_argument("--type", required=True, help="tipo (buff, trait, interaction, …)")
    p.add_argument("--name", required=True)
    p.add_argument("--class", dest="cls")
    p.add_argument("--module")
    p.add_argument("--body", help="fragmento XML con los hijos de la raíz")
    p.add_argument("--xml", help="documento XML completo")
    p.add_argument("--instance", help="hex o d:decimal")
    p.add_argument("--bits", type=int, choices=[64, 32], default=64)
    p.add_argument("--group", default="0")
    p.add_argument("--with-simdata", help="SimData binario o JSON")
    p.add_argument("--package", help="paquete de entrada (sin él se crea)")
    add_write(p)
    add_comment_flags(p)

    p = command(g, "clone", clone, "copia un tuning con nombre e instancia nuevos (el original no cambia)")
    p.add_argument("selector", help="nombre, tipo:nombre, T:G:I o instancia del que se copia (con --from, sin nombre)")
    p.add_argument("--name", required=True, help="nombre del nuevo")
    p.add_argument("--instance", help="hex o d:decimal (por defecto, hash del nombre)")
    p.add_argument("--bits", type=int, choices=[64, 32], default=64)
    p.add_argument("--group", default="0")
    p.add_argument("--from", dest="source", action="append", help="paquete de origen (repetible); sin él, el índice")
    p.add_argument("--no-simdata", action="store_true")
    p.add_argument("--package", help="mod al que añadirlo (sin él se crea)")
    p.add_argument("--db", help="fichero del índice")
    add_write(p)
    add_comment_flags(p, db=False)

    p = command(g, "comment", comment, "comenta las fuentes de un proyecto con los nombres de lo que citan")
    p.add_argument("folder", help="carpeta del proyecto")
    p.add_argument("--locale", default="en-US", help="idioma de los textos (por defecto en-US)")
    p.add_argument("--dry-run", action="store_true", help="informa sin escribir nada")
    p.add_argument("--db", help="fichero del índice")

    p = command(g, "find", find, "busca en el tuning de varios paquetes")
    p.add_argument("packages", nargs="+")
    p.add_argument("--text", help="texto en nombre, valor o comentario")
    p.add_argument("--path", help="ruta o final de ruta")
    p.add_argument("--type")
    add_page(p)
