"""Execution regression tests. These are unit tests, NOT client IL parity."""
import sys
import json
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from battle_engine.actions import SkillState, TeamSP
from battle_engine.combatant import Combatant
from battle_engine.effects import EffectDefinition, EffectParameters, EffectState, burst_parameters
from battle_engine.conditions import condition_matches
from battle_engine.random import f32
from battle_engine.runtime import PvpBattle
from battle_engine.targeting import UnsupportedBattleMechanism


def row(**kw):
    values = dict(id=1, classType='BuffParent', subType=1, statType=3,
        buffApplyType=0, ownerType=0, AddBuffId=0, conditionAddBuffId=0,
        buffConditionId=0, buffCountType=0, buffTurn=2, buffValue=.5,
        magicValue=.1, overLapCount=1, overLapMax=0, overLapRedeucePerTurn=0,
        buffType=0, buffMakerType=0, buffGroup=[])
    values.update(kw)
    return NS(**values)


def effect(**kw):
    r = row(**kw)
    return EffectState(r, EffectParameters.from_table(r))


def unit(identity=1, hp=100, team='blue'):
    settings = NS(AtkMin=0, AtkMax=100000, DefMin=-1, DefMax=.9,
        CriMin=0, CriMax=1, CriDMin=0, CriDMax=100, CriRatio=2)
    return Combatant(identity=identity, char_id=identity, hp=hp, team=team,
        base=(100, 20, 30, .1, .2, .5, 1, .5, .3), settings=settings,
        skill_state=SkillState(identity))


class CounterTests(unittest.TestCase):
    def test_dodge_original_client_il_vectors(self):
        fixture=json.loads((Path(__file__).parent/'fixtures/dodge-vectors.json').read_text())
        for case in fixture['cases']:
            e=effect(classType='Dodge',subType=case['subtype'],buffCountType=case['count_type'],
                buffTurn=case['turns'],buffValue=case['value'],magicValue=case['magic'])
            for step in case['steps']:
                if step['op']=='success':e.dodge_successes+=1
                if step['op']=='processed' and e.row.subType==1:e.elapsed+=1
                if step['op']=='tick':e.tick()
                self.assertAlmostEqual(e.dodge_rate,step['rate'])
                self.assertEqual(e.expired,step['expired'])

    def test_burst_channels_preserve_float_and_integer_conversion(self):
        tables=NS(rows=lambda _: {(1,1):NS(burstBuff=[0],valueType=[10,12,20,30],
            buffOrder=[0,0,0,0],modifyValue=[f32(.2),f32(3.9),f32(.3),f32(.4)]),
            (1,2):NS(burstBuff=[0],valueType=[10],buffOrder=[0],modifyValue=[f32(.2)])})
        costume=NS(id=1)
        main=burst_parameters(tables,costume,0,2)
        self.assertEqual((main.value,main.turns),(f32(.2)+f32(.2),3))
        self.assertEqual(burst_parameters(tables,costume,0,2,child='add').value,f32(.3))
        self.assertEqual(burst_parameters(tables,costume,0,2,child='condition').value,f32(.4))
        self.assertEqual(burst_parameters(tables,costume,1,2).value,0)

    def test_hit_counter_does_not_tick_with_turns(self):
        e = effect(buffCountType=1)
        e.tick()
        self.assertEqual(e.elapsed, 0)
        e.on_hit()
        self.assertFalse(e.expired)
        e.on_hit()
        self.assertTrue(e.expired)

    def test_normal_counter_is_independent(self):
        e = effect(buffCountType=5)
        e.tick(); e.on_hit()
        self.assertEqual(e.elapsed, 0)
        e.on_normal_attack(); e.on_normal_attack()
        self.assertTrue(e.expired)

    def test_permanent_counts_do_not_expire(self):
        for count in (2, 3):
            e = effect(buffCountType=count, buffTurn=0)
            for _ in range(5):
                e.tick(); e.on_hit(); e.on_normal_attack()
            self.assertFalse(e.expired)

    def test_instant_uses_unmodified_table_duration(self):
        r = row(buffTurn=0)
        e = EffectState(r, EffectParameters(.5, 0, 5, 0, 0, 0))
        self.assertTrue(e.instant)
        self.assertFalse(effect(buffTurn=2).instant)

    def test_stack_refresh_caps_remaining_and_resets_elapsed(self):
        e = effect(overLapCount=2, overLapMax=3, overLapRedeucePerTurn=1)
        e.tick(); e.after_execute(); e.refresh(10)
        self.assertEqual((e.elapsed, e.remaining_stacks, e.value), (0, 3, 1.5))

    def test_consumed_stack_expiry(self):
        e = effect(buffTurn=10, overLapCount=1, overLapMax=3, overLapRedeucePerTurn=1)
        e.after_execute()
        self.assertTrue(e.expired)


class ExecutionTests(unittest.TestCase):
    def battle(self):
        b = PvpBattle.__new__(PvpBattle)
        b.turn, b.trace = 1, []
        b.settings = NS(chainMaxCount=100)
        b.teams = {'blue': [unit()], 'red': [unit(2, team='red')]}
        b.sp = {t: TeamSP(5, 20) for t in b.teams}
        return b

    def test_hp_storage_clamped_and_death_resolves_at_boundary(self):
        b = self.battle()
        actor, target = b.teams['blue'][0], b.teams['red'][0]
        target.effects.append(effect())
        b.hurt(actor, target, 1000, 0, False)
        self.assertEqual(target.hp, 0)
        self.assertEqual(len(target.effects), 1)  # ECB retains ordinary corpse effects.
        self.assertFalse(any(e['kind']=='death' for e in b.trace))
        b.settle_death(target)
        self.assertEqual(len([e for e in b.trace if e['kind']=='death']), 1)
        b.hurt(actor, target, 1000, 0, False)
        self.assertEqual(len([e for e in b.trace if e['kind']=='death']), 1)

    def test_repeated_normal_hits_retain_chain_within_turn(self):
        # E46 updates a dodge dictionary, not chain. E44 increments chain.
        b = self.battle()
        actor, target = b.teams['blue'][0], b.teams['red'][0]
        for _ in range(3):
            b.hit(actor, target)
        self.assertEqual(target.chain, 3)

    def test_skill_target_lookup_uses_costume_skill_group(self):
        b = self.battle()
        actor, front = b.teams['blue'][0], b.teams['red'][0]
        rear = unit(3, team='red')
        actor.position = 0
        actor.skill_state.current_costume = 103
        actor.selected_skill = (NS(id=103, level=5), NS(attack_range=0, attack_range_count=0), ())
        b.grids = {'blue': [actor] + [None] * 11,
                   'red': [front, None, None, rear] + [None] * 8}
        data = {('CostumeTable', 103): NS(skillGroupId=501, targetType=0),
                ('SkillTable', (501, 5)): NS(targetType=1, mainTargetType=0)}
        b.tables = NS(get=Mock(side_effect=lambda table, key: data[table, key]))
        self.assertEqual(b.targets(actor), [rear])
        b.tables.get.assert_any_call('SkillTable', (501, 5))

    def test_hit_consumes_count_buff(self):
        b = self.battle()
        actor, target = b.teams['blue'][0], b.teams['red'][0]
        target.effects.append(effect(buffCountType=1, buffTurn=1))
        b.hit(actor, target)
        self.assertEqual(target.effects, [])

    def test_dodge_rng_boundary_and_success_decay(self):
        b=self.battle();a,t=b.teams['blue'][0],b.teams['red'][0]
        b.rng=NS(next_int=Mock(return_value=70))
        self.assertFalse(b.dodges(a,t));b.rng.next_int.assert_not_called()
        e=effect(classType='Dodge',subType=0,buffValue=.7,magicValue=.2)
        t.effects.append(e)
        self.assertTrue(b.dodges(a,t))  # Client >= includes the exact boundary.
        self.assertEqual(e.dodge_successes,1)
        self.assertFalse(b.dodges(a,t))
        e.row.buffValue=2
        b.rng.next_int.reset_mock()
        self.assertTrue(b.dodges(a,t));b.rng.next_int.assert_not_called()

    def test_dodged_skill_repeat_skips_all_effects_and_hit_counters(self):
        b=self.battle();a,t=b.teams['blue'][0],b.teams['red'][0]
        t.effects.append(effect(classType='Dodge',subType=1,buffValue=1,buffTurn=1,buffCountType=1))
        d=row(classType='DotDamage',subType=0)
        a.selected_skill=(NS(id=1),NS(repeat_count=2,action=NS(costume_id=1),burst_cooldown_decrease=0),
                          [EffectDefinition(d,EffectParameters.from_table(d),0)])
        b.targets=lambda _: [t]
        b.apply=Mock();b.hit=Mock()
        b.act(a)
        self.assertEqual(b.apply.call_count,1)
        self.assertEqual(b.hit.call_count,1)
        self.assertFalse(t.effects)

    def test_stat_counter_runs_once_after_surviving_hit_without_recursion(self):
        b=self.battle();a,t=b.teams['blue'][0],b.teams['red'][0]
        b.settings.HpMaxLimit=100000
        e=effect(classType='WoundedAddBuff',subType=0,statType=1,buffValue=.35)
        e.creator=t;t.effects.append(e)
        b.damage=Mock(return_value=(35,False))
        b.hit(a,t)
        self.assertEqual(a.hp,65)
        self.assertEqual(b.damage.call_args.args,(t,a,35))
        self.assertEqual(t.chain,1)
        self.assertEqual(sum(v['kind']=='counter' for v in b.trace),1)
        t.hp=0;b.hit(a,t)
        self.assertEqual(b.damage.call_count,1)

    def test_zero_counter_skips_damage_and_critical_randomness(self):
        b=self.battle();a,t=b.teams['blue'][0],b.teams['red'][0]
        e=effect(classType='WoundedAddBuff',subType=0,statType=1,buffValue=0)
        e.creator=t;t.effects.append(e)
        b.damage=Mock(return_value=(1,False))
        b.hit(a,t)
        b.damage.assert_not_called()
        self.assertEqual(a.hp,100)
        self.assertFalse(any(v['kind']=='counter' for v in b.trace))

    def test_disallowed_mechanisms_fail_before_dispatch(self):
        b = self.battle()
        for change in [dict(classType='UnknownEffect'), dict(AddBuffId=3), dict(buffConditionId=4),
            dict(classType='Barrier',subType=3), dict(classType='EnhancedDamage',subType=17),
            dict(classType='BuffParent',subType=10), dict(buffCountType=8)]:
            with self.subTest(change=change), self.assertRaises(UnsupportedBattleMechanism):
                b.check_effect(row(**change))

    def test_sp_steal_has_two_separate_clamps(self):
        b = self.battle()
        e = effect(classType='SkillPointBuff', subType=1, buffValue=30, magicValue=30)
        e.creator = b.teams['blue'][0]
        b.execute(b.teams['red'][0], e)
        self.assertEqual((b.sp['blue'].current, b.sp['red'].current), (20, 0))

    def test_barrier_does_not_intercept_true_damage(self):
        b = self.battle()
        b.settings.minAttackDamage = 1
        b.settings.chainDamageValue = .1
        a, t = b.teams['blue'][0], b.teams['red'][0]
        t.effects.append(effect(classType='Barrier',subType=0,buffValue=1))
        self.assertEqual(b.damage(a,t,80,dtype='true'), (80,False))

    def test_simultaneous_annihilation_blue_defeat_precedence(self):
        b = self.battle()
        for units in b.teams.values():
            units[0].hp = 0
        self.assertEqual(b.winner(), 'red')

    def test_watchdog_cannot_fabricate_winner(self):
        b = self.battle()
        with self.assertRaisesRegex(RuntimeError, 'without a computed winner'):
            b.run(max_turns=0)

    def test_critical_overflow_and_runtime_caps(self):
        u = unit()
        u.additive[7] = 1.5
        self.assertEqual(u.get_stat(7), 1)
        self.assertEqual(u.get_stat(8), 3)
        self.assertEqual(u.get_stat(4), 0)

    def test_dispel_excludes_group_not_quantity(self):
        b = self.battle()
        a, t = b.teams['blue'][0], b.teams['red'][0]
        removable = effect(subType=5)
        excluded = effect(id=2,subType=5,buffGroup=[9000])
        permanent = effect(id=3,subType=5,buffCountType=2)
        t.effects[:] = [removable,excluded,permanent]
        cancel = effect(classType='BuffGroupCancel',subType=1,magicValue=9000)
        cancel.creator = a
        b.execute(t,cancel)
        self.assertEqual(t.effects,[excluded,permanent])

    def test_energy_guard_absorbs_in_registration_order(self):
        b = self.battle()
        a,t = b.teams['blue'][0],b.teams['red'][0]
        s1,s2 = effect(classType='EnergyGuard',subType=0),effect(classType='EnergyGuard',subType=0,id=2)
        s1.energy,s2.energy = 30,20
        t.effects[:] = [s1,s2]
        b.hurt(a,t,75,0,False)
        self.assertEqual(t.hp,75)
        self.assertEqual(b.trace[-1]['hp_damage'],25)
        # Whole original EDA removes depleted shields inside the receiver.
        self.assertEqual(t.effects,[])

    def test_pure_damage_bypasses_energy(self):
        b = self.battle()
        a,t = b.teams['blue'][0],b.teams['red'][0]
        shield = effect(classType='EnergyGuard',subType=0)
        shield.energy = 100
        t.effects[:] = [shield]
        b.hurt(a,t,50,0,False,bypass_energy=True)
        self.assertEqual((t.hp,shield.energy),(50,100))

    def test_energy_creation_uses_creator_stat_and_truncation(self):
        b = self.battle()
        b.settings.HpMaxLimit = 100000
        a,t = b.teams['blue'][0],b.teams['red'][0]
        e = effect(classType='EnergyGuard',subType=0,statType=1,buffValue=.3333,ownerType=0)
        e.creator=a
        b.initialize_energy(t,e)
        self.assertEqual((e.energy,e.max_energy),(33,33))

    def test_vulnerability_adds_to_category_and_filters_type(self):
        b = self.battle()
        a,t = b.teams['blue'][0],b.teams['red'][0]
        t.effects[:] = [effect(classType='Vulnerable',subType=0,buffValue=.5),
                       effect(classType='Vulnerable',subType=1,buffValue=.25),
                       effect(classType='Vulnerable',subType=2,buffValue=.75)]
        self.assertEqual(b.vulnerability(a,t,None),.75)

    def test_conditional_replacement_chain_is_next_hit(self):
        class Condition:
            id=42;logicalType=0;chainMore=15;chainLess=0;chainMultiple=0
            def ListFields(self):return []
        t=unit()
        t.chain=13
        self.assertFalse(condition_matches(Condition(),t))
        t.chain=14
        self.assertTrue(condition_matches(Condition(),t))

    def test_transformation_keeps_original_costume_and_does_not_refresh(self):
        b=self.battle();a=b.teams['blue'][0]
        r=row(classType='Transformation',buffApplyType=2,buffValue=67802,buffTurn=6)
        d=EffectDefinition(r,EffectParameters.from_table(r),0)
        b.apply(a,a,d,1)
        self.assertEqual(a.effects[0].transformation_costume,a.skill_state.current_costume)
        a.effects[0].tick()
        b.apply(a,a,d,1)
        self.assertEqual(len(a.effects),1)
        self.assertEqual(a.effects[0].elapsed,1)

    def test_field_replaces_reapplies_and_expires_without_stacking(self):
        b=self.battle();a,t=b.teams['blue'][0],b.teams['red'][0]
        b.grids={k:v+[None]*11 for k,v in b.teams.items()}
        r=row(id=10,classType='BattleAreaBuff',buffApplyType=2,buffValue=35,magicValue=0,buffTurn=0,buffMakerType=5)
        child=row(id=11,classType='StatBuff',statType=3,buffValue=.6,buffTurn=3,buffMakerType=5)
        data={('BuffTable',10):r,('BuffTable',11):child,('BattleFieldBuffTable',35):NS(buffID=11,teamType=1)}
        b.tables=NS(get=lambda table,key:data[table,key])
        b.apply(a,a,EffectDefinition(r,EffectParameters.from_table(r),0),1)
        self.assertEqual(a.relative[3],.6);self.assertFalse(t.effects)
        for age in (1,2):
            for u in (a,t):u.area_elapsed=age
            b.refresh_area('red')
            self.assertEqual(a.relative[3],.6);self.assertEqual(len(a.effects),1)
            self.assertIs(a.effects[0].creator,a)
        a.area_elapsed=t.area_elapsed=3
        b.refresh_area('blue')
        self.assertFalse(a.effects);self.assertEqual(a.relative[3],0)
        # Opponent replacement clears the old friendly stat contribution.
        b.apply(t,t,EffectDefinition(r,EffectParameters.from_table(r),0),1)
        self.assertFalse(a.effects);self.assertEqual(t.relative[3],.6)

    def test_field_target_team_policies_and_unsupported_child(self):
        b=self.battle();a,t=b.teams['blue'][0],b.teams['red'][0]
        b.grids={k:v+[None]*11 for k,v in b.teams.items()}
        r=row(id=10,classType='BattleAreaBuff',buffValue=35,magicValue=0,buffTurn=0)
        child=row(id=11,classType='StatBuff',statType=3,buffValue=.6,buffTurn=3,buffMakerType=5)
        f=NS(buffID=11,teamType=0)
        data={('BuffTable',10):r,('BuffTable',11):child,('BattleFieldBuffTable',35):f}
        b.tables=NS(get=lambda table,key:data[table,key])
        b.apply(t,t,EffectDefinition(r,EffectParameters.from_table(r),0),1)
        self.assertEqual([len(u.effects) for u in (a,t)],[1,1])
        f.teamType=2;b.refresh_area('red')
        self.assertEqual([len(u.effects) for u in (a,t)],[1,0])
        child.classType='Summon'
        with self.assertRaises(UnsupportedBattleMechanism):b.area_program(r)

    def test_conditional_main_sub_target_uses_fixed_range_order(self):
        class Condition:
            id=21;logicalType=0;chainMore=0;chainLess=0;chainMultiple=0;subTarget=1;mainTarget=0
            def ListFields(self):return []
        t=unit();t.target_role='main'
        self.assertFalse(condition_matches(Condition(),t))
        t.target_role='sub'
        self.assertTrue(condition_matches(Condition(),t))


if __name__ == '__main__':
    unittest.main()
