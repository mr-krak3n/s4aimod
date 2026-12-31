"""Template: add effects (loot, notification…) to game interactions, without replacing them.

The effects are written in the `basic_extras` of an interaction of your own (tuning/*.xml of
the mod), the donor, which is not added to anything. Each one keeps the moment and the tests it
is tuned with. Only `basic_extras` are copied, not the `outcome` of the donor.

Usage: copy to workspace/mods/<Mod>/scripts/<creator>_<mod>_loot_to_interactions.py and fill in
CONFIGURATION. Empty, it does nothing. IDs are the decimal tuning instances (the `s` attribute).
"""

import services
import sims4.log
from sims4.resources import Types

logger = sims4.log.Logger('loot_to_interactions', default_owner='s4aimod-cli')

# --- CONFIGURATION -----------------------------------------------------------

# {target interaction: (your own donor interaction whose basic_extras are added to it, ...)}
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


def _inject(manager):
    try:
        for target_id, donor_ids in ADDITIONS.items():
            for target in _get(Types.INTERACTION, (target_id,)):
                for donor in _get(Types.INTERACTION, donor_ids):
                    if donor is target:
                        logger.error('{} cannot be added to itself', target)
                        continue
                    for extra in donor.basic_extras:
                        if extra in (target._additional_basic_extras or ()):
                            continue
                        target.add_additional_basic_extra(extra)
                        # What the game does with its own extras when loading
                        if hasattr(extra.factory, 'on_affordance_loaded_callback'):
                            extra.factory.on_affordance_loaded_callback(target, extra)
    except Exception:
        logger.exception('Injection failed')


# Runs once the data of all the tuning has been loaded
services.get_instance_manager(Types.INTERACTION).add_on_load_complete(_inject)
