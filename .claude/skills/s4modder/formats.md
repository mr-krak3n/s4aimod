# Format data

- Audio: SNR (header) = `01A527DB`, SNS (data) = `01EEF63A`.
- **EALayer3 v1** (codec 5): the granules of an MPEG-1 MP3, each with its own header and no bit reservoir. A granule marked `0xEE` is followed by uncompressed samples (16-bit PCM, big endian, **one channel after the other**, not interleaved): in the game's audio they are the exact first 47 samples, which the decoder cannot produce correctly. Sample 0 is number 1105 of the decoded output. `audio import` writes:
  - **In-memory SNR:** a single block, without uncompressed samples and with two granules of silence at the end (35 bytes in stereo). Confirmed in the game on 2026-12-26.
  - **In-memory SNR with loop (type `1`, read only):** 12-byte header; the third integer is the sample where it repeats. If it is not 0, there are two blocks: intro and loop.
  - **Streaming SNS:** imitates the game's audio. The first block declares 47 samples and carries the `0xEE` in the **second** granule of each track; the others declare 1152 or a multiple; the last one (`0x80`) gathers several frames, with at least one spare empty one, and is padded to a multiple of 64 bytes. Seen in 12 audio files from EP06 (one opens with empty frames and 2351 samples). The 47 samples are zero, as `ealayer3` set them. The game crashed with `ealayer3` output as is and not with this structure, confirmed in the game on 2026-12-26. It is not known which of the differences caused the crash.
  - **SNR header of an SNS:** another resource with the same group and instance. It is 8 bytes: `0x05` (codec), channels − 1 (6 bits), sample rate (18 bits), type (3 bits: `2` streaming, `3` looping streaming) and total samples (29 bits), equal to the sum of the SNS blocks. With a loop it has 8 more bytes: the sample and the byte of the SNS where it repeats (zero, from the beginning; the SNS is the same as without a loop). If there is an intro, the SNS is two complete sections one after the other, each with its initial 47-sample block and its final `0x80` block, and the 8 bytes point to the second (the 49 looping ones in the game satisfy this). Checked against the game's 1058 pairs (2026-12-26); 3 of them have type `1` and audio inside the SNR itself. `audio import --type effects` generates it, with `--loop` looping from the beginning; on two looping audio files it gives, byte for byte, the same one that already worked in the game.
  - **Trailing silence in loops:** MP3 pads the end (about 1400 samples, 30 ms). `--loop` subtracts it from the total of the last block using the duration in the MP3's LAME tag.
  - **Digital silence:** it is preserved. Confirmed in the game (2026-12-26): audio rebuilt this way, without added inaudible noise, sounds fine.
  - **`ealayer3` 0.7.0 as a reference:** at 32 kHz it shifts the sound 1152 samples earlier when exporting and does not apply the initial 47; there the differences with `audio export` are its error.
- The same resource can be in several game packages: the one whose path contains "delta" wins.
- The game's combined tuning: `62E94D38`. `03E9D964` is `pie_menu_category`, not combined.
  - It is usually binary SimData, but in the base packages of `Data`, `FP01` and `GP01` it is text XML, and in the `EP01` one the schema pointers are shifted (as if each header carried its fields after it).
  - The Delta packages bring the resource with the same key and, by load priority (`Resource.cfg`), replace the base one entirely: an instance that exists only in the base one is probably no longer used.
- **Saves (`.save`):** DBPF. A `0000000D` resource is `EA.Sims4.Persistence.SaveGameData` (protobuf, proto2) and each `00000006` is the `ZoneObjectData` of a lot (instance = `zone_id`); `0000000F`, `00000010` and `00000014` are JPEG thumbnails.
  - The schemas are in `Game/Bin/Python/generated.zip`: each `*_pb2.pyc` carries its serialized `FileDescriptorProto` as a `str` constant (latin-1). `PersistableData` uses extensions (`extend`), all with the same name.
  - Checked with 5 saves from versions 1.99 to 1.130 (2026-12-26): all lots are read (up to 420, with 95,205 objects) and no sim points to a nonexistent household. `timestamp` and `last_zone` appear in none.
  - Where a sim is mentioned (seen with 81 newborns, 2026-12-30): `sims`; `households.sims.ids`; in `save_slot.gameplay_data`, `family_tree_service` (its node and others' edges), `relationship_service.relationships` and sometimes `drama_schedule_service.drama_nodes.custom_data` (ID in 8 bytes, e.g. job offers with the sim as client). An instantiated newborn is also an object on its lot with `object_id` = `sim_id` (the crib). The CLI does not write saves; after deleting them with `protobuf.Editor` and `dbpf.Package` no reference remained, **not yet tested in the game** (the `SaveGameData`, which came in RefPack, is written out in zlib).
- The game runs Python 3.7: `.pyc` files must be compiled with that version.

## Reading a save

Requires `game_folder` (the formats are read from the installed game) and `mods_folder`, which is used to find the `saves` folder. Saves are never modified. The EA account email and name are not shown.

```
s4aimod-cli save list
s4aimod-cli save sims Slot_00000002 --household Ortega
```

| Command | What it gives |
|---|---|
| `save list` | Saves, most recent first. `--folder` for another folder |
| `save info` | Name, game version, active household and totals |
| `save sims`, `households`, `zones`, `neighborhoods` | Listings. Filtered with `--name`, `--household` (sims and lots) and `--player` (households) |
| `save objects <save> <lot>` | Objects on a lot, by ID or exact name; `inside` gives the container if it is in an inventory |
| `save get <save> --sim <id>` | All the data of one element (`--sim`, `--household`, `--zone` or `--neighborhood`). `--path` drills into a field and `--depth` expands more levels |

`--names` (in `save objects` and `save get`) puts next to each known ID of an object, trait, skill and the like its name from the index (`{"id", "name"}`; `name` is null if the index does not have it, e.g. from a mod that is no longer installed). It needs `index build`.

Limits: without `--names` objects and traits appear by ID, not by name; sim and household inventories are not interpreted, they can only be seen raw with `save get`.
