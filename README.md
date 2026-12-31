# s4aimod-cli

A Python CLI that lets an AI (or a script) inspect, create and edit **The Sims 4** mods. The game is never modified. It has been tested with [Claude Code](https://claude.com/claude-code).

## Features

- **Mods:** read, create, edit, validate and install them: packages, tuning, SimData, scripts and overrides of game resources.
- **Tuning help:** explain which options a tuning accepts, with examples from the game, and clone it as a new one.
- **Sound:** export and import game audio.
- **3D meshes:** export object and clothing meshes to Blender and import them back.
- **Images:** export and import textures and icons.
- **Translation:** edit the game's text tables and machine-translate a mod (its texts are sent to Google Translate).
- **Annotations:** XML comments with the name of every referenced ID and text.
- **Objects:** clone a game object into a new catalog item.
- **Sims:** copy households and create sims with changes.
- **Sim preview:** draw a sim's head or dressed body to a PNG without opening the game.
- **Rigged FBX export:** export a whole sim to FBX with its skeleton, skin weights and textures.
- **Game data:** index and search the game and your mods, find conflicts and read saves (read-only).

This document only covers installation, initial setup and updating. Usage is in the [`s4modder`](.claude/skills/s4modder/SKILL.md) skill, and the rest of the documentation is in the [knowledge index](.claude/docs/knowledge-index.md).

## Project memory

The repository keeps a written [knowledge index](.claude/docs/knowledge-index.md) that the AI reads and updates as it works, so what it learns is still there in the next session:

- **Mistakes** made while developing the tool, with their cause and how to avoid them ([recorded errors](.claude/rules/knowledge-errors.md)).
- **Research about the game** done while making mods: what was found out goes to the [`s4modder`](.claude/skills/s4modder/SKILL.md) skill, and the notes on each mod to that mod's `README.md`.

The model itself is not trained: these are Markdown files that you can review, correct and version. The AI follows them as instructions, so it can forget to write something down or write it down wrong.

## Third-party code

[unpyc3](s4aimod-cli/vendor/unpyc3/README.md), a Python 3.7 decompiler, is included unmodified under the [GPL-3.0](s4aimod-cli/vendor/unpyc3/LICENSE). It runs as a separate process.

## Installation

For Windows with PowerShell. You need Git and an internet connection.

### 1. Get the repository

```powershell
git clone https://github.com/mr-krak3n/s4aimod.git
```

```powershell
cd s4aimod
```

Run the rest of the commands from this folder.

### 2. Python 3.7.9

This is the version the game ships with: a mod's scripts must be compiled with it.

1. Download the installer: <https://www.python.org/ftp/python/3.7.9/python-3.7.9-amd64.exe>
2. Run it **leaving "Add Python 3.7 to PATH" unchecked**, so it does not become your default Python. Leave the `py` launcher (*py launcher*) checked.

This should print `Python 3.7.9`:

```powershell
py -3.7 --version
```

Python 3.7 has not received security patches since 2023: do not use it to open images or packages of dubious origin.

### 3. Virtual environment

Create it:

```powershell
py -3.7 -m venv .venv
```

Activate it:

```powershell
.venv\Scripts\Activate.ps1
```

The prompt now starts with `(.venv)`. You have to activate it in every new terminal. If PowerShell blocks the activation, run this and try again (it lasts as long as that terminal):

```powershell
Set-ExecutionPolicy -Scope Process RemoteSigned
```

### 4. Install the tool

```powershell
python -m pip install --upgrade pip
```

```powershell
python -m pip install -e ".[all]"
```

Editable mode (`-e`) is mandatory. The `all` extra installs every optional dependency: Pillow (`images` extra), needed to convert images to and from PNG, and tqdm (`progress` extra), for the progress bar of `index build --display`.

Check that it responds:

```powershell
s4aimod-cli --version
```

## Initial setup

### 1. Game folder and Mods folder

Replace the paths with yours:

```powershell
s4aimod-cli config set game_folder "C:\Program Files\EA Games\The Sims 4"
```

```powershell
s4aimod-cli config set mods_folder "$HOME\Documents\Electronic Arts\The Sims 4\Mods"
```

The name of the folder in Documents depends on the game's language: for example, it is `Los Sims 4` in Spanish.

The configuration is saved in `%LOCALAPPDATA%\s4aimod\config.json`, next to the index.

### 2. Create the workspace

```powershell
s4aimod-cli workspace init --creator-name "YourName"
```

It creates whatever is missing in `workspace\`, without overwriting anything. `workspace\` is where mods are made and git ignores it: if you want to version them, run `git init` inside it.

### 3. Check the setup

```powershell
s4aimod-cli workspace status --pretty
```

It reports what is missing and the command that fixes it.

### 4. Index the game

```powershell
s4aimod-cli index build
```

Repeat it after a game update or when you change mods. To watch a progress bar, add `--display`.

## Optional tools

### Blender

Only needed to edit 3D meshes (`.blend`) and to export sims to FBX. Tested with 3.3, 4.0 and 4.1. If it is not found automatically, say where it is:

```powershell
s4aimod-cli config set blender "C:\Tools\blender\blender.exe"
```

### ffmpeg

Only needed to export audio to WAV. To install it:

```powershell
winget install Gyan.FFmpeg
```

Then open a new terminal and activate the environment again. If you already have it and it is not on the `PATH`, say where it is:

```powershell
s4aimod-cli config set ffmpeg "C:\Tools\ffmpeg\bin\ffmpeg.exe"
```

## Updating

```powershell
git pull
```

Only if `pyproject.toml` has changed, reinstall:

```powershell
python -m pip install -e ".[all]"
```

## Disclaimer

This is an unofficial, fan-made project. It is not affiliated with, endorsed or sponsored by Electronic Arts Inc. or Maxis. *The Sims* is a trademark of Electronic Arts Inc.

This project is vibe coded: it was written largely with AI assistance, so review what it does before relying on it.

The repository contains no game files: you need your own copy of the game. Whatever you extract or decompile from it remains subject to EA's terms.

## License

[MIT](LICENSE), except the [third-party code](#third-party-code).
