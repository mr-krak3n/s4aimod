"""Template: add states to objects.

The states are taken from the `state` component of a donor object (of the mod or of the
game). They are only added to objects that already have a state component.

Usage: copy to workspace/mods/<Mod>/scripts/<creator>_<mod>_states_to_objects.py and fill in CONFIGURATION.
Empty, it does nothing. IDs are the decimal tuning instances (the `s` attribute).
"""

import services
import sims4.log
from sims4.resources import Types
from sims4.tuning.instance_manager import InstanceManager
from tag import Tag

logger = sims4.log.Logger('states_to_objects', default_owner='s4aimod-cli')

# --- CONFIGURATION -----------------------------------------------------------

# Which objects: everything filled in is used (they add up)
OBJECT_IDS = ()             # object tuning instances
WITH_AFFORDANCE_ID = None   # objects that already have this interaction
NAME_CONTAINS = None        # piece of the internal object name (case-sensitive)
TAGS = ()                   # tag.Tag names, e.g. ('Func_Computer',)

DONOR_OBJECT_ID = None      # object whose state component is copied
COPY_STATES = True          # its `states`
COPY_TRIGGERS = True        # its `state_triggers`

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


def _select_objects():
    definition_manager = services.definition_manager()
    found = []
    for tuning_id in OBJECT_IDS:
        # DefinitionManager.get returns definitions: the tuning is asked of InstanceManager
        tuning = InstanceManager.get(definition_manager, tuning_id)
        if tuning is None:
            logger.error('No existe el objeto {}', tuning_id)
        else:
            found.append(tuning)
    if WITH_AFFORDANCE_ID is not None:
        for affordance in _get(Types.INTERACTION, (WITH_AFFORDANCE_ID,)):
            found.extend(t for t in definition_manager._tuned_classes.values()
                         if affordance in getattr(t, '_super_affordances', ()))
    if NAME_CONTAINS:
        found.extend(t for t in definition_manager._tuned_classes.values()
                     if NAME_CONTAINS in getattr(t, '__name__', ''))
    if TAGS:
        definition_manager.refresh_build_buy_tag_cache(refresh_definition_cache=False)
        tags = tuple(getattr(Tag, name) for name in TAGS)
        found.extend(d.cls for d in definition_manager.get_definitions_for_tags_gen(tags))
    return tuple(set(found))


def _inject(manager):
    try:
        if DONOR_OBJECT_ID is None:
            return
        donor = InstanceManager.get(services.definition_manager(), DONOR_OBJECT_ID)
        component = getattr(getattr(donor, '_components', None), 'state', None)
        if component is None:
            logger.error('El donante {} no existe o no tiene componente de estados', DONOR_OBJECT_ID)
            return
        source = component._tuned_values
        for obj in _select_objects():
            component = getattr(getattr(obj, '_components', None), 'state', None)
            if obj is donor or component is None:
                continue
            values = component._tuned_values
            if COPY_STATES:
                values = values.clone_with_overrides(states=values.states + _new(values.states, source.states))
            if COPY_TRIGGERS:
                values = values.clone_with_overrides(
                    state_triggers=values.state_triggers + _new(values.state_triggers, source.state_triggers))
            component._tuned_values = values
    except Exception:
        logger.exception('Falló la inyección')


# Runs once the data of all the tuning has been loaded
services.get_instance_manager(Types.OBJECT).add_on_load_complete(_inject)
