"""Textures cited by the materials (MATD and MTST) of an RCOL, and changing their keys."""

import struct

from ..core.binary import Reader
from ..core.dbpf import Key
from ..core.errors import S4Error
from .rcol import Rcol

TEXTURES = (4, 0x10004)  # parameter types that cite a texture; 0x40004 (cube map) is left where it is


def _count(r, size):
    """Number of entries of `size` bytes that follow, checking that they fit."""
    n = r.u32()
    if n * size > len(r.data) - r.pos:
        raise S4Error("BAD_FORMAT", f"{r.what}: datos truncados", entries=n, size=len(r.data))
    return n


def _textures(chunk):
    """[(position in the chunk, key)] of the textures of a MATD."""
    r = Reader(chunk, 4, "MATD")
    version = r.u32()
    r.take(20)
    if r.take(4) != b"MTRL" or version != 0x103:
        raise S4Error("UNSUPPORTED", "material no reconocido", version=version)
    r.take(8)
    n = _count(r, 16)
    out = []
    for _ in range(n):
        _, kind, count, off = r.unpack("4I")
        if count == 4 and kind in TEXTURES:
            instance, type_, group = Reader(chunk, 28 + off, "MATD").unpack("QII")
            out.append((28 + off, Key(type_, group, instance)))
    return out


def _states(chunk):
    """[(reference to the MATD, variant hash)] of an MTST."""
    r = Reader(chunk, 4, "MTST")
    version = r.u32()
    if version != 0x300:
        raise S4Error("UNSUPPORTED", "versión de MTST no soportada", version=version)
    r.take(8)
    n = _count(r, 12)
    return [r.unpack("3I")[::2] for _ in range(n)]


def textures(data, variant=None):
    """Texture keys of the RCOL, without repeating and in chunk order.

    With `variant` (variant hash): those of the MATDs no MTST cites plus those of the entries
    with that variant; from an MTST that lacks it, all of them. Includes neither cubes nor null keys.
    """
    rcol = Rcol.parse(data)
    cited, chosen = set(), set()
    for c in rcol.chunks if variant is not None else ():
        if c[:4] == b"MTST":
            states = [(rcol.resolve(ref), v) for ref, v in _states(c)]
            cited.update(i for i, _ in states)
            chosen.update([i for i, v in states if v == variant] or [i for i, _ in states])
    found = {}
    for i, c in enumerate(rcol.chunks):
        if c[:4] == b"MATD" and (i not in cited or i in chosen):
            found.update((k, None) for _, k in _textures(c) if k.instance)
    return list(found)


def retarget(data, keys, instances):
    """The RCOL with other keys; without changes returns `data` as is.

    `keys` = {Key: Key} and `instances` = {instance: instance}. Internal and external keys are changed
    by exact key and, otherwise, by instance (with their type and group); textures, only by exact key.
    """
    rcol = Rcol.parse(data)

    def new(k):
        if k in keys:
            return keys[k]
        return k._replace(instance=instances[k.instance]) if k.instance in instances else k

    changed = False
    for table in (rcol.keys, rcol.external):
        for i, k in enumerate(table):
            table[i] = new(k)
            changed = changed or table[i] != k
    for i, c in enumerate(rcol.chunks):
        if c[:4] != b"MATD":
            continue
        out = bytearray(c)
        for pos, k in _textures(c):
            n = keys.get(k, k)
            struct.pack_into("<QII", out, pos, n.instance, n.type, n.group)
        if out != c:
            rcol.chunks[i], changed = bytes(out), True
    return rcol.pack() if changed else data
