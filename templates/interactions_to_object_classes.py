"""Template: add interactions to all objects of a class (e.g. all doors).

Useful when the objects share no interaction, name or tag: all object tunings whose class
is the given one or derives from it are included, also those of other packs and mods.

Usage: copy to workspace/mods/<Mod>/scripts/<creator>_<mod>_interactions_to_object_classes.py and
fill in CONFIGURATION. Empty, it does nothing. IDs are the decimal tuning instances.
"""

import importlib

import services
import sims4.log
from sims4.resources import Types

logger = sims4.log.Logger('interactions_to_object_classes', default_owner='s4aimod-cli')

# --- CONFIGURATION -----------------------------------------------------------

CLASSES = ()                # 'module.Class', e.g. ('objects.doors.door.Door',)
INTERACTION_IDS = ()        # SuperInteraction to add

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


def _classes():
    found = []
    for path in CLASSES:
        module_name, class_name = path.rsplit('.', 1)
        found.append(getattr(importlib.import_module(module_name), class_name))
    return tuple(found)


def _inject(manager):
    try:
        affordances = _get(Types.INTERACTION, INTERACTION_IDS)
        classes = _classes()
        if not affordances or not classes:
            return
        for obj in services.definition_manager()._tuned_classes.values():
            if issubclass(obj, classes) and hasattr(obj, '_super_affordances'):
                obj._super_affordances += _new(obj._super_affordances, affordances)
    except Exception:
        logger.exception('Injection failed')


# Runs once the data of all the tuning has been loaded
services.get_instance_manager(Types.OBJECT).add_on_load_complete(_inject)
