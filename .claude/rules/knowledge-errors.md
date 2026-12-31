---
paths:
  - "s4aimod-cli/**"
  - "tests/**"
---

# Recorded errors

File for recording mistakes made during development, with enough context to keep them from recurring.

Format of each entry:
- **What happened:** brief description of the error
- **Why it happened:** root cause
- **How to avoid it:** rule or pattern to follow in the future

---

### Quadratic LRLE decoder
- **What happened:** decoding large images took forever.
- **Why it happened:** the buffer was sliced (`data = data[n:]`) at every step, copying it whole.
- **How to avoid it:** in codecs, advance with an index; do not slice the buffer inside a loop.

### Mislabeled resource type
- **What happened:** `03E9D964` was listed as combined tuning and it is `pie_menu_category`.
- **Why it happened:** the identifier was noted down without checking it.
- **How to avoid it:** tuning types are `fnv32(name)`; verify it before adding one to `types.py`.

### ealayer3 output used as is
- **What happened:** the game crashed with a mod's new songs.
- **Why it happened:** `ealayer3` leaves an initial uncompressed block (`0xEE`) that working audio does not have, and it was accepted because it decoded fine.
- **How to avoid it:** that a file decodes does not prove it works in the game; compare its structure with that of one that already works **in the same way** (in-memory SNR or streaming SNS): what is valid for one is not valid for the other.

### Download contents taken for granted
- **What happened:** `tools install` failed with `ealayer3` because the ModTheSims zip does not include `libmpg123.dll`.
- **Why it happened:** its contents were inferred from a local folder assembled from files from several places, and the tests simulated that same assumption.
- **How to avoid it:** list the actual contents of a download before hardcoding it in the code and the tests.

### Stereo PCM assumed to be interleaved
- **What happened:** when exporting to WAV, the first 47 samples of stereo audio came out mixed between channels.
- **Why it happened:** the usual order (left, right, left…) was taken for granted; EALayer3 stores one whole channel after the other.
- **How to avoid it:** check a format's order and edges with real stereo audio, not only with mono or silence.

### Object SimData: infinite recursion on write
- **What happened:** `object clone --own-tuning` crashed Python with any real object, although its tests passed.
- **Why it happened:** the codec had only been tested with a synthetic SimData without `Object` fields, which in the game do not declare their schema.
- **How to avoid it:** test a codec's round trip with a broad sample of real resources of each type a command is going to use, in addition to synthetic ones.

### BGEO index read as global
- **What happened:** `sim preview` faces came out with spikes on the mouth with some sculpts, although all 1851 files were read without errors.
- **Why it happened:** the index is relative to the vectors of its level of detail, and read as global it also falls inside the list; the synthetic test repeated the same assumption.
- **How to avoid it:** an index staying in range does not prove it points to the right place; also check that the values read are plausible (here, 2 m displacements on a head) and that the counts of each level add up.

### Sculpts for another head accepted as good
- **What happened:** most of the generated sims had crooked lumps on their faces, and several batches went by without anyone noticing.
- **Why it happened:** 152 of 310 sculpts carry a BGEO for another mesh (first level of 1650 vertices, not 2458) and apply without raising any error.
- **How to avoid it:** before applying a BGEO, check that its first level has the size of those used by real sims with that head, and look at a sample of what was generated before using it.

### Memory exhausted by too many processes
- **What happened:** drawing many sim parts with 18 processes left the user's PC with RAM at 100 %.
- **Why it happened:** `preview.Loader` keeps every texture it reads, and nobody measured how much a process grew before launching many.
- **How to avoid it:** before splitting up a long job, measure a process's memory after many tasks, not just after the first, and empty the cache between them.

### Data numbered according to a folder that changes
- **What happened:** a data preparation script could no longer be repeated: what it read no longer matched what had been saved.
- **Why it happened:** the items were numbered by their order in the Tray, which changes when households are saved or deleted.
- **How to avoid it:** store next to the data the identifier of what was read, not its position in a user folder.

### Perfect score from an invalid computation
- **What happened:** an accuracy test gave 16 of 16 and it was false: the real score was 1 to 4.
- **Why it happened:** an empty image caused a division by zero, and the rank was counted with `>`, which with NaN is always false (rank 0, a hit).
- **How to avoid it:** in accuracy measurements, check that all scores are finite and distrust a perfect result.

### Translations hidden by a second table
- **What happened:** a mod with `en-US.json` and `es-ES.json` showed up in English with the game in Spanish.
- **Why it happened:** without `"name"`, `project build` made one table per file and filled each one in every language: the same keys with two texts, and nothing warned about it.
- **How to avoid it:** a default value must not split what belongs together; when filling in, check that no key ends up with two texts in the same language.
