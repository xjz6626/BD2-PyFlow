import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from battle_engine.targeting import ActionUnit, main_target, next_actor, range_indices, UnsupportedBattleMechanism


class TargetingTests(unittest.TestCase):
    def test_hidden_fallback_is_global_not_per_column(self):
        grid = [None] * 12
        grid[1] = ActionUnit(1, 10, hidden=True)
        grid[2] = ActionUnit(2, 10)
        self.assertEqual(main_target(grid, 1), 2)
        grid[2].hp = 0
        self.assertEqual(main_target(grid, 1), 1)

    def test_skip_stays_in_column_even_with_only_one_unit(self):
        grid = [None] * 12
        grid[0] = ActionUnit(1, 10)
        grid[1] = ActionUnit(2, 10)
        grid[4] = ActionUnit(3, 10)
        self.assertEqual(main_target(grid, 0, skip=True), 0)
        self.assertEqual(main_target(grid, 1, skip=True), 4)

    def test_column_search_prefers_right_then_left(self):
        grid = [None] * 12
        grid[0] = ActionUnit(1, 10)
        grid[11] = ActionUnit(2, 10)
        self.assertEqual(main_target(grid, 1), 11)
        grid[11].hp = 0
        self.assertEqual(main_target(grid, 1), 0)
        grid[0].hp = 0
        self.assertEqual(main_target(grid, 1), -1)

    def test_action_order_is_supplied_sequence_not_grid_or_identity_sort(self):
        units = [ActionUnit(30, 0), ActionUnit(20, 10, action_block=1),
                 ActionUnit(10, 10, last_action_turn=3), ActionUnit(90, 10), ActionUnit(2, 10)]
        unit, index = next_actor(units, 3, 7)
        self.assertIs(unit, units[3])
        self.assertEqual(index, 8)
        self.assertEqual(unit.last_action_turn, 0)
        unit.last_action_turn = 3
        unit, index = next_actor(units, 3, index)
        self.assertIs(unit, units[4])
        unit.hp = 0
        self.assertEqual(next_actor(units, 3, index), (None, 9))

    def test_visit_order_and_edge_clipping(self):
        self.assertEqual(range_indices(4, 4, 1), [4, 5, 3, 7, 1])
        self.assertEqual(range_indices(0, 12, 1), [0, 1, 3, 4])
        self.assertEqual(range_indices(4, 25, 1), [4, 3, 5, 6, 7, 8])
        self.assertEqual(range_indices(4, 7, 2, red=True), [4, 5])
        self.assertEqual(range_indices(4, 4, 0), [4, 5, 3, 7, 1])

    def test_unknown_range_fails(self):
        with self.assertRaises(UnsupportedBattleMechanism):
            range_indices(0, 999, 1)


if __name__ == '__main__':
    unittest.main()
