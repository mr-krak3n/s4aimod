"""Template: add interactions when clicking on a Sim.

For socials that go inside a mixer list (friendly, romantic…), use
`mixer_interactions.py`.

Usage: copy to workspace/mods/<Mod>/scripts/<creator>_<mod>_interactions_to_sims.py and fill in CONFIGURATION.
Empty, it does nothing. IDs are the decimal tuning instances (the `s` attribute).
"""

import services
import sims4.log
from sims4.resources import Types
from sims4.tuning.instance_manager import InstanceManager

logger = sims4.log.Logger('interactions_to_sims', default_owner='s4aimod-cli')

# --- CONFIGURATION -----------------------------------------------------------

INTERACTION_IDS = ()        # interactions to add

OBJECT_SIM = 14965          # game object_sim tuning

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


def _new(current, items):
    """What of `items` is not yet in `current`."""
    result = []
    for item in items:
        if item not in current and item not in result:
            result.append(item)
    return tuple(result)


def _inject(manager):
    try:
        sim = InstanceManager.get(services.definition_manager(), OBJECT_SIM)
        affordances = _get(Types.INTERACTION, INTERACTION_IDS)
        sim._super_affordances += _new(sim._super_affordances, affordances)
    except Exception:
        logger.exception('Injection failed')


# Runs once the data of all the tuning has been loaded
services.get_instance_manager(Types.OBJECT).add_on_load_complete(_inject)
