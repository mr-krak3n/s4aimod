# Services and NPCs

## Phone services ("Hire a service")

Investigated on 2026-12-26 (read in the code and tuning, **not tested in the game**).

- **Phone list:** interaction `9838` (`PickServiceNpcSuperInteraction`); each row is an element of `service_npcs`. To add one without an override: create a custom interaction of the same class with a single element and, when `Types.INTERACTION` loads, add its `service_npcs` to that of `9838`.
- **Chain:** `service_npc` (price, job) → hiring interaction → situation (`ServiceNpcSituation`) → job → role. The price is charged when the NPC leaves.
- **Once per shift:** `ServiceNpcManager` does not send the same service twice in the same shift if `time_last_started_service` in the household's record is not `None`.
- **WickedWhims interactions on a custom NPC:** call its functions, never copy its code (CC BY-NC-ND). The link depends on internal names: it can break with a WickedWhims update.
- **Preventing a relationship from going up:** wrap, in `Relationship`, the methods `add_track_score`, `set_track_score`, `set_track_to_max` and `add_relationship_bit` (not with `from_load`).
- **One-time and recurring**: with `_recurring` enabled and its two names (`one_time_name`, `recurring_name`), and a non-empty `tag_list` in the entry, the service appears in two rows. The recurring one comes back on every schedule until dismissed or not paid.
- **Storing custom household data**: `household.get_service_npc_record(<custom key>, add_if_no_record=True)` creates a record that is saved with the game. `user_specified_data_id` (integer) and `user_specified_selections` (two lists of integers; only loaded if neither is empty) can be used. Read in the code, not tested in the game.
- **Situations that come on their own**: the mail carrier, the cleaner and the other services inherit from `ServiceNpcSituation`; nanny and butler have their own class. Useful for telling a service apart from a visitor.
- **Uniform with specific garments**: a game `Outfit` only picks garments by tags; those without any distinguishing one (e.g. the StrangerVille military uniforms) require a custom class in the script. Not tested in the game.
- A service situation lowers the game's maximum speed when it starts and does not release it until leaving (`speed_request`): on night shifts it has to be released so sleeping can fast-forward.

## Vacant apartments in a building

Their household is none: `TravelObjectHouseholdOwnerHomeZone` returns 0 and travel from the door is cancelled with no warning and no `lastException`. The apartment's zone comes from the door: `services.get_door_service().get_plex_door_infos(plex_door_search_type=PlexDoorSearchType.DOORS_TO_OTHER_UNITS)`.

## Asking an NPC for something and having them reply with a dialog

- The "an NPC invites you over" dialog is the drama node `NPCInviteSituationDramaNode` (`dramaNode_Phone_NPCInvite`): go, go with more Sims or not go. It works for a custom copy launched by the player.
- It is launched with the loot `schedule_drama_node` and `time_delay` (with it `time_option` does not count; omit `cooldown_data`, which would prevent repeating it).
- The chosen Sim is the sender: `sender_sim_info` `participant_type` = `PickedSim`. In the text, `{0.…}` is the recipient and `{1.…}` the inviter.
- `phone_ring_type` `NO_RING` opens the dialog without the phone ringing.
- If it does not pass its `run_tests` nothing is seen: put a notification in `tests_failed_loot`.
- "The Sim is sleeping / busy" is a `partial` `outcome` with `test_and_results` (copy it from `phone_Invite_Over`); the actions go in `default_actions` on `PickedSim`.
- "The Sim is not on my lot": a custom `TestSetInstance` with an OR between `existence` `exists` False and `location` with `is_on_active_lot` (variant `t="Is_or_is_not_on_active_lot"`, not `enabled`) and `is_or_is_not_on_active_lot` False (the `location` test fails with an unloaded Sim).
- Many `OptionalTunable` change the variant name (`enabled_name`). With a `t` that does not exist, the game leaves a string as the value and the test raises `AttributeError` when used; building and validating do not detect it. Check it in the class (`script show … --full`). Also watch out when copying shapes between dialogs: the `text` of a picker (`picker_dialog`) is wrapped (`t="enabled"` and inside it `t="single"`) and that of a normal dialog is not.

## A Sim's home, and picking one of several answers

- Home lot: `sim_info.household.home_zone_id` (falsy: no home). Names: `services.get_persistence_service()`
  `.get_zone_proto_buff(zone_id).name` and `.get_neighborhood_proto_buff(zone.neighborhood_id).name`; either can be empty.
  There is no text token for the neighbourhood name: pass it as an extra token of a dialog (`show_dialog(additional_tokens=…)`).
- No XML test compares the home zones of two Sims (`in_same_household` misses roommates and For Rent tenants).
- A `partial` outcome (`test_and_results`) only evaluates `PickedSim`: it does nothing for a `TargetSim` social, and on
  failure the default actions still run.
- To pick one of several answers in XML: `outcome` `test_based`, `prioritized_tested_outcomes` (first passing wins,
  each with its own loot and animation) plus `fallback_outcomes`, which is ignored unless `use_fallback_as_default`.
  Works for panel and pie-menu interactions.
- Fame test: `ranked_statistic` (`ranked_stat` 188229, `value_threshold` = stars, `who`).
- A script subclass of `LootActions` is accepted wherever a loot is referenced (the restriction checks the MRO names).
- Relationship panel `_test`: the other Sim is in `picked_item_ids` and `target` is the actor; in the pie menu it is `target`.
- Dialog portrait: `icon` with the `participant` variant (`participant_type`); the `participant` field is deprecated.
