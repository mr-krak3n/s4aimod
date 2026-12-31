# CLI architecture (`s4aimod-cli`)

## Overview

A Python (≥3.7) CLI with no mandatory dependencies; Pillow is optional. Usage and contract: `.claude/skills/s4modder/SKILL.md` (the `README.md` only covers requirements, installation, initial setup and updating). There is no server or graphical interface.

The implementation is our own, based on the formats. **No decompiled code is copied and no EA or third-party tool files are distributed**: `ffmpeg` and the 3.7 standard library are external (configurable path; `ffmpeg` is also looked up on the `PATH`), as is Blender (which is also looked up in its usual folder). `unpyc3` (GPL-3.0) is included unmodified in `s4aimod-cli/vendor/unpyc3/`, with its license, and runs in a separate process; the `unpyc3` key is only for using another one.

---

## Key files

| File | Responsibility |
|---|---|
| `s4aimod-cli/cli.py` | Parser, `run(argv) -> (envelope, code)`, JSON envelope. Tests and `batch` call `run`; `main` writes text for commands registered with `common.add_text` |
| `s4aimod-cli/config.py` | User configuration (`%LOCALAPPDATA%\s4aimod`) |
| `s4aimod-cli/objclone.py`, `commands/clone.py` | `object clone`: the pure logic (no disk or index; reads with `read` and `siblings`) and the CLI that feeds it from the index and writes the project |
| `s4aimod-cli/translator.py` | Google Translate client for `stbl translate` (no key, POST to `translate_a/single`): language codes and protection of `{…}` and `<…>` with `⟦n⟧` marks. The tests replace `fetch` |
| `s4aimod-cli/core/errors.py` | Error with a stable code; nothing should come out as a traceback |
| `s4aimod-cli/core/dbpf.py` | Read and write `.package` (DBPF 2.1) |
| `s4aimod-cli/core/types.py` | Table of resource types and `simdata_group` |
| `s4aimod-cli/core/hashing.py`, `refpack.py`, `binary.py` | FNV, old compression, binary reading |
| `s4aimod-cli/res/` | One codec per format: stbl, simdata, tuning, combined, casp, objects, images, namemap |
| `s4aimod-cli/res/audio.py`, `scripts.py` | EALayer3 audio ↔ MP3 in pure Python (WAV with `ffmpeg`); 3.7 pyc and `.ts4script` |
| `s4aimod-cli/res/scriptview.py` | `script find` and `script show`: looks up names in the `.pyc` files and gives only the requested piece; keeps what has been decompiled in `scripts/`, next to the index |
| `s4aimod-cli/res/tunables.py` | `tuning explain`: reads the decompiled class (`INSTANCE_TUNABLES` / `FACTORY_TUNABLES`, its bases and `REMOVE_INSTANCE_TUNABLES`) and gives each option with its declaration |
| `s4aimod-cli/game/savenames.py` | `save --names`: which fields of a save are IDs and of what type. A new ID field is added here |
| `s4aimod-cli/res/material.py` | Textures cited by the MATD/MTST of an RCOL and changing their keys |
| `s4aimod-cli/res/rcol.py`, `meshdoc.py`, `mlod.py`, `geom.py`, `s4aimod-cli/blender/__init__.py`, `blender/scripts/` | 3D meshes and FBX of a sim: see `knowledge-meshes.md` |
| `s4aimod-cli/game/index.py` | SQLite index |
| `s4aimod-cli/game/protobuf.py` | Protobuf: `Message` reads (lazily) and `Editor` modifies, with the schemas from the game's `generated.zip` |
| `s4aimod-cli/game/save.py` | Model of a `.save` game: rows, messages and objects per lot |
| `s4aimod-cli/game/tray.py` | Tray households: reading, copying with new IDs and thumbnails to JPEG |
| `s4aimod-cli/sims/sim.py` | A sim's appearance as JSON and applying a document of changes (face, body, skin, voice, clothing, name) |
| `s4aimod-cli/sims/sliders.py` | Catalog of Create a Sim sliders: name, region, opposite and limits (read from the game through the index) |
| `s4aimod-cli/sims/dmap.py` | Deformation maps (`DMAP`): how much each vertex moves according to its second UV layer |
| `s4aimod-cli/sims/paint.py` | Color of the preview: skin tone, coat, block-wise texture reading and blending of the face layers |
| `s4aimod-cli/sims/preview.py` | Figure of a sim (head or dressed body): reads skeleton, `BOND`, `BGEO` and sculpts, deforms the meshes and decides which parts are seen (region map and hidden parts). Draws it to PNG without dependencies (`sim preview`) |
| `s4aimod-cli/sims/figure.py`, `bake.py` | `sim export`: from the figure to the `blender.fbx` document, with its textures to PNG |
| `s4aimod-cli/commands/` | One module per group; `common.py` has selectors, inputs and safe writing |

## Decisions

- Python 3.7 or later is supported, not only 3.7: the user only needs a single Python and new versions keep working. When contributing, do not use syntax or standard library APIs later than 3.7, or SQLite features later than 3.31.
- A resource without changes is preserved byte for byte; the codecs are verified by reading and rewriting real mods.
- Every write goes through `common.py`: temporary file + rename, `.bak` with `--in-place`, blocked in `game_folder`.
- SimData uses the same instance as its tuning and the group from `types.simdata_group(type)`.
- In the game's SimData the `Object` fields do not declare their schema: the table they point to gives it. On reading it is noted in the field as `target`, and on writing it is mandatory if the value is not null.
- Audio is converted with our own code, without `ealayer3` (user's decision, 2026-12-26): EALayer3 stores the same granules as an MP3 with a different wrapping, so going from one to the other neither re-encodes nor loses quality. Only WAV requires decoding, and `ffmpeg` does that. Checked against `ealayer3`: same bytes when importing 24 MP3s; when exporting some 285 game audio files, the same granules.
- Saves are read-only: no `save` command writes. The schemas are read from the installed game (the `.pyc` files are analyzed, not executed) and are not copied into the repository; that way they also follow the installed version.
- The Tray is written to, but only by adding: `tray copy` never modifies or replaces files. `protobuf.Editor` returns the original bytes of everything that is not changed, including unknown fields.
- The EA account email and name are never output. `save.py` removes `email`, `persona_name` and `creator_name` from every message, and `save get` also hides those texts inside any other (a mod stores its settings, with the account name, in the description of a hidden household). `Save.root` keeps the account: do not dump it to the output. The filter (`_Private`) depends on the internal attributes of `protobuf.Message`.
- The most used read commands write text and not JSON: for the same queries it takes up much less. `--json` keeps the general contract.
- The SQL index `resources_name` is created when the index is opened if missing, without raising `SCHEMA_VERSION`, so as not to force rebuilding it entirely.
- `unpyc3` is not modified (it is third party): its fixes are applied from the helper program of `scripts.decompile`. A function that fails does not spoil its module.
- A new command is registered in its module and appears by itself in `capabilities` and `schema`.
- Layers, each depends only on the previous ones: `core` ← `res` ← `game` ← `sims`; `commands` uses all of them. A new module goes in the folder of its layer.

## Sim to FBX

`sim get|preview|export` read from a Tray household or from a save (`--save`, one of the two); from the save only that sim's message is decoded. `preview` and `export` leave in `doc["outfits"]` only the requested outfit: `Loader.figure` uses the first one.

- `preview.Loader.figure(doc, scales, body, details=False) -> Figure(surfaces, notes, joints)`: used by `preview` and `export`.
  - `Surface`: besides the deformed mesh, `name` (part type) and `image` (`paint.Skin` or `paint.Texture`; None if it is a flat color). With `details` (only `export`), `maps`: `{normal|specular|roughness|emission: image}`; parts painted on the skin share theirs.
  - `Joint(name, label, parent, matrix)`: bone **already deformed**; `name` is the hash, `label` the rig text and `matrix`, 3×4 by rows in world space (it may carry scale).
- `figure.build(name, fig) -> (document, {name: PNG})`: one material per image (those sharing `image` share material and PNG), unique names (`Top`, `Top.001`), bones by index and weights that add up to 1. A vertex whose bones are not in the skeleton takes those of the nearest weighted vertex (werewolves), and filler meshes of 3 vertices or fewer are omitted. Coordinates and UVs remain as in the game.
  - Document: `name`, `bones` (`name`, `parent`, `matrix`), `materials` (`name`, `image` or null, `alpha`, `color` 0..1 and, only if they exist, `normal`, `specular`, `roughness` and `emission`, which are PNG names) and `meshes` (`name`, `material`, `positions`, `normals`, `uv`, `triangles` flat; `weights` per vertex, `[[bone, weight]]`).
- `blender.fbx(exe, document, images, path)`: runs `blender/scripts/figure.py` and publishes the FBX all at once.
- `bake`: decoding the whole texture is slow in Python, so `used` gives the 4×4 blocks that the UVs touch (with margin) and `bake` only computes those; the rest gets the average color. The composited skin (`paint.Skin.block`) is baked the same way.
- **Maps:** `paint.Placed` places a map that only carries a piece, `paint.Layers` overlays those of several garments (each covers the ones below where its color texture is opaque; light adds up) and `paint.Look` converts them. Format in the game: `.claude/skills/s4modder/sims.md`, "Relief, shine and light maps".
- **Skeleton:** a mod's wins over the game's, because some (WickedWhims) add bones that their parts use.

## Objects: data verified against the game

Basis of `object clone` (read-only; no clone has been tested in the game yet).

- OBJD and COBJ share group and instance. The OBJD cites Model, Rig, Slot, Footprint and Icon; there may be null keys (instance 0).
- MODL `01661233` (group 0) cites its MLOD `01D10F34` as external, with **the same instance**; the group (`0`, `1`, `00010000`, `00010001`, `00010002`) distinguishes the LOD.
- The internal keys of MODL and MLOD include their own and others (MTST, VBUF, IBUF, embedded MLOD) with its instance. Internal ones with another instance are not touched.
- **MODL companions:** the game looks them up by the model's instance, so a clone copies them with the new instance and the same group: light `03B4C61D` (copied by 499 of 500 mods), thumbnail_camera `16CA6BC4`, `B0118C15`, `033B2B66`, `81CA1A10`, `6F40796A`, `07576A17`, `76BCF80C`, `78C8BCE4`, `1709627D`, `656322B7`.
- `81CA1A10` (`MTBL`, holes) cites the model's instance and it has to be changed: from byte 12, records of 56 that start with it; the second 8-byte field sometimes repeats it. There are also 391 general tables, with several models, where a clone is not listed; it is unknown whether it matters.
- `76BCF80C` (`TRIM`) cites a `02019972` material, but no catalog object uses it.
- `Rcol.parse(d).pack() == d` on MODL, MLOD, light, thumbnail_camera, `B0118C15`, `033B2B66`, footprint and slot; except MODL and MLOD, all have a single internal key, their own. The rig and `81CA1A10` to `656322B7` of the previous list are not valid RCOL: they are copied as is.
- **Textures** (structure of MATD and MTST: `knowledge-meshes.md`): in a MATD they are the entries of count 4 and type `4`, `0x10004` or `0x40004`, of 16 bytes `<QII` (instance, type, group). `0x40004` are cube maps: they are not copied. In parameters, type 1 = floats and 2 = integer.
- **Color variants:** `fnv32(OBJD.MaterialVariant)` is the variant hash of the MTST (414 of 414 objects with a variant). Some objects do not have it.
- 767 of 97980 objects cite a MODL that does not exist in the game: `RESOURCE_NOT_FOUND`. Those with several models: `UNSUPPORTED`.
- That the game generates the catalog thumbnail, and therefore it is not copied, is a **deduction from clues, unverified**.

**Keys of a clone:** with `seed = creator:name` and `N = high_bit64(seed)`, so repeating the command gives the same ones. OBJD, COBJ and footprint: group `80000000`, instance N. MODL, MLOD, companions, rig and slot: their group, instance N. Textures: group `80000000`, instance `high_bit64(seed:original_key)`. Texts: `fnv32(seed:name)` and `fnv32(seed:description)`. The Icon does not change.

## Workspace

Mods are made in `workspace/`, inside this repository, with the same `.venv`. Only the tool is versioned: mods have no history or copy and `git clean -fdx` would delete them; to version them, `git init` inside `workspace/`.

```text
.venv/            Python 3.7 with s4aimod-cli in editable mode
s4aimod-cli/      tool code
s4aimod.py        allows importing it (`import s4aimod`) without installing it
tests/
workspace/        own .gitignore, mods/ (one project per mod) and reference/
```

- `workspace init` creates whatever is missing without overwriting, looks for the game and the Mods folder and saves the undefined keys (`--no-save`: only reports). `--creator-name` saves that name, replacing any there was (also with `--no-save`). Repeatable; it does not create the index.
- `workspace status`: each check is `ok`, `missing` or `warning`, with the command that fixes it, and `next_steps`. A missing optional tool is not an error.

| Decision | Reason |
|---|---|
| A single workspace, fixed at `<repo>/workspace` (`workspace.ROOT`), whatever the current folder | User's decision (2026-12-26): replaces workspaces in separate folders. Requires editable installation; otherwise, `init` refuses |
| The guide for making mods is the `s4modder` skill (`.claude/skills/s4modder/`), with no template in the package and no `workspace/CLAUDE.md` | User's decision (2026-12-26): tool and mods share a repository, so there is nothing to copy to another folder |
| The root `CLAUDE.md` says to read the guide when making mods, without importing it | It does not load the guide when developing the tool |
| `workspace/` is in the repository's `.gitignore`; `workspace init` creates its structure | User's decision (2026-12-26): the repository versions only the tool. `workspace/`'s own `.gitignore` is useful if the mods are versioned in a separate git |
| All configuration goes in one `config.json`; the workspace has no file of its own (it exists if the folder exists) | User's decision (2026-12-30): `workspace.json` only repeated `creator_name` |
| Configuration, index and script cache live in `%LOCALAPPDATA%\s4aimod`, not in the repository | User's decision (2026-12-31): with the repository on a hard drive, indexing into `<repo>/config` was extremely slow |

## Developing and testing

- The installation's `.venv` is fine for developing. Tested with Python 3.7.9 and 3.11.
- Tests: `.venv\Scripts\python -m unittest discover -s tests`. Those that need something external are skipped if it is missing: `ffmpeg` on the `PATH` and the variables `S4AIMOD_TEST_STDLIB` and `S4AIMOD_TEST_BLENDER` (path to `blender.exe`). `S4AIMOD_TEST_PYTHON37` is only needed if they are run with a version other than 3.7.

## Installation problems

| Symptom | Solution |
|---|---|
| `py -3.7` does not find that version | `py --list` and reinstall Python 3.7.9; if `py` does not exist, reinstall with the launcher checked |
| `python --version` says 3.7 outside the environment | "Add Python 3.7 to PATH" was checked: remove its paths from `Path` |
| `s4aimod-cli` is not recognized | Environment not activated; `.venv\Scripts\s4aimod-cli` also works |
| pip fails to install | Check the connection, the repository path and that pip is up to date |
| `NOT_A_WORKSPACE` | `workspace init`; if it says it is not running from its repository, reinstall with `-e` |
| Python 3.7 not found for scripts | The environment was created with another Python: recreate `.venv`; check that `python37` does not point elsewhere (`config show`) |
| `TOOL_MISSING` with `ffmpeg` | Install it or give its path; if just installed, open a new terminal |
