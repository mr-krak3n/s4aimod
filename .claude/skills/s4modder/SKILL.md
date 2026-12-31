---
name: s4modder
description: Create, edit, test or debug The Sims 4 mods with the s4aimod-cli CLI in workspace/ (tuning, scripts, objects, meshes, texts, images, audio, services, Tray sims). Use before making or changing any mod; not for developing the tool itself.
---

# How to make mods with `s4aimod-cli`

The Sims 4 mods are created with the `s4aimod-cli` CLI in the `workspace/` folder of this repository. The game is never modified: its resources are read, and the changes come out as a separate mod.

**Always start with `s4aimod-cli workspace status`**: it says what is configured, what is missing (and which command fixes it), which projects exist and what the next steps are. If `s4aimod-cli` is not recognized, use `.venv\Scripts\s4aimod-cli`.

**Run the commands from the repository root**: all paths in this guide start there.

## Annexes

Read only the one the task needs; they are next to this file.

| Annex | When to read it |
|---|---|
| [objects.md](objects.md) | New build or buy object (`object clone`), changing a mesh or a texture |
| [services.md](services.md) | Phone services, NPCs who visit the home, situations, relationships |
| [sims.md](sims.md) | Sims: Tray households, face, body, clothing, skin and hair |
| [formats.md](formats.md) | Audio, combined tuning, saves and other formats |

## Folders

| Path | What it is |
|---|---|
| `workspace/mods/` | One project per mod |
| `workspace/reference/` | Resources extracted from the game, only for studying them |
| The rest of the repository | The tool's code: not touched when making a mod |

## CLI contract

- Every command writes **a single JSON**: `ok`, `data`, `warnings`, and `error` (`code`, `message`, `details`) if it fails. Check `ok` and **always read `warnings`**: that is where assumptions, ignored files and validation problems show up.
- Exception: `index search`, `tuning show`, `tuning explain`, `script find` and `script show` write **compact text**, with warnings as `# warning: …`; `--json` gives the usual JSON. Their errors are still JSON.
- Do not guess options: `s4aimod-cli capabilities`, `s4aimod-cli schema <command>` or `<group> --help`.
- Writes: depending on the command, `--out PATH` or `--in-place` (leaves a `.bak`). `--dry-run` shows the changes without writing. `EXISTS` means the destination already exists: `--force` overwrites it (check first that it is yours).
- Resource selector: `TYPE:GROUP:INSTANCE` (type by name or id, e.g. `interaction:0:…`) or just the instance. **The instance is read as hexadecimal**; a decimal number (like those in tuning XML) is written `d:12345`. On `AMBIGUOUS`, choose from `error.details.candidates`.
- Paginated listings: `--limit`, `--offset`; continue while `next_offset` is not `null`.
- XML/JSON content: literal, `@file` or `-` (stdin). For XML, use `@file` and you avoid quoting problems.
- `s4aimod-cli batch file.json` runs several commands (a list of argument lists). `python -m s4aimod` is the same as `s4aimod-cli`. `--pretty` indents the JSON.
- `package extract` with a single resource and `--out file.ext` writes that file; otherwise, a folder.
- Exit code by error class (that of each code, in `capabilities`): 0 success; 1 internal failure; 2 wrong arguments or values, or ambiguous selector; 3 does not exist; 4 damaged content or unsupported format; 5 refused (the destination already exists or the path belongs to the game); 6 system error or external tool error.

## Commands

| Group | What it does |
|---|---|
| `workspace` | `init`: create or complete the workspace. `status`: what there is, what is missing and the projects |
| `package` | List, read, extract, add, remove, merge, compare, validate, comment, unpack and rebuild |
| `tuning` | Read and edit XML by path, search, see references, create, comment; `show` reads the game's, `explain` says what a tuning accepts, `clone` copies one as new |
| `simdata` | Read, edit, clone, convert to JSON and back |
| `stbl` | Game texts in all languages; `translate` translates them ("Translating a mod") |
| `casp`, `object` | Clothing/CAS and build/buy objects (`object clone`: [objects.md](objects.md)) |
| `image`, `audio` | See data, export, import |
| `mesh` | 3D meshes: see data, export to Blender and import ([objects.md](objects.md)) |
| `script` | Inspect, disassemble, decompile, compile, create a template, `find` and `show` |
| `save` | Read saves, read-only ([formats.md](formats.md)) |
| `tray`, `sim` | Library households and sims' appearance, preview and FBX ([sims.md](sims.md)) |
| `index` | SQLite index of the game and mods: search, see conflicts |
| `override` | Copy an original resource (with its SimData) into a mod to change it |
| `project` | Create, build, install and `deploy` (both at once) a complete mod |
| `hash`, `types`, `config` | Utilities |

## From idea to installed mod

1. **Understand the request.** What must happen in the game, to whom (ages, Sims), on which object, which texts and languages. Ask about whatever changes the design.
2. **See how the game does it.** If the mod already exists, read its `README.md` first: its research notes avoid investigating again. Look for something similar, extract it to `workspace/reference/` and read it ("Investigating the original game"). Do not invent classes, modules, fields or IDs: copy them from a real example.
3. **Choose the approach** (see "Choosing the approach": **tuning first, script only as a last resort**) and tell the user which one and why, justifying each thing that is going to be in code.
4. **Create the project:** `s4aimod-cli project init workspace/mods/MyMod --name "My Mod"`.
5. **Edit** the project files.
6. **Build and validate:** `s4aimod-cli project build workspace/mods/MyMod` and `s4aimod-cli package validate workspace/mods/MyMod/build/<creator>_<name>.package`. Rebuilding needs `--force`. A script-only mod does not produce a `.package`.
7. **Install:** `s4aimod-cli project install workspace/mods/MyMod` (`--force` to update). It copies to `Mods/<creator>_<name>/`. In later rounds, `project deploy workspace/mods/MyMod` does steps 6 and 7 at once, replacing what the project had built and installed (validation problems come out in `warnings`).
8. **Ask the user to test it in the game**, with concrete steps: what to do, what they should see and what to bring you if it fails. Before ending, write in the mod's `README.md` what you found out (resources, classes, what did not work) and what is left to test. Before testing, mods and script mods must be enabled in the game options (patches usually disable them) and the game must be restarted. Errors are left in `lastException*.txt` files in the game's user folder, inside Documents.

The IDs and texts cited in the XML are commented with their name automatically when building and editing (`s4aimod-cli tuning comment workspace/mods/MyMod` does it without building): do not write them by hand. They are useful for review: if after building a large ID still has no name, check that it is spelled correctly or run `s4aimod-cli index build`.

### Comments with the names of references

In the mod's XML, every ID and every cited text has its name next to it: `<T n="display_name">0x5D0EBBE8<!--Buy Investor License--></T>`.

- They are added automatically by `tuning set`, `insert`, `replace`, `create`, `override`, `object clone --own-tuning` and `project build` (which also updates the project's XML; only the comments change). `--no-comments` prevents it. Without packaging: `tuning comment <folder>` (accepts `--dry-run` and `--locale es-ES`).
- Names come first from the mod itself and then from the index (game and Mods folder): to cite a mod just installed or updated, `index build`. Without an index only the mod's own references are commented, with a warning.
- The comment of a reference that is found is replaced, even if it was written by hand; that of one not found is kept.
- An ordinary number above 9999 (a price, a duration) may match an ID and get a name that does not belong to it. It does not affect the game.

### Project

| Folder | Contents |
|---|---|
| `tuning/` | `*.xml`; its SimData next to it as `<same name>.simdata` or `.simdata.json`. Packaged with **group 0** |
| `strings/` | `*.json`: `{"locale":"en-US","strings":{"MyText":"Hello"}}`. Files with the same `"name"` (or without one) form one table: that is how languages are added. Missing languages and texts are filled in with en-US |
| `images/` | `*.png` or `*.dds`; the instance comes from the file name |
| `resources/` | Ready-made resources, named `TYPE_GROUP_INSTANCE.ext`: they keep that exact key |
| `scripts/` | `*.py` |

- `project init` leaves a sample script in `scripts/` (with `inject_to` and a `creator.name` cheat). **Delete it if the mod has no scripts**: otherwise a `.ts4script` is generated and Python 3.7 is required.
- If you remove all the scripts, `install` no longer copies the old `.ts4script` and `project build --force` deletes it from `build/`. If `install` warns that a copy remains in Mods, tell the user; do not delete it without asking.
- In tuning a text is cited by its key: `s4aimod-cli hash MyText` gives the `fnv32`.
- Always write `s="…"` on the tuning root. If it is missing, it comes from the name `n` and renaming changes the ID. `s4aimod-cli tuning create` generates a new one already with its instance.
- If the resource you imitate has SimData, yours needs it too: `s4aimod-cli simdata clone` and adjust the values to match the tuning.
- `simdata clone` takes the key of the SimData resource (`545AC67A:…`), not that of the tuning, and with `--out` writes a **package**; to leave it in `tuning/`, then `simdata export <package> <key> --out <name>.simdata.json`.
- A tuning can use a class of your own from the script: `c="MyClass" m="script_name"`. It is code: only if it complies with "Tuning first".

### Translating a mod

```
s4aimod-cli stbl translate <mod.package> --to es-ES --delta --out <other.package>    # rebuilds the package
s4aimod-cli stbl translate <mod.package> --to fr --external --out <translations.json|.package>
```

- **It sends the mod's texts to Google Translate**: tell the user if the mod is not theirs or is private.
- `--to` and `--from` accept `es-ES`, `es` or `spanish`; `--from` is `auto` by default and the table of that language is translated or, if there is none, the en-US one.
- `--delta` skips texts whose destination already differs from the original (copies of the English are translated). With `--external` it also skips what is already in `--out` and completes it; if an original text changed, its old translation is kept.
- `--external` does not touch the package: the `.json` can be reviewed by hand and applied with `stbl import @file --package <mod> --out <other>`; the `.package` carries only the translated tables. If the mod already includes that language, the two tables clash: better to rebuild.
- `--dry-run` counts what is pending without sending anything. If the translator fails halfway, what was done is saved with a warning: repeat with `--delta` on that result.
- `{0.…}` and `<…>` tags are preserved; what is inside `{M0.…}{F0.…}` is not translated. Review the result: it is machine translation.
- In your own project, translations go in `strings/*.json`; what this command writes is lost when the project is rebuilt.

## Choosing the approach

### Tuning first (mandatory)

**Everything that can be done in XML with the game's standard tunables is done in XML.** A custom script is a fallback resource, only for what is impossible with them; being shorter or more convenient in Python is not a reason.

1. **Look for the mechanic in the game.** Almost everything already exists (loans, calls, deadlines, cooldowns, debts, gifts…): locate it and read its tuning.
2. **Read the tunable classes** it uses (`script show <module.Class> --full`: `FACTORY_TUNABLES` / `INSTANCE_TUNABLES`) to know which parameters they accept and combine them until you get the behavior. Look at their variants too (loots, tests, outcomes, drama nodes), not only what the example uses.
3. **Only if no game tunable can do it**, use code, the bare minimum. Custom classes (`c="MyClass"`) and XML Injector do not count as game tunables.
4. **Justify in writing each thing done with code**: what it does, which tunables were looked at and why they do not work. Tell the user and leave it in the mod's `README.md`. If it would be possible in XML but at a cost (e.g. an override incompatible with other mods), say exactly that; do not present it as impossible.
5. **If the code is an injection, use a template** ("Injection templates"): it is maintained in a single place and in the mod only its configuration is filled in. Do not write logic inside the template.

Before giving something up as impossible, check these game pieces:

| Need | Usual tuning |
|---|---|
| Remembering a state between two Sims or of one Sim | Relationship bit (with `directionality`), hidden trait, buff or statistic |
| Cooldown | Bit or buff with `timeout`, the interaction's `lock_out_time` |
| Running something after a period, also after saving and loading | `schedule_drama_node` loot with `time_delay`; canceled with `cancel_scheduled_drama_node` |
| Call or dialog with answers | `DialogDramaNode` (`dialog_multi_response`, `possible_responses` with their tests) |
| Showing or hiding an interaction | `test_globals` (bits, funds, household, age…); with `tooltip` it shows grayed out |
| Probability that rises with the relationship | `outcome` of type `test_based` with weights and multipliers |
| Money, relationship, bits, notifications | `LootActions`; each operation accepts its own `tests` |

Two traps: a bit's `timeout` shifts when the save is reloaded several times (fine for a cooldown, not for a deadline that must be met), and a drama node that fails its tests applies `tests_failed_loot` also when the Sim is not loaded or is busy.

### Common cases

| Case | Method | Reason |
|---|---|---|
| Add an interaction to a **game** object or affordance list | **Injection with a template** (justified exception to "tuning first") | In XML the resource would have to be replaced, and only one mod can do that |
| **Own or cloned** object | The object's tuning (`_super_affordances`) | The tuning is yours: no possible conflict |
| Change a value of an existing interaction (e.g. the age for drinking coffee) | **Override** of that interaction; script if there is a risk of conflict | It is the simplest, but only one mod can replace each resource |
| New content (buff, trait, interaction…) | New tuning with its own name and instance | It overwrites nothing |

- Before an override, check whether another mod already touches that key: `s4aimod-cli index where <key>` or `s4aimod-cli index conflicts`.
- **Injections:** always start from a template ("Injection templates").
- Injection timing: `services.get_instance_manager(Types.X).add_on_load_complete(fn)` runs with the data of all tuning already loaded.
- In Python, a `TunableLocalizedString` is the already created text (`_create_localized_string(key)`); those that receive tokens (`…Factory`) are functions.

## Injection templates

`templates/` holds Python code ready to inject into the game's tuning. **Before writing an injection, read the index** [knowledge-templates.md](../../docs/knowledge/knowledge-templates.md): which template to use, how it is used and, if none fits, how to create the new one (mandatory, for reuse).

## Investigating the original game

**Index** (needs `game_folder`): `s4aimod-cli index build` (incremental; repeat it after updating the game or the mods). `--display` adds a progress bar for people (needs `tqdm`); do not use it yourself.

```
s4aimod-cli index search coffee buff:happy                  # by internal name (usually in English); several at once, with or without type
s4aimod-cli index search --text "coffee"                    # by visible text (STBL tables)
s4aimod-cli tuning show <name|key> [more…]                  # read tuning, straight from the index
s4aimod-cli tuning explain <name|key>                       # its class, the options it accepts and which it uses
s4aimod-cli tuning explain <name|key> --option <option>     # one option: declaration and game examples
s4aimod-cli script find <name>                              # which modules define and use a class, function or attribute
s4aimod-cli script show <module[.Class[.method]]> [more…]   # their code
```

- **To spend less:** ask for several names in a single call, do not extract to disk what you are only going to read, and do not decompile whole modules.
- **Tuning:** `tuning show` puts next to each reference its name and next to each text its content. If it is long, `--depth 2` to get your bearings and `--path a/b` for one part. `--xml` gives the XML as is, to copy it.
- **New resource from a similar one:** `s4aimod-cli tuning clone <name|key> --name <creator:name> --out <package>` copies the tuning and its SimData with another name and instance (`--from <package>` for a mod's; `--bits 32` for relationship bits); then `package extract` it into the project. Citations of the original ID are left as they are: read `warnings`.
- **SimData:** `s4aimod-cli override <key> --out workspace/reference/coffee.package` and `s4aimod-cli simdata get <package> <key>`.
- **Texts:** `index search --text … --json` gives `package` and `string_key`; `s4aimod-cli stbl get <package> --key <string_key>`.
- **Scripts:** the game ships zips with Python 3.7 `.pyc` files in its folder (normally under `Data/Simulation/Gameplay/`; check). `script find` and `script show` use them by default (`--script` for another zip or `.ts4script`). Start with `find`; `show` of a function gives its code and of a class or module, only the outline (`--full` for everything). If it does not define what you ask for, it may be inherited: look it up with `find`. What cannot be decompiled comes out as bytecode. To write modules to disk: `script decompile <zip> --module <m> --out workspace/reference/scripts`.
- **Saves:** `s4aimod-cli save list|info|sims|households|zones|objects|get` reads the user's without modifying them; useful for seeing what the game stores about a sim, household or lot ([formats.md](formats.md), "Reading a save").
- **See how a mod is made:** `s4aimod-cli package comment <mod.package> --out workspace/read/<name>.package` makes a copy with commented XML (do not install it next to the original: it would duplicate its resources; `.ts4script` files are not read this way); to see them as files, `package extract <copy> --all --decoded --out <folder>`.
- **Changing a game resource in your mod:** extract the override to `workspace/mods/MyMod/resources/` (`package extract … --all`) and edit it there; that way it keeps its group. Do not move it to `tuning/`, which puts it in group 0.

## Rules

- **Never write in the game folder.** The tool blocks it (`PROTECTED_PATH`); do not work around it.
- **Do not redistribute game files.** `workspace/reference/` is only for studying: do not publish it, do not push it to git and do not copy into a mod more than the change needs.
- **Do not work around the tool's errors** (no building or patching binaries by hand or with your own scripts). If a command fails or gives a wrong result, report it with the command, the `error` and the `warnings`.
- **Stable names and instances, prefixed with the creator** (`creator_name`): tuning, texts, images and script modules.
- **Do not change IDs already published** (instances, text keys, resource names): it breaks saves and translations.
- **Ask before** touching other people's mods or anything in the Mods folder other than the installation of this project.
- **Do not claim that something works in the game** until the user has tested it. Building and validating only shows that the package is coherent. Reading the game is verified, with limits (`.claude/docs/knowledge/knowledge-tech.md`), but not everything the tool generates has been tested in it: if something does not load, say so and consider that reason.

## Configuration

Managed with `s4aimod-cli config set|get|unset <key> [value]`; `config show` shows each value. Everything is optional and goes in `%LOCALAPPDATA%\s4aimod` (with the index and the game's decompiled scripts), which is created automatically. The values come from the `S4AIMOD_CONFIG` file or, if it is not defined, from `%LOCALAPPDATA%\s4aimod\config.json`; with `--config FILE`, from that one.

| Key | What for |
|---|---|
| `creator_name` | Prefix of mod names |
| `game_folder` | Index the game (read-only) |
| `mods_folder` | Install mods |
| `index_path` | Index file; by default, `%LOCALAPPDATA%\s4aimod\index.sqlite` |
| `python37` | Compile and decompile scripts. Not needed with the tool on 3.7, but if defined, it takes precedence; with a later version it is mandatory |
| `python37_stdlib` | 3.7 standard library, if missing from the `python37` installation |
| `unpyc3` | Use another `unpyc3.py` instead of the bundled one |
| `ffmpeg` | Export audio to WAV, if it is not on the `PATH` |
| `blender` | `.blend` meshes and `sim export`, if it is not on the `PATH` or in its usual folder |

 `s4aimod-cli config detect` looks for the game (Windows registry, Steam libraries and EA App/Origin folders) and the Mods folder in Documents; `--save` stores only the keys that have no value (`--force` replaces those that already do). If there are several candidates, let the user choose.

- `unpyc3` is bundled. The `ffmpeg` on the `PATH` is used if there is no configured path; if it is missing, **do not install it on your own**: ask the user's permission (`winget install Gyan.FFmpeg`).
- Scripts: compiling requires Python 3.7 (if the tool already runs on 3.7, nothing needs configuring). Decompiling also requires, with the tool on a later version, `python37_stdlib`.
- Meshes: `.blend` files need Blender (tested with 3.3, 4.0 and 4.1); if it is not found, `s4aimod-cli config set blender <path to blender.exe>`. Do not install it on your own.
- Audio: MP3 ↔ SNR/SNS needs nothing; exporting to WAV needs `ffmpeg`. Converting images from or to PNG needs Pillow.

## Without the game or without the index

- **With the game and without the index:** `s4aimod-cli index build`.
- **Without the game or without `game_folder`:** you can create, edit, validate and build mods with your own content, and study loose packages (`--from <package>` in `override`). You cannot consult the originals: **do not invent their IDs, classes or fields**. Say what is missing and ask for the game path or a sample package.

## Known limits (do not waste time)

- **Custom interactions with an object posture** (lying down, sitting…): the game does not take the posture or spot from the animation for a mod's interactions, and the interaction is discarded without error. They have to be copied with a script from a game interaction with the same animation (`_auto_constraints`; details in `.claude/docs/knowledge/knowledge-tech.md`).
- **Relationship bits (`RelationshipBit`):** the game writes `i="relbit"` and the tool only accepts `i="relationship_bit"` (on load, the game does not read `i`). Their SimData goes in group `004DFB84`, but the tool computes `0004DF19`: do not leave the `.simdata.json` in `tuning/`; encode it to `resources/545AC67A_004DFB84_<instance as 16 hex>.simdata`. `package validate` will therefore report one `simdata_group` per bit (the game's ones have that group).
- **Relationship bit ID:** 32-bit (use `fnv32` of the name with the high bit set, not the `fnv64` of `tuning create`). With a larger one, once the bit is set the game can no longer save, and neither building nor validation warns about it.
- **Images:** `image import` accepts DST, RLE2, RLES, DDS and PNG (in RLES, transparent black is left uncovered); LRLE, single-channel RLE2 (`L8`) and CAS thumbnails are read-only.
- **Audio:** `audio import --type effects` generates the SNS and its SNR header. If the original sound loops (`audio info` on its SNR gives `flags_raw` `0x3`), add `--loop`: it repeats whole, from the beginning. If its `loop_start` is not 0, the original has an intro that does not repeat; that cannot be generated, warn about it. To avoid a gap when it repeats, encode the MP3 with LAME or ffmpeg from the original; if the trailing silence cannot be trimmed, `audio import` warns. The game's audio uses group `001407EC`; pass it with `--group`.
- **Decompilation:** some game functions do not come out with `unpyc3`; `script show` then gives their bytecode, do not insist. Decompiled code may contain errors.
- **Combined tuning:** it is read, not written. To change something in it, use `override`; read its warnings, because the key's group is an assumption. If it warns that an update replaces the combined tuning without that tuning, look for another: the game probably no longer uses it.
