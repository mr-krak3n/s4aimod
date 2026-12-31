"""Entry point: parses argv and writes to stdout a JSON document, or text for the read commands."""

import contextlib
import io
import json
import os
import sys
import traceback

from . import __version__
from .commands import (audio, cas, config, image, index, mesh, meta, override, package, project, save, script, sim,
                       simdata, stbl, tray, tuning, workspace)
from .commands.common import Ctx, Parser, global_flags
from .core.errors import S4Error

MODULES = (meta, package, stbl, tuning, simdata, cas, image, audio, script, config, index, override, project, workspace,
           save, mesh, tray, sim)


def build_parser():
    p = Parser(prog="s4aimod-cli", parents=[global_flags()],
               description="Inspecciona, crea y edita mods de Los Sims 4. La salida es JSON, salvo en los "
                           "comandos de lectura con --json (texto por defecto).")
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="_group", metavar="COMANDO", required=True)
    for m in MODULES:
        m.register(sub)
    return p


def _failure(name, err):
    return {"ok": False, "command": name, "error": err.as_dict()}


def run(argv, config_path=None, debug=False, depth=0, text=False):
    """Runs an argv and returns (envelope, exit code). Envelope None if argparse already printed the help.

    With `text`, the read commands return their text (str) instead of the envelope."""
    words = []
    for a in argv:
        if a.startswith("-"):
            break
        words.append(a)
    name = " ".join(words[:2]) or None
    try:
        parser = build_parser()
        try:
            args = parser.parse_args(argv)
        except SystemExit as e:
            return None, e.code or 0
        name, debug = args._cmd, debug or getattr(args, "debug", False)
        ctx = Ctx(getattr(args, "config", None) or config_path, debug, depth)
        # any library print goes to stderr: stdout is only the JSON
        with contextlib.redirect_stdout(sys.stderr):
            data = args._func(args, ctx)
            if text and hasattr(args, "_text") and not args.json and not getattr(args, "pretty", False):
                shown = args._text(data, args)
                if shown is not None:
                    return "\n".join([f"# aviso: {w}" for w in ctx.warnings] + [shown]), 0
        return {"ok": True, "command": name, "data": data, "warnings": ctx.warnings}, 0
    except S4Error as e:
        env = _failure(name, e)
        if getattr(e, "data", None) is not None:
            env["data"] = e.data
        if debug:
            traceback.print_exc()
        return env, e.exit_code
    except KeyboardInterrupt:
        return _failure(name, S4Error("INTERNAL", "interrumpido")), 1
    except OSError as e:
        if debug:
            traceback.print_exc()
        err = S4Error("IO", f"error de entrada/salida: {e.strerror or e}", path=str(e.filename or ""))
        return _failure(name, err), err.exit_code
    except Exception as e:
        if debug:
            traceback.print_exc()
        return _failure(name, S4Error("INTERNAL", f"{type(e).__name__}: {e}")), 1


def emit(env, pretty=False):
    text = env if isinstance(env, str) else json.dumps(env, ensure_ascii=False, indent=2 if pretty else None,
                      separators=None if pretty else (",", ":"), default=str)
    data = text.encode("utf-8", "backslashreplace") + b"\n"
    out = getattr(sys.stdout, "buffer", None)
    try:
        if out is None:
            sys.stdout.write(data.decode("utf-8"))
        else:
            sys.stdout.flush()
            out.write(data)
            out.flush()
    except OSError:          # the reader closed the pipe
        with contextlib.suppress(OSError):
            os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())


def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(encoding="utf-8")            # also for --help
    if isinstance(sys.stderr, io.TextIOWrapper):
        sys.stderr.reconfigure(encoding="utf-8", errors="backslashreplace")
    env, code = run(argv, text=True)
    if env is not None:
        emit(env, "--pretty" in argv)
    return code
