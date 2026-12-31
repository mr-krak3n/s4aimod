"""workspace: init, status."""

import importlib.util
import os
import platform
import sys

from .. import __version__, config, detect, workspace
from ..core.errors import S4Error
from .common import atomic_write, command, group
from .config import save
from .index import index_path
from .project import MANIFEST

GITIGNORE = """# recursos del juego: no se publican
reference/
# salida de construcción
mods/*/build/
__pycache__/
*.bak*
"""


def _projects(root):
    base, out = os.path.join(root, "mods"), []
    if not os.path.isdir(base):
        return out
    for name in sorted(os.listdir(base)):
        folder = os.path.join(base, name)
        if os.path.isfile(os.path.join(folder, MANIFEST)):
            out.append(f"workspace/mods/{name}")
    return out


def status_of(root, values):
    """Checks, projects and next steps of a workspace."""
    checks = []

    def check(name, state, detail, fix=None, optional=False):
        c = {"name": name, "status": state, "detail": detail}
        if fix:
            c["fix"] = fix
        if optional:
            c["optional"] = True
        checks.append(c)

    def folder(key, valid, why):
        v = values.get(key)
        fix = f"s4aimod-cli config detect --save (o s4aimod-cli config set {key} RUTA)"
        if not v:
            check(key, "missing", "sin configurar", fix)
        elif not valid(v):
            check(key, "warning", f"{why}: {v}", f"s4aimod-cli config set {key} RUTA")
        else:
            check(key, "ok", v)

    folder("game_folder", detect.is_game, "no contiene el ejecutable del juego")
    folder("mods_folder", os.path.isdir, "no existe la carpeta")
    creator = values.get("creator_name")
    check("creator_name", "ok" if creator else "missing", creator or "sin configurar",
          None if creator else "s4aimod-cli config set creator_name NOMBRE")
    for key, why in (("python37", "necesario para compilar scripts"), ("unpyc3", "necesario para descompilar"),
                     ("ffmpeg", "necesario para exportar audio a WAV"),
                     ("blender", "necesario para convertir mallas a .blend")):
        value = config.tool(values, key)
        if value and os.path.exists(value):
            check(key, "ok", value, optional=True)
        else:
            check(key, "missing", why, config.tool_fix(key), True)
    pillow = importlib.util.find_spec("PIL") is not None
    check("pillow", "ok" if pillow else "missing", "instalado" if pillow else "necesario para convertir PNG",
          None if pillow else f'"{sys.executable}" -m pip install Pillow', True)
    index = index_path(values)
    if os.path.isfile(index):
        check("index", "ok", index)
    else:
        check("index", "missing", "sin índice de recursos del juego",
              "s4aimod-cli index build" if values.get("game_folder") else "configura game_folder y s4aimod-cli index build")

    projects = _projects(root)
    steps = [c["fix"] for c in checks if c["status"] != "ok" and not c.get("optional")]
    if not projects:
        steps.append('s4aimod-cli project init workspace/mods/MiMod --name "Mi Mod"')
    return {"checks": checks, "projects": projects, "next_steps": steps}


def init(args, ctx):
    workspace.require_repo()
    root = workspace.ROOT
    name = None if args.creator_name is None else args.creator_name.strip()
    if name == "":
        raise S4Error("BAD_VALUE", "--creator-name no puede estar vacío")
    found, candidates, missing = detect.propose()
    changes, kept = detect.plan(ctx.user_config, found)
    games = [*candidates.get("game_folder", []), *([found["game_folder"]] if "game_folder" in found else [])]

    files = [(os.path.join(root, ".gitignore"), GITIGNORE.encode("utf-8"))]
    new_files = [(p, d) for p, d in files if not os.path.exists(p)]
    new_dirs = [d for d in (os.path.join(root, n) for n in ("mods", "reference")) if not os.path.isdir(d)]
    for path in [root, *(p for p, _ in new_files), *new_dirs]:
        ctx.guard_write(path, games)        # nor inside a game not yet configured

    save_keys = [] if args.no_save else changes
    not_saved = kept if not args.no_save else [*kept, *(
        {"key": c["key"], "current": c["old"], "detected": c["new"]} for c in changes)]
    if name is not None:        # requested by hand: saved even if there was already another, also with --no-save
        save_keys = [c for c in save_keys if c["key"] != "creator_name"]
        not_saved = [c for c in not_saved if c["key"] != "creator_name"]
        old = ctx.user_config.get("creator_name")
        if old != name:
            save_keys.append({"key": "creator_name", "old": old, "new": name})
    values = {**ctx.user_config, **{c["key"]: c["new"] for c in save_keys}}
    if not args.dry_run:
        for d in new_dirs:
            os.makedirs(d, exist_ok=True)
        for path, content in new_files:
            atomic_write(path, content)
        if save_keys:
            save(ctx, values)
    for k, v in candidates.items():
        ctx.warn(f"varios candidatos para {k}, no se elige ninguno: {'; '.join(v)}")
    res = {"root": root, "created": [*(d + os.sep for d in new_dirs), *(p for p, _ in new_files)],
           "detected": found, "candidates": candidates, "not_found": missing, "saved": save_keys,
           "not_saved": not_saved, **status_of(root, values)}
    if args.dry_run:
        res["dry_run"] = True
    return res


def status(args, ctx):
    root = workspace.require()
    return {"root": root, "tool_version": __version__, "python_version": platform.python_version(),
            **status_of(root, ctx.config)}


def register(sub):
    g = group(sub, "workspace", "carpeta de trabajo para mods (workspace/ del repositorio)")
    p = command(g, "init", init, "crea lo que falte del workspace y detecta el juego")
    p.add_argument("--creator-name", help="nombre de creador; se guarda en la configuración")
    p.add_argument("--no-save", action="store_true", help="no guarda lo detectado en la configuración de usuario")
    p.add_argument("--dry-run", action="store_true", help="informa sin escribir nada")
    command(g, "status", status, "qué está listo, qué falta y siguientes pasos")
