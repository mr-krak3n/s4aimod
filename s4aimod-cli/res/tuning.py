"""Tuning XML: reading as a tree and editing by path.

Path: segments separated by "/". Each segment is the n attribute of a child or
its position (0, 1, …; -1 = last). Example: "loot_actions/0/actor". The empty
path is the root.
"""

import copy
import re
import xml.etree.ElementTree as ET

from ..core.compat import indent, tostring, xml_parser
from ..core.errors import S4Error

COMMENT = ET.Comment


def parse(data):
    try:
        return ET.fromstring(data, parser=xml_parser())
    except (ET.ParseError, ValueError, LookupError) as e:
        line, col = getattr(e, "position", (None, None))
        raise S4Error("BAD_FORMAT", f"invalid XML: {e}", line=line, column=col) from None


def dump(root, like=b""):
    """Serializes keeping the BOM and line endings of the original `like`."""
    body = '<?xml version="1.0" encoding="utf-8"?>\n' + tostring(root)
    if b"\r\n" in like[:4096]:
        body = body.replace("\r\n", "\n").replace("\n", "\r\n")
    return (b"\xef\xbb\xbf" if like[:3] == b"\xef\xbb\xbf" else b"") + body.encode("utf-8")


def kids(e):
    return [c for c in e if c.tag is not COMMENT]


def value(e):
    return (e.text or "").strip()


def note(e):
    """Comment attached to the value: <T>123<!--name--></T>."""
    return next(((c.text or "").strip() for c in e if c.tag is COMMENT), None)


def header(root):
    g = root.get
    h = {"tag": root.tag, "type": g("i"), "class": g("c"), "module": g("m"), "name": g("n")}
    try:
        h["instance"] = f"{int(g('s')):016X}"
        h["s"] = g("s")
    except (TypeError, ValueError):
        h["instance"] = None
    return h


def tree(e, depth=None):
    o = {"tag": e.tag}
    o.update(e.attrib)
    v, n, ch = value(e), note(e), kids(e)
    if v:
        o["value"] = v
    if n and not ch:
        o["comment"] = n
    if ch:
        if depth == 0:
            o["child_count"] = len(ch)
        else:
            o["children"] = [tree(c, None if depth is None else depth - 1) for c in ch]
    return o


def step(e, seg, path):
    ch = kids(e)
    hit = [c for c in ch if c.get("n") == seg]
    if len(hit) > 1:
        raise S4Error("AMBIGUOUS", f"several elements with n={seg}; use their position", path=path)
    if hit:
        return hit[0]
    if re.fullmatch(r"-?\d+", seg) and -len(ch) <= int(seg) < len(ch):
        return ch[int(seg)]
    raise S4Error("ITEM_NOT_FOUND", f"'{seg}' does not exist in path '{path}'",
                  available=[c.get("n") or i for i, c in enumerate(ch)][:50])


def find(root, path):
    e = root
    for seg in filter(None, path.split("/")):
        e = step(e, seg, path)
    return e


def fragment(text):
    """XML fragment with one or several elements."""
    ch = kids(parse(f"<x>{text}</x>".encode("utf-8")))
    if not ch:
        raise S4Error("BAD_VALUE", "the XML fragment contains no elements")
    return [copy.deepcopy(c) for c in ch]


def _reindent(root):
    indent(root)


def set_value(root, path, val=None, attrs=None):
    e = find(root, path)
    if val is not None:
        if kids(e):
            raise S4Error("BAD_VALUE", f"'{path}' has children; it does not take a simple value", children=len(kids(e)))
        for c in list(e):
            e.remove(c)          # the comment described the old value
        e.text = val
    for k, v in (attrs or {}).items():
        if v is None:
            e.attrib.pop(k, None)
        else:
            e.set(k, v)
    return e


def insert(root, path, xml, at=None):
    e = find(root, path)
    new = fragment(xml)
    if value(e):
        raise S4Error("BAD_VALUE", f"'{path}' contains a value, not a list")
    names = {c.get("n") for c in kids(e)} - {None}
    for n in new:
        if n.get("n") in names:
            raise S4Error("EXISTS", f"there is already a child n={n.get('n')} in '{path}'")
    ch = kids(e)
    pos = len(e) if at is None or at >= len(ch) else list(e).index(ch[at])
    for i, n in enumerate(new):
        e.insert(pos + i, n)
    _reindent(root)
    return len(new)


def replace(root, path, xml):
    e = find(root, path)
    if e is root:
        raise S4Error("BAD_VALUE", "the root cannot be replaced; use `package put`")
    new = fragment(xml)
    parent = next(p for p in root.iter() if any(c is e for c in p))
    i = next(i for i, c in enumerate(parent) if c is e)
    parent.remove(e)
    for k, n in enumerate(new):
        parent.insert(i + k, n)
    _reindent(root)


def delete(root, path):
    e = find(root, path)
    if e is root:
        raise S4Error("BAD_VALUE", "the root cannot be deleted; use `package remove`")
    next(p for p in root.iter() if any(c is e for c in p)).remove(e)
    _reindent(root)


def paths(root):
    """Yields (path, element) of the whole tree."""
    def walk(e, pre):
        yield pre, e
        ch = kids(e)
        names = [c.get("n") for c in ch]
        for i, c in enumerate(ch):
            n = names[i]
            seg = n if n and names.count(n) == 1 and "/" not in n else str(i)
            yield from walk(c, f"{pre}/{seg}" if pre else seg)
    yield from walk(root, "")


def refs(root):
    """References to other resources: tuning ids, texts and TGI keys."""
    out = []
    for p, e in paths(root):
        v = value(e)
        if not v or e is root:
            continue
        r = None
        if re.fullmatch(r"0x[0-9A-Fa-f]{1,8}", v):
            r = {"kind": "string", "key": f"0x{int(v, 16):08X}"}
        elif re.fullmatch(r"[0-9A-Fa-f]{8}:[0-9A-Fa-f]{8}:[0-9A-Fa-f]{16}", v):
            r = {"kind": "resource", "key": v.upper()}
        elif v.isdigit() and (int(v) > 9999 or note(e)):
            r = {"kind": "tuning", "s": v, "instance": f"{int(v):016X}"}
        if r:
            r["path"] = p
            if note(e):
                r["comment"] = note(e)
            out.append(r)
    return out


def create(itype, cls, module, name, s, body=None):
    root = ET.Element("I" if itype != "tuning" else "M")
    if itype != "tuning":
        root.set("c", cls)
        root.set("i", itype)
        root.set("m", module)
    root.set("n", name)
    root.set("s", str(s))
    for c in fragment(body) if body else []:
        root.append(c)
    _reindent(root)
    return root
