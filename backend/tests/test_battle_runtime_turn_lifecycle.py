"""Real-runtime counterexamples derived from the original turn machine.

The fixture substitutes local design rows only; preparation, actions, effect
ticks, death handling, deferred removal, and turn advancement use PvpBattle.
No captured match or desired winner is an input to these cases.
"""
import unittest
from dataclasses import replace

from backend.tests.test_arena_special_integration import add_unit, buff, context
from battle_engine.damage import CriticalMode
from battle_engine.special_effects import DeathZoneState


class RuntimeTurnLifecycleTests(unittest.TestCase):
    def run_one_red_turn(self, battle):
        battle.turn = 2
        battle.settings.spTurnAddPvPCount = 0
        with self.assertRaisesRegex(RuntimeError, 'watchdog'):
            battle.run(max_turns=2)
        self.assertEqual(battle.turn, 3)

    def test_end_turn_releases_summon_killed_by_dot(self):
        """125F -> 1243 -> 1244 -> Unit EAE precedes the next turn."""
        battle = context()
        battle.tables.add_buff(buff(101, 'StatBuff', buffApplyType=2,
                                   buffTurn=4, buffValue=0.))
        dot = battle.tables.add_buff(buff(102, 'DotDamage', subType=1,
                                         buffTurn=2, buffValue=1.))
        add_unit(battle, 1, 'blue', 3)
        enemy = add_unit(battle, 2, 'red', 0, buff_ids=[101])
        spawn = add_unit(battle, 5000, 'blue', 0, hp=10, char_type=4)
        battle.apply(enemy, spawn, dot)

        self.run_one_red_turn(battle)

        self.assertTrue(spawn.is_dead())
        self.assertEqual(spawn.char_id, 0)
        self.assertIsNone(battle.grids['blue'][0])

    def test_end_turn_flushes_children_of_expired_aura(self):
        """125E -> 123F -> Unit E75 flushes Aura1398's E76 queue."""
        battle = context()
        battle.tables.add_buff(buff(101, 'StatBuff', buffApplyType=2,
                                   buffTurn=4, buffValue=0.))
        child = battle.tables.add_buff(buff(202, 'StatBuff', buffTurn=10,
                                           buffValue=.5))
        aura = battle.tables.add_buff(buff(201, 'Aura', buffTurn=1,
                                          AddBuffId=202))
        aura = replace(aura, additional=child)
        owner = add_unit(battle, 1, 'blue', 0, shape=6)
        ally = add_unit(battle, 2, 'blue', 1)
        add_unit(battle, 3, 'red', 0, buff_ids=[101])
        battle.apply(owner, owner, aura)
        self.assertEqual((owner.get_stat(3), ally.get_stat(3)), (30, 30))

        self.run_one_red_turn(battle)

        self.assertFalse(any(effect.row.id == 201 for effect in owner.effects))
        self.assertEqual([(unit.char_id, effect.row.id)
                          for unit in (owner, ally)
                          for effect in unit.effects], [])
        self.assertEqual((owner.get_stat(3), ally.get_stat(3)), (20, 20))

    def test_action_end_clears_dead_aura_owner_and_its_live_child(self):
        """1241 -> EC4 -> EA4 clears dead ordinary units at action end."""
        battle = context()
        battle.tables.add_buff(buff(101, 'DotDamage', subType=1,
                                   buffValue=10.))
        child = battle.tables.add_buff(buff(202, 'StatBuff', buffTurn=10,
                                           buffValue=.5))
        aura = battle.tables.add_buff(buff(201, 'Aura', buffTurn=10,
                                          AddBuffId=202))
        aura = replace(aura, additional=child)
        actor = add_unit(battle, 1, 'blue', 0, buff_ids=[101])
        owner = add_unit(battle, 2, 'red', 0, shape=6)
        ally = add_unit(battle, 3, 'red', 1)
        battle.apply(owner, owner, aura)
        self.assertEqual(ally.get_stat(3), 30)

        battle.prepare('blue')
        battle.act(actor)

        self.assertTrue(owner.is_dead())
        self.assertEqual([effect.row.id for effect in owner.effects], [])
        self.assertEqual([effect.row.id for effect in ally.effects], [])
        self.assertEqual(ally.get_stat(3), 20)

    def test_owner_effect_flushes_aura_children_before_enemy_damage(self):
        """Math1158 flushes the acting team after each owner effect root."""
        battle = context()
        battle.tables.add_buff(buff(101, 'BuffGroupCancel', buffApplyType=2,
                                   subType=0, buffValue=99.))
        battle.tables.add_buff(buff(102, 'DotDamage', subType=1))
        child = battle.tables.add_buff(buff(202, 'StatBuff', buffTurn=10,
                                           buffValue=.5))
        aura = battle.tables.add_buff(buff(201, 'Aura', buffTurn=10,
                                          AddBuffId=202, buffGroup=[99]))
        aura = replace(aura, additional=child)
        actor = add_unit(battle, 1, 'blue', 0, buff_ids=[101, 102])
        target = add_unit(battle, 2, 'red', 0)
        battle.apply(actor, actor, aura)
        self.assertEqual(actor.get_stat(3), 30)

        battle.prepare('blue')
        battle.act(actor)

        damage = [event for event in battle.trace
                  if event['kind'] == 'damage' and event['buff'] == 102]
        self.assertEqual([event['damage'] for event in damage], [20])
        self.assertEqual(target.hp, 80)

    def test_action_terminal_completes_machine_turn_boundary(self):
        """1260 checks the win; 125E still flushes, adds SP and advances."""
        battle = context()
        battle.settings.spTurnAddPvPCount = 3
        battle.tables.add_buff(buff(101, 'DotDamage', subType=1,
                                   buffValue=10.))
        add_unit(battle, 1, 'blue', 0, buff_ids=[101])
        add_unit(battle, 2, 'red', 0)

        outcome = battle.run(max_turns=1)

        self.assertEqual(outcome.winner, 'blue')
        self.assertEqual(outcome.final_turn, 2)
        self.assertEqual({team: resource.current
                          for team, resource in battle.sp.items()},
                         {'blue': 13, 'red': 13})

    def test_dot_terminal_completes_machine_turn_boundary(self):
        """125F effect deaths are followed by the rest of 125E."""
        battle = context()
        battle.turn = 2
        battle.settings.spTurnAddPvPCount = 3
        battle.tables.add_buff(buff(101, 'StatBuff', buffApplyType=2,
                                   buffTurn=4, buffValue=0.))
        dot = battle.tables.add_buff(buff(102, 'DotDamage', subType=1,
                                         buffTurn=2, buffValue=10.))
        blue = add_unit(battle, 1, 'blue', 0)
        red = add_unit(battle, 2, 'red', 0, buff_ids=[101])
        battle.apply(red, blue, dot)

        outcome = battle.run(max_turns=2)

        self.assertEqual(outcome.winner, 'red')
        self.assertEqual(outcome.final_turn, 3)
        self.assertEqual({team: resource.current
                          for team, resource in battle.sp.items()},
                         {'blue': 13, 'red': 13})

    def test_end_turn_resets_all_creator_critical_modes_before_any_dot(self):
        """125F -> 11EE resets both teams before 11EF visits RED first."""
        battle = context()
        battle.tables.add_buff(buff(101, 'StatBuff', buffApplyType=2,
                                   buffTurn=4, buffValue=0.))
        dot = battle.tables.add_buff(buff(102, 'DotDamage', buffTurn=2))
        creator = add_unit(battle, 1, 'blue', 0)
        creator.base = (100, 20, 0, 0., 0., 0., 1., 0., 0.)
        creator.critical_mode = CriticalMode.ACTIVE
        target = add_unit(battle, 2, 'red', 0, buff_ids=[101])
        battle.apply(creator, target, dot)

        self.run_one_red_turn(battle)

        damage = [event for event in battle.trace
                  if event['kind'] == 'damage' and event['buff'] == 102]
        self.assertEqual([(event['damage'], event['critical'])
                          for event in damage], [(20, False)])

    def test_death_zone_ticks_before_boundary_sp_addition(self):
        """125F ticks zones; 125E adds SP only after 125F returns."""
        battle = context()
        battle.tables.add_buff(buff(101, 'StatBuff', buffApplyType=2,
                                   buffTurn=4, buffValue=0.))
        add_unit(battle, 1, 'blue', 0)
        add_unit(battle, 2, 'red', 0, buff_ids=[101])
        battle.death_zones = {('blue', 1): [DeathZoneState(301, False, 1)]}

        class ObservedTrace(list):
            # Observe actual PvpBattle events without replacing a battle method.
            def append(self, event):
                if event['kind'] == 'sp' and event.get('reason') == 'turn boundary':
                    event = dict(event, zone_count_at_event=len(battle.death_zones))
                super().append(event)

        battle.trace = ObservedTrace()

        self.run_one_red_turn(battle)

        boundaries = [event for event in battle.trace
                      if event['kind'] == 'sp'
                      and event.get('reason') == 'turn boundary']
        self.assertEqual([event['zone_count_at_event']
                          for event in boundaries], [0, 0])


if __name__ == '__main__':
    unittest.main()
