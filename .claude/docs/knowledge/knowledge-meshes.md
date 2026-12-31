# 3D meshes: format and design

Our own implementation, based on the formats. No code or files from EA or third-party tools are copied.
Verified with real resources from `ClientDeltaBuild0.package` except where it says **(unverified)**.

## Division of work

| File | What it does |
|---|---|
| `s4aimod-cli/res/rcol.py` | Container: blocks, keys and references |
| `s4aimod-cli/res/meshdoc.py` | Neutral mesh: validate, compare, tangents, bounds |
| `s4aimod-cli/res/mlod.py` | Objects: MODL and MLOD ↔ neutral mesh |
| `s4aimod-cli/res/geom.py` | CAS: GEOM ↔ neutral mesh |
| `s4aimod-cli/blender/__init__.py` | Runs Blender in the background |
| `s4aimod-cli/blender/scripts/` | Scripts that run **inside** Blender: neutral mesh ↔ `.blend` (`scene.py`) and sim → FBX (`figure.py`) |
| `s4aimod-cli/commands/mesh.py` | `mesh info`, `mesh export`, `mesh import` |

Principle: you always start from the original mesh and only the geometry of the edited groups changes. Importing what was exported without touching it gives back the same bytes.

## On a project

The package of `mesh info|export|import` can be a project folder (with `s4aimod.json`): the work is done on its `resources/T_G_I.*`. `import` requires `--in-place` (no `--out`) and copies the original to `build/backup/`, outside `resources/` so that `project build` does not package it.

## Neutral mesh

JSON (`meshdoc.new`, `meshdoc.validate`). Axes and UVs **as in the game** (Y up, V not flipped); only the Blender scripts convert.

- Document: `format`, `version`, `kind` (`"object"` or `"cas"`), `key` (T:G:I text), `lod` (number or null), `state` (null: base geometry), `groups`.
- Group:
  - `index`: position of the mesh in the resource. It is the only thing that identifies the group on import.
  - `name`: informative text.
  - `positions`: flat list of 3n. `normals`: flat list of 3n or null.
  - `uvs`: list of layers, each a flat 2n. `colors`: list of layers, each a flat 4n, from 0 to 1.
  - `bones`: `0x%08X` texts (hash). `weights`: null, or per vertex a list of `[position in bones, weight]`.
  - `triangles`: flat list of indices.

## Codec API (`mlod.py` and `geom.py`)

- `info(data, lod=None) -> dict`: JSON serializable. `groups` with `index`, `name`, `vertices`, `triangles`, `uvs`, `colors`, `bones` (number), `bounds` and `editable`: `"full"`, `"vertices"` (same vertices and triangles; they can be moved and UVs, normals, colors and weights changed) or `"none"`. In objects, also `role` (`"model"`, `"sun_shadow"`, `"drop_shadow"`, `"other"`), `shader`, `states` and, in MODL, `lods` (`lod`, `shadow`, `embedded`, `key`, `min_z`, `max_z`); in CAS, `version`.
- `to_doc(data, key, lod=None) -> dict`: neutral mesh. `key` is a text.
- `from_doc(data, doc, lod=None) -> (bytes, changes)`: starts from `data` and replaces the groups of `doc`. Groups missing from `doc` and those equal to the original (`meshdoc.same_geometry`) are not touched; if none changes it returns `data` as is and `changes == []`. `changes`: list of `{"group", "vertices": [before, after], "triangles": [before, after]}`.
- A group of `doc` whose `index` does not exist: `S4Error("ITEM_NOT_FOUND")`. What cannot be edited safely: `S4Error("UNSUPPORTED")`; never a doubtful result.
- `lod`: only for MODL with several MLODs inside; ignored in the others. It is the id given by `lods`, not a position; if it does not exist, `ITEM_NOT_FOUND`. By default, the first embedded one. If the LOD is external, `S4Error("UNSUPPORTED", ..., key=MLOD key)`.

## Blender API (`blender/__init__.py`)

- `export(exe, doc, path, timeout=300)`: creates the `.blend` at `path`.
- `import_(exe, path, timeout=300) -> (doc, warnings)`: reads a `.blend`; the document already comes validated.
- `fbx(exe, figure, images, path, timeout=300)`: FBX of a sim (contract: `knowledge-backend.md`, "Sim to FBX").
- `find()`: executable on the PATH or in the usual folders, or None.
- Errors: `TOOL_MISSING` if it cannot be run, `TOOL_FAILED` with the end of the output if it fails, `BAD_VALUE` if the scene is not usable (the script returns the message).

## RCOL

`<5I`: version 3, number of public blocks, 0, number of external, number of internal. Then the internal keys and the external ones, 16 bytes each (`<QII`: instance, type, group), and `(position, size)` u32 per internal block. Blocks aligned to 4 with zeros.

u32 reference: 0 null; high 4 bits: 0 public, 1 private (the number of public ones is added), 3 external; low 28 bits: index from 1.

Block types: VBUF `0x01D0E6FB`, IBUF `0x01D0E70F`, shadow VBUF `0x0229684B`, shadow IBUF `0x0229684F`, VRTF `0x01D0E723`, SKIN `0x01D0E76B`, MATD `0x01D0E75D`, MTST `0x02019972`, MLOD `0x01D10F34`; the type 0 one, without a tag, is the "swizzle info".

## MODL (0x300)

Tag, version, number of LODs, bounds 6f, number of extra bounds + 24 bytes each, fade type u32, distance f32, 2×u32. Then 20 bytes per LOD: ref to the MLOD (internal or external), flags u32, id u16, sun shadow u16, z min f32, z max f32. Mind the exact order: without extra bounds the header takes 56 bytes.

## MLOD (0x205; a few 0x206)

Tag, version, number of meshes. Per mesh: u32 length in bytes of what follows and

1. name hash, material ref (MATD or MTST), VRTF ref (null in shadows), VBUF ref, IBUF ref
2. u32: `flags << 8 | primitive type` (always 3, triangles)
3. `stream_offset` (bytes within the VBUF data), `start_vertex` (0), `start_index`, `min_vertex_index` (0), `vertex_count`, `primitive_count`
4. bounds 6f, SKIN ref, number of bones + hashes, scale ref (MATD with `posScale`)
5. number of states + 5×u32 each: hash, `start_index`, `min_vertex_index`, `vertex_count`, `primitive_count`
6. parent name u32, mirror normal 3f + offset f, unidentified u32
7. version ≥ 0x206 and flags & 0x4000: 6f per bone

Flags: 0x10 sun shadow, 0x8 floor shadow. 18 % of meshes have states.

## Vertices

**VBUF**: tag, version 0x101, 0, ref to the swizzle info; the data starts at byte 16.

**Swizzle info**: number of segments; per segment: vertex size, number of vertices, position in bytes and size/4 u32 commands: 1 = 32 bits, 2 = 2×16 bits. FLOAT2/3/4 → ones; UBYTE4 and UBYTE4N → 1; SHORT2 → 2; SHORT4 → 2, 2. One segment per mesh, contiguous and covering the whole VBUF. Buffers are not shared between MLODs.

**VRTF**: tag, version 2, vertex size, number of declarations, 0, and 4 bytes per declaration: usage, index, format, position. There are some 45 combinations: always obey the declaration.

- Usages: 0 position, 1 normal, 2 UV, 3 bones, 4 weights, 5 tangent, 6 color.
- Formats: 1 FLOAT2 (not seen in UVs), 2 FLOAT3, 4 UBYTE4, 6 SHORT2, 7 SHORT4, 8 UBYTE4N.

**SHORT4 position**: 3×i16 + u16 `w`; value = i16 / w. There is a single `w` per mesh. If `w` is 0 or 1, value = i16 × `posScale`. Normally w ≈ 1/posScale.

**UBYTE4N normal and tangent**: byte b → (b − 128) / 127, in x, y, z order. The fourth is 128 in the normal; in the tangent it is the sign, the opposite of `meshdoc.tangents`: 1 if it is +1, 255 if it is −1. **Weights and color**: b / 255; the weights add up to 255.

**SHORT2 UV**: i16 × scale. The scale comes from `uvScales` (4 floats) of the mesh's MATD: layer n uses [2n, 2n+1]; if they are 0 or do not exist, the first two; if there is none, 1/32767.

**Meshes without VRTF** (flag 0x10 also appears in meshes with VRTF, and there it does not mean shadow): flag 0x10 → 8 bytes, SHORT4 position only. Flag 0x8 → 16 bytes, position (w 511 if it is 0) + 4×i16, UV in the first two. Flags 0x1A00/0x1A40 → 32 bytes in floats: position 3, normal 3, UV 2. There are others of 36 and 44 bytes, which are not edited.

**IBUF**: tag, version 2, flags, 0, data. Flag 1: the indices are accumulated differences; flag 2: 32-bit (otherwise, i16). They are relative to the mesh, but the accumulation runs through the whole buffer, without restarting at each one. The indices of the base and of the states cover the IBUF without gaps.

## Materials and bones

**MATD** (0x103): tag, version, name hash, shader hash, size of the MTRL block (length − 28), 2×0; at byte 28 `MTRL`, 0, data length, number of entries, and per entry hash, type (1 float), count and position relative to the start of MTRL. The ones of interest are `fnv32("uvScales")` and `fnv32("posScale")`, 4 floats. Texture entries: `knowledge-backend.md`, "Objects".

**MTST** (0x300): tag, version, hash, 0, count, and per element 3×u32: MATD ref, state hash, variant hash. If `uvScales` changes, it changes in **all** its MATDs.

**SKIN** (1): tag, version, count, hashes, one inverse 4×3 matrix per bone. The vertices' bone indices point to the mesh's bone list.

## GEOM (0xC to 0xF)

RCOL with one block. Tag, version, position and size of the key list (the position is counted from byte 12), shader hash, (if not 0) u32 size + MTNF block, merge group, order, number of vertices, number of formats, formats `<IIB` (usage, type, bytes), interleaved vertices, u32 number of submeshes (1), u8 index size (2), u32 number of indices, u16 indices and the tail:

- UV stitches: count, and per entry u32 vertex, u32 n, n×2f
- seam stitches: count + 6 bytes each (u32 vertex, u16)
- slot rays: count + 66 bytes each
- bones: count + u32 hashes
- final u32, always 0 in 1500 samples; then, the key list

That is version 0xF, the only one in `ClientDeltaBuild0`. Other packages have older ones, and only the tail changes: 0xE has no final u32; 0xD neither, and its rays take 63 bytes; 0xC, in addition, has no seam stitches.

Usages: 1 position, 2 normal, 3 UV, 4 bones, 5 weights, 6 tangent, 7 color, 10 vertex identifier (may repeat). Position, normal and tangent are 3 floats (tangent without sign); UV, 2 floats; bones, weights and color, 4 bytes. The weights add up to 255, from highest to lowest.

Each UV stitch lists (|u|, v) of the **second** UV layer of the vertices at its position. The game does not store how it picks the vertices or the repetitions, so they cannot be reconstructed.

The tail points to vertices, so changing the number of vertices or the triangles is only allowed if there are no stitches or rays: 210 of the 19710 GEOMs in `ClientDeltaBuild0` (1 %); in a sample of all the game's packages, 39 of 1881, and in the user's mods, 5 of 215 (2 %). With the same count and the same triangles, the tail is kept and the UV stitches are updated if the UVs change.

## Writing rules (objects)

- Vertices and indices are replaced in their span; `stream_offset` and `start_index` are corrected for **all** meshes of **all** MLODs of the RCOL that use that buffer, as is the swizzle info. If another mesh shares the span, `UNSUPPORTED`.
- Mesh bounds: those of the new vertices. In MODL, expand its own if they do not contain it.
- If the UVs fit in the current scale, it is not changed. If not, new scale = max |uv| / 32767 in all the MATDs of the material, and the UVs of the other meshes that use it are re-encoded. External material: `UNSUPPORTED`.
- Positions: the same, with `posScale` and `w = floor(1 / posScale)`.
- Bones: only those the mesh already has; at most 4 per vertex (the largest remain), sum 255. No vertex with weight: all to the first bone. Only some without weight: `BAD_VALUE` with the number.
- A UV layer is missing: copy of the first. A color layer is missing: the most repeated value of the original. The normal is missing and needed: `BAD_VALUE`.
- Tangents: recalculated (`meshdoc.tangents`).
- More than 65535 vertices: `BAD_VALUE`.
- States: `vertex_count` also counts their vertices, and all meshes with states (18 %) share them with the base. With the same vertices and triangles it is overwritten in place, without touching IBUF or states; if the topology changes, `UNSUPPORTED`.
- Editing a loose MLOD does not update the bounds of the MODL that cites it.

## Blender script rules

- Conversion: the game's (x, y, z) → (x, −z, y) in Blender; V → 1 − V. It does not change the winding of the faces.
- One object per group, with `s4aimod_index` as a custom property; `key`, `kind`, `lod` and `state` on the scene. On import, mesh objects without `s4aimod_index` give a warning and are ignored; two with the same one are `BAD_VALUE`.
- On export, vertices with equal position and weights are merged, so editing can be done without cuts at the seams; UVs, color and normals are per corner. A triangle that would end up degenerate or repeated keeps its own vertices.
- Each corner stores its original vertex in the integer attribute `s4_vertex` (stored + 1, so that 0 means "new"). On import, corners of the same original vertex with nearly equal values become a single vertex again, and the output goes in the original order with the new ones at the end. So moving vertices changes neither their number nor their order.
- On import, modifiers and object transforms are applied and it is triangulated. With negative scale the winding of the faces is flipped.
- Vertex groups: one per bone, named `0x%08X`. A group with another name gives a warning and is ignored.
- An original vertex is only split if the normals of its corners differ by more than 0.5 per component: a new hard edge of less than about 29° is averaged.
- Modifiers are applied with their viewport settings. Maximum 8 UV layers.
- Each corner also stores the original normal (`s4_normal`) and the one Blender gave on export (`s4_baked`): if it has not changed, the original is returned.
- Compatible with Blender 3.3 to 4.1: per-corner normals changed API in 4.1.
- Blender is run with `--factory-startup --disable-autoexec`: a third-party `.blend` cannot execute code.

## FBX of a sim (`blender/scripts/figure.py`)

- Same coordinate and UV conversion as in `scene.py`.
- **Bones:** the axis of a game bone is its X, and in Blender it is the Y: Blender Y = game X, Z = game Z orthogonalized, X = Y × Z. Bone scale is removed.
- Length: up to the child that best follows the axis; with no aligned child, 0.02. Never less than 0.002: Blender deletes zero-length ones.
- **Scale:** in meters and with `apply_scale_options="FBX_SCALE_ALL"`, so that no object comes out with scale 100. No leaf bones or animation.
- **Embedded textures** (`path_mode="COPY"`, `embed_textures`). `export_fbx_bin._gen_vid_path` is replaced: the original writes the full temporary path into the FBX, with the Windows user.
- **Color:** flat colors come in sRGB and `Base Color` is linear: they are converted.
- **Maps:** `normal` goes through a Normal Map node; normal, shine and roughness are read as data (`Non-Color`). The names of `Specular` and `Emission` change in 4.0. The FBX importer adds the Normal Map node even without an image.
- Faces that repeat a vertex are discarded. The tests with real Blender (`tests/test_blender_figure.py`) pass on 3.3, 4.0 and 4.1.

## Verified (2026-12-26)

- Codecs: reading and rewriting gives the same bytes on 2987 MODL/MLOD and on the 19710 GEOMs of `ClientDeltaBuild0`.
- With Blender 4.1: 30 object meshes and 30 CAS meshes exported to `.blend` and imported untouched give the same bytes; moving their vertices, what was asked is read back.
- Tests with Blender 3.3, 4.0 and 4.1.
- **Not verified in the game**: no imported mesh has been seen in it yet.
