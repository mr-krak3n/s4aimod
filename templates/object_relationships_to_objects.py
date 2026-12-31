"""Template: allow Sims to have a relationship with an object.

The component is taken from a donor object (of the mod or of the game). An object
that already has one is not touched.

Usage: copy to workspace/mods/<Mod>/scripts/<creator>_<mod>_object_relationships_to_objects.py and fill in CONFIGURATION.
Empty, it does nothing. IDs are the decimal tuning instances (the `s` attribute).
"""

import services
import sims4.log
from sims4.resources import Types
from sims4.tuning.instance_manager import InstanceManager
from tag import Tag

logger = sims4.log.Logger('object_relationships_to_objects', default_owner='s4aimod-cli')

# --- CONFIGURATION -----------------------------------------------------------

# Which objects: everything filled in is used (they add up)
OBJECT_IDS = ()             # object tuning instances
WITH_AFFORDANCE_ID = None   # objects that already have this interaction
NAME_CONTAINS = None        # piece of the internal object name (case-sensitive)
TAGS = ()                   # tag.Tag names, e.g. ('Func_Computer',)

DONOR_OBJECT_ID = None      # object whose component is copied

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


def _select_objects():
    definition_manager = services.definition_manager()
    found = []
    for tuning_id in OBJECT_IDS:
        # DefinitionManager.get returns definitions: the tuning is asked of InstanceManager
        tuning = InstanceManager.get(definition_manager, tuning_id)
        if tuning is None:
            logger.error('Object {} does not exist', tuning_id)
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
        component = getattr(getattr(donor, '_components', None), 'object_relationships', None)
        if component is None:
            logger.error('Donor {} does not exist or does not have that component', DONOR_OBJECT_ID)
            return
        for obj in _select_objects():
            components = getattr(obj, '_components', None)
            if components is None or not hasattr(components, 'object_relationships'):
                continue
            if components.object_relationships is None:
                obj._components = components.clone_with_overrides(object_relationships=component)
            elif obj is not donor:
                logger.warn('{} already has the component: not changed', obj)
    except Exception:
        logger.exception('Injection failed')


# Runs once the data of all the tuning has been loaded
services.get_instance_manager(Types.OBJECT).add_on_load_complete(_inject)
