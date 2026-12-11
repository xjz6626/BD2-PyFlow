"""Mixed-ticket recovery verifies a fresh wallet without repeating settlement."""
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock,patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from battle_engine.resume import resume_pvp
from game_workflows import WorkflowFailure
from test_arena_recovery import append,tickets,user,active,JournalAPI
from webui import WebController
from webui import READ_ONLY,AssistantCondition
from assistant_recovery import arena_not_started


class PaidArenaRecoveryTests(unittest.TestCase):
    def original(self,root,*,baseline=True):
        source=root/'original';source.mkdir()
        destination=root/'resume';destination.mkdir()
        if baseline:
            append(source,'LoginUser',pb.LoginUserResponse(user_info=dict(pvp_ticket_stack=7)))
        append(source,'PvpBattleUserInfo',user())
        append(source,'ChargeCostInfo',tickets(3))
        append(source,'PvpBattleMatching',pb.PvpBattleMatchingResponse(),pb.PvpBattleMatchingRequest(boost_pvp_ticket=5))
        append(source,'BattleVerifyState',active())
        append(source,'PvpBattleEnd',pb.PvpBattleEndResponse(battle_result=1,change_vp=16),pb.PvpBattleEndRequest(battle_result=1))
        append(source,'BattleVerifyState',active())
        return source,destination

    def checks(self,state=None):
        return [('BattleVerifyState',state or pb.BattleVerifyStateResponse(state=3)),
                ('PvpBattleUserInfo',user(116,1)),('ChargeCostInfo',tickets(0))]

    def test_paid_settlement_only_exits_once_and_checks_real_stack(self):
        with tempfile.TemporaryDirectory() as d:
            source,destination=self.original(Path(d))
            api=JournalAPI(destination,self.checks(active())+[('BattleExit',pb.BattleExitResponse())]+self.checks()+self.checks())
            refresh=api.client.arena_refresh_wallet=Mock(return_value=pb.UserDBInfo(pvp_ticket_stack=5))
            result=resume_pvp(api,None,source)
            self.assertEqual(result['recovery_mode'],'exit_only')
            self.assertTrue(result['checks']['persistent_tickets'])
            self.assertEqual(sum(n=='BattleExit' for n,_ in api.calls),1)
            self.assertNotIn('PvpBattleEnd',[n for n,_ in api.calls])
            refresh.assert_called_once_with('resume-after')
            self.assertEqual(next(x for x in result['resource_changes'] if x.get('type')==24)['delta'],-2)

    def test_paid_missing_frozen_wallet_never_queries_or_mutates(self):
        with tempfile.TemporaryDirectory() as d:
            source,destination=self.original(Path(d),baseline=False)
            api=JournalAPI(destination,[])
            api.client.arena_refresh_wallet=Mock()
            with self.assertRaises(WorkflowFailure):resume_pvp(api,None,source)
            self.assertEqual(api.calls,[])
            api.client.arena_refresh_wallet.assert_not_called()

    def test_paid_stack_drift_fails_postcheck_without_resending_end(self):
        with tempfile.TemporaryDirectory() as d:
            source,destination=self.original(Path(d))
            api=JournalAPI(destination,self.checks()+self.checks())
            api.client.arena_refresh_wallet=Mock(return_value=pb.UserDBInfo(pvp_ticket_stack=4))
            with self.assertRaises(WorkflowFailure):resume_pvp(api,None,source)
            self.assertFalse(any(n in ('PvpBattleEnd','BattleExit','PvpBattleMatching') for n,_ in api.calls))


class WalletRefreshBridgeTests(unittest.TestCase):
    def test_arena_readonly_journal_releases_only_never_started_cases(self):
        with tempfile.TemporaryDirectory() as d:
            case=dict(name='arena_batch',evidence=d)
            self.assertFalse(arena_not_started(case,READ_ONLY))
            ledger=Path(d)/'ledger.private.json';ledger.write_text('[]')
            self.assertTrue(arena_not_started(case,READ_ONLY))
            ledger.write_text(json.dumps([dict(path='/LoginUser'),dict(path='/ChargeCostInfo')]))
            self.assertTrue(arena_not_started(case,READ_ONLY))
            ledger.write_text(json.dumps([dict(path='/PvpBattleMatching',status='pending')]))
            self.assertFalse(arena_not_started(case,READ_ONLY))
            self.assertFalse(arena_not_started(dict(case,name='daily_run'),READ_ONLY))

    def test_rejected_mixed_match_requires_unchanged_real_wallet(self):
        for balance in (7,6):
            with self.subTest(balance=balance),tempfile.TemporaryDirectory() as d:
                directory=Path(d);before=tickets(1);info=user()
                append(directory,'LoginUser',pb.LoginUserResponse(user_info=dict(pvp_ticket_stack=7)))
                append(directory,'ChargeCostInfo',before)
                append(directory,'PvpBattleUserInfo',info)
                row=append(directory,'PvpBattleMatching',request=pb.PvpBattleMatchingRequest(boost_pvp_ticket=2),confirmed=False)
                rows=json.loads((directory/'ledger.private.json').read_text());rows[-1].update(status='returned',transport=dict(http_status=200,error_type=19))
                (directory/'ledger.private.json').write_text(json.dumps(rows))
                controller=SimpleNamespace(pending_case=dict(name='arena_batch',evidence=d),recovery=lambda:dict(operation='arena'),
                    persist_pending=Mock(),reconciliation_required=True,refresh_arena_wallet=Mock(return_value=pb.UserDBInfo(pvp_ticket_stack=balance)))
                api=Mock();api.call.side_effect=[pb.BattleVerifyStateResponse(state=3),before,info]*2
                if balance==7:
                    WebController.reconcile_arena(controller,api)
                    controller.persist_pending.assert_called_once_with(None)
                    self.assertFalse(controller.reconciliation_required)
                    self.assertEqual(api.call.call_count,6)
                else:
                    with self.assertRaises(AssistantCondition):WebController.reconcile_arena(controller,api)
                    controller.persist_pending.assert_not_called()
                    self.assertTrue(controller.reconciliation_required)
                controller.refresh_arena_wallet.assert_called_once_with(api.client,'matching-reconciliation')
                self.assertTrue(all(c.args[0] in READ_ONLY for c in api.call.call_args_list))

    def test_refresh_keeps_login_evidence_and_updates_original_client(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);current=root/'match';current.mkdir()
            client=SimpleNamespace(directory=current,owner_index='7',user_key='old',session_cookie='old',rows=[],on_event=None,close=Mock())
            client.save=lambda:(current/'ledger.private.json').write_text(json.dumps(client.rows),encoding='utf-8')
            login=pb.LoginUserResponse(user_info=dict(owner_index=7,user_key='new',pvp_ticket_stack=8))
            def connector(target,refresh=False):
                self.assertTrue(refresh);target.mkdir()
                (target/'login-result.private.json').write_text(json.dumps(dict(http_status=200,error_type=0)),encoding='utf-8')
                return SimpleNamespace(client=SimpleNamespace(owner_index='7',user_key='new',session_cookie='new-cookie',login_response=login,close=Mock())),login.user_info
            controller=SimpleNamespace(connector=connector,cache=None,data_version='test',wallet_login_path=root/'latest.private.json')
            wallet=WebController.refresh_arena_wallet(controller,client,'after')
            self.assertEqual(wallet.pvp_ticket_stack,8)
            self.assertEqual(client.session_cookie,'new-cookie')
            self.assertEqual(controller.session['user_key'],'new')
            row=client.rows[0]
            self.assertTrue(row['decoded']);self.assertEqual(row['transport']['error_type'],0)
            self.assertTrue((current/(row['prefix']+'.response.private.pb')).is_file())
            self.assertTrue(controller.wallet_login_path.is_file())
            client.close.assert_not_called()


if __name__=='__main__':unittest.main()
