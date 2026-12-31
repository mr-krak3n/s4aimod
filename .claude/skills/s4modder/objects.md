# Objects and meshes

## Making a new object

`object clone` copies a game object, with its own keys, into a project: it shows up in the catalog as a separate object and the original does not change. It needs the game and the index. **It has not been tested in the game**: start with an unchanged clone (only name and price) and have the user test it before touching the mesh or textures.

1. Project: `s4aimod-cli project init workspace/mods/MyChair --name "My Chair"` and delete the sample script.
2. Choose the original: `s4aimod-cli index search --type object_definition --name chair --source game`. Each color variant is a different OBJD; the chosen one is cloned. For your own model, prefer one of similar shape and size (rig and slots are its own) and with meshes marked `editable: "full"`.
3. Clone (first with `--dry-run`; **read the warnings**):
   ```
   s4aimod-cli object clone <Name|T:G:I|instance> --project workspace/mods/MyChair --name MyChair --price 250 --title "My chair" --description "..." --locale en-US
   ```
   - `--name` fixes the keys: do not change it after publishing. `--title` is what is shown (defaults to `--name`).
   - `--own-tuning` copies the tuning (and its SimData) to `tuning/`, to add interactions to it; without it the original's is referenced and it behaves the same.
   - `--no-textures` keeps referencing the game's textures.
   - The files in `strings/` and `tuning/` carry the name; if another strings file already uses it, a suffix is added.
   - It leaves `resources/` (object, catalog, model and what goes with it), `images/*.dst` (textures) and `strings/`.
   - Objects with several models are rejected (`UNSUPPORTED`).
4. Build: `s4aimod-cli project build workspace/mods/MyChair`, validate and install like any mod.
5. Change the mesh, on the project folder ("Changing a mesh"). The keys `01661233:…` (MODL) and `01D10F34:…` (MLOD) are the file names in `resources/`; use the whole key, because they share the instance.
6. Change a texture (needs Pillow). After building, look at it: `s4aimod-cli image export workspace/mods/MyChair/build/<creator>_<name>.package <T:G:I> --out workspace/reference/texture.png`. Put your PNG in `images/` with **the same name** as the `.dst` and **remove the `.dst`** (two files with the same key do not build). Rebuild with `--force`.

- Repeating `object clone` gives `EXISTS`. With `--force` it **replaces what it generated**, including imported meshes and texts (your `.png`/`.dds` in `images/` are kept) and, if the name belonged to another object, deletes the leftover `resources/` (listed in `changes` as `delete`): to change something in an already edited clone, edit its files. Price or other properties: `s4aimod-cli object set` on a package, not on `resources/`.
- Keys and what gets copied: `.claude/docs/knowledge/knowledge-backend.md`, "Objects".

## Changing a mesh

Types: `model` (MODL) and `model_lod` (MLOD) in objects, `geometry` (GEOM) in CAS.

```
s4aimod-cli override <key> --out workspace/reference/chair.package
s4aimod-cli mesh info workspace/reference/chair.package <key>
s4aimod-cli mesh export workspace/reference/chair.package <key> --out workspace/reference/chair.blend
s4aimod-cli mesh import workspace/reference/chair.blend --package workspace/reference/chair.package --in-place
```

- Look at `editable` in `mesh info` **before** editing: `full`, `vertices` (only move vertices and change UVs, normals, colors and weights) or `none`.
- The `.blend` is edited by the user, or by you with a Blender script. Do not rename the vertex groups (they are the bones) or delete the `s4aimod_index` property of the objects. Modifiers and transforms are applied on import.
- An object has several meshes depending on distance: `lods` in the MODL (`--lod`) and separate MLODs, each with its own key. The ones you do not change will still be the originals from far away; say so or change them all.
- With the result, extract the resource into the project's `resources/` (`package extract … --all`).
- In a project (e.g. a clone) no package is needed: `mesh info`, `export` and `import` accept its folder. `mesh import <file>.blend --package workspace/mods/MyChair --in-place` changes the file in `resources/`.
- `mesh info` says in `editable`, per group, what can be changed. Material, bones and everything not edited are kept. With `.json` instead of `.blend` Blender is not needed.
- In a project, `mesh import` requires `--in-place` and leaves a copy of the original in `build/backup/`.
- This is new and has not been tested in the game: say so.

## Limits

- **3D meshes:** you start from that of an existing resource ("Changing a mesh"). In objects with `editable: "full"` it can be replaced with a completely different model, also in a clone (except meshes with states, 18 %). In almost all clothing and hair, and in groups with `editable: "vertices"`, you cannot add or remove vertices, only move the existing ones and change UVs, normals, colors and weights (of the CAS ones, about 2 % allow more; in clothing it is a limit of the tool, not of the game).
- **Rigs and animations:** not edited; only extracted and repackaged as they are.
