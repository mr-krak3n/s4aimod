"""Runs Blender in the background: neutral mesh <-> .blend and a sim's figure -> FBX.

The data goes back and forth through JSON files: Blender writes its own things to standard output.
"""

import json
import os
import shutil
import subprocess
import tempfile

from .. import config, detect
from ..core.errors import S4Error
from ..res import meshdoc

TIMEOUT = 300
SCRIPTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "scripts")
SCRIPT = os.path.join(SCRIPTS, "scene.py")
FIGURE_SCRIPT = os.path.join(SCRIPTS, "figure.py")


def find():
    """blender.exe from the PATH or, failing that, the highest installed version; None if there is none."""
    return config._on_path("blender") or detect.blender_exe()


def _run(exe, work, mode, source, target, timeout, script=SCRIPT):
    job, result = os.path.join(work, "job.json"), os.path.join(work, "result.json")
    with open(job, "w", encoding="utf-8") as f:
        json.dump({"mode": mode, "input": source, "output": target, "result": result}, f)
    argv = [os.fspath(exe), "--background", "--factory-startup", "--disable-autoexec",
            "--python-exit-code", "1", "--python", script, "--", job]
    try:
        p = subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           timeout=timeout)
    except subprocess.TimeoutExpired:
        raise S4Error("TOOL_FAILED", "Blender exceeded the maximum time", timeout=timeout) from None
    except OSError as e:
        raise S4Error("TOOL_MISSING", f"cannot run Blender: {e}", path=os.fspath(exe)) from None
    answer = None
    if not p.returncode:
        try:
            with open(result, encoding="utf-8") as f:
                answer = json.load(f)
        except (OSError, ValueError):
            pass
    if answer is None:
        raise S4Error("TOOL_FAILED", "Blender failed", exit_code=p.returncode,
                      output=p.stdout.decode("utf-8", "replace").strip()[-1500:])
    if "error" in answer:
        raise S4Error("BAD_VALUE", answer["error"])
    return answer


def _publish(source, path):
    """Copies `source` to `path` in one go."""
    partial = None
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        # first next to the destination, so the replacement happens in one go
        handle, partial = tempfile.mkstemp(suffix=".tmp", dir=os.path.dirname(path))
        os.close(handle)
        shutil.copyfile(source, partial)
        os.replace(partial, path)
    except OSError as e:
        if partial and os.path.exists(partial):
            os.remove(partial)
        raise S4Error("IO", f"cannot write {path}: {e}", path=path) from None


def export(exe, doc, path, timeout=TIMEOUT):
    """Creates (or replaces) the .blend `path` from a neutral mesh."""
    meshdoc.validate(doc)
    path = os.path.abspath(os.fspath(path))
    with tempfile.TemporaryDirectory(prefix="s4aimod_blender_") as work:
        source, blend = os.path.join(work, "mesh.json"), os.path.join(work, "mesh.blend")
        with open(source, "w", encoding="utf-8") as f:
            json.dump(doc, f)
        _run(exe, work, "export", source, blend, timeout)
        if not os.path.isfile(blend):
            raise S4Error("TOOL_FAILED", "Blender did not create the .blend")
        _publish(blend, path)


def import_(exe, path, timeout=TIMEOUT):
    """(neutral mesh, warnings) of a .blend created with `export`. Does not modify the file."""
    path = os.path.abspath(os.fspath(path))
    if not os.path.isfile(path):
        raise S4Error("FILE_NOT_FOUND", f"the file does not exist: {path}", path=path)
    with tempfile.TemporaryDirectory(prefix="s4aimod_blender_") as work:
        answer = _run(exe, work, "import", path, None, timeout)
    if "doc" not in answer:
        raise S4Error("TOOL_FAILED", "Blender did not return the mesh")
    return meshdoc.validate(answer["doc"]), answer.get("warnings", [])


def fbx(exe, figure, images, path, timeout=TIMEOUT):
    """Creates (or replaces) the FBX `path`, with the textures inside. `images`: {name: PNG bytes}."""
    path = os.path.abspath(os.fspath(path))
    with tempfile.TemporaryDirectory(prefix="s4aimod_blender_") as work:
        source, target = os.path.join(work, "figure.json"), os.path.join(work, "figure.fbx")
        with open(source, "w", encoding="utf-8") as f:
            json.dump(figure, f)
        for name, data in images.items():
            with open(os.path.join(work, name), "wb") as f:
                f.write(data)
        _run(exe, work, "fbx", source, target, timeout, FIGURE_SCRIPT)
        if not os.path.isfile(target):
            raise S4Error("TOOL_FAILED", "Blender did not create the FBX")
        _publish(target, path)
