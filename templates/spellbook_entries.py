"""Template: add spells and potions to the spellbook.

The book is completed just before it opens. It only shows them: learning them (practice, duel,
mentor, tomes) is added with random_loot_actions, tests_to_test_sets and
objects_to_creation_interactions.

Usage: copy to workspace/mods/<Mod>/scripts/<creator>_<mod>_spellbook_entries.py and fill in CONFIGURATION.
Empty, it does nothing. IDs are the decimal tuning instances (the `s` attribute).
"""

import services
import sims4.log
from sims4.resources import Types
from spells.spellbook import SpellbookHelper
from ui.book_tuning import BookCategoryDisplayType
from ui.spellbook_tuning import SpellbookTuning

logger = sims4.log.Logger('spellbook_entries', default_owner='s4aimod-cli')

# --- CONFIGURATION -----------------------------------------------------------

# ((category, instance, after), ...)
# category: WITCH_PRACTICAL_SPELL, WITCH_MISCHIEF_SPELL, WITCH_UNTAMED_SPELL or WITCH_POTION
#   (in WITCH_POTION the instance is that of the potion's recipe, not of a spell)
# after: instance after which it is placed, or None to put it at the end
ENTRIES = ()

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


def _add(category_data, entry, after):
    entries = list(category_data.content.entries)
    if entry in entries:
        return
    position = len(entries)
    for index, current in enumerate(entries):
        if after is not None and current.guid64 == after:
            position = index + 1
    entries.insert(position, entry)
    category_data.content = category_data.content.clone_with_overrides(entries=tuple(entries))


def _inject():
    for category, tuning_id, after in ENTRIES:
        resource_type = Types.RECIPE if category == 'WITCH_POTION' else Types.SPELL
        category_type = getattr(BookCategoryDisplayType, category)
        for entry in _get(resource_type, (tuning_id,)):
            for category_data in SpellbookTuning.CATEGORY_DATAS:
                if category_data.content.category_type == category_type:
                    _add(category_data, entry, after)


_original_view_spellbook = SpellbookHelper.view_spellbook


def _view_spellbook(self, *args, **kwargs):
    try:
        _inject()
    except Exception:
        logger.exception('Falló la inyección')
    return _original_view_spellbook(self, *args, **kwargs)


SpellbookHelper.view_spellbook = _view_spellbook
