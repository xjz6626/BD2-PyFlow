import sys
import unittest
from pathlib import Path
from types import SimpleNamespace as N

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from battle_engine.combatant import Combatant
from battle_engine.effects import EffectParameters, EffectState
from battle_engine.passive_effects import (immune_group_matches, effect_immunity,
    duration_change_applies, chain_addition, chain_limit, chain_multiplier,
    reset_chain, change_cooldown)


def effect(kind, *, value=0, magic=0, stat=0, subtype=0, stacks=1, creator=None):
    row = N(classType=kind, statType=stat, subType=subtype,
        overLapMax=5 if stacks > 1 else 0, overLapCount=stacks)
    return EffectState(row, EffectParameters(value, magic, 1, stacks, 0, row.overLapMax), creator)


class PassiveImmunityTests(unittest.TestCase):
    def tables(self, kind, subtype=0, group=0):
        row = N(buffClassType=[kind], buffSubType=[subtype], buffGroupType=[group])
        return N(rows=lambda _: {1: row})

    def row(self, kind, *, subtype=1, count=0, groups=()):
        return N(classType=kind, subType=subtype, buffCountType=count, buffGroup=groups)

    def test_knockback_is_movement_only_and_permanent_counts_ignore_immunity(self):
        self.assertEqual(immune_group_matches(self.tables('KnockBack'), 1, self.row('KnockBack')), 1)
        self.assertEqual(immune_group_matches(self.tables('StatBuff'), 1, self.row('StatBuff')), 2)
        for count in (2, 3):
            self.assertEqual(immune_group_matches(self.tables('StatBuff'), 1,
                self.row('StatBuff', count=count)), 0)

    def test_cancel_zero_fields_are_exact_values_instead_of_wildcards(self):
        tables = self.tables('BuffGroupCancel')
        self.assertEqual(immune_group_matches(tables, 1, self.row('BuffGroupCancel', subtype=1)), 0)
        self.assertEqual(immune_group_matches(tables, 1, self.row('BuffGroupCancel', subtype=0)), 0)
        self.assertEqual(immune_group_matches(tables, 1,
            self.row('BuffGroupCancel', subtype=0, groups=[0])), 2)

    def test_innate_immunity_precedes_live_effects_and_bad_arrays_fail(self):
        target = N(innate_immunity=1, effects=[effect('Immune', value=2)])
        self.assertEqual(effect_immunity(self.tables('KnockBack'), target, self.row('KnockBack')), 1)
        malformed = N(rows=lambda _: {1: N(buffClassType=['StatBuff'], buffSubType=[], buffGroupType=[0])})
        with self.assertRaisesRegex(ValueError, 'parallel array'):
            immune_group_matches(malformed, 1, self.row('StatBuff'))


class PassiveDurationAndCooldownTests(unittest.TestCase):
    def test_duration_filters_use_creator_identity_and_ordinary_maker_count(self):
        owner, caster, other = object(), object(), object()
        row = N(buffMakerType=0, buffCountType=0, buffType=0)
        buff = N(row=row, creator=owner)
        change = N(row=N(subType=0), creator=caster)
        self.assertTrue(duration_change_applies(change, buff, owner))
        buff.creator = other
        self.assertFalse(duration_change_applies(change, buff, owner))
        change.row.subType, row.buffType, buff.creator = 2, 1, caster
        self.assertTrue(duration_change_applies(change, buff, owner))
        row.buffMakerType = 5
        self.assertFalse(duration_change_applies(change, buff, owner))

    def test_unlisted_duration_subtype_falls_through_source_switch(self):
        change = N(row=N(subType=-1), creator=None)
        buff = N(row=N(buffMakerType=0, buffCountType=0, buffType=0), creator=None)
        self.assertTrue(duration_change_applies(change, buff, object()))
        buff.row.buffCountType = 1
        self.assertFalse(duration_change_applies(change, buff, object()))

    def target(self):
        return N(skill_state=N(current_costume=1, last_used={1: 3, 2: 7}),
                 cooldown_recorded={1: 4, 2: 5, 9: 99})

    def test_cooldown_current_all_and_repeat_modes(self):
        target = self.target()
        change_cooldown(target, 0, -2, repeat_count=3)
        self.assertEqual(target.skill_state.last_used, {1: -3, 2: 7})
        change_cooldown(target, 11, 2, repeat_count=3)
        self.assertEqual(target.skill_state.last_used, {1: -1, 2: 9})
        change_cooldown(target, 2, -50, repeat_count=3)
        self.assertEqual(target.skill_state.last_used, {1: -1, 2: 9})

    def test_zero_all_clears_recorded_orphans_and_current_zero_is_local(self):
        target = self.target()
        change_cooldown(target, 10, 0)
        self.assertEqual(target.skill_state.last_used, {2: 7})
        self.assertEqual(target.cooldown_recorded, {2: 5, 9: 99})
        change_cooldown(target, 1, 0)
        self.assertEqual(target.skill_state.last_used, {})
        self.assertEqual(target.cooldown_recorded, {})


class PassiveChainTests(unittest.TestCase):
    def test_chain_addition_and_keepers_use_client_decimal_integer_conversion(self):
        value = .9999999999999999
        actor = N(effects=[effect('ChainBuff', subtype=0, value=value)])
        target = N(chain=5, effects=[effect('ChainBuff', subtype=1, value=value),
            effect('ChainKeeperBuff', value=value)])
        self.assertEqual(chain_addition(actor, target), 2)
        reset_chain(target)
        self.assertEqual(target.chain, 1)

    def test_limit_uses_unstacked_value_and_keeper_never_creates_chain(self):
        target = N(chain=1, effects=[effect('ChainLimit', value=3.9, stacks=3),
            effect('ChainKeeperBuff', value=5)])
        self.assertEqual(chain_limit(target), 2)
        reset_chain(target)
        self.assertEqual(target.chain, 1)
        target.effects.clear()
        reset_chain(target)
        self.assertEqual(target.chain, 0)
        self.assertEqual(chain_limit(target), 2147483647)

    def test_chain_bonus_uses_recipient_and_actor_channels(self):
        actor = N(effects=[effect('ChainBonusBuff', subtype=0, value=.25),
            effect('ChainBonusBuff', subtype=1, value=99),
            effect('ChainBonusBuff', subtype=2, value=.125)])
        target = N(chain=4, effects=[effect('ChainBonusBuff', subtype=0, value=99),
            effect('ChainBonusBuff', subtype=1, value=.5),
            effect('ChainBonusBuff', subtype=2, value=.125)])
        self.assertEqual(chain_multiplier(actor, target, N(chainDamageValue=.125)), 5.5)


class PassivePressureTests(unittest.TestCase):
    def unit(self, effects):
        unit = Combatant(identity=1, hp=100, char_id=1, element=2)
        unit.effects = effects
        unit.additive, unit.relative = {3: .25}, {3: .5}
        return unit

    def test_no_pressure_reads_distinct_accumulators(self):
        unit = self.unit([effect('StatBuff', stat=3, value=99)])
        self.assertEqual(unit.buff_stat(3), .25)
        self.assertEqual(unit.buff_stat(3, relative=True), .5)

    def test_pressure_recomputes_positive_negative_and_global_death_time_level(self):
        death = effect('DeathTime', value=.25)
        death.death_time_stacks = 2
        unit = self.unit([effect('StatBuff', stat=3, value=.5),
            effect('StatBuff', stat=3, value=-.25), death,
            effect('Pressure', value=.5)])
        unit.death_time_level = 3
        self.assertEqual(unit.buff_stat(3), .375)
        self.assertEqual(unit.buff_stat(3, relative=True), .375)

    def test_pressure_uses_element_virtual_stat_and_blood_has_no_hp_channel(self):
        unit = self.unit([effect('ElementBuff', subtype=2, value=.5),
            effect('Pressure', value=.5)])
        self.assertEqual(unit.buff_stat(5), .25)
        unit.element = 1
        self.assertEqual(unit.buff_stat(5), 0)
        unit.effects = [effect('BloodBlessing', stat=1, value=.5),
            effect('StatBuff', stat=1, value=-.125), effect('Pressure', value=.5)]
        self.assertEqual(unit.buff_stat(1), -.125)


if __name__ == '__main__':
    unittest.main()
