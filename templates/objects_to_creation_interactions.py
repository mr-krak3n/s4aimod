"""Template: add objects to those an interaction can create at random.

For interactions that create an object chosen from a list (e.g. «search for tomes»). Each
new object uses the weight, with its conditions, of one that is already in the list.

Usage: copy to workspace/mods/<Mod>/scripts/<creator>_<mod>_objects_to_creation_interactions.py and fill in CONFIGURATION.
Empty, it does nothing. IDs are the decimal tuning instances (the `s` attribute).
"""

import services
import sims4.log
from sims4.collections import make_immutable_slots_class
from sims4.resources import Types

logger = sims4.log.Logger('objects_to_creation_interactions', default_owner='s4aimod-cli')

# --- CONFIGURATION -----------------------------------------------------------

# {interaction: ((new_definition, like_definition), ...)}
# They are object *definition* instances (the object_definition key), not of its tuning.
# like_definition: the one already in the list whose weight is copied.
ADDITIONS = {}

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


def _creation_data(interaction):
    """The definition lists of the interaction's creation extras."""
    extras = list(getattr(interaction, 'basic_extras', ()))
    outcome = getattr(interaction, 'outcome', None)
    if outcome is not None:
        extras.extend(outcome.get_basic_extras_gen())
    for extra in extras:
        data = getattr(getattr(extra, '_tuned_values', None), 'creation_data', None)
        if getattr(data, 'definitions', None):
            yield data


def _inject(manager):
    try:
        definition_manager = services.definition_manager()
        entry_type = make_immutable_slots_class(('weight', 'definition'))
        for interaction_id, additions in ADDITIONS.items():
            for interaction in _get(Types.INTERACTION, (interaction_id,)):
                for definition_id, like_id in additions:
                    definition = definition_manager.get(definition_id)
                    if definition is None:
                        logger.error('Definition {} does not exist', definition_id)
                        continue
                    found = False
                    for data in _creation_data(interaction):
                        entries = {entry.definition.id: entry for entry in data.definitions}
                        if like_id not in entries:
                            continue
                        found = True
                        if definition_id not in entries:
                            entry = entry_type({'weight': entries[like_id].weight, 'definition': definition})
                            data.definitions = tuple(data.definitions) + (entry,)
                    if not found:
                        logger.error('{} does not create definition {}', interaction, like_id)
    except Exception:
        logger.exception('Injection failed')


# Runs once the data of all the tuning has been loaded
services.get_instance_manager(Types.INTERACTION).add_on_load_complete(_inject)
