"""Configuration: a user JSON (in `%LOCALAPPDATA%\\s4aimod`) plus what the workspace sets."""

import json
import os
import sys

from .core.errors import S4Error

KEYS = {
    "game_folder": "Carpeta del juego (solo lectura: nunca se escribe en ella)",
    "mods_folder": "Carpeta Mods del usuario (destino de `project install`)",
    "creator_name": "Nombre de creador para proyectos y scripts",
    "python37": "python.exe de Python 3.7 (compile/decompile)",
    "python37_stdlib": "Librería estándar de 3.7 si la instalación base falta (p. ej. EA/base.zip/lib)",
    "unpyc3": "Ruta a otro unpyc3.py, en vez del incluido",
    "ffmpeg": "Ruta a ffmpeg.exe, si no está en el PATH (exportar audio a WAV)",
    "blender": "Ruta a blender.exe, si no está en el PATH ni en su carpeta habitual (mallas)",
    "index_path": "Base de datos SQLite de `index`",
}
UNPYC3 = os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor", "unpyc3", "unpyc3.py")
PATH_KEYS = [k for k in KEYS if k != "creator_name"]


def default_dir():
    """Configuration, index and script cache. Outside the repository, which may be on a slow drive:
    the index is large and written at random. Created when writing to it."""
    base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, "s4aimod")


def resolve_path(explicit=None):
    return os.path.abspath(explicit or os.environ.get("S4AIMOD_CONFIG") or os.path.join(default_dir(), "config.json"))


def is_python37():
    return sys.version_info[:2] == (3, 7)


def python37(values):
    """3.7 interpreter: the configured one; if none, the current one when it is already 3.7."""
    v = values.get("python37")
    if v is None and is_python37():
        return sys.executable
    return v


def _on_path(name):
    """Program on the PATH. Does not use `shutil.which`, which on Windows looks in the current folder first."""
    name += ".exe" if os.name == "nt" else ""
    for folder in os.environ.get("PATH", "").split(os.pathsep):
        path = os.path.join(folder.strip('"'), name)
        if os.path.isabs(path) and os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    return None


def tool(values, key):
    """Path of a tool: the configured one or, if none, the bundled one or the one on the PATH."""
    if key == "python37":
        return python37(values)
    v = values.get(key)
    if v is None and key == "ffmpeg":
        return _on_path("ffmpeg")
    if v is None and key == "blender":
        from . import blender          # here: blender imports this module
        return blender.find()
    return UNPYC3 if v is None and key == "unpyc3" else v


def tool_fix(key):
    """Command that fixes a missing tool."""
    return {"ffmpeg": "winget install Gyan.FFmpeg (o s4aimod-cli config set ffmpeg RUTA)",
            "blender": "winget install BlenderFoundation.Blender (o s4aimod-cli config set blender RUTA)",
            "unpyc3": "s4aimod-cli config unset unpyc3"}.get(key, f"s4aimod-cli config set {key} RUTA")


def load(path):
    if not os.path.exists(path):
        return {}
    try:
        with open(path, encoding="utf-8-sig") as f:
            d = json.load(f)
    except (ValueError, RecursionError) as e:
        raise S4Error("BAD_FORMAT", f"configuración no válida: {e}", path=path) from None
    if not isinstance(d, dict) or not all(isinstance(v, str) for v in d.values()):
        raise S4Error("BAD_FORMAT", "la configuración debe ser un objeto de textos", path=path)
    return d
