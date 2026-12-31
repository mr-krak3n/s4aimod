"""Template: add services to the phone's service list.

Each service (its `service_npc`, cost, texts...) is written in the `service_npcs` list
of a PickServiceNpcSuperInteraction of your own (tuning/*.xml of the mod, which need not
be offered in the game) and its rows are copied to the game lists. Rows whose
`service_npc` is already in the list are not repeated.

Usage: copy to workspace/mods/<Mod>/scripts/<creator>_<mod>_service_npcs_to_phone_list.py and fill in CONFIGURATION.
Empty, it does nothing. IDs are the decimal tuning instances (the `s` attribute).
"""

import services
import sims4.log
from sims4.resources import Types

logger = sims4.log.Logger('service_npcs_to_phone_list', default_owner='s4aimod-cli')

# --- CONFIGURATION -----------------------------------------------------------

DONOR_INTERACTION_IDS = ()       # your own interactions whose `service_npcs` rows are copied

TARGET_INTERACTION_IDS = (9838,)  # game service lists; 9838 is the phone one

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


def _inject(manager):
    try:
        donors = _get(Types.INTERACTION, DONOR_INTERACTION_IDS)
        if not donors:
            return
        for target in _get(Types.INTERACTION, TARGET_INTERACTION_IDS):
            if not hasattr(target, 'service_npcs'):
                logger.error('{} no es una lista de servicios', target)
                continue
            current = tuple(target.service_npcs)
            known = [entry.service_npc for entry in current]
            for donor in donors:
                for entry in donor.service_npcs:
                    if entry.service_npc not in known:
                        current += (entry,)
                        known.append(entry.service_npc)
            target.service_npcs = current
    except Exception:
        logger.exception('Falló la inyección')


# Runs once the data of all the tuning has been loaded
services.get_instance_manager(Types.INTERACTION).add_on_load_complete(_inject)
