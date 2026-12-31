"""Template: add mixers (socials, etc.) to AffordanceList lists.


Usage: copy to workspace/mods/<Mod>/scripts/<creator>_<mod>_mixer_interactions.py and fill in CONFIGURATION.
Empty, it does nothing. IDs are the decimal tuning instances (the `s` attribute).
"""

import services
import sims4.log
from sims4.resources import Types

logger = sims4.log.Logger('mixer_interactions', default_owner='s4aimod-cli')

# --- CONFIGURATION -----------------------------------------------------------

AFFORDANCE_LIST_IDS = ()    # AffordanceList snippets, e.g. 24508 (social_Mixers_Friendly_NonTouching)
INTERACTION_IDS = ()        # mixers to add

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
        mixers = _get(Types.INTERACTION, INTERACTION_IDS)
        for affordance_list in _get(Types.SNIPPET, AFFORDANCE_LIST_IDS):
            affordance_list.value += _new(affordance_list.value, mixers)
    except Exception:
        logger.exception('Falló la inyección')


# Runs once the data of all the tuning has been loaded
services.get_instance_manager(Types.SNIPPET).add_on_load_complete(_inject)
