# Sims: Tray and appearance

Read on 2026-12-27 in 31 Tray households (65 sims) and one save (674 sims with faces). **Writing:** verified in the game (2026-12-27) that a household created with `tray copy` shows up in the library, can be placed and the sim is the same as the original.
- **Observed ranges (66 sims):** face and body sliders 0 to 1; `physique` 9 numbers from 0 to 1 with 3 decimals and a trailing comma; `voice_pitch` −0.82 to 1.12. In the 542 outfits, parts, `body_types` and `part_shifts` go in step and no `body_type` repeats.
- **Genetics (`genetic_data`):** repeats face, physique and voice. The physique always matches the sim's; the face, in 14 of 66.
- **Outfit category:** 0 to 12: daily, formal, athletic, sleep, party, bathing, career, situation, special, swimwear, hot weather, cold weather, batuu. There can be several of the same one.
- **Sim name:** it is also in the card (`metadata.hh_metadata.sim_data`), and `first_name_key`/`last_name_key` must be 0 for the text to be used.

- **`.householdbinary`:** `<II` (version 1, size), `EA.Sims4.Network.FamilyData` in protobuf and 5 final bytes `01 00000000` (31 of 31). Its sims are `EA.Sims4.Persistence.SimData`, the same message as in saves.
- **`.trayitem`:** `<II` (0, size) and `EA.Sims4.Network.TrayMetadata`, with nothing after it (40 of 40). It repeats the sims' name, age and gender. Type 1 = household, 2 = lot (deduced from the number of files).
- **`.hhi` (household, two: group `…02` of 300×200 and `…03` of 591×394), `.sgi` (sim, 640×640) and `.bpi` (lot):** 24-byte header (`u32` size, the rest constant) and a JPEG XORed with the repeated key `41 25 E6 CD 47 BA B2 1A` (182 of 182).
  - Writing your own (round trip verified; in the game, untested): the header of an existing one with the size changed. Transparency goes inside the JPEG, after the JFIF block: APP0 segment `ffe0`, length, `ALFA`, big-endian `u32` and a grayscale PNG of that size (all under 64 KiB).
- **File names:** `0xGROUP!0xID.ext`, in lowercase. `.householdbinary` group 0, `.trayitem` 1 (household) or 2 (lot), `.sgi` `0x13` and with the **sim's** ID. The group of the `.hhi` files does not come from the ID or the name (different households share it); origin unknown.
- **Household and sim ID (64 bits):** 16 own bits, 32 of date in seconds (`item_timestamp` − 63536414906; `item_timestamp` counts from year 1) and 16 of counter.
- **Face and body:** `SimData.facial_attr` is a `BlobSimFacialCustomizationData`: `sculpts` (keys) and `face_modifiers` / `body_modifiers` (key and amount from 0 to 1). `physique` is a text of comma-separated numbers. Skin is `skin_tone` plus `skin_tone_val_shift`.
- **The keys are instances of game resources:** the 395 face and 92 body modifiers used are `sim_modifier`; 307 of 308 sculpts, `sculpt`; 119 of 120 skins, `skintone`; 11375 of 11411 parts, `cas_part`. What is missing may come from mods.
- **Game editor thumbnails:** resource `0x3C1AF1F2` (in the `thumbnails.package` files), with the instance of the `cas_part`; JPEG with the same `ALFA` block. Groups 1 and `0x101` of 100×100, 2 and `0x102` of 104×148; `0x1__` is the male one. There are no skin tone thumbnails. Mod parts may not include them.
- **Nude parts:** `y[fm]Top_Nude`, `y[fm]Bottom_Nude` and `y[fm]Shoes_Nude` (without the "shown in the editor" flag).
- A teen or older human sim usually has 70 face modifiers (85 at most) and 5 or 6 sculpts.

### Sliders and sim reconstruction

Method taken from a third-party **GPL-3.0** project (**do not copy its code**; only the format here) and checked against the game on 2026-12-27.

- **Name:** the modifier's key is the `fnv64` of its name (`yfheadJaw_Narrow`). The names are in the `Client_CASModifierTuning_*` and similar tunings (module `casmodifiertuning`; inside the *combined tuning*, not as a loose resource). They give 281 of the 354 keys used by Tray sims; changing the prefix (`yf`, `ym`, `cu`, `pu`, `iu`...) yields 317. The rest are not in the tuning: `sliders._EXTRA` has those found by trying words and confirmed by the key (`Nose_TipWide`, `Chest_In`, `Modifier_Chin_Round`...). About 20 human editor keys remain unnamed; they are recognized by their region and their opposite.
- **Editor drag points (`cas_hotspot`, `0x8B18FF6E`, version 15; 503 of 503 read, loose in the packages):** they say which sliders the editor offers and which is the opposite of each. `u32` version, age and gender, species, form (0 normal, 32 werewolf); bytes: level (0 basic, 1 detail, 2 whole), color on the map, cursor, region; 20 bytes not fully interpreted (a texture); byte 40 = number of entries. 42-byte entry `<BBff4Q`: view (7 front, 0x18 profile, 0x20 back), flag, horizontal and vertical sensitivity, and the left, right, up and down modifiers (0 = none). The 1018 keys have a `sim_modifier`.
- **Coverage:** the editor offers 274 of the 296 keys of the human sims in the Tray (95 % of uses).
- **Species:** 1 human, 2 dog, 3 cat, 4 small dog, 5 fox, 6 horse (by the prefix of their sliders: `ad`, `ac`, `al`, `ax`, `ah`/`ch`).
- **What the tuning gives by age and occult:** `Scale` (multiplies the amount; 0 cancels it), `LimitDirectManip` and `LimitRandomize` (despite the name, limits when dragging and when randomizing). In the Tray, 1141 of 1153 amounts respect `LimitDirectManip`; the other 12 exceed it, so the game accepts more. A tuning can be for one sex only (`Genders`) and completes or changes the one for both. The teen and elder fairy ones say `HUMAN`: tell them apart by name. Weight = amount × `Scale`. `Offset` and `MinValue`: not interpreted; `Offset` is not the starting amount (it only matches in 83 of 573 cases).
- **`sim_modifier` (`SMOD`, version 144; 1756 of 1756 read):** RCOL container with the keys; the BGEO, if any, is the only *delayload*. Then: version, age and gender, region, subregion, link tag (5 `u32`); keys of `BOND`, shape `DMAP` and normals `DMAP` (ITG); number of bones and pairs (hash, multiplier). The link tag is the RCOL reference to the BGEO.
- **Regions:** 0 eyes, 1 nose, 2 mouth, 3 cheeks, 4 chin, 5 jaw, 6 forehead, 8 eyebrows, 9 ears, 10 head, 12 whole face, 14 chest, 15 upper chest, 16 neck, 17 shoulders, 18 arm, 19 forearm, 20 hands, 21 waist, 22 hips, 23 belly, 24 buttocks, 25 thighs, 26 lower leg, 27 feet, 28 body; in animals, 29 and 30 front and rear halves, 31 tail, 33 and 34 front and hind legs. Up to 12 the sim stores them in `face_modifiers`; from 14 on, in `body_modifiers` (no exceptions in the Tray).
- **Three mechanisms**, combinable. Distribution of the 4861 uses in the Tray: BGEO only 48 %, BGEO + BOND 33 %, DMAP only 14 %, BOND only 3 %, BOND + DMAP 1 %.
  - **BGEO** (version 0x600; 1851 of 1851 read): per-vertex displacements, linked by the mesh's vertex ID. Per LOD: base ID, number of vertices and of vectors. Map of `i16` (bit 0 position, bit 1 normal, rest = accumulated jump of the index, which **carries on from one LOD to the next**: 1851 of 1851, but it is **relative to the vectors of its LOD**: those of the previous LODs must be added, 5478 of 5478 levels. Otherwise, spikes appear on the mouth mesh with some sculpts) and vectors of 3 `u16` (signed `^0x8000`, divided by 8000 = meters).
  - **BOND** (`0x0355E0A6`, RCOL): `u32` 1, `u32` count; per bone `<I10f`: hash, displacement, scale increment and rotation (quaternion minus identity). It moves, rotates and scales bones; it has to be applied with the skeleton (`rig`) and the weights. **The scale is inherited by child bones:** `yfheadEyes_Small` only scales the `EyeScale` bones, and only that way does the eyeball shrink. Without it, mixed sliders come out wrong: the BGEO is only the touch-up (in `yfheadMouth_Wide` and `yfheadMouth_Down` the BGEO goes in the opposite direction to the name).
  - **DMAP** (body and physique): displacement map read with the second UV layer; it is subtracted and weighted by the vertex color.
- **Order of application:** BGEO per part → physique and body DMAP → BOND, one by one, updating the skeleton.
- **Skeleton (`rig`, `0x8EAF13DE`, instance `fnv64` of the name):** `<3I` (3, 1, number of bones); per bone `<10f` (position, xyzw quaternion, scale), name with `u32` length, `i32` mirror, `i32` parent, `u32` name hash (`fnv32`), `u32` flags; 136 final bytes. `auRig` (teen or older), `cuRig`, `puRig`, `iuRig`, `buRig`; animals `adRig`, `acRig`, `alRig`, `axRig`, `ahRig` and, for young ones, `cdRig` (both dogs), `ccRig`, `chRig`. Each bone carries the text of its name (`b__ROOT__`, `b__Spine0__`…). `auRig` has 165, `adRig` 178 and `ahRig` 195, with no scales at rest.
- **Sculpt (`sculpt`, `0x9D1AB874`, version 176, RCOL):** 5 `u32` like the `sim_modifier`, 3 texture ITGs, a single byte, two `DMAP` ITGs and one `BOND`. 817 carry a BGEO; about 10 do not. Applied with weight 1.
  - **Not all of them fit the same head:** of the 310 with a BGEO in the adult face catalog, 152 declare 1650 vertices in the first level and not 2458. On the usual head they leave asymmetric lumps, and none of the 32 real sims looked at uses them. It is unknown which head they are for.
- **What gets drawn:** the `body_type` 3 part of the first outfit; in animals the ears are another part (`body_type` 60). In humans, BGEO and BOND cover ~98 % of facial traits; in cats and dogs almost all of them also have a `DMAP`.
- **Base head:** `cas_part` `yfHead` (`1B41`), mesh of 1533 vertices in the most detailed LOD (IDs 0 to 1492). BGEO applied and measured: `NostrilNarrow`, `Jaw_Narrow`, `Chin_Up` and `Brows_Up` move what their names say (3 to 7 mm at most).
- **`DMAP` (`0xDB43E069`; 1314 of 1314 read: 1288 v7, 18 v9, 8 v5), worked out from the game files:**
  - Header: `u32` version, width, height, age and sex; if version > 5, `u32` species; `u8` build (0 Heavy, 1 Fit, 2 Lean, 3 Bony, 4 Pregnant, 9 = slider, 100/101 = average), `u8` normals; in v9, 3 more bytes (the first, bytes per point: 3 or 4); `u32`×4 box (minimum and maximum x, minimum and maximum y); `u8` layers (0 body and skirt, 1 skirt, 2 body); if version > 5, minimum and range (2 floats) per layer; in v5 they are −0.2 and 0.4 (normals: −0.75 and 1.5). At the end, `u32` size of the rows and one row per y.
  - Row: `u16` size, `u8` compression (0 raw, 1 RLE, 2 empty), `u8` layers. RLE: `u8` m, 4m bytes of shortcuts that can be skipped and runs of `u8` times + point.
  - 3-byte point: 128, 128, 128 = still; otherwise, minimum + range × b/255. 4-byte point: 11, 11 and 10 bits; (1024, 1024, 512) = still.
  - Sampling: x = |u|·(width/2 − 1), y = v·(height − 1), with the second UV layer; the value **is subtracted** and its x is inverted if u < 0. Skirt weight = first byte of the vertex color / 63.
  - The two sides of a seam read different points: vertices in the same place have to be made equal, also between meshes, or cracks open up (they showed on cats and dogs).
- **Physique (`physique`):** five weights, in the order Heavy, Fit, Lean, Bony, Pregnant, over the map `fnv64("<prefix>body_<build>_Shape")` (`yf`, `ym`, `ef`, `em`, `cu`, `pu`, `iu`, `ad`…). The game does not have them all (the infant has no Bony or Fit). The Lean ones for dog, cat, small dog and fox have another name, not found; their keys are in `preview._LEAN`.

### Relief, shine and light maps

Measured on 1352 parts used by the sims of one save (2026-12-27): 894 with `normal_map`, 1126 with `specular_map` and 14 with `emission`; none with `sheen_map` or `color_shift_mask`.

- **Normals** (`0x00B2D882`, DST5): X in alpha and Y in green, neutral 132, Y up (OpenGL). Red and blue are not used. The signs were checked with buttons and seams, under side lighting.
- **Pieces:** the normal map may be smaller than the color texture; it goes at 1:1 scale and outside it is neutral. In humans (1024×2048): 1024×1024 → (0, 1024), except hair, hat and beard → (0, 0); 1024×512 → (0, 1536); 512×256 → (512, 256). In animals (2048×1024): 512 wide → (1536, 0).
- **Shine** (`0xBA856C78`, RLES; 512×1024 in humans): covers the whole texture, stretched. G, reflection strength; R, its blur; A, shine strength; B, its falloff. The meaning comes from community forums and is for objects; in CAS it matches what was measured, but **it is not confirmed**. The conversion to shine and roughness in `paint.py` is our own approximation.
- **Emission** (`0x00B2D882`): color over black; alpha is ignored. 1024×1024 is placed like the normals.

### Sim skin, hair and textures

Worked out from the game files and by comparing 13 sims with their Tray thumbnails (2026-12-27).

- **A single texture for everything painted:** skin, eyes, eyebrows, makeup, stubble and details share the head's UVs; 1024×2048 in humans, 2048×1024 in animals.
- **Order:** tone (or base color) → coat → sculpt relief → tone eyelashes → parts by `sort_layer`; for each part, `shadow` (multiplies) and then `diffuse`.
- **The part's `composition_method`:** 0 and 1 normal; 2 multiply (blush, stubble); 3 *overlay* (skin details, scars, animal head and ears); 4 lips and matte eyeshadow.
- **Human heads:** their `diffuse` exists as LRLE (transparent) and as RLE2 (with an old skin). The **LRLE** one is what counts: the skin comes from the tone.
- **Tone (`skintone`, `0x0354796A`, version 12; 181 of 181):** `u32` version, `u8` number of states and per state `<QQ3f` (LRLE texture, mask, 1.0 and two makeup opacities); `u32` number of layers and `<IQ` per layer (age and sex flags, texture: eyelashes); `<HHI` hue, saturation and opacity of a second pass (barely noticeable; not applied); `u32` 6-byte tags; `u8` BGRA swatches; `f32` order; `u64` tuning; `u16` panel; `3f` minimum, maximum and step of `skin_tone_shift` (−0.05 to 0.05, in steps of 0.005).
- **Relief:** the sculpt's first ITG (byte 20) is a gray texture. They are all blended together, the region 3 one (whole face) first, and the result is applied **only once** as *overlay*. Applying them one by one leaves the skin white. Where there is no relief, a gray chosen by eye is used: 190 in humans, 140 in animals.
- **Coat:** `SimData.pelt_layers.layers` = `{layer_id, color ARGB}`, in order. `layer_id` is a `0x26AF8338` resource (version 8; 519 in the game) with the texture instance at byte 30. The texture is a single-channel mask that is tinted with the color.
- **Single-channel RLE2 (`L8  RLE2`; 514 of 514):** `<4H` like the others; per mip `<2i` (commands, data); `u16` command = count × 4 + operation: 0 zeros, 1 16-byte block (4×4, by rows), 2 all 255.
- **Old LRLE (version `00000000`; 41 of 109 used):** header like V002 but without a palette. Each command carries the operation in the low 2 bits: 0 transparent, 1 BGRA literals (count in 6 bits), 2 repetition of one pixel, 3 B, G, R and A planes one after another and compressed separately (bit 0 literal, bit 1 repeat a byte, otherwise zeros; runs may cross from one plane to another). Counts are *varint*, with 5 bits in the first byte (6 in the plane literals).
- **Hair, hats, glasses and beards with volume:** own mesh, RLE2 `diffuse` with transparency. All their vertices have ID 0: BGEOs do not move them.
- **Which parts are seen:** `exclude_part_flags` is a bit mask of the `body_type`s that the part hides (a helmet removes hair and earrings). Separately, the **region map** (`0xAC16FBEC`, RCOL): `<2I` version 1 and count; entry `<IfBI` (region, layer, replace, number of keys) and their ITGs. Meshes are placed from higher to lower layer if their region is free; region 0 is always seen.

## Commands

- `tray list`; `tray copy ID --name NAME` copies a household. They never modify the existing ones.
- `sim get HOUSEHOLD`: appearance of a library sim as JSON. `sim create HOUSEHOLD --doc @changes.json --name NAME`: new sim with changes; the original is not touched. Households and sims created with `tray copy` and `sim create` are tested in the game.
- `sim sliders --region nose`: what can be changed, with its opposite and its limits.
- `sim preview HOUSEHOLD --out face.png [--doc @changes.json]`: draws the head without opening the game, with its skin, hair and accessories; `--view body`, the whole sim dressed; with `--doc`, before and after.
- `get`, `preview` and `export` also read from a save: `--save SAVE --sim ID` instead of `HOUSEHOLD` (the ID comes from `save sims`).

### Export a sim to FBX

`sim export` outputs a whole sim, with skeleton, weights and textures inside the FBX. It requires the game, the index and Blender. The save is only read.

```
s4aimod-cli sim preview --save Slot_00000002 --sim <id> --outfit formal --view body --out sim.png
s4aimod-cli sim export --save Slot_00000002 --sim <id> --outfit formal --out sim.fbx
```

- With a library sim, give the household ID (`tray list`) instead of `--save`; `--sim` is only needed if it has several sims.
- `--outfit`: `daily`, `formal`, `athletic`, `sleep`, `party`, `bathing`, `career`, `situation`, `special`, `swimwear`, `hot_weather`, `cold_weather` or `batuu`, with `:2`, `:3`… if there are several. Without it, the first outfit; if the sim does not have it, the error lists the ones there are.
- Textures, if the clothing or accessory has them: color (`skin.png`, `hair.png`…), `…_normal.png` (OpenGL relief, Y up), `…_specular.png` and `…_roughness.png` (approximate: the game uses a different material system) and `…_emission.png`.
- It comes out in the rest pose and with the game's bone names. Untested in Unity and Unreal; Unreal uses relief in DirectX, so there the green channel has to be inverted.
