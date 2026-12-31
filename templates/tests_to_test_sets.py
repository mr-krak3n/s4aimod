"""Template: add conditions to a game TestSetInstance.

A test set passes if any of its groups passes, and a group if all its
conditions pass. The conditions are written in a TestSetInstance of your own (tuning/*.xml of the mod).

Usage: copy to workspace/mods/<Mod>/scripts/<creator>_<mod>_tests_to_test_sets.py and fill in CONFIGURATION.
Empty, it does nothing. IDs are the decimal tuning instances (the `s` attribute).
"""

import services
import sims4.log
from sims4.resources import Types

logger = sims4.log.Logger('tests_to_test_sets', default_owner='s4aimod-cli')

# --- CONFIGURATION -----------------------------------------------------------

# New alternative groups: {target test set: (your own test sets, ...)}
NEW_GROUPS = {}

# Conditions added to groups that already exist:
# {target test set: ((your own test set, positions), ...)}
# The conditions of your own set's first group are used. positions: tuple of groups
# of the target counting from 0 (look at them with `s4aimod-cli tuning show`), or None for all.
EXTRA_TESTS = {}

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
        for target_id, additions in EXTRA_TESTS.items():
            for target in _get(Types.SNIPPET, (target_id,)):
                for source_id, positions in additions:
                    for source in _get(Types.SNIPPET, (source_id,)):
                        tests = source.test[0]
                        for index in range(len(target.test)) if positions is None else positions:
                            group = tuple(target.test[index])
                            target.test[index] = group + _new(group, tests)
        # Afterwards, so the new groups do not receive the conditions above
        for target_id, source_ids in NEW_GROUPS.items():
            for target in _get(Types.SNIPPET, (target_id,)):
                for source in _get(Types.SNIPPET, source_ids):
                    for group in _new(target.test, source.test):
                        target.test.append(group)
    except Exception:
        logger.exception('Injection failed')


# Runs once the data of all the tuning has been loaded
services.get_instance_manager(Types.SNIPPET).add_on_load_complete(_inject)
