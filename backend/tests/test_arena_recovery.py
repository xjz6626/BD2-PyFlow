"""Arena stage recovery and business rules; all data and requests are local."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from arena_rules import arena_eligibility, arena_postcheck, arena_idle, arena_verified_match
from battle_engine.resume import resume_pvp, recovery_status
from game_workflows import WorkflowFailure, WorkflowPrecondition, PvpFlow, arena_claim_send


def tickets(amount):
    return pb.ChargeCostInfoResponse(cost_time_info=[dict(cost_item_info=dict(type=15, item_count=amount))])


def user(vp=100, wins=0, losses=0):
    return pb.PvpBattleUserInfoResponse(engine_type=1, base_info=dict(vp=vp, win_count=wins, lose_count=losses))


def active():
    return pb.BattleVerifyStateResponse(state=3, team_type=1, blue_char_info=[pb.BattleCharDBInfo()], red_char_info=[pb.BattleCharDBInfo()])


def append(directory, name, response=None, request=None, confirmed=True):
    ledger = directory / 'ledger.private.json'
    rows = json.loads(ledger.read_text()) if ledger.exists() else []
    prefix = str(len(rows)) + '-' + name
    row = dict(path='/' + name, prefix=prefix, status='returned' if confirmed else 'pending',
               decoded=confirmed, transport=dict(http_status=200, error_type=0) if confirmed else {})
    rows.append(row)
    ledger.write_text(json.dumps(rows), encoding='utf-8')
    if response is not None:
        (directory / (prefix + '.response.private.pb')).write_bytes(response.SerializeToString())
    if request is not None:
        (directory / (prefix + '.request.private.pb')).write_bytes(request.SerializeToString())
    return row


class JournalAPI:
    def __init__(self, directory, responses):
        self.client = SimpleNamespace(directory=directory)
        self.responses = iter(responses)
        self.calls = []

    def call(self, name, **params):
        self.calls.append((name, params))
        expected, response = next(self.responses)
        if name != expected:
            raise AssertionError(f'Expected {expected}, got {name}')
        request = getattr(pb, name + 'Request')(**params)
        if response is None or isinstance(response, Exception):
            append(self.client.directory, name, request=request, confirmed=False)
            if isinstance(response, Exception):
                raise response
            return None
        append(self.client.directory, name, response, request)
        return response


class ArenaRuleTests(unittest.TestCase):
    def facts(self):
        return dict(BattleVerifyState=pb.BattleVerifyStateResponse(state=3),
                    ChargeCostInfo=tickets(3), PvpBattleUserInfo=user())

    def test_missing_is_not_zero_or_unsupported(self):
        self.assertEqual(arena_eligibility({})['status'], 'missing_state')
        facts = self.facts(); facts['ChargeCostInfo'] = pb.ChargeCostInfoResponse()
        self.assertEqual(arena_eligibility(facts)['missing_state'], ['ChargeCostInfo.type15'])
        facts['ChargeCostInfo'] = tickets(0)
        self.assertEqual(arena_eligibility(facts)['status'], 'unavailable')

    def test_shared_rule_accepts_exported_json_and_preserves_provenance(self):
        from google.protobuf.json_format import MessageToDict
        facts = {n: MessageToDict(m, preserving_proto_field_name=True) for n, m in self.facts().items()}
        result = arena_eligibility(facts, context=dict(account='hashed', data_version='v1', observed_at='test'))
        self.assertTrue(result['available']); self.assertEqual(result['freshness']['account'], 'hashed')

    def test_stale_active_pending_and_unsupported_are_distinct(self):
        self.assertEqual(arena_eligibility(self.facts(), context=dict(validity='stale'))['status'], 'missing_state')
        facts = self.facts(); facts['BattleVerifyState'] = active()
        self.assertEqual(arena_eligibility(facts)['status'], 'reconciliation_required')
        facts = self.facts(); facts['PvpBattleUserInfo'].engine_type = 9
        self.assertEqual(arena_eligibility(facts)['status'], 'unsupported')
        self.assertEqual(arena_eligibility(self.facts(), context=dict(reconciliation_required=True))['recovery_action'], 'arena_check')

    def test_success_requires_win_loss_counts_not_only_vp_and_idle(self):
        result = arena_postcheck(user(), 3, 1, pb.PvpBattleEndResponse(battle_result=1, change_vp=16),
                                pb.BattleVerifyStateResponse(state=3), user(116), tickets(2))
        self.assertFalse(result['verified']); self.assertFalse(result['checks']['wins'])

    def test_verifier_success_with_teams_is_a_match_and_empty_success_is_idle(self):
        self.assertTrue(arena_verified_match(active()))
        self.assertFalse(arena_idle(active()))
        empty = pb.BattleVerifyStateResponse(state=3)
        self.assertTrue(arena_idle(empty)); self.assertFalse(arena_verified_match(empty))
        empty.team_type = 1
        self.assertFalse(arena_idle(empty)); self.assertFalse(arena_verified_match(empty))

    def test_unfinished_error_unknown_and_missing_team_never_reach_calculation_or_end(self):
        observations = []
        for value in (0, 1, 2, 4, 9):
            state = active(); state.state = value; observations.append(state)
        for field in ('blue_char_info', 'red_char_info'):
            state = active(); state.ClearField(field); observations.append(state)
        state = active(); state.team_type = 0; observations.append(state)
        observations.append(pb.BattleVerifyStateResponse(state=3))
        for state in observations:
            with self.subTest(state=state.state, team=state.team_type,
                              blue=len(state.blue_char_info), red=len(state.red_char_info)):
                api = Mock(); api.call.return_value = tickets(3)
                api.pvp.pvp_battle_user_info.return_value = user()
                api.pvp.pvp_battle_user_info.return_value.engine_type = pb.BATTLE_ENGINE_V1
                api.pvp.pvp_battle_matching.return_value = pb.PvpBattleMatchingResponse()
                api.battle.battle_verify_state.side_effect = [pb.BattleVerifyStateResponse(state=3), state]
                provider = Mock()
                with self.assertRaises(WorkflowFailure) as caught: PvpFlow(api).run(1, provider)
                self.assertTrue(caught.exception.reconciliation_required)
                provider.assert_not_called()
                api.pvp.pvp_battle_end.assert_not_called(); api.battle.battle_exit.assert_not_called()

    def test_recorded_old_and_new_success_states_pass_flow_without_duplicate_writes(self):
        root = Path(__file__).resolve().parents[2]
        sources = [root/'local-validation/2026-11-16/webui-logic-replan/arena-recovery/saved-evidence-replay/source',
                   root/'local-validation/2026-11-16/webui/live/20261116-155856-327977-e9289e9dcdae8da7']
        if not all((p/'010-BattleVerifyState.response.private.pb').is_file() for p in sources):
            self.skipTest('Local private recorded state samples are unavailable')
        for source in sources:
            with self.subTest(source=source.name):
                state = pb.BattleVerifyStateResponse.FromString((source/'010-BattleVerifyState.response.private.pb').read_bytes())
                self.assertEqual((state.state, state.team_type, len(state.blue_char_info), len(state.red_char_info)), (3, 1, 5, 5))
                api = Mock(); api.call.side_effect = [tickets(3), tickets(2)]
                api.pvp.pvp_battle_user_info.side_effect = [user(), user(116, 1)]
                api.pvp.pvp_battle_matching.return_value = pb.PvpBattleMatchingResponse()
                api.pvp.pvp_battle_end.return_value = pb.PvpBattleEndResponse(battle_result=1, change_vp=16)
                api.battle.battle_verify_state.side_effect = [pb.BattleVerifyStateResponse(state=3), state, state, state,
                                                            pb.BattleVerifyStateResponse(state=3)]
                api.battle.battle_exit.return_value = pb.BattleExitResponse()
                provider = Mock(return_value=dict(battle_result=1, end_inven_index=[123]))
                flow = PvpFlow(api); flow.run(1, provider)
                self.assertTrue(flow.postcheck['verified'])
                provider.assert_called_once()
                api.pvp.pvp_battle_matching.assert_called_once()
                api.pvp.pvp_battle_end.assert_called_once()
                api.battle.battle_exit.assert_called_once()

    def test_custom_provider_cannot_bypass_payment_gate(self):
        api = Mock(); api.battle.battle_verify_state.return_value = pb.BattleVerifyStateResponse(state=3)
        api.call.return_value = tickets(0); api.pvp.pvp_battle_user_info.return_value = user()
        with self.assertRaises(WorkflowPrecondition):
            PvpFlow(api).run(1, Mock())
        api.pvp.pvp_battle_matching.assert_not_called()

    def test_state_drift_during_calculation_never_sends_end_or_exit(self):
        api=Mock();api.call.return_value=tickets(3);api.pvp.pvp_battle_user_info.return_value=user()
        api.pvp.pvp_battle_matching.return_value=pb.PvpBattleMatchingResponse()
        api.battle.battle_verify_state.side_effect=[pb.BattleVerifyStateResponse(state=3),active(),
                                                   pb.BattleVerifyStateResponse(state=3)]
        with self.assertRaises(WorkflowFailure) as caught:
            PvpFlow(api).run(1,lambda matching,state:dict(battle_result=1,end_inven_index=[123]))
        self.assertTrue(caught.exception.reconciliation_required)
        api.pvp.pvp_battle_end.assert_not_called();api.battle.battle_exit.assert_not_called()


class ArenaRecoveryTests(unittest.TestCase):
    def original(self, root, *, settled=True, exit_attempt=None):
        source = root / 'original'; source.mkdir()
        destination = root / 'resume'; destination.mkdir()
        append(source, 'PvpBattleUserInfo', user())
        append(source, 'ChargeCostInfo', tickets(3))
        for name in ('PvpBattleDeckInfo', 'CharInfo', 'CostumeInfo', 'EquipInfo', 'CharAwakeInfo'):
            append(source, name, getattr(pb, name + 'Response')())
        append(source, 'PvpBattleMatching', pb.PvpBattleMatchingResponse(), pb.PvpBattleMatchingRequest(boost_pvp_ticket=1))
        append(source, 'BattleVerifyState', active())
        if settled:
            append(source, 'PvpBattleEnd', pb.PvpBattleEndResponse(battle_result=1, change_vp=16),
                   pb.PvpBattleEndRequest(battle_result=1, end_inven_index=[123]))
            append(source, 'BattleVerifyState', active())
        if exit_attempt is not None:
            append(source, 'BattleExit', pb.BattleExitResponse() if exit_attempt else None,
                   pb.BattleExitRequest(is_resume_cancel=False), confirmed=exit_attempt)
        return source, destination

    def checks(self, state=None):
        return [('BattleVerifyState', state or pb.BattleVerifyStateResponse(state=3)),
                ('PvpBattleUserInfo', user(116, 1)), ('ChargeCostInfo', tickets(2))]

    def test_confirmed_end_only_sends_missing_exit(self):
        with tempfile.TemporaryDirectory() as d:
            source, dest = self.original(Path(d))
            api = JournalAPI(dest, self.checks(active()) + [('BattleExit', pb.BattleExitResponse())] + self.checks())
            with patch('battle_engine.resume.PythonPvpResultProvider', side_effect=AssertionError('must not recalculate')):
                result = resume_pvp(api, None, source)
            self.assertEqual(result['recovery_mode'], 'exit_only')
            self.assertEqual(sum(n == 'BattleExit' for n, _ in api.calls), 1)
            self.assertNotIn('PvpBattleEnd', [n for n, _ in api.calls])
            self.assertTrue((source / 'arena-exit-claim.private.json').exists())

    def test_uncertain_exit_idle_is_reconciled_read_only(self):
        with tempfile.TemporaryDirectory() as d:
            source, dest = self.original(Path(d), exit_attempt=False)
            api = JournalAPI(dest, self.checks())
            result = resume_pvp(api, None, source)
            self.assertEqual(result['recovery_mode'], 'postcheck_only')
            self.assertEqual(len(api.calls), 3)

    def test_uncertain_exit_active_never_resends(self):
        with tempfile.TemporaryDirectory() as d:
            source, dest = self.original(Path(d), exit_attempt=False)
            api = JournalAPI(dest, self.checks(active()))
            with self.assertRaises(WorkflowFailure): resume_pvp(api, None, source)
            self.assertEqual(len(api.calls), 3)

    def test_uncertain_end_never_calls_network_or_calculator(self):
        with tempfile.TemporaryDirectory() as d:
            source, dest = self.original(Path(d), settled=False)
            append(source, 'PvpBattleEnd', request=pb.PvpBattleEndRequest(battle_result=1), confirmed=False)
            api = JournalAPI(dest, [])
            with self.assertRaises(WorkflowFailure): resume_pvp(api, None, source)
            self.assertEqual(api.calls, [])
            self.assertEqual(recovery_status(source)['stage'], 'settlement_unknown')

    def test_account_drift_or_team_drift_never_exits(self):
        for drift in ('account', 'team'):
            with self.subTest(drift=drift), tempfile.TemporaryDirectory() as d:
                source, dest = self.original(Path(d))
                state = active()
                if drift == 'team': state.team_type = 2
                values = self.checks(state)
                if drift == 'account': values[1] = ('PvpBattleUserInfo', user(116, 2))
                api = JournalAPI(dest, values)
                with self.assertRaises(WorkflowFailure): resume_pvp(api, None, source)
                self.assertEqual(len(api.calls), 3)

    def test_claim_before_transport_survives_restart_and_blocks_resend(self):
        with tempfile.TemporaryDirectory() as d:
            source, dest = self.original(Path(d), settled=False)
            api = JournalAPI(dest, [])
            (dest / 'ledger.private.json').write_text('[]')
            arena_claim_send(api, 'end', source=source, details=dict(battle_result=1))
            with self.assertRaises(WorkflowFailure): resume_pvp(api, None, source)
            self.assertFalse(recovery_status(source)['can_resume'])
            self.assertEqual(api.calls, [])

    def test_previous_resume_settlement_is_found_via_immutable_claim(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); source, dest = self.original(root, settled=False)
            previous = root / 'previous'; previous.mkdir()
            append(previous, 'PvpBattleEnd', pb.PvpBattleEndResponse(battle_result=1, change_vp=16),
                   pb.PvpBattleEndRequest(battle_result=1))
            append(previous, 'BattleVerifyState', active())
            arena_claim_send(JournalAPI(previous, []), 'end', source=source)
            api = JournalAPI(dest, self.checks(active()) + [('BattleExit', pb.BattleExitResponse())] + self.checks())
            self.assertEqual(recovery_status(source)['stage'], 'exit')
            self.assertEqual(resume_pvp(api, None, source)['recovery_mode'], 'exit_only')
            self.assertNotIn('PvpBattleEnd', [n for n, _ in api.calls])

    def test_failed_postcheck_keeps_lock_after_single_exit(self):
        with tempfile.TemporaryDirectory() as d:
            source, dest = self.original(Path(d))
            api = JournalAPI(dest, self.checks(active()) + [('BattleExit', pb.BattleExitResponse()), ('BattleVerifyState', None)])
            with self.assertRaises(WorkflowFailure) as caught: resume_pvp(api, None, source)
            self.assertTrue(caught.exception.reconciliation_required)
            self.assertEqual(sum(n == 'BattleExit' for n, _ in api.calls), 1)

    def provider(self):
        provider=Mock(return_value=dict(battle_result=1,end_inven_index=[123]))
        provider.report.return_value=dict(finish=dict(battle_result=1),trace=[])
        provider.outcome=SimpleNamespace(final_turn=1);provider.battle=SimpleNamespace(trace=[])
        return provider

    def test_first_resume_claims_do_not_block_first_send(self):
        with tempfile.TemporaryDirectory() as d:
            source,dest=self.original(Path(d),settled=False)
            api=JournalAPI(dest,[('BattleVerifyState',active()),
                ('PvpBattleEnd',pb.PvpBattleEndResponse(battle_result=1,change_vp=16)),
                ('BattleVerifyState',active()),('BattleExit',pb.BattleExitResponse())]+self.checks())
            with patch('battle_engine.resume.PythonPvpResultProvider',return_value=self.provider()):
                result=resume_pvp(api,None,source)
            self.assertEqual(result['recovery_mode'],'computed_and_settled')
            self.assertEqual([n for n,_ in api.calls].count('PvpBattleEnd'),1)
            self.assertEqual([n for n,_ in api.calls].count('BattleExit'),1)
            self.assertEqual(recovery_status(source)['stage'],'postcheck')

    def test_unfinished_or_incomplete_frozen_state_never_calls_network_or_calculator(self):
        for value, missing in ((0, None), (1, None), (2, None), (4, None), (3, 'red_char_info'), (3, 'blue_char_info')):
            with self.subTest(state=value, missing=missing), tempfile.TemporaryDirectory() as d:
                source, dest = self.original(Path(d), settled=False)
                state = active(); state.state = value
                if missing: state.ClearField(missing)
                append(source, 'BattleVerifyState', state)
                api = JournalAPI(dest, [])
                with patch('battle_engine.resume.PythonPvpResultProvider') as provider, self.assertRaises(WorkflowFailure):
                    resume_pvp(api, None, source)
                provider.assert_not_called(); self.assertEqual(api.calls, [])

    def test_restart_after_settlement_checkpoint_failure_only_exits(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);source,dest=self.original(root,settled=False)
            first=JournalAPI(dest,[('BattleVerifyState',active()),
                ('PvpBattleEnd',pb.PvpBattleEndResponse(battle_result=1,change_vp=16)),
                ('BattleVerifyState',None)])
            with patch('battle_engine.resume.PythonPvpResultProvider',return_value=self.provider()),self.assertRaises(WorkflowFailure):
                resume_pvp(first,None,source)
            second_dir=root/'restart';second_dir.mkdir()
            second=JournalAPI(second_dir,self.checks(active())+[('BattleExit',pb.BattleExitResponse())]+self.checks())
            with patch('battle_engine.resume.PythonPvpResultProvider',side_effect=AssertionError('no repeat calculation')):
                self.assertEqual(resume_pvp(second,None,source)['recovery_mode'],'exit_only')
            self.assertNotIn('PvpBattleEnd',[n for n,_ in second.calls])

    def test_restart_after_successful_exit_and_failed_postcheck_is_read_only(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);source,dest=self.original(root)
            first=JournalAPI(dest,self.checks(active())+[('BattleExit',pb.BattleExitResponse()),
                ('BattleVerifyState',pb.BattleVerifyStateResponse(state=3)),('PvpBattleUserInfo',None)])
            with self.assertRaises(WorkflowFailure):resume_pvp(first,None,source)
            second_dir=root/'restart';second_dir.mkdir()
            second=JournalAPI(second_dir,self.checks())
            self.assertEqual(resume_pvp(second,None,source)['recovery_mode'],'postcheck_only')
            self.assertEqual(len(second.calls),3)

    def test_restart_after_end_timeout_never_resends_or_exits(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);source,dest=self.original(root,settled=False)
            first=JournalAPI(dest,[('BattleVerifyState',active()),('PvpBattleEnd',None)])
            with patch('battle_engine.resume.PythonPvpResultProvider',return_value=self.provider()),self.assertRaises(WorkflowFailure):
                resume_pvp(first,None,source)
            second_dir=root/'restart';second_dir.mkdir();second=JournalAPI(second_dir,[])
            with self.assertRaises(WorkflowFailure):resume_pvp(second,None,source)
            self.assertEqual(second.calls,[])


if __name__ == '__main__': unittest.main()
