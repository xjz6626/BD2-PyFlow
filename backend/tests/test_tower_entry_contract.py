"""Tower stage/deck separation from original 0600EBAC -> 06007220."""
import base64
from pathlib import Path
import sys
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from battle_engine.permanent import FieldPlan, NativeFieldDriver, field_runtime
from battle_engine.native_pve import NativePveDriver
from game_workflows import WorkflowPrecondition


class TowerEntryContractTests(unittest.TestCase):
    def test_all_three_modes_use_stage_magic_and_zero_monster_identity(self):
        for mode in (16, 19, 20):
            with self.subTest(mode=mode):
                plan = FieldPlan(mode, 9000123, 3003, 0, 0, 23)
                request = pb.BattleEnterRequest(**plan.enter_parameters())
                restored = pb.BattleEnterRequest.FromString(request.SerializeToString())
                self.assertEqual((restored.battle_mode, restored.battle_deck), (mode, 9000123))
                self.assertEqual((restored.group_id, restored.monster_id), (0, 0))
                self.assertEqual((restored.stage_magic_group_id, restored.stage_magic_id,
                                  restored.stage_magic_level), (0, 23, 0))
                self.assertEqual({field.name for field, value in restored.ListFields()},
                                 {'battle_mode', 'battle_deck', 'stage_magic_id'})

    def test_stage_is_explicit_and_never_inferred_from_deck_or_old_monster(self):
        for mode in (16, 19, 20):
            with self.subTest(mode=mode), self.assertRaisesRegex(ValueError, 'stage'):
                FieldPlan(mode, 9000123, 3003, 0, 23).enter_parameters()
        plan = FieldPlan(16, 9000123, 3003, 99, 999, 23)
        self.assertEqual((plan.enter_parameters()['group_id'], plan.enter_parameters()['monster_id']), (0, 0))
        self.assertEqual(plan.enter_parameters()['stage_magic_id'], 23)

    def test_castle_and_quest_keep_real_field_group_and_monster(self):
        for mode in (4, 7):
            with self.subTest(mode=mode):
                request = pb.BattleEnterRequest(**FieldPlan(mode, 206, 1, 13, 42, 9).enter_parameters())
                self.assertEqual((request.group_id, request.monster_id, request.stage_magic_id), (13, 42, 0))
                self.assertEqual({field.name for field, value in request.ListFields()},
                                 {'battle_mode', 'battle_deck', 'group_id', 'monster_id'})

    def tables(self):
        return NS(get=lambda name, ident: pb.CharDBInfo(id=ident), rows=lambda name: {})

    def messages(self):
        return {name: getattr(pb, name+'Response')() for name in ('CharInfo', 'CostumeInfo', 'EquipInfo', 'CharAwakeInfo')}

    def test_native_stage_is_separate_from_original_deck_start_index(self):
        for mode in (16, 19, 20):
            plan = FieldPlan(mode, 9000123, 3003, 0, 0, 23)
            value = field_runtime(self.tables(), plan, pb.BattleEnterResponse(battle_deck=9000123), self.messages(), [], [])
            self.assertEqual(value['runtime']['battle_enter_stage_id'], 23)
            self.assertNotIn('battle_index', value['runtime'])
            self.assertEqual(value['runtime']['mode'], mode)
            saved = pb.BattleEnterResponse.FromString(base64.b64decode(value['cases'][0]['deck']['pb']))
            self.assertEqual(saved.battle_deck, 9000123)

    def test_regular_field_runtime_does_not_acquire_tower_stage(self):
        plan = FieldPlan(7, 206, 1, 13, 42, 9)
        value = field_runtime(self.tables(), plan, pb.BattleEnterResponse(), self.messages(), [], [])
        self.assertNotIn('battle_enter_stage_id', value['runtime'])

    def test_worker_ready_must_confirm_same_stage_at_both_boundaries(self):
        driver = NativeFieldDriver(FieldPlan(16, 9000123, 3003, 0, 0, 23), {}, '.')
        for initialized in (False, True):
            ready = dict(kind='ready', mode=16, battle_deck=9000123, initialized=initialized)
            with self.subTest(initialized=initialized), patch.object(NativePveDriver, '_receive', return_value=ready):
                with self.assertRaises(WorkflowPrecondition): driver._receive()
                ready['battle_enter_stage_id'] = 24
                with self.assertRaises(WorkflowPrecondition): driver._receive()
                ready['battle_enter_stage_id'] = 23
                self.assertIs(driver._receive(), ready)


if __name__ == '__main__': unittest.main()
