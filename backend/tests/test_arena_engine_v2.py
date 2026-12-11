"""Offline V2 sparse-verifier settlement and recovery regression tests."""
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from assistant_recovery import arena_match_verified
from assistant_service import AssistantService
from arena_rules import arena_eligibility
from battle_engine.resume import resume_pvp
from game_workflows import PvpFlow, WorkflowFailure
import test_arena_recovery as recovery
from test_arena_recovery import JournalAPI, active, append, tickets, user


def sparse():
    return pb.BattleVerifyStateResponse.FromString(bytes([8, 3]))


def provider(winner=1):
    finish = dict(battle_result=winner, end_inven_index=[123] if winner == 1 else [])
    value = Mock(return_value=finish)
    value.client_skip.return_value = finish
    value.finish_source = 'independent_calculation'
    value.report.return_value = dict(finish=finish, trace=[])
    value.outcome = SimpleNamespace(final_turn=2)
    value.battle = SimpleNamespace(trace=[])
    value.preflight = {}
    return value


class ArenaEngineV2Tests(unittest.TestCase):
    def api(self, winner=1, engine=pb.BATTLE_ENGINE_V2, state=None):
        api = Mock()
        api.client = SimpleNamespace()
        api.call.side_effect = [tickets(40), tickets(39)]
        before = user(); before.engine_type = engine
        after = user(116 if winner == 1 else 84, int(winner == 1), int(winner == 2))
        after.engine_type = engine
        api.pvp.pvp_battle_user_info.side_effect = [before, after]
        api.pvp.pvp_battle_matching.return_value = pb.PvpBattleMatchingResponse(battle_random_seed=42)
        api.pvp.pvp_battle_end.return_value = pb.PvpBattleEndResponse(battle_result=winner, change_vp=16)
        observed = sparse() if state is None else state
        api.battle.battle_verify_state.side_effect = [sparse(), observed, observed, observed, sparse()]
        api.battle.battle_exit.return_value = pb.BattleExitResponse()
        return api

    def test_only_v2_accepts_exact_sparse_success(self):
        self.assertEqual(len(sparse().SerializeToString()), 2)
        self.assertTrue(arena_match_verified(sparse(), pb.BATTLE_ENGINE_V2))
        self.assertFalse(arena_match_verified(sparse(), pb.BATTLE_ENGINE_V1))
        for state in [pb.BattleVerifyStateResponse(state=n) for n in (0, 1, 2, 4)] + [
                pb.BattleVerifyStateResponse(state=3, team_type=1),
                pb.BattleVerifyStateResponse(state=3, blue_char_info=[pb.BattleCharDBInfo()])]:
            self.assertFalse(arena_match_verified(state, pb.BATTLE_ENGINE_V2))

    def test_sparse_v2_computes_win_and_loss_even_when_skip_requested(self):
        for winner in (1, 2):
            with self.subTest(winner=winner):
                api = self.api(winner)
                calculate = provider(winner)
                flow = PvpFlow(api)
                flow.run(1, calculate, client_verified_skip=True)
                calculate.assert_called_once_with(api.pvp.pvp_battle_matching.return_value, sparse())
                calculate.client_skip.assert_not_called()
                api.pvp.pvp_battle_matching.assert_called_once_with(boost_pvp_ticket=1)
                api.pvp.pvp_battle_end.assert_called_once_with(**calculate.return_value)
                api.battle.battle_exit.assert_called_once_with(is_resume_cancel=False)
                self.assertTrue(flow.postcheck['verified'])

    def test_v1_full_teams_keep_verified_skip(self):
        api = self.api(engine=pb.BATTLE_ENGINE_V1, state=active())
        calculate = provider()
        PvpFlow(api).run(1, calculate, client_verified_skip=True)
        calculate.assert_not_called()
        calculate.client_skip.assert_called_once()

    def test_service_uses_python_calculation_for_sparse_v2(self):
        api = self.api()
        calculate = provider()
        catalog = SimpleNamespace(tables=object(), annotate=lambda value: value)
        with patch('battle_engine.provider.PythonPvpResultProvider.capture', return_value=calculate):
            result = AssistantService(api, catalog).arena_match(1)
        self.assertEqual(result['finish_source'], 'independent_calculation')
        calculate.assert_called_once()
        calculate.client_skip.assert_not_called()

    def test_sparse_state_drift_prevents_settlement(self):
        api = self.api()
        api.battle.battle_verify_state.side_effect = [sparse(), sparse(), active()]
        with self.assertRaises(WorkflowFailure):
            PvpFlow(api).run(1, provider(), client_verified_skip=True)
        api.pvp.pvp_battle_end.assert_not_called()
        api.battle.battle_exit.assert_not_called()

    def test_v1_eligibility_accepts_complete_legacy_engine(self):
        before = user(); before.engine_type = pb.BATTLE_ENGINE_V1
        self.assertTrue(arena_eligibility(dict(BattleVerifyState=sparse(),
            ChargeCostInfo=tickets(40), PvpBattleUserInfo=before))['available'])

    def test_sparse_v2_resume_computes_once_without_rematching(self):
        for winner in (1, 2):
            with self.subTest(winner=winner), tempfile.TemporaryDirectory() as folder:
                source, destination = recovery.ArenaRecoveryTests().original(Path(folder), settled=False)
                append(source, 'BattleVerifyState', sparse())
                calculate = provider(winner)
                api = JournalAPI(destination, [('BattleVerifyState', sparse()),
                    ('PvpBattleEnd', pb.PvpBattleEndResponse(battle_result=winner, change_vp=16)),
                    ('BattleVerifyState', sparse()), ('BattleExit', pb.BattleExitResponse()),
                    ('BattleVerifyState', sparse()),
                    ('PvpBattleUserInfo', user(116 if winner == 1 else 84, int(winner == 1), int(winner == 2))),
                    ('ChargeCostInfo', tickets(2))])
                with patch('battle_engine.resume.PythonPvpResultProvider', return_value=calculate):
                    result = resume_pvp(api, None, source, client_verified_skip=True)
                self.assertEqual(result['recovery_mode'], 'computed_and_settled')
                calculate.assert_called_once()
                calculate.client_skip.assert_not_called()
                names = [name for name, _ in api.calls]
                self.assertNotIn('PvpBattleMatching', names)
                self.assertEqual(names.count('PvpBattleEnd'), 1)
                self.assertEqual(names.count('BattleExit'), 1)
                self.assertTrue(all(result['checks'].values()))
                self.assertIn('Python', result['message'])

    def test_sparse_settled_resume_sends_only_missing_exit(self):
        with tempfile.TemporaryDirectory() as folder:
            source, destination = recovery.ArenaRecoveryTests().original(Path(folder), settled=False)
            append(source, 'BattleVerifyState', sparse())
            append(source, 'PvpBattleEnd', pb.PvpBattleEndResponse(battle_result=1, change_vp=16),
                   pb.PvpBattleEndRequest(battle_result=1, end_inven_index=[123]))
            append(source, 'BattleVerifyState', sparse())
            checks = recovery.ArenaRecoveryTests().checks()
            api = JournalAPI(destination, checks + [('BattleExit', pb.BattleExitResponse())] + checks)
            with patch('battle_engine.resume.PythonPvpResultProvider', side_effect=AssertionError('No recalculation')):
                result = resume_pvp(api, None, source, client_verified_skip=True)
            self.assertEqual(result['recovery_mode'], 'exit_only')
            self.assertEqual([name for name, _ in api.calls].count('BattleExit'), 1)
            self.assertNotIn('PvpBattleEnd', [name for name, _ in api.calls])

    def test_full_team_resume_keeps_skip_without_simulation_outcome(self):
        with tempfile.TemporaryDirectory() as folder:
            source, destination = recovery.ArenaRecoveryTests().original(Path(folder), settled=False)
            calculate = provider()
            calculate.finish_source = 'current_match_client_verified_skip'
            calculate.outcome = calculate.battle = None
            api = JournalAPI(destination, [('BattleVerifyState', active()),
                ('PvpBattleEnd', pb.PvpBattleEndResponse(battle_result=1, change_vp=16)),
                ('BattleVerifyState', active()), ('BattleExit', pb.BattleExitResponse())] +
                recovery.ArenaRecoveryTests().checks())
            with patch('battle_engine.resume.PythonPvpResultProvider', return_value=calculate):
                result = resume_pvp(api, None, source, client_verified_skip=True)
            calculate.assert_not_called()
            calculate.client_skip.assert_called_once()
            self.assertIsNone(result['turns'])


if __name__ == '__main__':
    unittest.main()
