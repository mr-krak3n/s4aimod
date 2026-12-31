"""Automatic comments in the commands that write to a mod (see `s4aimod-cli/comments.py`)."""

import contextlib
import os

from .. import comments
from ..core import types
from ..core.dbpf import Key
from ..core.errors import S4Error
from .common import atomic_write, read_file
from .index import db_path, open_index


def add_comment_flags(p, db=True):
    p.add_argument("--no-comments", action="store_true", help="no comenta el XML con los nombres de lo que cita")
    if db:
        p.add_argument("--db", help="fichero del índice")


@contextlib.contextmanager
def commenter(args, ctx, own):
    """Returns fn(xml: bytes) -> commented bytes. Without index it only uses the mod's own names (`own`).

    An index failure never prevents writing: a warning is issued and it goes on.
    """
    if getattr(args, "no_comments", False):
        yield lambda data: data
        return
    ix, ambiguous = None, set()
    if os.path.isfile(db_path(args, ctx)):
        try:
            ix = open_index(args, ctx)
        except S4Error as e:
            ctx.warn(f"comentarios solo con los nombres del mod: {e.message}")
    else:
        ctx.warn("comentarios solo con los nombres del mod: no hay índice (`s4aimod-cli index build`)")

    def fn(data):
        nonlocal ix
        try:
            new, report = comments.annotate(data, own, ix)
        except S4Error as e:
            ctx.warn(f"comentarios solo con los nombres del mod: {e.message}")
            if ix is not None:
                ix.close()
            ix = None
            new, report = comments.annotate(data, own)
        ambiguous.update(report["ambiguous"])
        return new

    try:
        yield fn
    finally:
        if ix is not None:
            ix.close()
        if ambiguous:
            ctx.warn("sin comentar, porque varios mods dan nombres distintos a: "
                     + ", ".join(map(str, sorted(ambiguous)[:20])))


def source_files(folder):
    """The tuning XMLs of a project: tuning/*.xml and the loose resources of a tuning type."""
    from .project import _files
    out = [f for f in _files(os.path.join(folder, "tuning")) if f.lower().endswith(".xml")]
    for path in _files(os.path.join(folder, "resources")):
        stem, ext = os.path.splitext(os.path.basename(path))
        try:
            key = Key.parse(stem)
        except S4Error:
            continue
        if ext.lower() == ".xml" and key.type in types.TUNING:
            out.append(path)
    return out


def comment_sources(args, ctx, folder, locale=0):
    """Comments the sources of a project and returns those that change; with --dry-run it does not write them."""
    if getattr(args, "no_comments", False):
        return []
    own = comments.Names(locale).add_project(folder)
    changed = []
    with commenter(args, ctx, own) as annotate:
        for path in source_files(folder):
            data = read_file(path)
            new = annotate(data)
            if new != data:
                changed.append(path)
                if not getattr(args, "dry_run", False):
                    ctx.guard_write(path)
                    atomic_write(path, new)
    return changed
