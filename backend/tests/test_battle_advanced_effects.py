import sys
import unittest
from pathlib import Path
from types import SimpleNamespace as N

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from battle_engine.advanced_effects import (aura_update, aura_expiry_removals,
    chain_add_applications, buff_group_check_applications, buff_group_unit_count,
    reactive_damage_specs, reactive_damage_amount, dispatch_aura_update)
from battle_engine.effects import EffectDefinition, EffectParameters, EffectState


class Unit:
    def __init__(self, char_id, team='blue', *, dead=False, effects=()):
        self.char_id, self.team, self.dead = char_id, team, dead
        self.effects = list(effects)
        self.parent_subtypes = set()
        self.attack_type = 0

    def is_dead(self):
        return self.dead

    def get_stat(self, stat):
        return {1: 500, 2: 200, 3: 100}[stat]


def state(key=1, *, kind='Aura', subtype=0, value=10, magic=0, child=2,
          maker=0, groups=(), creator=None):
    row = N(id=key, classType=kind, subType=subtype, AddBuffId=child,
            magicValue=magic, buffMakerType=maker, buffGroup=groups,
            statType=3, overLapMax=0, overLapCount=0)
    parameters = EffectParameters(value, magic, 2, 0, 0, 0)
    additional = EffectDefinition(N(id=child), parameters, -1) if child else None
    definition = EffectDefinition(row, parameters, -1, additional=additional)
    return EffectState(row, parameters, creator, definition=definition)


class AdvancedEffectTests(unittest.TestCase):
    def test_aura_checks_id_across_creators_and_removes_first_only(self):
        owner, first, outside = Unit(1), Unit(2), Unit(3)
        owner.effects = [state(2, creator=Unit(9))]
        outside.effects = [state(2), state(2)]
        effect = state(creator=owner)
        result = aura_update(owner, effect, [owner, first, outside, Unit(0)], [owner, first])
        self.assertEqual(len(result.applications), 1)
        self.assertIs(result.applications[0].target, first)
        self.assertIsNone(result.applications[0].target_count)
        self.assertEqual(result.removals, ((outside, outside.effects[0]),))
        self.assertEqual(len(aura_expiry_removals(effect, [owner, first, outside])), 3)

    def test_aura_owner_exclusion_and_per_unit_operation_order(self):
        owner, ally = Unit(1), Unit(2)
        result = aura_update(owner, state(subtype=1), [owner, ally], [owner, ally])
        events = []
        dispatch_aura_update(result,
            apply=lambda c, t, d, n: events.append(('apply', t.char_id)),
            remove=lambda t, e: events.append(('remove', t.char_id)),
            clear_suppressed=lambda t, i: events.append(('clear', t.char_id)))
        self.assertEqual(events, [('clear', 1), ('clear', 2), ('apply', 2)])

    def test_chain_uses_design_selector_and_modified_child(self):
        owner, creator = Unit(1), Unit(2)
        effect = state(kind='ChainAddBuff', magic=0.9, creator=creator)
        applications = chain_add_applications(owner, effect, 3)
        self.assertEqual(len(applications), 3)
        self.assertIs(applications[0].creator, creator)
        self.assertIs(applications[0].definition, effect.definition.additional)
        self.assertTrue(all(request.target_count is None for request in applications))
        effect.row.magicValue = 1
        self.assertEqual(chain_add_applications(owner, effect, 3), ())

    def test_group_check_counts_units_once_and_relative_team(self):
        owner, ally, enemy, dead = Unit(1), Unit(2), Unit(3, 'red'), Unit(4, dead=True)
        for unit in (ally, enemy, dead):
            unit.effects = [state(groups=[10]), state(groups=[10])]
        owner.effects = [state(groups=[10], maker=5)]
        teams = {'blue': [owner, ally, dead], 'red': [enemy]}
        self.assertEqual(buff_group_unit_count(teams['blue'], 10), 1)
        for selector, expected in ((0, 2), (1, 1), (2, 1), (3, 0)):
            effect = state(kind='BuffGroupCheckAddBuff', value=10, magic=selector, creator=enemy)
            applications = buff_group_check_applications(owner, effect, teams)
            self.assertEqual(len(applications), expected)
            for request in applications:
                self.assertIs(request.creator, owner)
                self.assertIs(request.target, owner)
                self.assertIsNone(request.target_count)

    def test_dispatch_preserves_dynamic_recipient_count_sentinel(self):
        owner = Unit(1)
        effect = state(kind='ChainAddBuff', creator=owner)
        events = []
        from battle_engine.advanced_effects import dispatch_applications
        dispatch_applications(chain_add_applications(owner, effect, 2),
            lambda creator, target, definition, count: events.append(count))
        self.assertEqual(events, [None, None])

    def test_reactive_damage_is_post_damage_scaled_and_attack_prohibition_applies(self):
        owner, creator = Unit(1), Unit(2)
        owner.effects = [state(kind='HitCountReactiveBuff', value=.375, creator=creator)]
        specs = reactive_damage_specs(owner)
        self.assertEqual(len(specs), 1)
        self.assertEqual(specs[0].raw_damage, 100)
        self.assertEqual(reactive_damage_amount(specs[0], 9.999999), 3)
        owner.parent_subtypes.add(7)
        self.assertEqual(reactive_damage_specs(owner), ())


if __name__ == '__main__':
    unittest.main()
