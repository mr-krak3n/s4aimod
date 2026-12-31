"""Template: add rewards to the satisfaction store.

The reward (Reward tuning) belongs to the mod, in tuning/*.xml.

Usage: copy to workspace/mods/<Mod>/scripts/<creator>_<mod>_satisfaction_store_rewards.py and fill in CONFIGURATION.
Empty, it does nothing. IDs are the decimal tuning instances (the `s` attribute).
"""

import services
import sims4.log
from satisfaction.satisfaction_tracker import SatisfactionTracker
from sims4.collections import FrozenAttributeDict, make_immutable_slots_class
from sims4.resources import Types

logger = sims4.log.Logger('satisfaction_store_rewards', default_owner='s4aimod-cli')

# --- CONFIGURATION -----------------------------------------------------------

# {reward: (cost, type)}; type: 'MONEY', 'BUFF', 'OBJECT', 'TRAIT', 'CASPART'
REWARDS = {}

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
        item_class = make_immutable_slots_class(('award_type', 'cost'))
        items = dict(SatisfactionTracker.SATISFACTION_STORE_ITEMS)
        for reward_id, (cost, award_type) in REWARDS.items():
            for reward in _get(Types.REWARD, (reward_id,)):
                items[reward] = item_class({
                    'award_type': getattr(SatisfactionTracker.SatisfactionAwardTypes, award_type),
                    'cost': cost,
                })
        SatisfactionTracker.SATISFACTION_STORE_ITEMS = FrozenAttributeDict(items)
    except Exception:
        logger.exception('Falló la inyección')


# Runs once the data of all the tuning has been loaded
services.get_instance_manager(Types.REWARD).add_on_load_complete(_inject)
