"""Makes `s4aimod` importable from the repository without installing it: the code is in `s4aimod-cli/`.

The folder has a hyphen and Python cannot import it by its name. The installed tool does not use this file
(see `package-dir` in pyproject.toml).
"""

import os

if __name__ == "__main__":          # python -m s4aimod
    import runpy

    runpy.run_module("s4aimod.__main__", run_name="__main__", alter_sys=True)
else:
    __path__ = [os.path.join(os.path.dirname(os.path.abspath(__file__)), "s4aimod-cli")]
    __file__ = os.path.join(__path__[0], "__init__.py")
    with open(__file__, "rb") as _init:
        exec(compile(_init.read(), __file__, "exec"))
