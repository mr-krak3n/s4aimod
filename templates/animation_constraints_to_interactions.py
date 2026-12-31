"""Template: give your own interactions the posture and place of a game interaction.

The game does not compute from the animation the constraints (`_auto_constraints`) of the
interactions of a mod: it reads them from a cache made for its own. Without them, an interaction
that requires an object posture is discarded without warning, and the Sim does not know where to stand.
They are copied from a game interaction that uses the same animation.

Usage: copy to workspace/mods/<Mod>/scripts/<creator>_<mod>_animation_constraints_to_interactions.py
and fill in CONFIGURATION. Empty, it does nothing. IDs are the decimal tuning instances.
"""

import functools

import sims4.log
from interactions.interaction_instance_manager import InteractionInstanceManager

logger = sims4.log.Logger('animation_constraints', default_owner='s4aimod-cli')

# --- CONFIGURATION -----------------------------------------------------------

DONORS = {}     # {mod interaction: game interaction with the same animation}

# --- Injection ---------------------------------------------------------------


def _copy(manager):
    for target_id, donor_id in DONORS.items():
        target = manager.get(target_id)
        donor = manager.get(donor_id)
        if target is None or donor is None:
            logger.error('No existe la interacción {} o su donante {}', target_id, donor_id)
        elif not donor._auto_constraints:
            logger.error('La interacción {} no tiene postura que copiar', donor_id)
        else:
            target._auto_constraints = dict(donor._auto_constraints)
            target._auto_constraint_is_canonical = donor._auto_constraint_is_canonical


def _inject():
    original = InteractionInstanceManager._use_animation_constraint_cache

    @functools.wraps(original)
    def wrapper(self, *args, **kwargs):
        result = original(self, *args, **kwargs)
        try:
            _copy(self)
        except Exception:
            logger.exception('Falló la inyección')
        return result

    InteractionInstanceManager._use_animation_constraint_cache = wrapper


# The animation cache is applied after loading the tuning: that step is wrapped
_inject()
