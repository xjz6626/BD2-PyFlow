"""Offline source mode2/4/5 encounter identity and quest-boundary integration."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from assistant_permanent_combat import run_quest_battle, run_field_battle
from assistant_permanent_recovery import _field_postcheck
from battle_engine.permanent import FieldPlan, FIELD_MODES, EXPLORATION_MODES
from game_workflows import WorkflowPrecondition


class FieldHuntingModeTests(unittest.TestCase):
    def setUp(self):
        guard = patch('socket.socket', side_effect=AssertionError('No network in field-mode tests'))
        guard.start(); self.addCleanup(guard.stop)

    def test_real_regen_zero_is_valid_for_normal_hunt_and_hunting_ground(self):
        self.assertEqual(EXPLORATION_MODES, frozenset((2, 4, 5)))
        self.assertEqual({key: FIELD_MODES[key] for key in EXPLORATION_MODES}, {2: 'NormalHunt', 4: 'TodayQuest', 5: 'HuntingGround'})
        for mode in (2, 5):
            for regen in (0, 71):
                with self.subTest(mode=mode, regen=regen):
                    plan = FieldPlan(mode, 206, 1, regen, 206)
                    self.assertEqual(plan.enter_parameters(), dict(battle_mode=mode, battle_deck=206, group_id=regen, monster_id=206))
            for group, monster in ((-1, 206), (0, 0), (0, -1)):
                with self.subTest(mode=mode, group=group, monster=monster), self.assertRaises(ValueError):
                    FieldPlan(mode, 206, 1, group, monster)

    def test_explorer_mode_is_preserved_and_historical_omission_stays_mode4(self):
        for mode in (None, 2, 4, 5):
            encounter = dict(pack_id=1, battle_deck=206, group_id=1 if mode in (None, 4) else 0, monster_id=206)
            if mode is not None: encounter['mode'] = mode
            original = deepcopy(encounter)
            after = pb.TodayQuestInfoResponse(today_end_time=500)
            service = NS(read=Mock(return_value=after), export=lambda value: value)
            with self.subTest(mode=mode), patch('assistant_permanent_combat.run_field_battle', return_value='source-plan') as run:
                self.assertEqual(run_quest_battle(service, pb.TodayQuestInfoResponse(), NS(), encounter=encounter), 'source-plan')
                plan, postcheck = run.call_args.args[1:]
                self.assertEqual(plan.mode, 4 if mode is None else mode)
                self.assertEqual(plan.enter_parameters()['battle_mode'], plan.mode)
                self.assertTrue(postcheck(pb.BattleEndResponse(battle_result=1))['verified'])
                service.read.assert_called_once_with('TodayQuestInfo')
            self.assertEqual(encounter, original)

    def test_nonfield_or_incomplete_encounters_stop_before_the_battle_bridge(self):
        cases = [None, {}, dict(mode=7, pack_id=1, battle_deck=206, group_id=1, monster_id=206),
                 dict(mode=5, pack_id=1, battle_deck=206, group_id=0, monster_id=0),
                 dict(mode=2, pack_id=1, battle_deck=206, group_id=0, monster_id=206, invented=True)]
        for encounter in cases:
            with self.subTest(encounter=encounter), patch('assistant_permanent_combat.run_field_battle') as run:
                with self.assertRaises(WorkflowPrecondition): run_quest_battle(NS(), pb.TodayQuestInfoResponse(), NS(), encounter=encounter)
                run.assert_not_called()

    def test_hunting_recovery_queries_today_quest_boundary_without_claiming_completion(self):
        for mode in (2, 4, 5):
            after = pb.TodayQuestInfoResponse(today_end_time=500)
            service = NS(read=Mock(return_value=after), export=lambda value: value)
            with self.subTest(mode=mode):
                result = _field_postcheck(service, FieldPlan(mode, 206, 1, 1 if mode == 4 else 0, 206),
                                          pb.TodayQuestInfoResponse(), pb.BattleEndResponse(battle_result=1))
                service.read.assert_called_once_with('TodayQuestInfo')
                self.assertTrue(result['verified']); self.assertEqual(result['progress'], after)
                self.assertNotIn('quest_completed', result)

    def test_hunting_run_uses_quest_snapshot_and_confirmed_death_events_after_revival(self):
        for mode in (2, 5):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as temp:
                directory = Path(temp); plan = FieldPlan(mode, 206, 1, 0, 206)
                before = pb.TodayQuestInfoResponse(today_end_time=500)
                event = dict(ordinal=1, turn=1, batch=1, unique_index=2, char=80060, team=2)
                action = dict(state=dict(teams=dict(red=dict(units=[dict(char=80060, hp=5)]))), death_events=[event])
                driver = NS(action=action)
                service = NS(api=NS(client=NS(directory=directory, state_context={})), tables=NS(),
                             stopped=lambda: False, begin=lambda: None, export=lambda value: value,
                             verified=lambda name, value, checks: value,
                             read=Mock(side_effect=lambda route, **params: before if route == 'TodayQuestInfo' else
                                 pb.BattleVerifyStateResponse(state=3)if route=='BattleVerifyState'else
                                 pb.ChargeCostInfoResponse(cost_time_info=[dict(cost_item_info=dict(type=kind))for kind in params['element_type']])if route=='ChargeCostInfo'else
                                 pb.DeckCostumeSettingInfoResponse()))
                messages = {name: getattr(pb, name + 'Response')() for name in ('CharInfo', 'CostumeInfo', 'EquipInfo', 'CharAwakeInfo')}
                flow = NS(run=Mock(return_value=dict(postcheck=dict(checks=dict(observed=True)))))
                with patch('routine_design.PackDesign', return_value=NS(rows=lambda name: {206: NS()})), \
                     patch('assistant_permanent_combat._field_pack_context', return_value={}), \
                     patch('assistant_permanent_combat.selected_queues', return_value=[]), \
                     patch('assistant_permanent_combat.field_runtime', return_value=dict(runtime=dict(mode=mode))), \
                     patch('assistant_permanent_combat.NativeFieldDriver', return_value=driver), \
                     patch('assistant_permanent_combat.EventCombatFlow', return_value=flow):
                    result = run_field_battle(service, plan, lambda value: None, messages=messages, teams=[NS()])
                self.assertIn('TodayQuestInfo', [call.args[0] for call in service.read.call_args_list])
                self.assertNotIn('EvilCastleTowerInfo', [call.args[0] for call in service.read.call_args_list])
                self.assertEqual(result['defeated_chars'], [80060])
                saved = json.loads((directory / 'permanent-field-context.private.json').read_text('utf8'))
                self.assertEqual(saved['plan']['mode'], mode)
                self.assertEqual(saved['before']['type'], 'Proto.Net.TodayQuestInfoResponse')


if __name__ == '__main__': unittest.main()
