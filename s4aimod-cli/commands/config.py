"""config: show, get, set, unset, path, detect."""

import os

from .. import config, detect
from ..core.errors import S4Error
from .common import atomic_write, command, group, to_json_bytes


def _key(k):
    if k not in config.KEYS:
        raise S4Error("BAD_VALUE", f"unknown configuration key: {k}", valid=list(config.KEYS))
    return k


def save(ctx, data):
    """Writes the user file."""
    ctx.guard_write(ctx.config_path)
    atomic_write(ctx.config_path, to_json_bytes(data))
    ctx.reload()


def show(args, ctx):
    return {"path": ctx.config_path, "exists": os.path.exists(ctx.config_path), "values": ctx.config,
            "keys": config.KEYS}


def get(args, ctx):
    return {"key": _key(args.key), "value": ctx.config.get(args.key)}


def _write(ctx, key, value):
    """Sets (or deletes, with None) a key."""
    old = ctx.user_config.get(key)
    new = dict(ctx.user_config)
    if value is None:
        new.pop(key, None)
    else:
        new[key] = value
    if value is not None or old is not None:
        save(ctx, new)
    changes = [] if value is None and old is None else [{"key": key, "old": old, "new": value}]
    return {"path": ctx.config_path, "changes": changes}


def set_(args, ctx):
    k, v = _key(args.key), args.value
    if k in config.PATH_KEYS:
        v = os.path.abspath(v)
        if k != "index_path" and not os.path.exists(v):
            ctx.warn(f"the path does not exist yet: {v}")
    return _write(ctx, k, v)


def unset(args, ctx):
    # also the keys of previous versions that remain in the file
    return _write(ctx, args.key if args.key in ctx.user_config else _key(args.key), None)


def path_(args, ctx):
    return {"path": ctx.config_path, "exists": os.path.exists(ctx.config_path)}


def detect_(args, ctx):
    found, candidates, missing = detect.propose()
    changes, kept = detect.plan(ctx.user_config, found, args.force)
    for k, v in candidates.items():
        ctx.warn(f"several candidates for {k}, none is chosen: {'; '.join(v)}")
    for k in missing:
        ctx.warn(f"{k} was not found")
    saved = bool(args.save and changes)
    if saved:
        save(ctx, {**ctx.user_config, **{c["key"]: c["new"] for c in changes}})
    return {"path": ctx.config_path, "proposed": found, "changes": changes, "not_saved": kept,
            "candidates": candidates, "not_found": missing, "saved": saved}


def register(sub):
    g = group(sub, "config", "user configuration")
    command(g, "show", show, "show the configuration")
    command(g, "path", path_, "path of the configuration file")
    command(g, "get", get, "read a key").add_argument("key")
    p = command(g, "set", set_, "set a key")
    p.add_argument("key")
    p.add_argument("value")
    q = command(g, "unset", unset, "delete a key")
    q.add_argument("key")
    p = command(g, "detect", detect_, "look for the game and the Mods folder")
    p.add_argument("--save", action="store_true", help="save the keys that have no value")
    p.add_argument("--force", action="store_true", help="with --save, also replace the ones that already have a value")
