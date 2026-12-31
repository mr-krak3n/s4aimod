"""save: list, info, sims, households, zones, neighborhoods, objects, get. Read only on saved games."""

import datetime
import os
import re

from ..core.errors import S4Error
from ..game.protobuf import Message, Schema
from ..game.save import Save
from ..game.savenames import add_names
from .common import add_page, command, group, page, parse_int
from .index import open_index

KINDS = ("sim", "household", "zone", "neighborhood")
HIDDEN = "(oculto)"
MIN_INSIDE = 4     # a shorter account name is only searched for as a full text: inside others it would show up by chance


def saves_folder(ctx):
    """The `saves` folder next to the mods folder."""
    return os.path.join(os.path.dirname(os.path.normpath(ctx.need("mods_folder"))), "saves")


def save_path(value, ctx):
    """Path, or file name (with or without .save) inside the saved games folder."""
    if os.path.isfile(value):
        return os.path.abspath(value)
    if value and os.path.basename(value) == value:
        folder = saves_folder(ctx)
        for name in (value, value + ".save"):
            path = os.path.join(folder, name)
            if os.path.isfile(path):
                return os.path.abspath(path)
    raise S4Error("FILE_NOT_FOUND", f"the save does not exist: {value}", path=value)


def load_schema(ctx):
    path = os.path.join(ctx.need("game_folder"), "Game", "Bin", "Python", "generated.zip")
    if not os.path.isfile(path):
        raise S4Error("TOOL_MISSING", "generated.zip, with the save schemas, is missing: check game_folder",
                      config_key="game_folder", value=path, config=ctx.config_path)
    return Schema.from_zip(path)


def open_save(args, ctx):
    path = save_path(args.save, ctx)
    return Save.open(path, load_schema(ctx))


def list_(args, ctx):
    folder = os.path.abspath(args.folder or saves_folder(ctx))
    if not os.path.isdir(folder):
        raise S4Error("FILE_NOT_FOUND", f"the saves folder does not exist: {folder}", path=folder)
    found = []
    for name in os.listdir(folder):
        path = os.path.join(folder, name)
        if name.lower().endswith(".save") and os.path.isfile(path):
            st = os.stat(path)
            found.append((st.st_mtime, name, path, st.st_size))
    found.sort(reverse=True)
    res = page(found, args)
    res["items"] = [{"file": name, "path": path, "size": size,
                     "modified": datetime.datetime.utcfromtimestamp(mtime).strftime("%Y-%m-%dT%H:%M:%SZ")}
                    for mtime, name, path, size in res["items"]]
    return {"folder": folder, **res}


def info(args, ctx):
    path = save_path(args.save, ctx)
    with Save.open(path, load_schema(ctx)) as s:
        return {**s.summary(), "path": path, "size": os.path.getsize(path)}


def _has_text(value, text):
    return text is None or text.lower() in (value or "").lower()


def _of_household(row, wanted):
    """--household: ID if it starts with 0x or d:; otherwise, text contained in the name."""
    if wanted is None:
        return True
    home = row.get("household")
    if wanted.lower().startswith(("0x", "d:")):
        ident = f"0x{parse_int(wanted, 64, 'household'):016X}"
        return bool(home) and home["id"] == ident
    return bool(home) and _has_text(home["name"], wanted)


def _rows(args, ctx, kind, keep):
    with open_save(args, ctx) as s:
        rows = getattr(s, kind)()
    return page([r for r in rows if keep(r)], args)


def sims(args, ctx):
    return _rows(args, ctx, "sims", lambda r: _has_text(
        f"{r['first_name'] or ''} {r['last_name'] or ''}", args.name) and _of_household(r, args.household))


def households(args, ctx):
    return _rows(args, ctx, "households",
                 lambda r: _has_text(r["name"], args.name) and (r["is_player"] or not args.player))


def zones(args, ctx):
    return _rows(args, ctx, "zones",
                 lambda r: _has_text(r["name"], args.name) and _of_household(r, args.household))


def neighborhoods(args, ctx):
    return _rows(args, ctx, "neighborhoods", lambda r: True)


def _zone_id(rows, text):
    """ZONE: exact name (case-insensitive) or ID."""
    wanted = text.casefold()
    prefixed = wanted.startswith(("0x", "d:"))
    hits = [] if prefixed else [r for r in rows if (r["name"] or "").casefold() == wanted]
    if len(hits) > 1:
        raise S4Error("AMBIGUOUS", f"several lots are named: {text}",
                      candidates=[{"id": r["id"], "name": r["name"]} for r in hits[:50]])
    if hits:
        return int(hits[0]["id"], 16)
    try:
        return parse_int(text, 64, "solar")
    except S4Error:
        if prefixed:
            raise
        raise S4Error("ITEM_NOT_FOUND", f"no lot is named: {text}", zone=text) from None


def objects(args, ctx):
    with open_save(args, ctx) as s:
        rows = s.zones()
        ident = _zone_id(rows, args.zone)
        items = s.objects(ident)
    hexed = f"0x{ident:016X}"
    name = next((r["name"] for r in rows if r["id"] == hexed), None)
    out = page(items, args)
    if args.names:
        with open_index(args, ctx) as ix:
            out["items"] = add_names(out["items"], ix, "objects")
    return {"zone": {"id": hexed, "name": name}, **out}


def _secrets(save):
    """Account name and email, so they do not show up even if repeated in another field (some mods store their
    settings, with the account name inside, in a household's description). Regular expression, or None."""
    out = set()
    try:
        account = save.root.get("account")
        for field in ("persona_name", "email"):
            value = account.get(field) if account is not None else None
            if value:
                out.add(value)
    except S4Error as e:
        if e.code != "UNSUPPORTED":
            raise
    if not out:
        return None
    return re.compile("|".join(re.escape(v) if len(v) >= MIN_INSIDE else rf"\A{re.escape(v)}\Z"
                               for v in sorted(out, key=len, reverse=True)), re.IGNORECASE)


def _redact(value, secrets):
    if isinstance(value, dict):
        return {k: _redact(v, secrets) for k, v in value.items() if k not in ("email", "persona_name")}
    if isinstance(value, list):
        return [_redact(v, secrets) for v in value]
    if isinstance(value, str) and secrets:
        return secrets.sub(HIDDEN, value)
    return value


def _lookup(message, path, depth):
    """Goes down through fields and indices and returns the final value in the to_dict format."""
    def missing():
        return S4Error("ITEM_NOT_FOUND", f"the path does not exist: {path}", path=path)

    cur, owner, field, index = message, None, None, None
    for part in path.split(".") if path is not None else ():
        if isinstance(cur, Message):
            try:
                present = cur.has(part)
            except S4Error as e:
                if e.code != "UNSUPPORTED":
                    raise
                present = False
            if not present:
                raise missing()
            owner, field, index = cur, part, None
            cur = cur.get(part)
        elif isinstance(cur, list) and part.isdecimal() and int(part) < len(cur):
            index = int(part)
            cur = cur[index]
        else:
            raise missing()
    if isinstance(cur, Message):
        return cur.to_dict(depth)
    if isinstance(cur, list) and cur and isinstance(cur[0], Message):
        return [m.to_dict(depth) for m in cur]
    out = owner.to_dict(0)[field]
    return out if index is None else out[index]


def get(args, ctx):
    if args.depth < 0:
        raise S4Error("BAD_VALUE", "--depth cannot be negative")
    kind = next(k for k in KINDS if getattr(args, k) is not None)
    ident = parse_int(getattr(args, kind), 64, "ID")
    with open_save(args, ctx) as s:
        value = _lookup(s.message(kind, ident), args.path, args.depth)
        value = _redact(value, _secrets(s))
    if args.names:
        with open_index(args, ctx) as ix:
            fields = ".".join(x for x in (args.path or "").split(".") if not x.isdecimal())
            value = add_names(value, ix, fields)
    return {"kind": kind, "id": f"0x{ident:016X}", "path": args.path, "value": value}


def add_names_flags(p):
    p.add_argument("--names", action="store_true",
                   help="next to each game ID, its name (needs the index)")
    p.add_argument("--db", help="index file")


def register(sub):
    g = group(sub, "save", "saved games (read-only)")

    def cmd(name, func, help, save=True):
        p = command(g, name, func, help)
        if save:
            p.add_argument("save", metavar="SAVE", help="path or name of the save (with or without .save)")
        return p

    p = cmd("list", list_, "saves in the folder, most recent first", save=False)
    p.add_argument("--folder", help="saves folder (default: `saves` next to mods_folder)")
    add_page(p)
    cmd("info", info, "summary of a save")
    p = cmd("sims", sims, "sims of the save")
    p.add_argument("--name", help="text contained in the name")
    p.add_argument("--household", help="household: ID (0x… or d:…) or text of its name")
    add_page(p)
    p = cmd("households", households, "households of the save")
    p.add_argument("--name", help="text contained in the name")
    p.add_argument("--player", action="store_true", help="played ones only")
    add_page(p)
    p = cmd("zones", zones, "lots of the save")
    p.add_argument("--name", help="text contained in the name")
    p.add_argument("--household", help="owner household: ID (0x… or d:…) or text of its name")
    add_page(p)
    add_page(cmd("neighborhoods", neighborhoods, "neighborhoods of the save"))
    p = cmd("objects", objects, "objects of a lot")
    p.add_argument("zone", metavar="ZONE", help="ID or exact name of the lot")
    add_names_flags(p)
    add_page(p)
    p = cmd("get", get, "raw message of a sim, household, lot or neighborhood")
    add_names_flags(p)
    which = p.add_mutually_exclusive_group(required=True)
    for k in KINDS:
        which.add_argument(f"--{k}", metavar="ID", help="ID (hex or d:decimal)")
    p.add_argument("--path", help="fields and indexes separated by dots, e.g. sims.ids.0")
    p.add_argument("--depth", type=int, default=1, help="submessage levels to expand (default 1)")
