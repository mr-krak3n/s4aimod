"""The templates of templates/ against doubles of the game modules.

They do not prove they work in the game: only that they inject what is configured without
duplicating and that unconfigured they touch nothing.
"""

import glob
import os
import runpy
import sys
import types
import unittest
from unittest import mock

TEMPLATES = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "templates")


class Slots:
    """Double of ImmutableSlots."""

    def __init__(self, values=None, **kwargs):
        self.__dict__.update(values or {}, **kwargs)

    def clone_with_overrides(self, **kwargs):
        return Slots(dict(self.__dict__, **kwargs))


class Manager:
    def __init__(self):
        self._tuned_classes = {}
        self.callbacks = []

    def get(self, tuning_id):
        return self._tuned_classes.get(tuning_id)

    def add_on_load_complete(self, callback):
        self.callbacks.append(callback)


class DefinitionManager(Manager):
    def refresh_build_buy_tag_cache(self, refresh_definition_cache=True):
        pass

    def get_definitions_for_tags_gen(self, tags):
        return [Slots(cls=t) for t in self._tuned_classes.values()
                if set(tags) & set(getattr(t, "tags", ()))]


class Game:
    def __init__(self):
        kinds = ("OBJECT", "INTERACTION", "SNIPPET", "ACTION", "TRAIT", "BUFF", "REWARD", "SPELL", "RECIPE")
        self.types = types.SimpleNamespace(**{k: k for k in kinds})
        self.managers = {k: Manager() for k in kinds}
        self.managers["OBJECT"] = DefinitionManager()
        self.logger = mock.Mock()
        self.tracker = types.SimpleNamespace(
            SATISFACTION_STORE_ITEMS={"old": 1},
            SatisfactionAwardTypes=types.SimpleNamespace(MONEY=0, BUFF=1))
        services = self._module(
            "services", get_instance_manager=self.managers.__getitem__,
            definition_manager=lambda: self.managers["OBJECT"])
        log = self._module("sims4.log", Logger=lambda *a, **k: self.logger)
        resources = self._module("sims4.resources", Types=self.types,
                                 Key=lambda *a: a)
        collections = self._module("sims4.collections", FrozenAttributeDict=dict,
                                   make_immutable_slots_class=lambda keys: Slots)
        localization = self._module("sims4.localization",
                                    _create_localized_string=lambda key: ("text", key))
        self.book = type("SpellbookHelper", (), {"view_spellbook": lambda self, context=None: "shown"})
        self.spellbook_tuning = types.SimpleNamespace(CATEGORY_DATAS=())
        self.interaction_manager = type("InteractionInstanceManager", (),
                                        {"_use_animation_constraint_cache": lambda self: None})
        categories = types.SimpleNamespace(WITCH_UNTAMED_SPELL=3, WITCH_POTION=4)
        self.modules = {m.__name__: m for m in (
            self._module("spells"),
            self._module("spells.spellbook", SpellbookHelper=self.book),
            self._module("ui"),
            self._module("interactions"),
            self._module("interactions.interaction_instance_manager",
                         InteractionInstanceManager=self.interaction_manager),
            self._module("ui.book_tuning", BookCategoryDisplayType=categories),
            self._module("ui.spellbook_tuning", SpellbookTuning=self.spellbook_tuning),
            services, log, resources, collections, localization,
            self._module("sims4", log=log, resources=resources, collections=collections,
                         localization=localization),
            self._module("sims4.tuning"),
            self._module("sims4.tuning.instance_manager", InstanceManager=Manager),
            self._module("tag", Tag=types.SimpleNamespace(Func_Computer=5)),
            self._module("buffs"),
            self._module("buffs.tunable", BuffReference=Slots),
            self._module("satisfaction"),
            self._module("satisfaction.satisfaction_tracker", SatisfactionTracker=self.tracker))}

    @staticmethod
    def _module(name, **attrs):
        module = types.ModuleType(name)
        module.__dict__.update(attrs)
        return module

    def add(self, kind, tuning_id, **attrs):
        tuning = type("Tuning_{}".format(tuning_id), (), attrs)
        self.managers[kind]._tuned_classes[tuning_id] = tuning
        return tuning

    def run(self, name, **config):
        """Loads the template, configures it and fires the injection twice."""
        view = self.book.view_spellbook
        cache = self.interaction_manager._use_animation_constraint_cache
        with mock.patch.dict(sys.modules, self.modules):
            namespace = runpy.run_path(os.path.join(TEMPLATES, name + ".py"))
        hooked = [(c.__globals__, lambda m=m, c=c: c(m))
                  for m in self.managers.values() for c in m.callbacks]
        wrapper = self.book.view_spellbook
        if wrapper is not view:
            # Does not wait for the tuning load: wraps the opening of the book
            hooked.append((wrapper.__globals__, lambda: wrapper(self.book())))
        cache_wrapper = self.interaction_manager._use_animation_constraint_cache
        if cache_wrapper is not cache:
            # Wraps the animation cache step: acts on the interactions
            hooked.append((cache_wrapper.__globals__,
                           lambda: cache_wrapper(self.managers["INTERACTION"])))
        assert len(hooked) == 1, hooked
        namespace, trigger = hooked[0]
        unknown = set(config) - set(namespace)
        assert not unknown, unknown
        namespace.update(config)
        trigger()
        trigger()
        if self.logger.exception.called:
            raise AssertionError("la plantilla registró una excepción")


class TemplatesTest(unittest.TestCase):
    def setUp(self):
        self.game = Game()

    def test_empty_configuration_changes_nothing(self):
        for path in glob.glob(os.path.join(TEMPLATES, "*.py")):
            with self.subTest(template=os.path.basename(path)):
                game = Game()
                game.add("OBJECT", 14965, _super_affordances=(), _phone_affordances=(),
                         _relation_panel_affordances=())
                before = dict(game.tracker.SATISFACTION_STORE_ITEMS)
                game.run(os.path.basename(path)[:-3])
                self.assertEqual(game.tracker.SATISFACTION_STORE_ITEMS, before)
                self.assertFalse(game.logger.error.called, game.logger.error.call_args)

    def test_interactions_to_objects_by_each_selector(self):
        sa = self.game.add("INTERACTION", 1)
        known = self.game.add("INTERACTION", 2)
        by_id = self.game.add("OBJECT", 10, _super_affordances=())
        by_sa = self.game.add("OBJECT", 11, _super_affordances=(known,))
        by_name = self.game.add("OBJECT", 12, _super_affordances=(sa,))
        by_tag = self.game.add("OBJECT", 13, _super_affordances=(), tags=(5,))
        other = self.game.add("OBJECT", 14, _super_affordances=())
        self.game.run("interactions_to_objects", INTERACTION_IDS=(1,), OBJECT_IDS=(10,),
                      WITH_AFFORDANCE_ID=2, NAME_CONTAINS="Tuning_12", TAGS=("Func_Computer",))
        self.assertEqual(by_id._super_affordances, (sa,))
        self.assertEqual(by_sa._super_affordances, (known, sa))
        self.assertEqual(by_name._super_affordances, (sa,))
        self.assertEqual(by_tag._super_affordances, (sa,))
        self.assertEqual(other._super_affordances, ())

    def test_interactions_to_object_classes(self):
        base = type("Base", (), {})
        sa = self.game.add("INTERACTION", 1)
        manager = self.game.managers["OBJECT"]
        derived = type("Derived", (base,), {"_super_affordances": ()})
        manager._tuned_classes[10] = derived
        other = self.game.add("OBJECT", 11, _super_affordances=())
        fake = self.game._module("fake_objects", Base=base)
        with mock.patch.dict(sys.modules, {"fake_objects": fake}):
            self.game.run("interactions_to_object_classes",
                          CLASSES=("fake_objects.Base",), INTERACTION_IDS=(1,))
        self.assertEqual(derived._super_affordances, (sa,))
        self.assertEqual(other._super_affordances, ())

    def test_interactions_to_sim_lists(self):
        for name, attr in (("interactions_to_sims", "_super_affordances"),
                           ("interactions_to_phones", "_phone_affordances"),
                           ("interactions_to_relationship_panel", "_relation_panel_affordances")):
            game = Game()
            sa = game.add("INTERACTION", 1)
            sim = game.add("OBJECT", 14965, **{attr: ()})
            game.run(name, INTERACTION_IDS=(1,))
            self.assertEqual(getattr(sim, attr), (sa,))

    def test_missing_id_is_reported_and_the_rest_injected(self):
        sa = self.game.add("INTERACTION", 1)
        mixers = self.game.add("SNIPPET", 3, value=())
        self.game.run("mixer_interactions", AFFORDANCE_LIST_IDS=(3,), INTERACTION_IDS=(9, 1))
        self.assertEqual(mixers.value, (sa,))
        self.assertTrue(self.game.logger.error.called)

    def test_loot_actions(self):
        money = types.SimpleNamespace(get_simoleon_delta=None)
        target = self.game.add("ACTION", 1, loot_actions=("a",), _simoleon_loot=None)
        self.game.add("ACTION", 2, loot_actions=("a", money))
        self.game.run("loot_actions", ADDITIONS={1: (2,)})
        self.assertEqual(target.loot_actions, ("a", money))
        self.assertEqual(target._simoleon_loot, [money])

    def test_random_loot_actions(self):
        entry = Slots(action="x", weight=1)
        target = self.game.add("ACTION", 1, random_loot_actions=(), _simoleon_loot=None)
        self.game.add("ACTION", 2, random_loot_actions=(entry,))
        self.game.run("random_loot_actions", ADDITIONS={1: (2,)})
        self.assertEqual(target.random_loot_actions, (entry,))

    def test_states(self):
        def component(*states):
            return Slots(state=Slots(_tuned_values=Slots(states=states, state_triggers=())))

        self.game.add("OBJECT", 1, _components=component("new"))
        target = self.game.add("OBJECT", 2, _components=component("old"))
        self.game.run("states_to_objects", DONOR_OBJECT_ID=1, OBJECT_IDS=(2,))
        self.assertEqual(target._components.state._tuned_values.states, ("old", "new"))

    def test_components_are_added_only_where_missing(self):
        for name, attr in (("name_component_to_objects", "name"),
                           ("object_relationships_to_objects", "object_relationships")):
            game = Game()
            game.add("OBJECT", 1, _components=Slots(**{attr: "donated"}))
            empty = game.add("OBJECT", 2, _components=Slots(**{attr: None}))
            used = game.add("OBJECT", 3, _components=Slots(**{attr: "own"}))
            game.run(name, DONOR_OBJECT_ID=1, OBJECT_IDS=(2, 3))
            self.assertEqual(getattr(empty._components, attr), "donated")
            self.assertEqual(getattr(used._components, attr), "own")

    def test_lockable_objects(self):
        sa = self.game.add("INTERACTION", 1)
        locking = Slots(_tuned_values=Slots(super_affordances=frozenset()))
        self.game.add("OBJECT", 2, _components=Slots(object_locking_component=locking))
        self.game.run("lockable_object_interactions", INTERACTION_IDS=(1,), OBJECT_IDS=(2,))
        self.assertEqual(locking._tuned_values.super_affordances, frozenset((sa,)))

    def test_service_npcs_to_phone_list(self):
        old, new = Slots(service_npc="butler"), Slots(service_npc="own")
        target = self.game.add("INTERACTION", 1, service_npcs=(old,))
        self.game.add("INTERACTION", 2, service_npcs=(new, Slots(service_npc="butler")))
        self.game.run("service_npcs_to_phone_list", DONOR_INTERACTION_IDS=(2,),
                      TARGET_INTERACTION_IDS=(1,))
        self.assertEqual(target.service_npcs, (old, new))

    def test_buffs_to_trait(self):
        buff = self.game.add("BUFF", 1)
        trait = self.game.add("TRAIT", 2, buffs=())
        self.game.run("buffs_to_trait", ADDITIONS={2: ((1, 7),)})
        self.assertEqual(len(trait.buffs), 1)
        self.assertIs(trait.buffs[0].buff_type, buff)
        self.assertEqual(trait.buffs[0].buff_reason, ("text", 7))

    def test_satisfaction_rewards(self):
        reward = self.game.add("REWARD", 1)
        self.game.run("satisfaction_store_rewards", REWARDS={1: (500, "BUFF")})
        item = self.game.tracker.SATISFACTION_STORE_ITEMS[reward]
        self.assertEqual((item.cost, item.award_type), (500, 1))
        self.assertIn("old", self.game.tracker.SATISFACTION_STORE_ITEMS)

    def test_recipes_to_interactions(self):
        target = self.game.add("INTERACTION", 1, recipes=("a",))
        recipe = self.game.add("RECIPE", 5)
        self.game.run("recipes_to_interactions", TARGET_INTERACTION_IDS=(1,), RECIPE_IDS=(5,))
        self.assertEqual(target.recipes, ("a", recipe))

    def test_purchase_list_options(self):
        target = self.game.add("INTERACTION", 1, purchase_list_option=("a",))
        self.game.add("INTERACTION", 2, purchase_list_option=("b",))
        self.game.run("purchase_list_options", TARGET_INTERACTION_IDS=(1,),
                      DONOR_INTERACTION_IDS=(2,))
        self.assertEqual(target.purchase_list_option, ("a", "b"))

    def test_picker_categories(self):
        dialog = Slots(_tuned_values=Slots(categories=()))
        self.game.add("INTERACTION", 1, picker_dialog=dialog)
        self.game.run("picker_dialog_categories", TARGET_INTERACTION_IDS=(1,),
                      CATEGORIES=(("Func_Computer", (2, 3), 4),))
        category, = dialog._tuned_values.categories
        self.assertEqual((category.tag, category.tooltip, category.disabled_tooltip),
                         (5, ("text", 4), None))

    def test_spellbook_entries(self):
        first = self.game.add("SPELL", 1, guid64=1)
        last = self.game.add("SPELL", 2, guid64=2)
        new = self.game.add("SPELL", 3, guid64=3)
        data = Slots(content=Slots(category_type=3, entries=(first, last)))
        other = Slots(content=Slots(category_type=4, entries=()))
        self.game.spellbook_tuning.CATEGORY_DATAS = (data, other)
        self.game.run("spellbook_entries", ENTRIES=(("WITCH_UNTAMED_SPELL", 3, 1),))
        for _ in range(2):
            self.assertEqual(self.game.book().view_spellbook(), "shown")
        self.assertEqual(data.content.entries, (first, new, last))
        self.assertEqual(other.content.entries, ())

    def test_affordances_to_buffs(self):
        sa = self.game.add("INTERACTION", 1)
        empty = dict(super_affordances=frozenset(), target_super_affordances=(),
                     actor_mixers={}, provided_mixers={})
        buff = self.game.add("BUFF", 2, **dict(empty, actor_mixers={"si": frozenset("a")}))
        self.game.add("BUFF", 3, **dict(empty, target_super_affordances=("t",),
                                        actor_mixers={"si": frozenset("b")}))
        self.game.run("affordances_to_buffs", BUFF_IDS=(2,), SUPER_AFFORDANCE_IDS=(1,),
                      DONOR_BUFF_IDS=(3,))
        self.assertEqual(buff.super_affordances, frozenset((sa,)))
        self.assertEqual(buff.target_super_affordances, ("t",))
        self.assertEqual(buff.actor_mixers, {"si": frozenset("ab")})

    def test_tests_to_test_sets(self):
        target = self.game.add("SNIPPET", 1, test=[("rank1",), ("rank2",)])
        self.game.add("SNIPPET", 2, test=[("unlocked",)])
        self.game.add("SNIPPET", 3, test=[("other",)])
        self.game.run("tests_to_test_sets", NEW_GROUPS={1: (3,)}, EXTRA_TESTS={1: ((2, (1,)),)})
        self.assertEqual(target.test, [("rank1",), ("rank2", "unlocked"), ("other",)])

    def test_unlocks_to_trait_fixups(self):
        spell = self.game.add("SPELL", 1)
        action = Slots(potential_unlocks=("own",), number_of_unlocks_to_grant=1)
        self.game.add("TRAIT", 2, sim_info_fixup_actions=(Slots(), action))
        self.game.run("unlocks_to_trait_fixups", UNLOCKS={2: (("SPELL", (1,)),)})
        self.assertEqual(action.potential_unlocks, ("own", spell))
        self.assertEqual(action.number_of_unlocks_to_grant, 2)

    def test_objects_to_creation_interactions(self):
        old = Slots(weight="rank3", definition=Slots(id=10))
        data = Slots(definitions=(old,))
        extra = Slots(_tuned_values=Slots(creation_data=data))
        outcome = Slots(get_basic_extras_gen=lambda: iter((Slots(), extra)))
        self.game.add("INTERACTION", 1, outcome=outcome)
        definition = Slots(id=20)
        self.game.managers["OBJECT"]._tuned_classes[20] = definition
        self.game.run("objects_to_creation_interactions", ADDITIONS={1: ((20, 10),)})
        self.assertEqual([(e.weight, e.definition.id) for e in data.definitions],
                         [("rank3", 10), ("rank3", 20)])

    def test_outcomes_to_interactions(self):
        target = self.game.add("INTERACTION", 1, outcome=Slots(_tested_outcomes=("own",)))
        self.game.add("INTERACTION", 2, outcome=Slots(_tested_outcomes=("new",)))
        self.game.run("outcomes_to_interactions", ADDITIONS={1: (2,)})
        self.assertEqual(target.outcome._tested_outcomes, ("own", "new"))

    def test_tests_to_interactions(self):
        class Tests(list):
            """Double of TestList: copies the list when built."""

            def __init__(self, items=()):
                super().__init__(items)
                self.run_list = list(self)

        original = Tests(("own",))
        target = self.game.add("INTERACTION", 1, test_globals=original)
        self.game.add("INTERACTION", 2, test_globals=Tests(("own", "new")))
        self.game.run("tests_to_interactions", ADDITIONS={1: (2,)})
        self.assertEqual(target.test_globals.run_list, ["own", "new"])
        self.assertEqual(original, ["own"])

    def test_loot_to_interactions(self):
        loaded = []
        factory = types.SimpleNamespace(
            on_affordance_loaded_callback=lambda affordance, extra: loaded.append((affordance, extra)))
        plain = Slots(factory=None)
        with_callback = Slots(factory=factory)

        def add(cls, extra):
            cls._additional_basic_extras = (cls._additional_basic_extras or []) + [extra]

        target = self.game.add("INTERACTION", 1, _additional_basic_extras=None,
                               add_additional_basic_extra=classmethod(add))
        self.game.add("INTERACTION", 2, basic_extras=(plain, with_callback))
        self.game.run("loot_to_interactions", ADDITIONS={1: (2,)})
        self.assertEqual(target._additional_basic_extras, [plain, with_callback])
        self.assertEqual(loaded, [(target, with_callback)])

    def test_animation_constraints_to_interactions(self):
        own = self.game.add("INTERACTION", 1, _auto_constraints=None,
                            _auto_constraint_is_canonical=False)
        self.game.add("INTERACTION", 2, _auto_constraints={"actor": "lie"},
                      _auto_constraint_is_canonical=True)
        self.game.run("animation_constraints_to_interactions", DONORS={1: 2})
        self.assertEqual(own._auto_constraints, {"actor": "lie"})
        self.assertTrue(own._auto_constraint_is_canonical)


if __name__ == "__main__":
    unittest.main()
