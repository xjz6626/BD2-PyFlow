import json
import math
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from battle_engine import BattleRandom
from battle_engine.numeric import client_truncate, client_round
from battle_engine.inputs import team_source, BattleInputError
from battle_engine.modifiers import potential_modifiers, pictorial_modifiers, equipment_modifiers
from battle_engine.damage import CriticalMode, critical_decision, NormalDamageFactors, normal_damage

class RandomTests(unittest.TestCase):
    def test_original_client_il_vectors(self):
        cases = json.loads((Path(__file__).parent / 'fixtures/battle-random-vectors.json').read_text())
        for case in cases:
            rng = BattleRandom(int(case['seed']))
            for expected in case['values']:
                if case['kind'] == 'raw':
                    actual = rng.next_u64()
                else:
                    fn = rng.next_int if case['kind'] == 'int32' else rng.next_long
                    actual = fn(int(case['lower']), int(case['upper']))
                self.assertEqual(actual, int(expected), case)

    def test_restored_state_keeps_future_random_draws_identical(self):
        original = BattleRandom(13631)
        for _ in range(19):
            original.next_u64()
        restored = BattleRandom.restore(original.snapshot())
        self.assertEqual([original.next_u64() for _ in range(100)], [restored.next_u64() for _ in range(100)])
        self.assertEqual(original.draws, restored.draws)

    def test_invalid_seed_is_rejected(self):
        for seed in (-1, 1 << 64, True, 1.5):
            with self.assertRaises(ValueError):
                BattleRandom(seed)

class NumericTests(unittest.TestCase):
    def test_original_decimal_il_boundary_cases(self):
        cases = json.loads((Path(__file__).parent / 'fixtures/battle-numeric-vectors.json').read_text())
        for case in cases:
            self.assertEqual(client_truncate(float(case['value']), case['digits']), float(case['result']), case)

    def test_truncation_and_bankers_rounding_are_different_operations(self):
        self.assertEqual(client_truncate(123.455, 2), 123.45)
        self.assertEqual(client_truncate(-123.455, 2), -123.45)
        self.assertEqual(client_round(2.5, 0), 2.0)
        self.assertEqual(client_round(3.5, 0), 4.0)
        self.assertEqual(client_truncate(math.nan), 0)
        with self.assertRaises(OverflowError):
            client_truncate(math.inf)
        with self.assertRaises(ValueError):
            client_truncate(1.23, 7)

class InputTests(unittest.TestCase):
    def setUp(self):
        class Tables:
            def get(self, name, key):
                return SimpleNamespace(**({'uniqueCharId': 1} if name == 'CharTable' else {'useUniqueCharId': 1}))
        self.tables = Tables()
        self.characters = [pb.CharDBInfo(inven_index=10, id=14)]
        self.costumes = [pb.CostumeDBInfo(inven_index=20, id=103)]
        self.deck = [pb.PvpBattleUserDeckInfo(char_inven_index=10, costume_inven_index=20, position=1, sequence=1)]

    def test_input_is_frozen_from_own_current_messages(self):
        team = team_source(self.tables, self.deck, self.characters, self.costumes, [], [], [])
        self.characters[0].id = 999
        self.assertEqual(team.actors[0].character.id, 14)

    def test_missing_and_duplicate_references_fail(self):
        with self.assertRaises(BattleInputError):
            team_source(self.tables, self.deck, [], self.costumes, [], [], [])
        with self.assertRaises(BattleInputError):
            team_source(self.tables, self.deck * 2, self.characters, self.costumes, [], [], [])

    def test_pvp_gear_overrides_character_field_equipment(self):
        equip = [pb.EquipDBInfo(inven_index=30), pb.EquipDBInfo(inven_index=31, use_char=10)]
        override_type = pb.PvpBattleDeckInfoResponse.DESCRIPTOR.fields_by_name['attack_deck_item_info'].message_type.name
        override = getattr(pb, override_type)(char_inven_index=10, connect_potential_costume=103)
        override.equip_info.add(equip_inven_index=30)
        team = team_source(self.tables, self.deck, self.characters, self.costumes, equip, [], [], [override])
        self.assertEqual([e.inven_index for e in team.actors[0].equipment], [30])
        self.assertEqual(team.actors[0].connected_potential_costume, 103)

    def test_pvp_missing_saved_gear_is_empty_without_field_equipment_fallback(self):
        equip = [pb.EquipDBInfo(inven_index=30), pb.EquipDBInfo(inven_index=31, use_char=10)]
        override_type = pb.PvpBattleDeckInfoResponse.DESCRIPTOR.fields_by_name['attack_deck_item_info'].message_type.name
        override = getattr(pb, override_type)(char_inven_index=10, connect_potential_costume=103)
        for index in (999, 0, 30, 998):
            override.equip_info.add(equip_inven_index=index)
        before = override.SerializeToString()
        team = team_source(self.tables, self.deck, self.characters, self.costumes, equip, [], [], [override])
        self.assertEqual([e.inven_index for e in team.actors[0].equipment], [30])
        self.assertEqual(override.SerializeToString(), before)
        del override.equip_info[:]
        override.equip_info.add(equip_inven_index=999)
        team = team_source(self.tables, self.deck, self.characters, self.costumes, equip, [], [], [override])
        self.assertEqual(team.actors[0].equipment, ())
        self.assertEqual(team.actors[0].connected_potential_costume, 103)
        ordinary = team_source(self.tables, self.deck, self.characters, self.costumes, equip, [], [])
        self.assertEqual([e.inven_index for e in ordinary.actors[0].equipment], [31])

    def test_real_equipment_duplicates_still_fail_with_stale_references_present(self):
        equip = [pb.EquipDBInfo(inven_index=30)]
        override_type = pb.PvpBattleDeckInfoResponse.DESCRIPTOR.fields_by_name['attack_deck_item_info'].message_type.name
        override = getattr(pb, override_type)(char_inven_index=10)
        for index in (999, 30, 30):
            override.equip_info.add(equip_inven_index=index)
        with self.assertRaisesRegex(BattleInputError, 'equipment'):
            team_source(self.tables, self.deck, self.characters, self.costumes, equip, [], [], [override])
        del override.equip_info[-1]
        second = pb.PvpBattleUserDeckInfo(char_inven_index=11, costume_inven_index=21, position=2, sequence=2)
        second_override = getattr(pb, override_type)(char_inven_index=11)
        second_override.equip_info.add(equip_inven_index=30)
        with self.assertRaisesRegex(BattleInputError, 'equipment'):
            team_source(self.tables, self.deck+[second], self.characters+[pb.CharDBInfo(inven_index=11,id=14)],
                        self.costumes+[pb.CostumeDBInfo(inven_index=21,id=103)], equip, [], [], [override,second_override])

class ModifierTests(unittest.TestCase):
    def test_collection_assigns_last_entry_instead_of_summing(self):
        a, b = pb.PictorialBuffStatDBInfo(stat_type=2, stat_value=.2), pb.PictorialBuffStatDBInfo(stat_type=2, stat_value=.3)
        self.assertEqual(pictorial_modifiers([a, b])[1].percent, .3)

    def test_locked_nodes_apply_in_pvp_but_not_pve(self):
        class Tables:
            def rows(self, name):
                return {103: SimpleNamespace(charUniqueId=1)}
            def get(self, name, key):
                return SimpleNamespace(nodeType=2, statType=3, statValue=11)
        costume = pb.CostumeDBInfo(id=103, potential_id=[1], potential_lock_id=[1])
        self.assertEqual(potential_modifiers(Tables(), 1, [costume], 103, pvp=True)[2].additive, 11)
        self.assertEqual(potential_modifiers(Tables(), 1, [costume], 103, pvp=False)[2].additive, 0)

    def test_identical_main_and_sub_option_have_distinct_growth_rules(self):
        class Tables:
            def get(self, name, key):
                return SimpleNamespace(rankValue1=[], rankValue2=[], rankValue3=[], levelValue=[0, 2],
                                       growthValue=5.0, defaultValue=10.0)
        item = pb.EquipDBInfo()
        item.base_info.level = 1
        item.base_info.rank.extend([0, 0, 0])
        item.base_info.main_option.add(group_id=1, id=3)
        item.base_info.sub_option.add(group_id=1, id=3)
        self.assertEqual(equipment_modifiers(Tables(), [item], 0)[2].additive, 30)

class DamageTests(unittest.TestCase):
    def test_critical_check_uses_client_random_and_caches_result(self):
        rng = BattleRandom(13631)
        result = critical_decision(rng, .35, CriticalMode.CHECK)
        self.assertTrue(result.active)
        self.assertEqual(result.next_mode, CriticalMode.ACTIVE)
        self.assertEqual(rng.draws, 1)
        repeated = critical_decision(rng, .01, result.next_mode)
        self.assertTrue(repeated.active)
        self.assertEqual(rng.draws, 1)

    def test_forced_critical_does_not_draw_or_change_check_cache(self):
        rng = BattleRandom(1)
        result = critical_decision(rng, 0, CriticalMode.CHECK, forced=True)
        self.assertTrue(result.active)
        self.assertEqual(result.next_mode, CriticalMode.CHECK)
        self.assertEqual(rng.draws, 0)

    def test_damage_preserves_defense_element_and_truncation_order(self):
        factors = NormalDamageFactors(raw_damage=101.9, critical_active=True, critical_damage_rate=.5,
            defense=.1, vulnerability_multiplier=1.0, category_multiplier=1.0,
            apply_element=True, element_bonus=.5, additional_multiplier=1.0,
            target_damage_bonus=0, conditional_resonance_bonus=None, actor_special_bonus=None,
            target_special_multiplier=None, minimum_damage=1)
        result = normal_damage(factors)
        self.assertEqual(result.damage, 204)
        self.assertEqual(result.element_component, 68)
        self.assertEqual([name for name, value in result.stages], ['base','critical','defense_and_category','element','final'])

if __name__ == '__main__':
    unittest.main()
