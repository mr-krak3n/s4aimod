# Technical debt and TODOs

TODOs, things that work but could be improved, or decisions made with a known trade-off. These are not bugs: they are features or improvements identified during development.

---

## Verified with the game installed (2026-12-26)

- `index search` and `override` of an interaction from the combined tuning (`266E`): the package comes out valid. Combined tuning: all 277 resources are read (541570 instances).
- 150 RLES images converted to PNG and 300 refpack resources decompressed, without errors (random samples).

## Unverified

- That the game accepts an `override` taken from the combined tuning: the key's group is an assumption.
- That the game displays correctly a mesh imported with `mesh import`.

## Mod interactions with animation

Deduced from the game code and confirmed in the game (2026-12-28):

- The constraints that come from the animation (posture and spot, `_auto_constraints`) are not computed at load time for a mod resource: `TunableAnimationReference` returns early because `caches.USE_ACC_AND_BCC` is on, and `InteractionInstanceManager._use_animation_constraint_cache` takes them from a game cache keyed by class name.
- A custom interaction whose animation requires an object posture (sleeping in it, sitting…) does nothing, with no `lastException`. It is fixed from a script, by copying after that method `_auto_constraints` and `_auto_constraint_is_canonical` from a game interaction with the same animation. Those that only need to get close work with `_constraints`.

## Timing of `basic_extras`

Read in the game code (`XevtTriggeredElement`): without `timing`, a `basic_extras` (loot included) runs **at the end** (`at_end`). In an interaction that does not end by itself it never runs, and `package validate` does not detect it: set `at_beginning` or `on_xevt`.

## Wrappers around game functions

Seen in `lastException` from real saves: a wrapper cannot assume the type of what it receives. The game calls `TraitTracker._remove_trait` with `None` on load (occults without their own trait for the current form), and there are statistics whose owner is the lot, with no `id`. A failure there prevents the Sim from loading: use `getattr(x, 'guid64', None)` and `getattr(owner, 'id', None)`.

## Relationship bit IDs

The ID of a custom `RelationshipBit` must be **32-bit** (less than 2^32). The game records every bit that gets set in the account statistics, in `EventData_RelationshipData.relationship_id`, which is `uint32` in the protobuf (`protocolbuffers/SimObjectAttributes_pb2`); with a larger ID, once it has been set one time **the game can no longer be saved** (`ValueError: Value out of range`, seen in `lastException`, 2026-12-30). `tuning create` generates 64-bit IDs and `package validate` does not check it.

## Known limits

- `mesh import` cannot add or remove vertices or triangles in almost any CAS mesh (98-99 %: stitches and rays that point to vertices) or in object meshes with states (18 %); it can move them and change UVs, normals, colors and weights. The other objects accept a completely different model. In CAS the limit belongs to the tool, not the game; idea for removing it in `knowledge-memory.md`. It also does not change scales of external materials.
- `audio import --loop` only repeats from the beginning; it does not generate loops with an intro (format in `.claude/skills/s4modder/formats.md`). On every pass there are 47 zero samples (1 ms), the ones our code puts at the start imitating `ealayer3` (the game's audio has the exact sound there; doing that requires decoding the MP3); a loop that works in the game has them too.
- `unpyc3` fails on some EA modules (3 of 107 in the sample, because of `SETUP_ANNOTATIONS`).
- LRLE (both versions), single-channel RLE2 (`L8`) and CAS thumbnails (`cas_part_thumbnail`) can be read but not imported; `image import` supports DST, RLE2, RLES, DDS and PNG. RLES writing reproduces 4 game images (EP07) byte for byte if their coverage is kept; it is not tested in the game.
- `types.simdata_group` fails with `relationship_bit` (it gives `0004DF19`; the game uses `004DFB84`): `project build`, `simdata clone` and `package validate` carry this over. Also check the other `_TUNING_EXTRA` types. `i="relbit"`, which is how the game writes it, is not accepted either.
- `project build` looks for duplicates by walking the list for every resource (quadratic): it would only be noticeable with thousands of resources.
- SimData exported from a cloned resource keeps the original's name and values: the JSON has to be fixed by hand (`name` and fields such as `_icon` or `_display_name`).

## `tuning show --xml` output is cut

`tuning show --xml` stops at about 400 lines by default; use `--limit 0` to get the whole resource.
