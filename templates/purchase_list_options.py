"""Template: add objects for sale to a purchase picker.

The options (`purchase_list_option`) are written in a purchase interaction of your own
(tuning/*.xml of the mod, which need not be offered in the game) and copied to the target ones.

Usage: copy to workspace/mods/<Mod>/scripts/<creator>_<mod>_purchase_list_options.py and fill in CONFIGURATION.
Empty, it does nothing. IDs are the decimal tuning instances (the `s` attribute).
"""

import services
import sims4.log
from sims4.resources import Types

logger = sims4.log.Logger('purchase_list_options', default_owner='s4aimod-cli')

# --- CONFIGURATION -----------------------------------------------------------

TARGET_INTERACTION_IDS = ()  # purchase pickers that receive the options
DONOR_INTERACTION_IDS = ()   # your own interactions whose options are copied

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
        donors = _get(Types.INTERACTION, DONOR_INTERACTION_IDS)
        for target in _get(Types.INTERACTION, TARGET_INTERACTION_IDS):
            if not hasattr(target, 'purchase_list_option'):
                logger.error('{} no es un selector de compra', target)
                continue
            for donor in donors:
                current = tuple(target.purchase_list_option or ())
                target.purchase_list_option = current + _new(current, donor.purchase_list_option or ())
    except Exception:
        logger.exception('Falló la inyección')


# Runs once the data of all the tuning has been loaded
services.get_instance_manager(Types.INTERACTION).add_on_load_complete(_inject)
