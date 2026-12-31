"""Python 3.7/3.8 equivalents of what the stdlib added later.

The output must be the same in all versions: order of XML attributes,
indentation, definition lines and link resolution.
"""

import ast
import contextlib
import io
import os
import shutil
import sys
import tempfile
import tokenize
import xml.etree.ElementTree as ET

_OLD_XML = sys.version_info < (3, 9)


def removeprefix(text, prefix):
    return text[len(prefix):] if prefix and text.startswith(prefix) else text


@contextlib.contextmanager
def temp_dir(prefix):
    """Temporary folder that does not fail if in the end it cannot be deleted."""
    path = tempfile.mkdtemp(prefix=prefix)
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


# ---------------------------------------------------------------- paths

def _final_path(path):
    import ctypes
    from ctypes import wintypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateFileW.restype = wintypes.HANDLE
    k.CreateFileW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                              wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
    k.GetFinalPathNameByHandleW.argtypes = (wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD)
    k.CloseHandle.argtypes = (wintypes.HANDLE,)
    # without access permissions; FILE_FLAG_BACKUP_SEMANTICS allows opening folders
    h = k.CreateFileW(path, 0, 7, None, 3, 0x02000000, None)
    if h == wintypes.HANDLE(-1).value:
        return None
    try:
        buf = ctypes.create_unicode_buffer(32768)
        if not 0 < k.GetFinalPathNameByHandleW(h, buf, len(buf), 0) < len(buf):
            return None
    finally:
        k.CloseHandle(h)
    out = buf.value
    if out.startswith("\\\\?\\UNC\\"):
        return "\\\\" + out[8:]
    return removeprefix(out, "\\\\?\\")


def realpath(path):
    """os.path.realpath; before 3.8 on Windows it did not follow junctions or links."""
    if os.name != "nt" or sys.version_info >= (3, 8):
        return os.path.realpath(path)
    head, tail = os.path.abspath(path), []
    while True:
        found = _final_path(head)
        parent, name = os.path.split(head)
        if found is None and parent != head:
            head = parent
            tail.insert(0, name)
            continue
        found = found or head
        return os.path.join(found, *tail) if tail else found


# ---------------------------------------------------------------- XML

class _CommentBuilder(ET.TreeBuilder):
    """TreeBuilder(insert_comments=True) from 3.8: only comments inside the root."""

    def __init__(self):
        super().__init__()
        self._depth = 0

    def start(self, tag, attrs):
        self._depth += 1
        return super().start(tag, attrs)

    def end(self, tag):
        self._depth -= 1
        return super().end(tag)

    def comment(self, text):
        if self._depth:
            self.start(ET.Comment, {}).text = text
            self.end(ET.Comment)


def xml_parser():
    """XMLParser that keeps comments."""
    builder = _CommentBuilder() if sys.version_info < (3, 8) else ET.TreeBuilder(insert_comments=True)
    return ET.XMLParser(target=builder)


def tostring(element):
    """ET.tostring(element, encoding="unicode") without reordering the attributes."""
    if not _OLD_XML:
        return ET.tostring(element, encoding="unicode")
    out = io.StringIO()
    qnames, namespaces = ET._namespaces(element, None)
    _serialize(out.write, element, qnames, namespaces)
    return out.getvalue()


def _attrib(text):
    for a, b in (("&", "&amp;"), ("<", "&lt;"), (">", "&gt;"), ('"', "&quot;"),
                 ("\r", "&#13;"), ("\n", "&#10;"), ("\t", "&#09;")):
        if a in text:
            text = text.replace(a, b)
    return text


def _serialize(write, elem, qnames, namespaces):
    tag, text = elem.tag, elem.text
    if tag is ET.Comment:
        write("<!--%s-->" % text)
    elif tag is ET.ProcessingInstruction:
        write("<?%s?>" % text)
    else:
        tag = qnames[tag]
        if tag is None:
            if text:
                write(ET._escape_cdata(text))
            for e in elem:
                _serialize(write, e, qnames, None)
        else:
            write("<" + tag)
            for uri, prefix in sorted((namespaces or {}).items(), key=lambda x: x[1]):
                write(' xmlns%s="%s"' % (":" + prefix if prefix else "", _attrib(uri)))
            for k, v in elem.items():
                if isinstance(k, ET.QName):
                    k = k.text
                v = qnames[v.text] if isinstance(v, ET.QName) else _attrib(v)
                write(' %s="%s"' % (qnames[k], v))
            if text or len(elem):
                write(">")
                if text:
                    write(ET._escape_cdata(text))
                for e in elem:
                    _serialize(write, e, qnames, None)
                write("</" + tag + ">")
            else:
                write(" />")
    if elem.tail:
        write(ET._escape_cdata(elem.tail))


def indent(root, space="  "):
    """ET.indent (3.9)."""
    if not _OLD_XML:
        ET.indent(root, space)
        return
    if not len(root):
        return
    levels = ["\n"]

    def walk(elem, level):
        child = level + 1
        if child == len(levels):
            levels.append(levels[level] + space)
        if not elem.text or not elem.text.strip():
            elem.text = levels[child]
        for c in elem:
            if len(c):
                walk(c, child)
            if not c.tail or not c.tail.strip():
                c.tail = levels[child]
        if not c.tail.strip():
            c.tail = levels[level]

    walk(root, 0)


# ---------------------------------------------------------------- ast

def constant(node):
    """(True, value) if the node is a literal; 3.7 does not generate ast.Constant."""
    if isinstance(node, ast.Constant):
        return True, node.value
    if sys.version_info < (3, 8):
        for name, field in (("Str", "s"), ("Bytes", "s"), ("Num", "n"), ("NameConstant", "value")):
            if isinstance(node, getattr(ast, name)):
                return True, getattr(node, field)
        if isinstance(node, ast.Ellipsis):
            return True, Ellipsis
    return False, None


def definition_lines(data, tree):
    """In 3.7 a decorated definition starts at its decorator; moves it to the def/class line."""
    if sys.version_info >= (3, 8):
        return tree
    nodes = [n for n in ast.walk(tree) if getattr(n, "decorator_list", None)]
    if not nodes:
        return tree
    lines, words = [], {"def", "class", "async"}
    try:
        source = io.BytesIO(data.replace(b"\r\n", b"\n").replace(b"\r", b"\n"))
        first = True      # first token of its logical line?
        for t in tokenize.tokenize(source.readline):
            if t.type in (tokenize.NEWLINE, tokenize.INDENT, tokenize.DEDENT, tokenize.ENCODING):
                first = True
            elif t.type not in (tokenize.NL, tokenize.COMMENT):
                if first and t.string in words:
                    lines.append(t.start[0])
                first = False
    except (tokenize.TokenError, SyntaxError, ValueError):
        return tree
    for n in nodes:
        n.lineno = next((x for x in lines if x >= n.lineno), n.lineno)
    return tree
