"""Own-team static preflight; never create an opponent or execute a battle."""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock, call, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from battle_engine.inputs import BattleInputError
from battle_engine.provider import PythonPvpResultProvider
from battle_engine.targeting import UnsupportedBattleMechanism


NAMES = ('PvpBattleDeckInfo', 'CharInfo', 'CostumeInfo', 'EquipInfo', 'CharAwakeInfo')


class Tables:
    def __init__(self):
        def costume(group):
            return NS(useUniqueCharId=1, skillGroupId=group, targetType=0,
                      attackRange=0, attackRangeCount=0)
        def skill():
            return NS(buffId=[7], cooldown=2, spReqCount=2, attackRange=0,
                      attackRangeCount=0, repeatCount=1, skillUseRate=1,
                      mainTargetType=0, targetType=0)
        self.data = {
            'BattleDefaultTable': {0: NS(weakElementEffect=0)},
            'CharTable': {14: NS(uniqueCharId=1)},
            # Different costume and skill-group IDs deliberately catch aliases.
            'CostumeTable': {103: costume(501), 104: costume(502)},
            'SkillTable': {(501, 5): skill(), (502, 5): skill()},
            'CostumeNodeTable': {}, 'CostumeBurstTable': {},
            'BuffTable': {7: NS(id=7, classType='StatBuff', subType=0, statType=3,
                buffApplyType=0, ownerType=0, AddBuffId=0, conditionAddBuffId=0,
                buffConditionId=0, buffCountType=0, buffTurn=2, buffValue=.5,
                magicValue=0, overLapCount=1, overLapMax=0, overLapRedeucePerTurn=0,
                buffType=0, buffMakerType=0, buffGroup=[])}
        }

    def get(self, table, key):
        return self.data[table][key]

    def rows(self, table):
        return self.data[table]


class PreflightTests(unittest.TestCase):
    def setUp(self):
        self.tables = Tables()
        self.messages = {name: getattr(pb, name + 'Response')() for name in NAMES}
        self.deck = self.messages['PvpBattleDeckInfo'].attack_deck_info.add(
            char_inven_index=10, costume_inven_index=20, position=1, sequence=1)
        self.messages['CharInfo'].char_info.add(inven_index=10, id=14)
        self.messages['CostumeInfo'].costume_info.add(inven_index=20, id=103, level=5)
        self.api = NS(call=Mock(side_effect=lambda name: self.messages[name]))

    def capture(self):
        return PythonPvpResultProvider.capture(self.tables, self.api)

    def add_second_costume(self):
        return self.messages['CostumeInfo'].costume_info.add(inven_index=21, id=104, level=5)

    def unsupported_second_skill(self):
        self.tables.data['SkillTable'][502, 5].buffId = [8]
        self.tables.data['BuffTable'][8] = NS(**{
            **vars(self.tables.data['BuffTable'][7]), 'id': 8, 'classType': 'UnknownEffect'})

    def test_capture_only_five_reads_without_battle_rng_stats_or_opponent(self):
        with patch('battle_engine.runtime.PvpBattle.__init__', side_effect=AssertionError('battle construction')), \
             patch('battle_engine.runtime.PvpBattle.run', side_effect=AssertionError('battle execution')), \
             patch('battle_engine.runtime.BattleRandom', side_effect=AssertionError('RNG')), \
             patch('battle_engine.runtime.Combatant', side_effect=AssertionError('combatant')), \
             patch('battle_engine.runtime.initial_stats', side_effect=AssertionError('stats')), \
             patch('battle_engine.provider.PvpInput.from_messages', side_effect=AssertionError('opponent')):
            provider = self.capture()
        self.assertEqual(self.api.call.call_args_list, [call(name) for name in NAMES])
        self.assertEqual(provider.preflight['status'], 'passed')
        self.assertEqual(provider.preflight['actor_count'], 1)
        self.assertEqual(provider.preflight['queued_costume_count'], 1)
        self.assertFalse(provider.preflight['guarantees_full_battle_support'])
        self.assertIn('unknown opponent', provider.preflight['not_checked'])
        self.assertEqual(set(provider.report()), {'kind', 'outcome', 'finish', 'trace'})
        self.assertIsNone(provider.battle)

    def test_rejects_unsupported_own_current_skill_during_capture(self):
        self.tables.data['BuffTable'][7].classType = 'UnknownEffect'
        with self.assertRaisesRegex(UnsupportedBattleMechanism, 'UnknownEffect'):
            self.capture()
        self.assertEqual(self.api.call.call_count, 5)

    def test_unused_inventory_and_inactive_entries_do_not_expand_scope(self):
        self.add_second_costume()
        self.unsupported_second_skill()
        self.tables.data['CostumeTable'][104].attackRange = 99
        self.messages['PvpBattleDeckInfo'].attack_deck_info.add(
            char_inven_index=999, costume_inven_index=999, position=-1, sequence=0)
        provider = self.capture()
        self.assertEqual(provider.preflight['program_count'], 1)

    def test_later_queued_costume_is_checked_even_when_not_first(self):
        self.add_second_costume()
        self.unsupported_second_skill()
        self.deck.costume_seq.add(costume_inven_index=20)
        self.deck.costume_seq.add(costume_inven_index=21)
        with self.assertRaisesRegex(UnsupportedBattleMechanism, 'UnknownEffect'):
            self.capture()

    def test_current_costume_skill_is_not_used_when_explicit_queue_differs(self):
        self.add_second_costume()
        self.unsupported_second_skill()
        self.deck.costume_inven_index = 21
        self.deck.costume_seq.add(costume_inven_index=20)
        self.assertEqual(self.capture().preflight['program_count'], 1)

    def test_queued_potential_insert_is_checked(self):
        costume = self.add_second_costume()
        self.unsupported_second_skill()
        self.tables.data['SkillTable'][502, 5].buffId = [7]
        self.tables.data['CostumeNodeTable'][104, 1] = NS(nodeType=3, addBuffId=8, addBuffOrder=0)
        costume.potential_id.append(1)
        self.deck.costume_seq.add(costume_inven_index=21)
        with self.assertRaisesRegex(UnsupportedBattleMechanism, 'UnknownEffect'):
            self.capture()

    def test_only_configured_burst_levels_are_checked(self):
        costume = self.messages['CostumeInfo'].costume_info[0]
        costume.burst_level = 2
        self.tables.data['CostumeBurstTable'][103, 1] = NS(
            spReqCount=0, cooldownDecreaseValue=0, modifyRepeatCount=0,
            modifyAttackRange=0, burstBuff=[8], burstBuffTextId=[1], buffPriority=[1],
            buffOrder=[], modifyValue=[], valueType=[])
        self.unsupported_second_skill()
        entry = self.deck.costume_seq.add(costume_inven_index=20, burst_level=0)
        self.assertEqual(self.capture().preflight['status'], 'passed')
        entry.burst_level = 1
        with self.assertRaisesRegex(UnsupportedBattleMechanism, 'UnknownEffect'):
            self.capture()

    def test_frozen_preflight_inputs_survive_live_message_mutation(self):
        provider = self.capture()
        self.messages['CharInfo'].char_info[0].id = 999
        self.messages['CostumeInfo'].costume_info[0].potential_id.append(999)
        self.deck.costume_seq.add(costume_inven_index=999)
        self.assertEqual(provider.validate_own_team()['status'], 'passed')
        self.assertEqual(provider.messages[1].char_info[0].id, 14)

    def test_invalid_active_position_and_duplicate_equipment_override_fail(self):
        self.deck.position = 12
        with self.assertRaisesRegex(ValueError, 'position'):
            self.capture()
        self.deck.position = 1
        item = self.messages['PvpBattleDeckInfo'].attack_deck_item_info.add(char_inven_index=10)
        self.messages['EquipInfo'].equip_info.add(inven_index=999)
        item.equip_info.add(equip_inven_index=999)
        item.equip_info.add(equip_inven_index=999)
        with self.assertRaisesRegex(BattleInputError, 'equipment'):
            self.capture()

    def test_stale_pvp_equipment_is_reported_without_changing_frozen_evidence(self):
        override = self.messages['PvpBattleDeckInfo'].attack_deck_item_info.add(char_inven_index=10)
        override.equip_info.add(equip_inven_index=0)
        override.equip_info.add(equip_inven_index=999)
        override.equip_info.add(equip_inven_index=30)
        self.messages['EquipInfo'].equip_info.add(inven_index=30)
        before = self.messages['PvpBattleDeckInfo'].SerializeToString()
        provider = self.capture()
        self.assertEqual(provider.preflight['status'], 'passed')
        self.assertEqual(provider.preflight['ignored_equipment_references'], 1)
        self.assertIn('空槽', provider.preflight['equipment_note'])
        self.assertEqual(self.messages['PvpBattleDeckInfo'].SerializeToString(), before)
        self.assertEqual(provider.messages[0].SerializeToString(), before)
        self.assertEqual(provider.validate_own_team()['ignored_equipment_references'], 1)
        self.assertEqual(self.api.call.call_count, 5)
        self.assertIsNone(provider.battle)

    def test_known_static_target_range_and_unseeded_skill_limits_fail(self):
        skill = self.tables.data['SkillTable'][501, 5]
        for field, value, message in (('mainTargetType', 2, 'MainTargetType'),
                                      ('targetType', 2, 'TargetType'),
                                      ('attackRange', 99, 'range shape'),
                                      ('skillUseRate', .5, 'Unity random')):
            original = getattr(skill, field)
            with self.subTest(field=field), self.assertRaisesRegex(UnsupportedBattleMechanism, message):
                setattr(skill, field, value)
                self.capture()
            setattr(skill, field, original)


if __name__ == '__main__':
    unittest.main()
