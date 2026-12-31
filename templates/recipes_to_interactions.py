"""Template: add recipes to the interactions that let you choose one to prepare or order it.

Useful for interactions with a `recipes` list (cooking, preparing drinks, ordering at a stall or bar).

Usage: copy to workspace/mods/<Mod>/scripts/<creator>_<mod>_recipes_to_interactions.py and fill in CONFIGURATION.
Empty, it does nothing. IDs are the decimal tuning instances (the `s` attribute).
"""

import services
import sims4.log
from sims4.resources import Types

logger = sims4.log.Logger('recipes_to_interactions', default_owner='s4aimod-cli')

# --- CONFIGURATION -----------------------------------------------------------

TARGET_INTERACTION_IDS = ()  # interactions with a `recipes` list
RECIPE_IDS = ()              # recipes added to them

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
        recipes = _get(Types.RECIPE, RECIPE_IDS)
        for target in _get(Types.INTERACTION, TARGET_INTERACTION_IDS):
            if not hasattr(target, 'recipes'):
                logger.error('{} no tiene lista de recetas', target)
                continue
            current = tuple(target.recipes or ())
            target.recipes = current + _new(current, recipes)
    except Exception:
        logger.exception('Falló la inyección')


# Runs once the data of all the tuning has been loaded
services.get_instance_manager(Types.INTERACTION).add_on_load_complete(_inject)
