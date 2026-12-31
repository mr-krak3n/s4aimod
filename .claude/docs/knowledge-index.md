# Knowledge Index

Update the corresponding files after every relevant change. New areas → new `knowledge-<area>.md` file, **always in `.claude/docs/knowledge/`**, never in `.claude/rules/`, + update this table.

`.claude/rules/` — loaded when working with the code (`paths:` in its header):

| File | Contents |
|---|---|
| `knowledge-errors.md` | Mistakes made during development and rules to avoid repeating them |

`.claude/skills/s4modder/` — **making mods** (skill; before creating or editing one). What is learned about the game goes here:

| File | Contents |
|---|---|
| `SKILL.md` | CLI contract and commands, steps, approach (injection, tuning or override), investigating the game, rules, configuration and limits |
| `objects.md` | New objects and meshes |
| `services.md` | Phone services and NPCs |
| `sims.md` | Tray, face and body, skin, hair, textures, `tray`/`sim` commands and FBX export |
| `formats.md` | Audio, combined tuning and saves (including the `save` commands) |

`.claude/docs/knowledge/` — tool development, loaded on demand:

| File | Contents |
|---|---|
| `knowledge-backend.md` | Architecture of the `s4aimod-cli` CLI: modules, decisions, verified object data (keys, MODL companions, textures), workspace, tests and installation problems |
| `knowledge-templates.md` | Injection templates in `templates/`: index, how to use them and how to create a new one (**read before writing an injection in a mod**) |
| `knowledge-meshes.md` | 3D meshes: MODL/MLOD/GEOM format, neutral mesh, contracts between modules and rules for writing |
| `knowledge-tech.md` | Technical debt and identified improvements (they work but could be better) |
| `knowledge-backlog.md` | Proposed improvements to the tool, with code and status |
| `knowledge-memory.md` | **Archive only, do not apply:** parked ideas, hypotheses and plans with date, status and when to review them. Not used in rules, reports, ideas or production unless the user asks. `Review on:` field + SessionStart hook (`.claude/hooks/revisiones.py`) that only flags the overdue ones |
