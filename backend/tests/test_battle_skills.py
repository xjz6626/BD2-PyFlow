import sys
import unittest
from pathlib import Path
from types import SimpleNamespace as N
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from battle_engine.skills import resolve_skill


class Tables:
    def __init__(self):
        self.data = {
            'CostumeTable': {1: N(skillGroupId=1)},
            'SkillTable': {(1, 5): N(buffId=[], cooldown=5, spReqCount=2,
                attackRange=0, attackRangeCount=0, repeatCount=3, skillUseRate=1)},
            'CostumeNodeTable': {
                (1, 1): N(nodeType=5, spDecreaseValue=3),
                (1, 2): N(nodeType=6, cooldownDecreaseValue=2),
                (1, 3): N(nodeType=7, attackRange=4, attackRangeCount=1),
                (1, 4): N(nodeType=7, attackRange=6, attackRangeCount=1)},
            'CostumeBurstTable': {
                (1, 1): N(spReqCount=2, cooldownDecreaseValue=1, modifyRepeatCount=2,
                           modifyAttackRange=25, modifyAttackRangeCount=1)}}

    def get(self, table, key):
        return self.data[table][key]

    def rows(self, table):
        return self.data[table]


class SkillConfigurationTests(unittest.TestCase):
    def resolve(self, nodes, burst=0, dynamic_cd=0):
        return resolve_skill(Tables(), N(id=1, level=5), active_node_ids=nodes,
             burst_level=burst, dynamic_sp_adjustment=0, dynamic_cooldown_decrease=dynamic_cd)

    def test_sp_clamp_precedes_dynamic_and_eligibility_burst(self):
        result = self.resolve([1], 1)
        self.assertEqual(result.action.eligibility_sp, 2)
        self.assertEqual(result.action.charged_sp, 1)
        self.assertEqual(result.action.burst_sp, 2)

    def test_cooldown_potential_and_history_reduction_are_separate(self):
        result = self.resolve([2], 1, 50)
        self.assertEqual(result.action.cooldown, 1)
        self.assertEqual(result.burst_cooldown_decrease, 1)

    def test_first_range_node_and_burst_override(self):
        result = self.resolve([3, 4])
        self.assertEqual((result.attack_range, result.attack_range_count), (4, 1))
        result = self.resolve([3, 4], 1)
        self.assertEqual((result.attack_range, result.attack_range_count), (25, 1))
        self.assertEqual(result.repeat_count, 5)

    def test_missing_node_does_not_get_silently_ignored(self):
        with self.assertRaises(KeyError):
            self.resolve([999])
