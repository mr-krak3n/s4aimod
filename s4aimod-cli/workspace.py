"""Mods workspace: the `workspace/` folder of the repository."""

import os

from .core.errors import S4Error

# the repository the tool runs from (editable install)
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.join(REPO, "workspace")


def find():
    """Root of the workspace; None if it has not been created yet."""
    return ROOT if os.path.isdir(ROOT) else None


def require():
    root = find()
    if root is None:
        raise S4Error("NOT_A_WORKSPACE", "el workspace no está creado; créalo con `s4aimod-cli workspace init`", path=ROOT)
    return root


def require_repo():
    """The tool must run from its repository, not from a copy in site-packages."""
    if not os.path.isfile(os.path.join(REPO, "pyproject.toml")):
        raise S4Error("NOT_A_WORKSPACE", "s4aimod-cli no se ejecuta desde su repositorio: "
                      'instálalo desde él con `python -m pip install -e ".[all]"`', path=REPO)
