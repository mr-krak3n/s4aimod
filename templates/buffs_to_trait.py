"""Template: add permanent buffs to a trait.


Usage: copy to workspace/mods/<Mod>/scripts/<creator>_<mod>_buffs_to_trait.py and fill in CONFIGURATION.
Empty, it does nothing. IDs are the decimal tuning instances (the `s` attribute).
"""

import services
import sims4.log
from buffs.tunable import BuffReference
from sims4.localization import _create_localized_string
from sims4.resources import Types

logger = sims4.log.Logger('buffs_to_trait', default_owner='s4aimod-cli')

# --- CONFIGURATION -----------------------------------------------------------

# {trait: ((buff, reason text key or None), ...)}
# The key is the fnv32 of the mod's text: `s4aimod-cli hash MyText`
ADDITIONS = {}

# --- Injection ---------------------------------------------------------------


def _get(resource_type, ids):
    """Already loaded tunings. A missing ID (another pack, typo) is warned about and skipped."""
    manager = services.get_instance_manager(resource_type)
    found = []
    for tuning_id in ids:
        tuning = manager.get(tuning_id)
        if tuning is None:
            logger.error('Tuning {} does not exist in {}', tuning_id, resource_type)
        else:
            found.append(tuning)
    return tuple(found)


def _reference(buff, reason_key):
    # The tuning leaves the text already created, not a function
    reason = None if reason_key is None else _create_localized_string(reason_key)
    return BuffReference(buff_type=buff, buff_reason=reason)


def _inject(manager):
    try:
        for trait_id, buffs in ADDITIONS.items():
            for trait in _get(Types.TRAIT, (trait_id,)):
                present = {reference.buff_type for reference in trait.buffs}
                for buff_id, reason_key in buffs:
                    for buff in _get(Types.BUFF, (buff_id,)):
                        if buff not in present:
                            present.add(buff)
                            trait.buffs += (_reference(buff, reason_key),)
    except Exception:
        logger.exception('Injection failed')


# Runs once the data of all the tuning has been loaded
services.get_instance_manager(Types.TRAIT).add_on_load_complete(_inject)
