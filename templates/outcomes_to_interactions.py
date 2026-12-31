"""Template: add possible outcomes to a game interaction.

For interactions with conditional outcomes (tested_outcomes), such as the uncontrolled magic
pickers. The outcomes, with their conditions and weights, are written in an
interaction of your own (tuning/*.xml of the mod).

Usage: copy to workspace/mods/<Mod>/scripts/<creator>_<mod>_outcomes_to_interactions.py and fill in CONFIGURATION.
Empty, it does nothing. IDs are the decimal tuning instances (the `s` attribute).
"""

import services
import sims4.log
from sims4.resources import Types

logger = sims4.log.Logger('outcomes_to_interactions', default_owner='s4aimod-cli')

# --- CONFIGURATION -----------------------------------------------------------

# {target interaction: (your own interactions whose outcomes are added to it, ...)}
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
            for target in _get(Types.INTERACTION, (target_id,)):
                if not hasattr(target.outcome, '_tested_outcomes'):
                    logger.error('{} no tiene resultados condicionados', target)
                    continue
                for source in _get(Types.INTERACTION, source_ids):
                    added = getattr(source.outcome, '_tested_outcomes', None)
                    if not added:
                        logger.error('{} no define tested_outcomes', source)
                        continue
                    current = tuple(target.outcome._tested_outcomes)
                    target.outcome._tested_outcomes = current + _new(current, added)
    except Exception:
        logger.exception('Falló la inyección')


# Runs once the data of all the tuning has been loaded
services.get_instance_manager(Types.INTERACTION).add_on_load_complete(_inject)
