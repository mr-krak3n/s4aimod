"""Template: add options to a game RandomWeightedLoot.

The options (action and weight) are written in a RandomWeightedLoot of your own (tuning/*.xml
of the mod) and copied to the target one.

Usage: copy to workspace/mods/<Mod>/scripts/<creator>_<mod>_random_loot_actions.py and fill in CONFIGURATION.
Empty, it does nothing. IDs are the decimal tuning instances (the `s` attribute).
"""

import services
import sims4.log
from sims4.resources import Types

logger = sims4.log.Logger('random_loot_actions', default_owner='s4aimod-cli')

# --- CONFIGURATION -----------------------------------------------------------

# {target RandomWeightedLoot: (your own RandomWeightedLoot whose options are added to it, ...)}
ADDITIONS = {}

# --- Injection ---------------------------------------------------------------


def _get(resource_type, ids):
    """Already loaded tunings. A missing ID (another pack, typo) is warned about and skipped."""
    manager = services.get_instance_manager(resource_type)
    found = []
    for tuning_id in ids:
        tuning = manager.get(tuning_id)
        if tuning is None:
            logger.error('No existe el tuning {} en {}', tuning_id, resource_type)
        else:
            found.append(tuning)
    return tuple(found)


def _new(current, items):
    """What of `items` is not yet in `current`."""
    result = []
    for item in items:
        if item not in current and item not in result:
            result.append(item)
    return tuple(result)


def _inject(manager):
    try:
        for target_id, source_ids in ADDITIONS.items():
            for target in _get(Types.ACTION, (target_id,)):
                for source in _get(Types.ACTION, source_ids):
                    if source is target:
                        logger.error('{} no puede añadirse a sí mismo', target)
                        continue
                    added = _new(target.random_loot_actions, source.random_loot_actions)
                    target.random_loot_actions += added
                    # The same RandomWeightedLoot computes when loading
                    money = [a.action for a in added if hasattr(a.action, 'get_simoleon_delta')]
                    if money:
                        target._simoleon_loot = list(target._simoleon_loot or ()) + money
    except Exception:
        logger.exception('Falló la inyección')


# Runs once the data of all the tuning has been loaded
services.get_instance_manager(Types.ACTION).add_on_load_complete(_inject)
