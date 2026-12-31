"""Configuration: a user JSON (in `%LOCALAPPDATA%\\s4aimod`) plus what the workspace sets."""

import json
import os
import sys

from .core.errors import S4Error

KEYS = {
    "game_folder": "Game folder (read-only: never written to)",
    "mods_folder": "The user's Mods folder (destination of `project install`)",
    "creator_name": "Creator name for projects and scripts",
    "python37": "python.exe of Python 3.7 (compile/decompile)",
    "python37_stdlib": "3.7 standard library if the base installation lacks it (e.g. EA/base.zip/lib)",
    "unpyc3": "Path to another unpyc3.py, instead of the bundled one",
    "ffmpeg": "Path to ffmpeg.exe, if it is not on the PATH (export audio to WAV)",
    "blender": "Path to blender.exe, if it is not on the PATH nor in its usual folder (meshes)",
    "index_path": "SQLite database of `index`",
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
    return {"ffmpeg": "winget install Gyan.FFmpeg (or s4aimod-cli config set ffmpeg PATH)",
            "blender": "winget install BlenderFoundation.Blender (or s4aimod-cli config set blender PATH)",
            "unpyc3": "s4aimod-cli config unset unpyc3"}.get(key, f"s4aimod-cli config set {key} PATH")


def load(path):
    if not os.path.exists(path):
        return {}
    try:
        with open(path, encoding="utf-8-sig") as f:
            d = json.load(f)
    except (ValueError, RecursionError) as e:
        raise S4Error("BAD_FORMAT", f"invalid configuration: {e}", path=path) from None
    if not isinstance(d, dict) or not all(isinstance(v, str) for v in d.values()):
        raise S4Error("BAD_FORMAT", "the configuration must be an object of strings", path=path)
    return d
