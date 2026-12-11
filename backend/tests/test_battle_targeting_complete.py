import sys
import unittest
from pathlib import Path
from types import SimpleNamespace as NS

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from battle_engine.conditions import chain_gain, condition_matches
from battle_engine.targeting import (ActionUnit, next_turn_owner, owner_target_indices,
                                     range_indices, select_main_target)


def condition(**values):
    row = NS(id=1, logicalType=0, ListFields=lambda: [])
    vars(row).update(values)
    return row


def effect(**values):
    row = NS(id=1, classType='StatBuff', subType=0, buffType=0, buffMakerType=0, buffGroup=[])
    vars(row).update(values)
    return NS(row=row, value=1.0, stackable=False, stacks=1)


def target(**values):
    unit = NS(char_id=1, effects=[], element=0, attack_type=0, chain=0, target_role='main')
    vars(unit).update(values)
    return unit


class CompleteRangeTests(unittest.TestCase):
    def test_every_shape_matches_client_source_visit_order(self):
        # Frozen directly from the source oracle, main=4/count=2. Explicit
        # expected values keep this regression independent of implementation.
        expected = [
            [4], [4,7,10], [4,5,3], [4,7,1,10], [4,5,3,7,1,10],
            [4,6,8,0,2], [4,0,1,2,3,5,6,7,8,9,10,11], [4,3], [4,5],
            [4,6], [4,8], [4,1], [4,5,3,7,1,6,8,0,2], [4,7,5,3,10,8,6],
            [4,6,10,7], [4,8,10,7], [4,6,8], [4,7,3], [4,7,5],
            [4,6,7,8,9,10,11], [4], [4,3,5,6,7,8,10,0,1,2],
            [4,3,5,6,7,8,9,10,11,0,1,2], [4,8,0], [4,6,2],
            [4,3,5,6,7,8,9,10,11], [4,3,5,0,2],
            [4,7,10,3,6,9,5,8,11], [0,2,4,6,8,10],
            [4,3,5,6,7,8,9,10,11], [4,6,8,0,2,5,3,1], [4,6,8,10],
            [4,6,8,0,2,7,1,10], [4,6,7,8,9,10,11], [4,5,3,6,8,0,2],
            [4,7,10,9,11], [4,7,6,8,10]]
        for kind, indices in enumerate(expected):
            with self.subTest(kind=kind):
                self.assertEqual(range_indices(4, kind, 2), indices)

    def test_duplicate_center_and_replacement_are_preserved(self):
        self.assertEqual(range_indices(4, 14, 3), [4,6,10,7,4])
        self.assertEqual(range_indices(4, 27, 0), [])
        self.assertEqual(range_indices(5, 28, 0), [0,2,4,6,8,10])
        self.assertEqual(range_indices(4, 26, 1), [4,3,5,0,2])

    def test_asymmetric_shapes_mirror_only_horizontally(self):
        for left, right in ((7,8), (9,10), (14,15), (17,18), (23,24)):
            self.assertEqual(range_indices(4,left,2,red=True), range_indices(4,right,2))

    def test_client_invalid_range_access_cannot_use_python_negative_indexing(self):
        with self.assertRaises(IndexError):
            range_indices(0,14,4)


class CompleteSelectorTests(unittest.TestCase):
    def grid(self):
        grid = [None] * 12
        for i, sequence in ((0,4), (1,2), (3,1), (7,2)):
            grid[i] = ActionUnit(i + 1, 10)
            grid[i].sequence = sequence
            grid[i].parent_subtypes = set()
        return grid

    def test_fixed_target_ignores_dead_hidden_focus(self):
        grid = self.grid()
        grid[0].parent_subtypes = {3}
        self.assertEqual(select_main_target(grid,0,main_target_type=1,main_target_value=11),11)

    def test_focus_precedes_taunt_uses_min_sequence_and_last_tie(self):
        grid = self.grid()
        grid[3].parent_subtypes = {2}
        grid[1].parent_subtypes = grid[7].parent_subtypes = {3}
        grid[7].hidden = True
        self.assertEqual(select_main_target(grid,0),7)
        self.assertEqual(select_main_target(grid,0,sequence_limit=1),3)
        grid[3].hp = 0
        self.assertEqual(select_main_target(grid,0,sequence_limit=1),0)

    def test_next_owner_sequence_wrap_and_grid_tie(self):
        grid = self.grid()
        self.assertIs(next_turn_owner(grid,grid[3]),grid[1])
        self.assertIs(next_turn_owner(grid,grid[0]),grid[3])
        self.assertEqual(owner_target_indices(grid,grid[3],4),[1])
        self.assertEqual(owner_target_indices(grid,grid[3],2),[3])
        self.assertEqual(owner_target_indices(grid,grid[3],1),list(range(12)))


class CompleteConditionTests(unittest.TestCase):
    def test_list_fields_and_or_and(self):
        unit = target(effects=[effect(buffGroup=[1,2])])
        self.assertTrue(condition_matches(condition(buffGroup=[1,9]),unit))
        self.assertFalse(condition_matches(condition(logicalType=1,buffGroup=[1,9]),unit))
        self.assertTrue(condition_matches(condition(logicalType=1,buffGroup=[1,2]),unit))
        self.assertTrue(condition_matches(condition(element=[0],attackType=[1]),unit))
        self.assertFalse(condition_matches(condition(logicalType=1,element=[0],attackType=[1]),unit))
        self.assertTrue(condition_matches(condition(logicalType=1),unit))
        self.assertFalse(condition_matches(condition(),unit))

    def test_counts_use_objects_not_stacks_and_exclude_other_makers(self):
        a = effect(); a.stacks = 9
        b = effect(buffType=1)
        c = effect(buffMakerType=1)
        unit = target(effects=[a,b,c])
        self.assertFalse(condition_matches(condition(buffMore=2),unit))
        self.assertTrue(condition_matches(condition(buffless=2),unit))
        self.assertTrue(condition_matches(condition(Debuffless=2),unit))
        self.assertFalse(condition_matches(condition(buffless=2),target()))
        self.assertFalse(condition_matches(condition(buffless=1),unit))

    def test_buff_id_requires_first_matching_stackable_effect(self):
        a = effect(id=7); a.stackable = True; a.stacks = 3
        unit = target(effects=[a])
        self.assertTrue(condition_matches(condition(buffId=7,buffOverLapCount=3),unit))
        self.assertFalse(condition_matches(condition(buffId=7,buffOverLapCount=4),unit))
        unit.effects.insert(0,effect(id=7))
        self.assertFalse(condition_matches(condition(buffId=7,buffOverLapCount=1),unit))

    def test_chain_bonus_truncates_each_source_and_suppression(self):
        dealt = effect(classType='ChainBuff',subType=0); dealt.value = 1.9
        received = effect(classType='ChainBuff',subType=1); received.value = 2.9
        unit = target(effects=[received],chain=1)
        actor = target(effects=[dealt])
        self.assertEqual(chain_gain(unit,actor),3)
        self.assertTrue(condition_matches(condition(chainMultiple=5),unit,attacker=actor))
        self.assertFalse(condition_matches(condition(chainMultiple=5),unit,attacker=actor,suppress_chain=True))
        self.assertFalse(condition_matches(condition(chainMultiple=1),unit,attacker=actor))


if __name__ == '__main__':
    unittest.main()
