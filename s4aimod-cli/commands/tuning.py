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
            ctx.warn(f"{sel} does not exist as hexadecimal: taken as decimal (d:{sel})")
            return int(sel), None
    head, sep, name = sel.partition(":")
    tid = types.TUNING_IDS.get(head.lower()) if sep else None
    name = name if tid is not None else sel
    hits = ix.named(name, tid) or ix.named(name, tid, partial=True)
    if not hits:
        raise S4Error("ITEM_NOT_FOUND", f"no tuning is named: {sel}", selector=sel)
    if len(hits) > 1:
        raise S4Error("AMBIGUOUS", f"several tunings match: {sel}",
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
        raise S4Error("BAD_VALUE", "--depth cannot be negative")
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
                ctx.warn(f"{info['name']}: it is only in a combined tuning that a game update replaces "
                         "without it; the game probably no longer uses it")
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
            out.append(f"… {i['more_lines']} more lines (--path PATH for a part, --limit 0 for everything)")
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
            raise S4Error("BAD_VALUE", f"--attr expects name=value: {a}")
        out[k] = v or None          # "name=" removes the attribute
    return out


def set_(args, ctx):
    value = None if args.value is None else text_input(args.value)
    attrs = _attrs(args.attr)
    if value is None and not attrs:
        raise S4Error("USAGE", "give --value or --attr")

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
        ctx.warn(f"{e.message}: the class cannot be read; the options come only from the game's examples")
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
        raise S4Error("BAD_VALUE", "--examples cannot be negative and --sample must be 1 or more")
    with open_index(args, ctx) as ix:
        xml, info = ix.tuning_xml(*_lookup(ix, args.selector, ctx))
        with guard(info["key"]):
            root = tuning.parse(xml)
        cls, module = root.get("c"), root.get("m")
        if not cls or not module:
            raise S4Error("UNSUPPORTED", f"{info['name']} has no Python class: it is not an <I> tuning")
        tid = Key.parse(info["key"]).type
        load = _script_loader(args, ctx)
        found = {"options": [], "bases": [], "missing": []}
        if load is not None:
            found = tunables.class_options(load, module, cls)
        for m in found["missing"]:
            ctx.warn(f"{m}: could not be read; the options it declares are missing")
        others = [r for r in ix.tunings(tid, cls=cls, limit=args.sample) if r.get("s") != root.get("s")]
        mine, theirs = _children(root), [(r, _children(r)) for r in others]
        options = {o["name"]: o for o in found["options"]}
        for name in list(mine) + [n for _, kids in theirs for n in kids]:
            options.setdefault(name, {"name": name, "kind": None, "declared_in": None, "description": None,
                                      "declaration": None})
        if args.option:
            if args.option not in options:
                raise S4Error("ITEM_NOT_FOUND", f"{cls} does not have the option {args.option}",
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
    out = [f"# {d['name']}  {d['key']}", f"class: {d['class']}"]
    if d["bases"]:
        out.append("inherits from: " + ", ".join(b.rsplit(".", 1)[-1] for b in d["bases"]))
    out.append(f"examples taken from {d['sampled']} game tunings of the same class")
    for o in d["options"]:
        out.append("")
        out.append(f"{o['name']}{' : ' + o['kind'] if o['kind'] else ''}  (used by {o['used']})")
        if o["description"]:
            text = o["description"]
            out.append("  " + (text if args.option or len(text) <= 200 else text[:199] + "…"))
        if o.get("declaration"):
            out.append(f"  declaration: {o['declaration']}")
        if o["value"] is not None and not args.option:
            out.append(f"  here: {o['value']}")
        for x in o["examples"]:
            if args.option:
                out.append(f"  example from {x['from']}:")
                out += ["    " + line for line in x["value"].split("\n")]
            else:
                out.append(f"  e.g. {x['value']}  [{x['from']}]")
    if d["next_offset"] is not None:
        out.append(f"\n… {d['total'] - d['next_offset']} more options: --offset {d['next_offset']}, "
                   "or --option NAME for a single one")
    return "\n".join(out)


def _check_instance(root, instance):
    h = tuning.header(root)
    if h["instance"] is None or int(h["instance"], 16) != instance:
        raise S4Error("BAD_VALUE", f"the s attribute of the XML ({root.get('s')}) does not match instance {instance}")


def load_simdata(path, name=None):
    """SimData from binary (DATA) or JSON; if it has a single instance it is renamed."""
    data = read_file(removeprefix(path, "@"))
    with guard(path):
        doc = simdata.decode(data) if data[:4] == b"DATA" else parse_json(data.decode("utf-8-sig"))
        if not isinstance(doc, dict) or not isinstance(doc.get("instances"), list):
            raise S4Error("BAD_VALUE", "it is not a SimData (binary or JSON)", path=path)
        if name and len(doc["instances"]) == 1:
            doc["instances"][0]["name"] = name
        return simdata.encode(doc)


def create(args, ctx):
    itype = args.type.lower()
    tid = types.TUNING_IDS.get(itype)
    if tid is None:
        raise S4Error("BAD_VALUE", f"unknown tuning type: {args.type}", hint="s4aimod-cli types --kind tuning")
    if args.body is not None and args.xml is not None:
        raise S4Error("USAGE", "use --body or --xml, not both")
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
                raise S4Error("BAD_VALUE", f"the n attribute of the XML ({root.get('n')}) does not match --name")
            if root.get("s") is None:
                root.set("s", str(inst))
            elif args.instance is None and root.get("s").isdigit():
                inst = int(root.get("s"))
            _check_instance(root, inst)
            got = root.get("i") if root.tag == "I" else "tuning"
            if got != itype:
                raise S4Error("BAD_VALUE", f"the XML is of type '{got}', not '{itype}'")
        else:
            if itype != "tuning" and not (args.cls and args.module):
                raise S4Error("USAGE", "--class and --module are required without --xml")
            body = text_input(args.body) if args.body is not None else None
            root = tuning.create(itype, args.cls, args.module, args.name, inst, body)
        xml = tuning.dump(root)
    key = Key(tid, parse_int(args.group, 32, "group"), inst)
    sim = load_simdata(args.with_simdata, args.name) if args.with_simdata else None

    def run(p):
        if p.find(key):
            raise S4Error("EXISTS", f"{key} already exists", key=str(key))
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
        raise S4Error("UNSUPPORTED", "only <I> tunings can be cloned; to replace another resource use `override`")
    if args.instance is not None:
        inst = parse_int(args.instance, 64, "instancia")
    else:
        inst = fnv32(args.name) | 0x80000000 if args.bits == 32 else high_bit64(args.name)
    old_name, old = root.get("n"), key.instance
    if inst == old:
        raise S4Error("BAD_VALUE", "the clone needs a name or instance different from those of the original")
    new_key = Key(key.type, parse_int(args.group, 32, "group"), inst)
    if os.path.isfile(db_path(args, ctx)):
        with open_index(args, ctx) as ix:
            if any(r["source"] == "game" for r in ix.where(new_key)):
                raise S4Error("EXISTS", f"the game already has a resource {new_key}: the clone would replace it",
                              key=str(new_key))
    own_refs = [path for path, el in tuning.paths(root) if tuning.value(el) == str(old)]
    if own_refs:
        ctx.warn(f"the XML references the original's ID ({old}) and it is left as is: {', '.join(own_refs[:10])}")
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
                raise S4Error("EXISTS", f"{k} already exists", key=str(k))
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
        raise S4Error("USAGE", "give --text, --path or --type")
    needle = args.text.lower() if args.text else None
    wanted = types.parse(args.type) if args.type else None
    out = []
    for src in args.packages:
        if not os.path.isfile(src):
            raise S4Error("FILE_NOT_FOUND", f"the file does not exist: {src}", path=src)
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
        p.add_argument("selector", help="T:G:I or instance")
        if path is not None:
            p.add_argument("--path", required=path, help="path: n or position separated by /")
        return p

    p = command(g, "show", show, "game tuning read from the index: one or several, compact and with names")
    p.add_argument("selector", nargs="+", help="name, type:name, T:G:I or instance (hex or d:decimal)")
    p.add_argument("--path", help="only a part: n or position separated by /")
    p.add_argument("--depth", type=int, help="levels shown")
    p.add_argument("--xml", action="store_true", help="the XML as is, to copy it")
    p.add_argument("--locale", default="en-US", help="language of the texts (default: en-US)")
    p.add_argument("--limit", type=int, default=400, help="maximum lines of each one (0 = all)")
    p.add_argument("--db", help="index file")
    add_text(p, _show_text)

    p = command(g, "explain", explain, "Python class of a tuning, options it accepts and examples from the game")
    p.add_argument("selector", help="name, type:name, T:G:I or instance (hex or d:decimal)")
    p.add_argument("--option", help="a single option, with its declaration and whole examples")
    p.add_argument("--examples", type=int, default=2, help="different examples of each option (default 2)")
    p.add_argument("--sample", type=int, default=400, help="how many tunings of the same class are looked at (400)")
    p.add_argument("--script", action="append", help="another .ts4script or zip (default: the game's)")
    p.add_argument("--locale", default="en-US", help="language of the texts (default: en-US)")
    p.add_argument("--db", help="index file")
    add_page(p, 60)
    add_text(p, _explain_text)

    p = cmd("get", get, "tree or XML of a tuning", path=False)
    p.add_argument("--depth", type=int)
    p.add_argument("--xml", action="store_true")
    p = cmd("set", set_, "change a value or attributes", path=True)
    p.add_argument("--value", help="text, @file or -")
    p.add_argument("--attr", action="append", help="name=value (empty removes it)")
    add_write(p)
    add_comment_flags(p)
    p = cmd("insert", insert, "add child elements", path=True)
    p.add_argument("--xml", required=True)
    p.add_argument("--at", type=int, help="position (default: at the end)")
    add_write(p)
    add_comment_flags(p)
    p = cmd("replace", replace, "replace an element", path=True)
    p.add_argument("--xml", required=True)
    add_write(p)
    add_comment_flags(p)
    add_write(cmd("delete", delete, "delete an element", path=True))
    add_page(cmd("refs", refs, "references to other resources"), 200)

    p = command(g, "create", create, "new tuning (instance = hash of the name)")
    p.add_argument("--type", required=True, help="type (buff, trait, interaction, …)")
    p.add_argument("--name", required=True)
    p.add_argument("--class", dest="cls")
    p.add_argument("--module")
    p.add_argument("--body", help="XML fragment with the children of the root")
    p.add_argument("--xml", help="whole XML document")
    p.add_argument("--instance", help="hex or d:decimal")
    p.add_argument("--bits", type=int, choices=[64, 32], default=64)
    p.add_argument("--group", default="0")
    p.add_argument("--with-simdata", help="binary SimData or JSON")
    p.add_argument("--package", help="input package (created if omitted)")
    add_write(p)
    add_comment_flags(p)

    p = command(g, "clone", clone, "copy a tuning with a new name and instance (the original does not change)")
    p.add_argument("selector", help="name, type:name, T:G:I or instance of the one to copy (with --from, without name)")
    p.add_argument("--name", required=True, help="name of the new one")
    p.add_argument("--instance", help="hex or d:decimal (default: hash of the name)")
    p.add_argument("--bits", type=int, choices=[64, 32], default=64)
    p.add_argument("--group", default="0")
    p.add_argument("--from", dest="source", action="append", help="source package (repeatable); without it, the index")
    p.add_argument("--no-simdata", action="store_true")
    p.add_argument("--package", help="mod to add it to (created if omitted)")
    p.add_argument("--db", help="index file")
    add_write(p)
    add_comment_flags(p, db=False)

    p = command(g, "comment", comment, "comment the sources of a project with the names of what they reference")
    p.add_argument("folder", help="project folder")
    p.add_argument("--locale", default="en-US", help="language of the texts (default: en-US)")
    p.add_argument("--dry-run", action="store_true", help="report without writing anything")
    p.add_argument("--db", help="index file")

    p = command(g, "find", find, "search the tuning of several packages")
    p.add_argument("packages", nargs="+")
    p.add_argument("--text", help="text in name, value or comment")
    p.add_argument("--path", help="path or end of path")
    p.add_argument("--type")
    add_page(p)
