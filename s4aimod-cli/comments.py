"""Comments with the name of what is referred to, in a mod's XML:
<T n="x">27767<!--StaticCommodity: StaticCommodity_UseComputer--></T> and <T n="y">0x5D0EBBE8<!--text--></T>.

The file text is edited without reserializing it: only the comments change. What is not
found is left as it was, including any comment it already had.
"""

import os
import re

from .core import types
from .core.errors import S4Error
from .core.hashing import high_bit64
from .res import stbl, tuning

_ATTR = r"""(?:\s+[^\s=<>/]+\s*=\s*(?:"[^"]*"|'[^']*'))*\s*"""
_TOKEN = re.compile(
    r"<!--.*?-->|<!\[CDATA\[.*?\]\]>|"              # what is commented out is not touched
    r"(?P<open><T" + _ATTR + r">)(?P<pre>\s*)(?P<value>[^<>\s](?:[^<>]*[^<>\s])?)(?P<post>\s*)"
    r"(?P<old><!--(?:(?!-->).)*-->)?(?P<tail>\s*)</T>", re.S)
_KEY = re.compile(r"0x[0-9A-Fa-f]{1,8}")
_TGI = re.compile(r"[0-9A-Fa-f]{8}:[0-9A-Fa-f]{8}:[0-9A-Fa-f]{16}")


class Names:
    """The mod's own names and texts; they take precedence over those of the index."""

    def __init__(self, locale=0):
        self.locale = locale
        self.tunings = {}                   # instance -> (class|None, name)
        self._texts = {}                    # key -> (preference, text)

    @property
    def texts(self):
        return {k: v for k, (_, v) in self._texts.items()}

    def add_tuning(self, data, instance=None):
        """XML of a mod tuning; what is not understood is ignored (it will fail where it should)."""
        try:
            root = tuning.parse(data)
            name, s = root.get("n"), instance
            if s is None and name:
                s = int(root.get("s") or high_bit64(name))
        except (S4Error, ValueError):
            return
        if name and root.tag in ("I", "M"):
            self.tunings[s] = root.get("c"), name

    def add_strings(self, locale, rows):
        """rows: (key, flags, text). The requested language wins, then en-US and then any."""
        rank = 2 if locale == self.locale else 1 if locale == stbl.parse_locale("en-US") else 0
        for key, _, text in rows:
            if key not in self._texts or rank > self._texts[key][0]:
                self._texts[key] = rank, text

    def add_package(self, pkg):
        for e in pkg.entries:
            if e.deleted or (e.key.type not in types.TUNING and e.key.type != types.STBL):
                continue
            try:
                data = pkg.data(e)
                if e.key.type == types.STBL:
                    self.add_strings(e.key.instance >> 56, stbl.decode(data))
                else:
                    self.add_tuning(data, e.key.instance)
            except S4Error:
                continue
        return self

    def add_project(self, folder):
        """The sources of a project folder: tuning/, strings/ and the loose resources."""
        from .commands.common import parse_json, read_file
        from .commands.project import _files
        from .commands.stbl import entries_of
        from .core.dbpf import Key
        for path in _files(os.path.join(folder, "tuning")):
            if path.lower().endswith(".xml"):
                self.add_tuning(read_file(path))
        for path in _files(os.path.join(folder, "strings")):
            if not path.lower().endswith(".json"):
                continue
            try:
                doc = parse_json(read_file(path).decode("utf-8-sig", "replace"))
                self.add_strings(stbl.parse_locale(doc.get("locale") or "en-US"), entries_of(doc["strings"]))
            except (S4Error, KeyError, TypeError, AttributeError):
                continue
        for path in _files(os.path.join(folder, "resources")):
            try:
                key = Key.parse(os.path.splitext(os.path.basename(path))[0])
                if key.type == types.STBL:
                    self.add_strings(key.instance >> 56, stbl.decode(read_file(path)))
                elif key.type in types.TUNING:
                    self.add_tuning(read_file(path), key.instance)
            except S4Error:
                continue
        return self


def _clean(text):
    """A single line and without what an XML comment does not allow."""
    text = " ".join(str(text).split())
    # invalid characters are removed first: removing them can bring two hyphens together
    text = "".join(c for c in text if c >= " " and c not in "\ufffe\uffff" and not "\ud800" <= c <= "\udfff")
    while "--" in text:
        text = text.replace("--", "- -")
    if text.endswith("-"):
        text += " "
    return text


def _ref(value, old):
    """("tuning", instance) | ("text", key) | None."""
    if _KEY.fullmatch(value):
        return "text", int(value, 16)
    if _TGI.fullmatch(value):
        return "tuning", int(value[-16:], 16)
    if value.isdecimal() and len(value) <= 20 and (int(value) > 9999 or old and int(value)) and not int(value) >> 64:
        return "tuning", int(value)
    return None


def annotate(data, own, ix=None):
    """(commented XML, {"changed": n, "ambiguous": [instances]}). `ix`: open index or None."""
    report = {"changed": 0, "ambiguous": []}
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return data, report
    found = [_ref(m["value"], m["old"]) for m in _TOKEN.finditer(text) if m["value"]]
    ids = {r[1] for r in found if r and r[0] == "tuning"} - set(own.tunings)
    keys = {r[1] for r in found if r and r[0] == "text"}
    names, ambiguous, texts = {}, set(), {}
    if ix is not None:
        names, ambiguous = ix.described(ids)
        texts = ix.texts(keys - set(own.texts), own.locale)
    names.update(own.tunings)
    texts.update(own.texts)

    def sub(m):
        ref = m["value"] and _ref(m["value"], m["old"])
        if not ref:
            return m[0]
        kind, i = ref
        if kind == "text":
            note = _clean(texts.get(i, ""))
        else:
            cls, name = names.get(i, (None, ""))
            note = _clean(f"{cls}: {name}" if cls and name else name)
        if not note:
            return m[0]
        comment = f"<!--{note}-->"
        if m["old"] == comment:
            return m[0]
        report["changed"] += 1
        before, after = (m["post"], m["tail"]) if m["old"] else ("", m["post"] + m["tail"])
        return m["open"] + m["pre"] + m["value"] + before + comment + after + "</T>"

    new = _TOKEN.sub(sub, text)
    report["ambiguous"] = sorted(ambiguous)
    return (new.encode("utf-8"), report) if report["changed"] else (data, report)
