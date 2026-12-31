"""Locates the game, the Mods folder and Blender.

Everything that depends on the machine goes through `System`, which the tests replace.
"""

import glob
import os
import re

STEAM_APP = "1222670"
EXECUTABLES = ("TS4_x64.exe", "TS4_DX9_x64.exe")
# name of the user folder in Documents according to the game language
USER_FOLDERS = ("The Sims 4", "Los Sims 4", "Die Sims 4", "Les Sims 4", "De Sims 4")
SHELL_FOLDERS = r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders"


class System:
    """What is queried from the real machine."""

    def __init__(self):
        self.windows = os.name == "nt"
        self.env = os.environ
        self.home = os.path.expanduser("~")

    def registry(self, hive, key, value, view=0):
        """Text from the Windows registry, or None. `view`: 0, 32 or 64 bits."""
        if not self.windows:
            return None
        import winreg
        access = winreg.KEY_READ | {0: 0, 32: winreg.KEY_WOW64_32KEY, 64: winreg.KEY_WOW64_64KEY}[view]
        root = {"HKLM": winreg.HKEY_LOCAL_MACHINE, "HKCU": winreg.HKEY_CURRENT_USER}[hive]
        try:
            with winreg.OpenKey(root, key, 0, access) as k:
                data = winreg.QueryValueEx(k, value)[0]
        except OSError:
            return None
        return data if isinstance(data, str) and data else None


def is_game(folder):
    return any(os.path.isfile(os.path.join(folder, "Game", "Bin", x)) for x in EXECUTABLES)


def unique(paths):
    out, seen = [], set()
    for p in paths:
        p = os.path.abspath(p)
        k = os.path.normcase(os.path.realpath(p))
        if k not in seen:
            seen.add(k)
            out.append(p)
    return out


def _program_files(system):
    return unique(v for v in (system.env.get(k) for k in ("ProgramFiles", "ProgramW6432", "ProgramFiles(x86)")) if v)


def blender_exe(system=None):
    """blender.exe of the highest version in `Program Files\\Blender Foundation`, or None."""
    system = system or System()
    found = []
    for root in _program_files(system):
        base = os.path.join(root, "Blender Foundation")
        for exe in glob.glob(os.path.join(glob.escape(base), "Blender *", "blender.exe")):
            m = re.match(r"Blender (\d+(?:\.\d+)*)$", os.path.basename(os.path.dirname(exe)))
            if m and os.path.isfile(exe):
                found.append((tuple(map(int, m.group(1).split("."))), exe))
    return max(found)[1] if found else None


def _steam_libraries(system):
    roots = [system.registry("HKCU", r"Software\Valve\Steam", "SteamPath"),
             system.registry("HKLM", r"SOFTWARE\Valve\Steam", "InstallPath", 32),
             *(os.path.join(p, "Steam") for p in _program_files(system))]
    if not system.windows:
        roots += [os.path.join(system.home, ".steam", "steam"),
                  os.path.join(system.home, "Library", "Application Support", "Steam")]
    libraries = []
    for root in filter(None, roots):
        libraries.append(root)
        try:
            with open(os.path.join(root, "steamapps", "libraryfolders.vdf"), encoding="utf-8", errors="replace") as f:
                text = f.read(1 << 20)
        except OSError:
            continue
        # current format ("path" "X") and old one ("1" "X")
        libraries += [m.replace("\\\\", "\\") for m in
                      re.findall(r'"(?:path|\d{1,3})"\s+"([^"]*[\\/][^"]*)"', text)]
    return unique(libraries)


def game_folders(system):
    found = [system.registry("HKLM", r"SOFTWARE\Maxis\The Sims 4", "Install Dir", v) for v in (64, 32)]
    for library in _steam_libraries(system):
        apps = os.path.join(library, "steamapps")
        names = ["The Sims 4"]
        try:
            with open(os.path.join(apps, f"appmanifest_{STEAM_APP}.acf"), encoding="utf-8", errors="replace") as f:
                m = re.search(r'"installdir"\s+"([^"]+)"', f.read(1 << 20))
            if m:
                names.insert(0, m.group(1))
        except OSError:
            pass
        found += [os.path.join(apps, "common", n) for n in names]
    found += [os.path.join(p, store, "The Sims 4") for p in _program_files(system)
              for store in ("EA Games", "Origin Games")]
    return unique(p for p in found if p and is_game(p))


def documents(system):
    value = system.registry("HKCU", SHELL_FOLDERS, "Personal")
    if value:
        env = {k.upper(): v for k, v in system.env.items()}
        return re.sub(r"%([^%]+)%", lambda m: env.get(m.group(1).upper(), m.group(0)), value)
    return os.path.join(system.home, "Documents")


def mods_folders(system):
    base = os.path.join(documents(system), "Electronic Arts")
    return unique(p for p in (os.path.join(base, n, "Mods") for n in USER_FOLDERS) if os.path.isdir(p))


def propose(system=None):
    """(values, {key: several candidates}, keys without candidate)."""
    system = system or System()
    found, candidates, missing = {}, {}, []
    for key, search in (("game_folder", game_folders), ("mods_folder", mods_folders)):
        options = search(system)
        if len(options) == 1:
            found[key] = options[0]
        elif options:
            candidates[key] = options
        else:
            missing.append(key)
    return found, candidates, missing


def plan(current, found, force=False):
    """(changes to save, keys that keep their different value)."""
    changes, kept = [], []
    for k, v in found.items():
        old = current.get(k)
        if old == v:
            continue
        if old is None or force:
            changes.append({"key": k, "old": old, "new": v})
        else:
            kept.append({"key": k, "current": old, "detected": v})
    return changes, kept
