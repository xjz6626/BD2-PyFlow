"""Original-client skip and exact server no-game receipt recovery, offline."""
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from arena_rules import arena_client_skip_finish
from battle_engine.recorded_pvp import no_game_receipt
from battle_engine.resume import _load_chain, recovery_status, resume_pvp
from game_workflows import WorkflowFailure
from test_arena_recovery import append, tickets, user, JournalAPI


def state(winner=2):
    return pb.BattleVerifyStateResponse(state=3, team_type=winner,
        blue_char_info=[dict(id=14, inven_index=101, hp=0 if winner == 2 else 100)],
        red_char_info=[dict(id=24, inven_index=201, hp=100 if winner == 2 else 0)])


class VerifiedSkipTests(unittest.TestCase):
    def inputs(self):
        actor = lambda i, c: NS(character=NS(inven_index=i, id=c))
        return NS(blue=NS(actors=(actor(101, 14),)), red=NS(actors=(actor(201, 24),)))

    def test_client_skip_uses_current_verified_winner_and_blue_survivors(self):
        for winner in (1, 2):
            with self.subTest(winner=winner):
                tables = NS(get=lambda *a: NS(type=0))
                result = arena_client_skip_finish(tables, self.inputs(), state(winner))
                self.assertEqual(result, dict(battle_result=winner, end_inven_index=[101] if winner == 1 else []))

    def test_incomplete_or_other_match_or_duplicate_roster_is_rejected(self):
        cases = [state() for _ in range(5)]
        cases[0].state = 1; cases[1].blue_char_info[0].inven_index = 999
        cases[2].red_char_info[0].id = 999; cases[3].blue_char_info.add().CopyFrom(cases[3].blue_char_info[0])
        cases[4].blue_char_info[0].hp = -1
        for current in cases:
            with self.subTest(current=current):
                with self.assertRaises(ValueError):
                    arena_client_skip_finish(NS(get=lambda *a: NS(type=0)), self.inputs(), current)

    def test_client_skip_does_not_construct_or_run_a_local_battle(self):
        from battle_engine.provider import PythonPvpResultProvider
        for winner in (1, 2):
            with self.subTest(winner=winner):
                provider = PythonPvpResultProvider(NS(get=lambda *a: NS(type=0)), *[pb.CharInfoResponse() for _ in range(5)])
                with patch('battle_engine.provider.PvpInput.from_messages', return_value=self.inputs()), \
                     patch('battle_engine.provider.PvpBattle', side_effect=AssertionError('No local battle')) as battle, \
                     patch.object(PythonPvpResultProvider, '__call__', side_effect=AssertionError('No local simulation')) as calculate:
                    result = provider.client_skip(pb.PvpBattleMatchingResponse(), state(winner))
                self.assertEqual(result, dict(battle_result=winner, end_inven_index=[101] if winner == 1 else []))
                self.assertIsNone(provider.report()['outcome'])
                self.assertEqual(provider.report()['trace'], [])
                self.assertEqual(provider.report()['finish_source'], 'current_match_client_verified_skip')
                self.assertEqual(provider.report()['independent_calculation_status'], 'not_run')
                battle.assert_not_called()
                calculate.assert_not_called()

    def test_client_skip_discards_an_earlier_simulation_instead_of_reporting_it(self):
        from battle_engine.provider import PythonPvpResultProvider
        from battle_engine.runtime import BattleOutcome
        provider = PythonPvpResultProvider(NS(get=lambda *a: NS(type=0)), *[pb.CharInfoResponse() for _ in range(5)])
        provider.outcome = BattleOutcome('blue', 6, (), (), (), 0)
        provider.battle = NS(trace=[{'old_match': True}])
        provider.finish = dict(battle_result=1, end_inven_index=[101])
        provider.finish_source = 'independent_calculation'
        with patch('battle_engine.provider.PvpInput.from_messages', return_value=self.inputs()), \
             patch.object(PythonPvpResultProvider, '__call__', side_effect=AssertionError('No local simulation')) as calculate:
            result = provider.client_skip(pb.PvpBattleMatchingResponse(), state())
        self.assertEqual(result, dict(battle_result=2, end_inven_index=[]))
        self.assertIsNone(provider.report()['outcome'])
        self.assertEqual(provider.report()['trace'], [])
        self.assertEqual(provider.report()['independent_calculation_status'], 'not_run')
        calculate.assert_not_called()

    def test_client_skip_rejects_an_unbound_verifier_without_simulating(self):
        from battle_engine.provider import PythonPvpResultProvider
        provider = PythonPvpResultProvider(NS(get=lambda *a: NS(type=0)), *[pb.CharInfoResponse() for _ in range(5)])
        observed = state()
        observed.blue_char_info[0].inven_index = 999
        with patch('battle_engine.provider.PvpInput.from_messages', return_value=self.inputs()), \
             patch.object(PythonPvpResultProvider, '__call__', side_effect=AssertionError('No local simulation')) as calculate:
            with self.assertRaises(ValueError):
                provider.client_skip(pb.PvpBattleMatchingResponse(), observed)
        self.assertIsNone(provider.finish)
        calculate.assert_not_called()


def rejected_original(root):
    source = root/'original'; source.mkdir(); destination = root/'recovery'; destination.mkdir()
    append(source, 'PvpBattleUserInfo', user(1855, 19, 7))
    append(source, 'ChargeCostInfo', tickets(35))
    append(source, 'PvpBattleMatching', pb.PvpBattleMatchingResponse(enemy_owner_index=987, enemy_vp=1900),
           pb.PvpBattleMatchingRequest(boost_pvp_ticket=1))
    append(source, 'BattleVerifyState', state())
    append(source, 'PvpBattleEnd', request=pb.PvpBattleEndRequest(battle_result=1, end_inven_index=[101]), confirmed=False)
    ledger = source/'ledger.private.json'; rows = json.loads(ledger.read_text())
    rows[2]['transport']['server_now_time'] = 1000000
    rows[-1].update(status='returned', transport=dict(http_status=200, error_type=2, server_now_time=1002000))
    ledger.write_text(json.dumps(rows), encoding='utf-8')
    return source, destination


def history(**overrides):
    values = dict(battle_index=777, battle_result=2, enemy_owner_index=987, enemy_vp=1900,
                  change_vp=7, time_value=8, is_no_game=True)
    values.update(overrides)
    return pb.PvpBattleHistoryResponse(attack_history_info=[values])


class RecordedAPI(JournalAPI):
    def call(self, name, **params):
        value = super().call(name, **params)
        self.client.last_result = dict(server_now_time=1010000)
        ledger = self.client.directory/'ledger.private.json'
        rows = json.loads(ledger.read_text())
        rows[-1]['transport']['server_now_time'] = 1010000
        ledger.write_text(json.dumps(rows), encoding='utf-8')
        return value


def checks(current):
    return [('BattleVerifyState', current), ('PvpBattleUserInfo', user(1848, 19, 8)), ('ChargeCostInfo', tickets(34))]


class RecordedLossTests(unittest.TestCase):
    def test_recovery_uses_server_receipt_then_only_exits_the_original_scene(self):
        with tempfile.TemporaryDirectory() as d:
            source, destination = rejected_original(Path(d))
            original = (source/'ledger.private.json').read_bytes()
            api = RecordedAPI(destination, [('PvpBattleHistory', history())] + checks(state()) +
                [('BattleExit', pb.BattleExitResponse())] + checks(pb.BattleVerifyStateResponse(state=3)))
            result = resume_pvp(api, None, source)
            self.assertEqual(result['recovery_mode'], 'server_recorded_no_game')
            self.assertTrue(all(result['checks'].values()))
            self.assertEqual(sum(n == 'BattleExit' for n, _ in api.calls), 1)
            self.assertFalse(any(n in ('PvpBattleEnd', 'PvpBattleMatching', 'LoginUser') for n, _ in api.calls))
            self.assertEqual((source/'ledger.private.json').read_bytes(), original)

    def test_wrong_opponent_time_or_non_no_game_receipt_cannot_unlock(self):
        for options in [dict(enemy_owner_index=123), dict(time_value=800), dict(is_no_game=False),
                        dict(battle_result=1), dict(enemy_vp=2000), dict(change_vp=-7)]:
            with self.subTest(options=options), tempfile.TemporaryDirectory() as d:
                source, destination = rejected_original(Path(d))
                api = RecordedAPI(destination, [('PvpBattleHistory', history(**options))])
                with self.assertRaises(WorkflowFailure):resume_pvp(api, None, source)
                self.assertEqual([n for n, _ in api.calls], ['PvpBattleHistory'])

    def test_duplicate_server_receipts_are_ambiguous(self):
        with tempfile.TemporaryDirectory() as d:
            source, _ = rejected_original(Path(d)); observed = history()
            observed.attack_history_info.add().CopyFrom(observed.attack_history_info[0])
            with self.assertRaises(WorkflowFailure):no_game_receipt(_load_chain(source), observed, 1010000)

    def test_account_drift_or_different_scene_never_exits(self):
        for drift in ('account', 'scene'):
            with self.subTest(drift=drift), tempfile.TemporaryDirectory() as d:
                source, destination = rejected_original(Path(d))
                observations = checks(state())
                if drift == 'account':observations[1] = ('PvpBattleUserInfo', user(1800, 19, 8))
                else:observations[0][1].blue_char_info[0].hp = 1
                api = RecordedAPI(destination, [('PvpBattleHistory', history())] + observations)
                with self.assertRaises(WorkflowFailure):resume_pvp(api, None, source)
                self.assertEqual(len(api.calls), 4)

    def test_read_only_mode_never_exits_an_active_scene(self):
        with tempfile.TemporaryDirectory() as d:
            source, destination = rejected_original(Path(d))
            api = RecordedAPI(destination, [('PvpBattleHistory', history())] + checks(state()))
            with self.assertRaises(WorkflowFailure):resume_pvp(api, None, source, postcheck_only=True)
            self.assertEqual(len(api.calls), 4)

    def test_already_attempted_exit_is_never_repeated(self):
        with tempfile.TemporaryDirectory() as d:
            source, destination = rejected_original(Path(d))
            append(source, 'BattleExit', request=pb.BattleExitRequest(), confirmed=False)
            api = RecordedAPI(destination, [('PvpBattleHistory', history())] + checks(state()))
            with self.assertRaises(WorkflowFailure):resume_pvp(api, None, source)
            self.assertEqual(len(api.calls), 4)

    def test_only_explicit_code_two_can_use_recorded_loss_recovery(self):
        with tempfile.TemporaryDirectory() as d:
            source, _ = rejected_original(Path(d))
            self.assertEqual(recovery_status(source)['stage'], 'rejected_recorded_result')
            ledger = source/'ledger.private.json'; rows = json.loads(ledger.read_text())
            rows[-1]['transport']['error_type'] = -6; ledger.write_text(json.dumps(rows))
            self.assertFalse(recovery_status(source)['can_resume'])

    def test_no_game_receipt_resolves_daily_budget_and_preserves_prior_steps(self):
        from assistant_daily import DailyExecutionFailure, load_daily_checkpoint, run_daily, validate_daily_resume
        from game_catalog import NameCatalog
        from test_daily_resources_v2 import LocalDailyV2, parameters
        from test_arena_loss_repair import controller_for
        class NoGameDaily(LocalDailyV2):
            def run(self, name, params):
                if name != 'arena' or self.arena_count != 1:return super().run(name, params)
                self.arena_count += 1
                self.read('PvpBattleUserInfo'); self.read('ChargeCostInfo', element_type=[15])
                matched = self.emit('PvpBattleMatching', pb.PvpBattleMatchingResponse(enemy_owner_index=987, enemy_vp=1900),
                                    pb.PvpBattleMatchingRequest(boost_pvp_ticket=1))
                matched['transport']['server_now_time'] = 1000000
                self.emit('BattleVerifyState', state())
                failed = self.emit('PvpBattleEnd', request=pb.PvpBattleEndRequest(battle_result=1), confirmed=False)
                failed.update(status='returned', transport=dict(http_status=200, error_type=2, server_now_time=1002000))
                self.save()
                self.user.base_info.vp -= 7; self.user.base_info.lose_count += 1; self.balances[15] -= 1
                self.pending = True
                raise WorkflowFailure('Injected rejected settlement', reconciliation_required=True)
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); catalog = NameCatalog(); original = root/'original'
            first = NoGameDaily(original, catalog, arena=3); p = parameters('arena', 'daily')
            with self.assertRaises(DailyExecutionFailure):run_daily(first, p)
            checkpoint = load_daily_checkpoint(original)
            child = Path(checkpoint['steps'][0]['arena_state']['current']['evidence'])
            destination = root/'recovery'; destination.mkdir()
            current = [('BattleVerifyState', state()), ('PvpBattleUserInfo', first.user), ('ChargeCostInfo', tickets(1))]
            final = [('BattleVerifyState', pb.BattleVerifyStateResponse(state=3)), ('PvpBattleUserInfo', first.user), ('ChargeCostInfo', tickets(1))]
            api = RecordedAPI(destination, [('PvpBattleHistory', history())] + current + [('BattleExit', pb.BattleExitResponse())] + final)
            result = resume_pvp(api, None, child)
            controller = controller_for(root, child)
            controller.pending_case.update(name='daily_run', daily_evidence=str(original), daily_step='arena')
            controller.resolve_daily_recovery(controller.pending_case, api, result, 'completed')
            checkpoint = load_daily_checkpoint(original)
            self.assertEqual(checkpoint['budget']['free_arena_tickets_spent'], 2)
            self.assertEqual(len(checkpoint['steps'][0]['arena_state']['completed']), 2)
            validate_daily_resume(checkpoint, p, account='test-a', data_version='v1')
            second = LocalDailyV2(root/'continue', catalog, arena=1); second.user.CopyFrom(first.user)
            result = run_daily(second, p, resume_from=original)
            self.assertEqual(result['summary']['free_arena_tickets_spent'], 3)
            self.assertEqual(second.executed, [('arena', dict(tickets=1)), ('daily', {})])


if __name__ == '__main__':unittest.main()
