"""Combined tuning (62E94D38): all the game's tuning in a single resource.

It is an XML packaged as SimData with six tables: document, nodes,
attributes, child lists, attribute lists (both null-terminated) and
strings. `<r x="N"/>` points to a shared fragment marked with x="N".
It is browsed without building the full tree, which takes hundreds of MB.

Some base packages of the game bring it as text XML, with the same
conventions. `read` returns the appropriate reader, both with the same interface.
"""

import struct
import xml.etree.ElementTree as ET

from ..core.compat import indent
from ..core.errors import S4Error
from .simdata import _Decoder


def read(data):
    if data[:4] == b"DATA":
        return Combined(data)
    if data[:64].lstrip(b"\xef\xbb\xbf \t\r\n")[:1] == b"<":
        return CombinedText(data)
    raise S4Error("UNSUPPORTED", "combined tuning que no es binario ni XML")


class Combined:
    def __init__(self, data):
        if data[:4] != b"DATA":
            raise S4Error("UNSUPPORTED", "combined tuning que no es binario")
        self.d = d = _Decoder(data).load()
        t = d.tables
        if len(t) < 6 or not t[1]["schema"] or not t[2]["schema"]:
            raise S4Error("UNSUPPORTED", "combined tuning con una estructura desconocida", tables=len(t))

        def off(i, *names):
            m = {f["name"]: f["offset"] for f in t[i]["schema"]["fields"]}
            try:
                return [m[n] for n in names]
            except KeyError as e:
                raise S4Error("UNSUPPORTED", f"combined tuning: falta el campo {e}") from None
        self.kids_at, self.text_at, self.attrs_at = off(1, "children", "text", "attrs")
        self.name_at, self.value_at = off(2, "name", "value")
        self.nodes, self.strings = t[1], t[5]
        self.first = d.ptr(t[0]["at"] + off(0, "first_element")[0])
        self.root = self.nodes["at"] + self.nodes["size"] * (self.nodes["count"] - 1)
        self._cache, self._shared = {}, None

    def text(self, i):
        s = self._cache.get(i)
        if s is None:
            s = self._cache[i] = self.d.name(self.strings["at"] + 4 * i) or ""
        return s

    def _list(self, p):
        while p is not None:
            q = self.d.ptr(p)
            if q is None:
                return
            yield q
            p += 4

    def label(self, n):
        return self.text(self.d.u(n + self.text_at))

    def attrs(self, n):
        u = self.d.u
        return {self.text(u(a + self.name_at)): self.text(u(a + self.value_at))
                for a in self._list(self.d.ptr(n + self.attrs_at))}

    def children(self, n):
        return self._list(self.d.ptr(n + self.kids_at))

    def is_text(self, n):
        return n < self.first

    def elements(self):
        size = self.nodes["size"]
        return range(self.first, self.root + size, size)

    def instances(self):
        """Yields (node, attributes) of each <I>/<M> with s, without entering them."""
        stack = [self.root]
        while stack:
            n = stack.pop()
            if self.is_text(n):
                continue
            tag = self.label(n)
            if tag in ("I", "M"):
                a = self.attrs(n)
                if "s" in a:
                    yield n, a
                    continue
            if tag != "g":
                stack.extend(reversed(list(self.children(n))))

    def _marked(self):
        """(node, value) of those with the x attribute, without reading the other attributes: there are hundreds of thousands."""
        u, is_x = self.d.u, {}
        for n in self.elements():
            for a in self._list(self.d.ptr(n + self.attrs_at)):
                k = u(a + self.name_at)
                if k not in is_x:
                    is_x[k] = self.text(k) == "x"
                if is_x[k]:
                    yield n, self.text(u(a + self.value_at))
                    break

    def shared(self, x):
        if self._shared is None:
            self._shared = {}
            for n, x_ in self._marked():
                if self.label(n) != "r":
                    self._shared.setdefault(x_, n)
        return self._shared.get(x)

    def element(self, n, depth=0):
        if depth > 200:
            raise S4Error("BAD_FORMAT", "combined tuning: referencias cíclicas")
        a = self.attrs(n)
        tag = self.label(n)
        if tag == "r":
            src = self.shared(a.get("x"))
            if src is None:
                raise S4Error("BAD_FORMAT", f"combined tuning: referencia x={a.get('x')} sin definición")
            e = self.element(src, depth + 1)
            if "n" in a:
                e.set("n", a["n"])
            return e
        a.pop("x", None)
        e = ET.Element(tag, a)
        for c in self.children(n):
            if self.is_text(c):
                if len(e):
                    e[-1].tail = (e[-1].tail or "") + self.label(c)
                else:
                    e.text = (e.text or "") + self.label(c)
            else:
                e.append(self.element(c, depth + 1))
        return e

    def find(self, s, itype=None):
        for n, a in self.instances():
            if a["s"] == str(s) and (itype is None or a.get("i", "tuning") == itype):
                e = self.element(n)
                indent(e)
                return e
        return None


class CombinedText(Combined):
    """Text XML variant: a node is the position of the element in the
    document; texts are represented by their own string."""

    def __init__(self, data):
        try:
            root = ET.fromstring(data)
        except (ET.ParseError, ValueError, LookupError) as e:
            raise S4Error("BAD_FORMAT", f"combined tuning: XML no válido: {e}") from None
        if root.tag != "combined":
            raise S4Error("UNSUPPORTED", f"combined tuning con una raíz desconocida: <{root.tag}>")
        self.nodes = list(root.iter())
        self.at = {e: i for i, e in enumerate(self.nodes)}
        self.root, self._shared = 0, None

    def label(self, n):
        return n if self.is_text(n) else self.nodes[n].tag

    def attrs(self, n):
        # a node from an outdated index may not exist
        return dict(self.nodes[n].attrib) if n < len(self.nodes) else {}

    def children(self, n):
        e = self.nodes[n]
        if e.text and (e.text.strip() or not len(e)):
            yield e.text
        for c in e:
            yield self.at[c]
            if c.tail and c.tail.strip():
                yield c.tail

    def is_text(self, n):
        return isinstance(n, str)

    def _marked(self):
        return ((i, e.get("x")) for i, e in enumerate(self.nodes) if e.get("x") is not None)


def pack(root):
    """Packs an ElementTree into this format (used by the tests)."""
    strings, ids = [], {}

    def sid(s):
        if s not in ids:
            ids[s] = len(strings)
            strings.append(s)
        return ids[s]
    texts, elems, attrs = [], [], []

    def walk(e):
        ch = []
        if e.text and e.text.strip():
            texts.append(sid(e.text))
            ch.append(("t", len(texts) - 1))
        for c in e:
            ch.append(("e", walk(c)))
        at = []
        for k, v in e.attrib.items():
            attrs.append((sid(k), sid(v)))
            at.append(len(attrs) - 1)
        elems.append((sid(e.tag), ch, at))
        return len(elems) - 1
    walk(root)
    clist, alist, rows = [], [], [(s, None, None) for s in texts]
    for s, ch, at in elems:
        ci = ai = None
        if ch:
            ci = len(clist)
            clist += [i if k == "t" else len(texts) + i for k, i in ch] + [None]
        if at:
            ai = len(alist)
            alist += at + [None]
        rows.append((s, ci, ai))
    from .simdata import _Encoder
    F = lambda n, t, o: {"name": n, "type": t, "offset": o}
    enc = _Encoder({"instances": [], "schemas": [
        {"name": "Doc", "hash": "0x1", "size": 4, "fields": [F("first_element", "Object", 0)]},
        {"name": "Node", "hash": "0x2", "size": 12, "fields": [
            F("attrs", "Object", 0), F("children", "Object", 4), F("text", "UInt32", 8)]},
        {"name": "Attr", "hash": "0x3", "size": 8, "fields": [F("name", "UInt32", 0), F("value", "UInt32", 4)]}]})
    T = [enc.table("Doc", "Doc", "Object"), enc.table(None, "Node", "Object"), enc.table(None, "Attr", "Object"),
         enc.table(None, None, "Object"), enc.table(None, None, "Object"), enc.table(None, None, "String")]
    enc.pool[("String", None)] = T[5]

    def p(t, pos, dst, i):
        enc.put(t, pos, "I", 0x80000000)
        if i is not None:
            enc.fix.append((t, pos, dst, i * dst["size"]))
    for t, n in zip(T, (1, len(rows), len(attrs), len(clist), len(alist), len(strings))):
        enc.alloc(t, n)
    p(T[0], 0, T[1], len(texts))
    for i, (s, c, a) in enumerate(rows):
        p(T[1], 12 * i, T[4], a)
        p(T[1], 12 * i + 4, T[3], c)
        enc.put(T[1], 12 * i + 8, "I", s)
    for i, (k, v) in enumerate(attrs):
        enc.put(T[2], 8 * i, "II", k, v)
    for i, c in enumerate(clist):
        p(T[3], 4 * i, T[1], c)
    for i, a in enumerate(alist):
        p(T[4], 4 * i, T[2], a)
    for i, s in enumerate(strings):
        enc.fix.append((T[5], 4 * i, *enc.text(s)))
    return enc.run()
