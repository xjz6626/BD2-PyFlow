"""Original1118 empty-queue fallback must not activate owned breakthrough.

Seed5521's original client red103 action exposed this regression. The test
constructs its own team from installed designs and never reads a match result.
"""
from dataclasses import replace
from types import SimpleNamespace as NS
import unittest

from backend.tests.test_battle_runtime_graph_integration import (
    DATA, PvpBattle, default_tables, mirror_input)


@unittest.skipUnless((DATA / 'current-design-protocol.pb').is_file(),
                     'Installed design catalog is not available')
class EmptyQueueRuntimeTests(unittest.TestCase):
    def battle(self, *, explicit_queue):
        tables = default_tables()
        inputs = mirror_input(tables, 103, True, count=1)
        actor = inputs.blue.actors[0]
        self.assertEqual(actor.costume.burst_level, 3)
        if not explicit_queue:
            actor = replace(actor, deck=NS(position=actor.deck.position,
                sequence=actor.deck.sequence, costume_seq=()))
            inputs = replace(inputs, blue=replace(inputs.blue, actors=(actor,)))
        battle = PvpBattle(tables, inputs)
        battle.sp['blue'].current = 20
        return battle, battle.teams['blue'][0]

    def test_empty_queue_uses_zero_burst_despite_owned_level_three(self):
        battle, actor = self.battle(explicit_queue=False)
        battle.prepare('blue')
        self.assertEqual(actor.selected_skill[1].action.charged_sp, 1)
        self.assertEqual(actor.current_burst_level, 0)
        self.assertEqual(battle.sp['blue'].current, 19)
        battle.act(actor)
        self.assertEqual([(e.row.id, e.parameters.value) for e in actor.effects],
                         [(103501, .9), (103502, .7)])

    def test_explicit_queue_still_selects_requested_burst(self):
        battle, actor = self.battle(explicit_queue=True)
        battle.prepare('blue')
        self.assertEqual(actor.selected_skill[1].action.charged_sp, 5)
        self.assertEqual(actor.selected_skill[1].action.burst_sp, 4)
        self.assertEqual(actor.current_burst_level, 3)
        self.assertEqual(battle.sp['blue'].current, 15)
        battle.act(actor)
        self.assertAlmostEqual(actor.effects[0].parameters.value, 1.3)
        self.assertAlmostEqual(actor.effects[1].parameters.value, 1.5)


if __name__ == '__main__':
    unittest.main()
