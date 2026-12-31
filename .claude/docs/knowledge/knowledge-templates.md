# Injection templates

`templates/` holds Python code ready to inject into the game's tuning. **Before writing an injection, look for the template here**; do not start from scratch. Copy it into the mod's `scripts/` with its own name (`<creator>_<mod>_<template>.py`; two mods with the same module name overwrite each other) and only fill in the configuration block (`CONFIGURATION`).

## Index

| Template | What it injects | Needs in `tuning/` |
|---|---|---|
| `interactions_to_objects` | Interactions on objects (by ID, interaction, name or tag) | The interactions |
| `interactions_to_object_classes` | Interactions on all objects of a class (e.g. doors) | The interactions |
| `interactions_to_sims` | Interactions when clicking on a Sim | The interactions |
| `interactions_to_phones` | Phone interactions | The interactions |
| `interactions_to_relationship_panel` | Relationship panel interactions | The interactions |
| `tests_to_interactions` | Extra conditions on game interactions (block, gray out, limit) | A donor interaction with the conditions in `test_globals` |
| `loot_to_interactions` | Extra effects when a game interaction runs (loot, notification) | A donor interaction with the effects in `basic_extras` |
| `mixer_interactions` | Mixers (socials…) into `AffordanceList` lists | The mixers |
| `loot_actions` | Operations into a `LootActions` | A `LootActions` with the operations |
| `random_loot_actions` | Options into a `RandomWeightedLoot` | A `RandomWeightedLoot` with the options |
| `states_to_objects` | States and state triggers | A donor object (or a game one) |
| `name_component_to_objects` | Being able to name an object | A donor object (or a game one) |
| `object_relationships_to_objects` | Sims' relationship with an object | A donor object (or a game one) |
| `lockable_object_interactions` | Interactions that respect locking (computers) | The interactions |
| `animation_constraints_to_interactions` | Posture and spot of a game animation on custom interactions | The interactions; a game one with the same animation |
| `buffs_to_trait` | Permanent buffs on a trait | The buffs |
| `satisfaction_store_rewards` | Rewards in the satisfaction store | The reward |
| `recipes_to_interactions` | Recipes into `recipes` lists (cooking, ordering at a stall or bar) | The recipe (with its SimData) |
| `purchase_list_options` | Objects in a purchase picker | A purchase interaction with the options |
| `service_npcs_to_phone_list` | A service in the phone's service list | A custom `PickServiceNpcSuperInteraction` with the row |
| `picker_dialog_categories` | Categories of a purchase picker | The icon and the text |
| `spellbook_entries` | Spells and potions in the spellbook, in order | The spells or recipes |
| `affordances_to_buffs` | Interactions available to whoever has a buff (e.g. spellcasters) | The interactions; a donor buff for mixers and those that target others |
| `tests_to_test_sets` | Conditions in a `TestSetInstance` (new groups or added to existing ones) | A `TestSetInstance` with the conditions |
| `unlocks_to_trait_fixups` | Unlocks granted by a trait (spells, recipes) | What gets unlocked |
| `objects_to_creation_interactions` | Objects an interaction can create at random | The object |
| `outcomes_to_interactions` | Outcomes in an interaction with `tested_outcomes` | A donor interaction with the outcomes |

## How they work

- They run via `add_on_load_complete` of the target manager, once the data of all tuning is loaded. The exceptions are `spellbook_entries` (the book is module tuning, not manager tuning, and is completed when it is opened, in `SpellbookHelper.view_spellbook`) and `animation_constraints_to_interactions` (runs after `InteractionInstanceManager._use_animation_constraint_cache`).
- Complex data (loot operations, states, components, purchase options) is copied from a donor tuning.
- They do not duplicate what is already in the target.
- Checked against the game scripts and with test doubles (`tests/test_templates.py`). **None has been tested inside the game yet.**

## If none fits, create the template

When a development needs to inject something that is not in the table (for example, an interaction into a situation), **create the template in `templates/` first** and use it in the mod, so it can be reused later.

- **Generic:** no mod names, IDs or texts; everything variable goes in `CONFIGURATION`.
- **Self-contained:** one file that imports no other templates, with the same structure as the existing ones (docstring, `CONFIGURATION`, `_get`, injection with `try`/`except` that logs the error).
- **Empty does nothing**, and it does not duplicate what the target already has.
- **Checked against the game:** classes, fields and injection timing are read from its scripts (`script find`, `script show`), not assumed.
- **With a test** in `tests/test_templates.py` (add there the doubles of the modules it imports): `python -m unittest tests.test_templates`.
- **Listed** in the index above.
