"""Template: add unlocks that a trait grants by default.

Some traits (e.g. the sages' ones) unlock spells or recipes when applied to the
Sim. This extends that list; the trait must already have an unlock action.

Usage: copy to workspace/mods/<Mod>/scripts/<creator>_<mod>_unlocks_to_trait_fixups.py and fill in CONFIGURATION.
Empty, it does nothing. IDs are the decimal tuning instances (the `s` attribute).
"""

import services
import sims4.log
from sims4.resources import Types

logger = sims4.log.Logger('unlocks_to_trait_fixups', default_owner='s4aimod-cli')

# --- CONFIGURATION -----------------------------------------------------------

# {trait: ((type, instances), ...)}; type: name of sims4.resources.Types
#   e.g. {123: (('SPELL', (456,)), ('RECIPE', (789,)))}
UNLOCKS = {}
# True: the trait also grants as many more unlocks as are added
GRANT_ADDED = True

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
        for trait_id, additions in UNLOCKS.items():
            items = []
            for type_name, ids in additions:
                items.extend(_get(getattr(Types, type_name), ids))
            for trait in _get(Types.TRAIT, (trait_id,)):
                for action in getattr(trait, 'sim_info_fixup_actions', ()):
                    if hasattr(action, 'potential_unlocks'):
                        added = _new(action.potential_unlocks, items)
                        action.potential_unlocks += added
                        if GRANT_ADDED:
                            action.number_of_unlocks_to_grant += len(added)
                        break
                else:
                    logger.error('El rasgo {} no tiene una acción de desbloqueo', trait)
    except Exception:
        logger.exception('Falló la inyección')


# Runs once the data of all the tuning has been loaded
services.get_instance_manager(Types.TRAIT).add_on_load_complete(_inject)
