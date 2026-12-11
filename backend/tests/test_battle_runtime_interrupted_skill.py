"""Actual runtime counterexamples for original Math1080 early returns.

Original IL1080 returns at021D (revived) or024E (dead, not self-destructing),
before the033C critical reset and034F Math107F completion call. Math107F
normally clears the reservation through E68 and records cooldown through EAB.
Only local design rows are substituted; damage, counters, revival and action
completion all execute in PvpBattle.
"""
import unittest

from backend.tests.test_arena_special_integration import add_unit, buff, context
from battle_engine.damage import CriticalMode


class InterruptedSkillRuntimeTests(unittest.TestCase):
    def scenario(self, *, repeat=2, revival=False, counter=True):
        battle = context()
        battle.tables.add_buff(buff(101, 'DotDamage', subType=1))
        guard = battle.tables.add_buff(buff(201, 'WoundedAddBuff',
            subType=0, buffTurn=10, buffValue=1.))
        marker = battle.tables.add_buff(buff(301, 'StatBuff', buffTurn=10,
                                            buffValue=0.))
        actor = add_unit(battle, 1, 'blue', 0,
                         hp=10 if counter else 100,
                         buff_ids=[101], repeat=repeat)
        target = add_unit(battle, 2, 'red', 0)
        battle.apply(actor, actor, marker)
        if counter:
            battle.apply(target, target, guard)
        if revival:
            definition = battle.tables.add_buff(buff(401, 'Revival',
                buffTurn=10, buffValue=.5))
            battle.apply(actor, actor, definition)
        battle.prepare('blue')
        self.assertIsNotNone(actor.selected_skill)
        return battle, actor, target

    def test_dead_actor_on_next_repeat_skips_skill_completion(self):
        battle, actor, target = self.scenario()

        battle.act(actor)

        self.assertEqual((actor.hp, target.hp), (0, 80))
        self.assertEqual(actor.critical_mode, CriticalMode.CHECK)
        self.assertEqual(actor.skill_state.last_used, {})
        self.assertIsNotNone(actor.selected_skill)
        self.assertEqual(actor.selected_skill[0].id, 11)
        # The enclosing Engine1260 still runs1241/EC4 after Math1080 returns.
        self.assertEqual(actor.effects, [])
        self.assertTrue(any(event['kind'] == 'effect_end'
                            and event['buff'] == 301 for event in battle.trace))

    def test_revived_actor_on_next_repeat_skips_skill_completion(self):
        battle, actor, target = self.scenario(revival=True)

        battle.act(actor)

        self.assertEqual((actor.hp, target.hp), (50, 80))
        self.assertFalse(actor.revival_interrupted)
        self.assertEqual(actor.critical_mode, CriticalMode.CHECK)
        self.assertEqual(actor.skill_state.last_used, {})
        self.assertIsNotNone(actor.selected_skill)
        self.assertEqual(actor.selected_skill[0].id, 11)
        self.assertEqual(len([event for event in battle.trace
                              if event['kind'] == 'revival']), 1)

    def test_normal_two_repeat_completion_clears_reservation_and_records_use(self):
        battle, actor, target = self.scenario(counter=False)

        battle.act(actor)

        self.assertEqual((actor.hp, target.hp), (100, 60))
        self.assertEqual(actor.critical_mode, CriticalMode.NONE)
        self.assertEqual(actor.skill_state.last_used, {11: 1})
        self.assertIsNone(actor.selected_skill)

    def test_death_on_last_repeat_still_reaches_skill_completion(self):
        battle, actor, target = self.scenario(repeat=1)

        battle.act(actor)

        self.assertEqual((actor.hp, target.hp), (0, 80))
        self.assertEqual(actor.critical_mode, CriticalMode.NONE)
        self.assertEqual(actor.skill_state.last_used, {11: 1})
        self.assertIsNone(actor.selected_skill)
        self.assertEqual(actor.effects, [])


if __name__ == '__main__':
    unittest.main()
