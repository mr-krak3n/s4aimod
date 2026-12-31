"""Names of the game IDs that appear in the views of a saved game (`--names`).

Only the fields listed here are looked up, and only among resources of the type each one holds: in a save most
integers are not IDs, and many of them collide by chance with the instance of some resource.
"""

import re

from ..core import types
from ..core.hashing import fnv32


def _types(names):
    return frozenset(types.BY_NAME.get(n, fnv32(n)) for n in names.split())


# (end of the dotted path of the field, types of the resource). Checked against real saved games.
_RULES = [(path, _types(kinds)) for path, kinds in (
    ("objects.guid", "object_definition"),
    ("icon_object_def.definition_id", "object_definition"),
    ("notebook_entries.object_recipe_id", "object_definition"),
    ("notebook_entries.tuning_reference_id", "notebook_entry"),
    ("parts.id", "cas_part"),
    ("parts.ids", "cas_part"),
    ("reward_parts.part_id", "cas_part"),
    ("trait_ids", "trait"),
    ("name_hash", "statistic"),
    ("trait_statistic_id", "statistic"),
    ("career_uid", "career"),
    ("track_uid", "career_track"),
    ("primary_aspiration", "aspiration_track"),
    ("current_mood", "mood"),
    ("mood_data.mood", "mood"),
    ("relationship_data.relationship_id", "relbit"),
    ("objective_data.enum", "objective"),
    ("objectives_completed", "objective aspiration"),
    ("milestones_completed", "aspiration household_milestone developmental_milestone"),
    ("milestone_id", "developmental_milestone"),
    ("goal_type_id", "situation_goal"),
    ("whim_guid", "whim"),
    ("whimset_guid", "aspiration"),
    ("active_whimset_guids", "aspiration"),
    ("unlocked_perks.perk", "bucks_perk"),
    ("premade_sim_template_id", "sim_template"),
    ("situation_id", "situation"),
    ("situation_type_id", "situation"),
    ("job_type_id", "situation_job"),
    ("role_state_type_id", "role_state"),
    ("emotional_loot_actions_type_id", "action"),
    ("unlock_instance_id", "recipe trait"),
    ("interaction", "interaction"),
    ("posture_aspect_body", "posture"),
    ("posture_carry_left", "posture"),
    ("posture_carry_right", "posture"),
    ("venue_type_id_on_save", "venue"),
    ("zone_director.resource_key.instance", "zone_director"),
    ("lot_traits", "zone_modifier"),
    ("service_type", "service_npc"),
    ("pivotal_moment_id", "snippet"),
    ("lunar_effect_id", "lunar_cycle"),
)]


def _id(value):
    """The number of a value that can be an ID (0 means "none"); the views write the large ones as hex text."""
    if isinstance(value, str):
        return int(value, 16) or None if re.fullmatch(r"0x[0-9A-F]{16}", value) else None
    return value if type(value) is int and value > 0 else None


def add_names(value, ix, path):
    """Copy of `value` where every known ID field is {"id": the ID as it was, "name": name or None}.

    `path` is the dotted path of `value` itself, without list positions.
    """
    found = []                                      # (holder, position, number, types)

    def walk(v, path):
        if isinstance(v, dict):
            out = {}
            for k, x in v.items():
                out[k] = walk(x, f"{path}.{k}" if path else k)
                mark(out, k, out[k], f"{path}.{k}" if path else k)
            return out
        if isinstance(v, list):
            out = [walk(x, path) for x in v]
            for i, x in enumerate(out):
                mark(out, i, x, path)
            return out
        return v

    def mark(holder, position, x, path):
        number = _id(x)
        if number is None:
            return
        for suffix, kinds in _RULES:
            if path == suffix or path.endswith("." + suffix):
                found.append((holder, position, number, kinds))
                return

    root = [walk(value, path)]
    mark(root, 0, root[0], path)                    # `value` may be a single ID (`get --path`)
    names = ix.typed_names({number for _, _, number, _ in found})
    for holder, position, number, kinds in found:
        name = next((names[number, t] for t in sorted(kinds) if (number, t) in names), None)
        holder[position] = {"id": holder[position], "name": name}
    return root[0]
