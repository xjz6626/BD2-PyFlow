"""Runtime regressions from installed ECB/FB1/FC2 and 1317/131A IL.

These tests exercise real PvpBattle methods with the small local design fixture;
they are regression checks, not a replacement for the independent native oracle.
No battle, targeting, effect, or death method is replaced by a test stub.
"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'backend'))

from backend.tests.test_arena_special_integration import add_unit, buff, context
from battle_engine.targeting import next_actor


class RuntimeActionSequenceTests(unittest.TestCase):
    def test_each_confirmed_death_immediately_renumbers_live_and_corpse_units(self):
        """ECB 0x06000ECB calls FB1/FC2 after each individual death."""
        battle = context()
        attacker = add_unit(battle, 10, 'blue', 0)
        units = [add_unit(battle, i + 1, 'red', i) for i in range(5)]
        expected = ((1, 5, 2, 3, 4), (4, 5, 1, 2, 3),
                    (4, 5, 1, 3, 2), (4, 5, 2, 3, 1))
        for victim_index, sequences in zip((1, 0, 3, 2), expected):
            with self.subTest(victim=units[victim_index].char_id):
                victim = units[victim_index]
                battle.hurt(attacker, victim, 1000, 0, False)
                self.assertFalse(battle.settle_death(victim))
                self.assertEqual(tuple(u.sequence for u in units), sequences)
                self.assertEqual(sorted(u.sequence for u in units), [1, 2, 3, 4, 5])
        # The original grid/roster is independent of the sortable action list.
        self.assertEqual(battle.teams['red'], units)
        self.assertEqual(battle.grids['red'][:5], units)

    def test_actor_selection_uses_current_order_and_does_not_repeat_acted_units(self):
        """12CA selects the updated list; 1260 marks the chosen actor acted."""
        battle = context()
        units = [add_unit(battle, i + 1, 'blue', i) for i in range(4)]
        enemy = add_unit(battle, 10, 'red', 0)
        for unit, sequence in zip(units, (3, 1, 4, 2)):
            unit.sequence = sequence
        battle.prepare('blue')
        actor, index = next_actor(battle.action_order('blue'), battle.turn, 0)
        self.assertIs(actor, units[1])
        battle.act(actor)
        self.assertEqual(actor.last_action_turn, battle.turn)

        battle.hurt(enemy, units[3], 1000, 0, False)
        battle.settle_death(units[3])
        self.assertEqual(tuple(u.sequence for u in units), (2, 1, 3, 4))
        actor, index = next_actor(battle.action_order('blue'), battle.turn, index)
        self.assertIs(actor, units[0])
        self.assertEqual(index, 2)
        battle.act(actor)

        battle.hurt(enemy, units[2], 1000, 0, False)
        battle.settle_death(units[2])
        actor, index = next_actor(battle.action_order('blue'), battle.turn, index)
        self.assertIsNone(actor)
        self.assertEqual(index, 2)
        self.assertEqual(battle.teams['blue'], units)

    def test_repeated_ordinary_corpse_settlement_still_runs_fb1(self):
        """ECB's object-only D58 guard is not a generic death-reported gate."""
        battle = context()
        attacker = add_unit(battle, 10, 'blue', 0)
        units = [add_unit(battle, i + 1, 'red', i) for i in range(3)]
        battle.hurt(attacker, units[0], 1000, 0, False)
        battle.settle_death(units[0])
        self.assertEqual(tuple(u.sequence for u in units), (3, 1, 2))

        # A separate HP write can precede that recipient's own EC5 callback.
        # Re-entering ordinary corpse ECB must inspect the current whole list.
        battle.hurt(attacker, units[1], 1000, 0, False)
        battle.settle_death(units[0])
        self.assertEqual(tuple(u.sequence for u in units), (3, 2, 1))
        self.assertEqual([e['char'] for e in battle.trace if e['kind'] == 'death'], [1])

    def test_repeated_lethal_skill_hits_reset_corpse_chain_before_hit_increment(self):
        """ECB D64(0) precedes E44's increment on every lethal/corpse hit."""
        battle = context()
        battle.tables.add_buff(buff(101, 'DotDamage', buffValue=10.))
        actor = add_unit(battle, 1, 'blue', 0, buff_ids=[101], repeat=2)
        target = add_unit(battle, 2, 'red', 0)
        battle.prepare('blue')
        battle.act(actor)
        self.assertTrue(target.is_dead())
        self.assertEqual(target.chain, 1)
        self.assertEqual([e['char'] for e in battle.trace if e['kind'] == 'death'], [2])

    def test_turn_start_resets_living_chains_on_both_teams_but_retains_corpses(self):
        """1317 excludes dead units before 131A reaches D65 chain reset."""
        battle = context()
        battle.settings.spTurnAddPvPCount = 0
        battle.settings.chainDamageValue = .1
        battle.tables.add_buff(buff(101, 'DotDamage', buffValue=10.))
        actor = add_unit(battle, 1, 'blue', 0, buff_ids=[101])
        blue_corpse = add_unit(battle, 2, 'blue', 1, hp=0)
        target = add_unit(battle, 3, 'red', 0)
        red_corpse = add_unit(battle, 4, 'red', 1, hp=0)
        actor.chain, blue_corpse.chain, target.chain, red_corpse.chain = 6, 7, 8, 9

        outcome = battle.run(max_turns=1)
        self.assertEqual((outcome.winner, outcome.final_turn), ('blue', 2))
        self.assertEqual((actor.chain, blue_corpse.chain, red_corpse.chain), (0, 7, 9))
        # Red is inactive this turn; its living target must still lose chain 8
        # before the actual damage formula reads it (200, rather than 360).
        self.assertEqual([e['damage'] for e in battle.trace if e['kind'] == 'damage'], [200])


if __name__ == '__main__':
    unittest.main()
