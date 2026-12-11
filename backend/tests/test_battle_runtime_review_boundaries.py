"""Narrow final-review guards for original EC4 and1080/1260 boundaries."""
import unittest
from dataclasses import replace

from backend.tests.test_arena_special_integration import add_unit, buff, context


class RuntimeReviewBoundaryTests(unittest.TestCase):
    def test_ec4_only_clears_area_when_dead_unit_has_effects(self):
        """EC4 requires dead AND effects.Count>0 before EA4 clears area."""
        for has_effects in (False, True):
            with self.subTest(has_effects=has_effects):
                battle = context()
                owner = add_unit(battle, 1, 'blue', 0)
                if has_effects:
                    definition = battle.tables.add_buff(buff(301, 'BuffParent',
                                                             buffTurn=3))
                    battle.apply(owner, owner, definition)
                owner.area_buff_id = 999
                owner.area_creator_team = 'red'
                owner.area_elapsed = 4
                owner.hp = 0

                battle.clear_corpse_effects((owner,))

                expected = (0, '', 0) if has_effects else (999, 'red', 4)
                self.assertEqual((owner.area_buff_id, owner.area_creator_team,
                                  owner.area_elapsed), expected)
                self.assertEqual(owner.effects, [])

    def test_repeat_tail_defers_corpse_aura_cleanup_to_action_tail(self):
        """1080 has1254/aura/E75; only1260 has1241/EC4 corpse cleanup."""
        battle = context()
        child = battle.tables.add_buff(buff(402, 'StatBuff', buffTurn=10,
                                           buffValue=.5))
        aura = battle.tables.add_buff(buff(401, 'Aura', buffTurn=10,
                                          AddBuffId=402))
        aura = replace(aura, additional=child)
        actor = add_unit(battle, 1, 'blue', 0)
        owner = add_unit(battle, 2, 'red', 0, shape=6)
        ally = add_unit(battle, 3, 'red', 1)
        battle.apply(owner, owner, aura)
        owner.hp = 0
        battle.settle_death(owner)

        battle.flush_deferred(actor, action_end=False)

        self.assertTrue(any(e.row.id == 401 for e in owner.effects))
        self.assertEqual(ally.get_stat(3), 30)

        battle.flush_deferred(actor)

        self.assertEqual(owner.effects, [])
        self.assertEqual(ally.effects, [])
        self.assertEqual(ally.get_stat(3), 20)


if __name__ == '__main__':
    unittest.main()
