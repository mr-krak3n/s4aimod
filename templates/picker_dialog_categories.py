"""Template: add categories (tabs) to a purchase picker.

The game reads `disabled_tooltip` when the category has no objects: it must be filled in.

Usage: copy to workspace/mods/<Mod>/scripts/<creator>_<mod>_picker_dialog_categories.py and fill in CONFIGURATION.
Empty, it does nothing. IDs are the decimal tuning instances (the `s` attribute).
"""

import services
import sims4.log
import sims4.resources
from sims4.collections import make_immutable_slots_class
from sims4.localization import _create_localized_string
from sims4.resources import Types
from tag import Tag

logger = sims4.log.Logger('picker_dialog_categories', default_owner='s4aimod-cli')

# --- CONFIGURATION -----------------------------------------------------------

TARGET_INTERACTION_IDS = ()  # purchase pickers
# (tag.Tag name, icon (type, instance) of the image, label text key)
# Image types: 0x00B2D882 (DST/DDS) and 0x2F7D0004 (PNG)
CATEGORIES = ()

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


def _categories():
    category_class = make_immutable_slots_class(('disabled_tooltip', 'icon', 'tag', 'tooltip'))
    for tag_name, (icon_type, icon_instance), text_key in CATEGORIES:
        yield category_class({
            'tag': getattr(Tag, tag_name),
            'icon': sims4.resources.Key(icon_type, icon_instance, 0),
            'tooltip': _create_localized_string(text_key),
            'disabled_tooltip': None,
        })


def _inject(manager):
    try:
        categories = tuple(_categories())
        for target in _get(Types.INTERACTION, TARGET_INTERACTION_IDS):
            dialog = getattr(target, 'picker_dialog', None)
            if dialog is None or not hasattr(dialog._tuned_values, 'categories'):
                logger.error('{} no tiene un selector con categorías', target)
                continue
            current = dialog._tuned_values.categories
            tags = {category.tag for category in current}
            added = tuple(c for c in categories if c.tag not in tags)
            dialog._tuned_values = dialog._tuned_values.clone_with_overrides(categories=current + added)
    except Exception:
        logger.exception('Falló la inyección')


# Runs once the data of all the tuning has been loaded
services.get_instance_manager(Types.INTERACTION).add_on_load_complete(_inject)
