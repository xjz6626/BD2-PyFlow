"""Offline roster filter facts; no account or optional image dependencies."""
from pathlib import Path
import sys
from types import SimpleNamespace as NS
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'tools'))
from export_growth_catalog import growth_catalog


class GrowthCatalogTests(unittest.TestCase):
    def test_water_zero_rarity_and_stage_cap_come_from_exact_character_row(self):
        class Tables:
            def rows(self, name):
                return {
                    'CharTable': {10: NS(element=0, grade=5, charGrowthId=101),
                                  11: NS(element=0, grade=5, charGrowthId=102)},
                    'CharGrowthTable': {101: NS(maxLevel=20), 102: NS(maxLevel=40)},
                    'CostumeTable': {701: NS(maxLevel=5)},
                }[name]
        result = growth_catalog(Tables())
        self.assertEqual(result['elements'][0], dict(id=0, name='水'))
        self.assertEqual(result['characters']['10'], dict(element=0, rarity=5, level_cap=20, is_temporary=False))
        self.assertEqual(result['characters']['11']['level_cap'], 40)
        self.assertEqual(result['costumes']['701'], dict(level_cap=5))

    def test_unknown_growth_cap_is_not_fabricated(self):
        class Tables:
            def rows(self, name):
                return {'CharTable': {3: NS(element=4, grade=3, charGrowthId=999)},
                        'CharGrowthTable': {}, 'CostumeTable': {}}[name]
        self.assertIsNone(growth_catalog(Tables())['characters']['3']['level_cap'])

    def test_temporary_marker_matches_client_type_check(self):
        class Tables:
            def rows(self, name):
                return {
                    'CharTable': {6764: NS(element=0, grade=5, charGrowthId=1, type=0),
                                  16761: NS(element=0, grade=5, charGrowthId=1, type=1),
                                  777: NS(element=0, grade=5, charGrowthId=1, type=2)},
                    'CharGrowthTable': {1: NS(maxLevel=100)}, 'CostumeTable': {},
                }[name]
        rows = growth_catalog(Tables())['characters']
        self.assertFalse(rows['6764']['is_temporary'])
        self.assertTrue(rows['16761']['is_temporary'])
        self.assertFalse(rows['777']['is_temporary'])


if __name__ == '__main__':
    unittest.main()
