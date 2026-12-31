"""Template: add interactions to a buff (whoever has the buff has them).

Useful to give interactions only to some Sims (e.g. spellcasters, with their occult
buff). The interactions the Sim adds to others and the mixers are written in a
buff of your own (tuning/*.xml of the mod) and copied to the target one.

Usage: copy to workspace/mods/<Mod>/scripts/<creator>_<mod>_affordances_to_buffs.py and fill in CONFIGURATION.
Empty, it does nothing. IDs are the decimal tuning instances (the `s` attribute).
"""

import services
import sims4.log
from sims4.resources import Types

logger = sims4.log.Logger('affordances_to_buffs', default_owner='s4aimod-cli')

# --- CONFIGURATION -----------------------------------------------------------

BUFF_IDS = ()               # target buffs
SUPER_AFFORDANCE_IDS = ()   # SuperInteraction the Sim will have
# Buffs of your own to copy super_affordances, target_super_affordances,
# actor_mixers and provided_mixers from
DONOR_BUFF_IDS = ()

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


def _merge(current, added):
    """Merges two mappings {super interaction: mixers}."""
    merged = dict(current)
    for key, mixers in added.items():
        merged[key] = frozenset(merged.get(key, ())) | frozenset(mixers)
    return type(current)(merged)


def _inject(manager):
    try:
        affordances = frozenset(_get(Types.INTERACTION, SUPER_AFFORDANCE_IDS))
        donors = _get(Types.BUFF, DONOR_BUFF_IDS)
        for buff in _get(Types.BUFF, BUFF_IDS):
            if affordances:
                buff.super_affordances = frozenset(buff.super_affordances) | affordances
            for donor in donors:
                buff.super_affordances = frozenset(buff.super_affordances) | frozenset(donor.super_affordances)
                buff.target_super_affordances = tuple(buff.target_super_affordances) + _new(
                    buff.target_super_affordances, donor.target_super_affordances)
                buff.actor_mixers = _merge(buff.actor_mixers, donor.actor_mixers)
                buff.provided_mixers = _merge(buff.provided_mixers, donor.provided_mixers)
    except Exception:
        logger.exception('Falló la inyección')


# Runs once the data of all the tuning has been loaded
services.get_instance_manager(Types.BUFF).add_on_load_complete(_inject)
