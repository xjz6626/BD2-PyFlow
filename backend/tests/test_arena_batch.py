"""Offline boost, payment, planning, and per-match batch journal checks."""
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from google.protobuf.json_format import MessageToDict

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from arena_batch import arena_plan, arena_options, arena_match_scope
from arena_rules import arena_eligibility, arena_postcheck
from assistant_service import AssistantService, AssistantCondition, normalize
from game_workflows import PvpFlow, WorkflowFailure, WorkflowPrecondition, arena_claim_send


def tickets(amount):
    return pb.ChargeCostInfoResponse(cost_time_info=[dict(cost_item_info=dict(type=15,item_count=amount))])


def user(vp=100,wins=0,losses=0):
    return pb.PvpBattleUserInfoResponse(engine_type=1,base_info=dict(vp=vp,win_count=wins,lose_count=losses))


def active():
    return pb.BattleVerifyStateResponse(state=3,team_type=1,blue_char_info=[pb.BattleCharDBInfo()],
                                      red_char_info=[pb.BattleCharDBInfo()])


def facts(amount=5):
    return dict(BattleVerifyState=pb.BattleVerifyStateResponse(state=3),ChargeCostInfo=tickets(amount),
                PvpBattleUserInfo=user())


def match_api(free_before,free_after,stack=None):
    api=Mock()
    api.client=SimpleNamespace()
    if stack is not None:
        api.client.arena_refresh_wallet=Mock(side_effect=[pb.UserDBInfo(pvp_ticket_stack=value) for value in stack])
    api.call.side_effect=[tickets(free_before),tickets(free_after)]
    api.pvp.pvp_battle_user_info.side_effect=[user(),user(148,1)]
    api.pvp.pvp_battle_matching.return_value=pb.PvpBattleMatchingResponse()
    api.pvp.pvp_battle_end.return_value=pb.PvpBattleEndResponse(battle_result=1,change_vp=48)
    api.battle.battle_verify_state.side_effect=[pb.BattleVerifyStateResponse(state=3),active(),active(),active(),
                                              pb.BattleVerifyStateResponse(state=3)]
    api.battle.battle_exit.return_value=pb.BattleExitResponse()
    return api


class ArenaBoostPlanTests(unittest.TestCase):
    def test_any_integer_boost_and_backward_compatible_single_parameters(self):
        self.assertEqual(normalize('arena',dict(tickets=17)),dict(tickets=17))
        self.assertEqual(normalize('arena',dict(tickets=40,persistent_tickets=0)),dict(tickets=40,persistent_tickets=0))
        self.assertEqual(normalize('arena_batch',dict(tickets=40,persistent_tickets=12)),dict(tickets=40,persistent_tickets=12))
        for value in (0,41,True,1.5):
            with self.subTest(value=value),self.assertRaises(AssistantCondition):
                normalize('arena',dict(tickets=value))
        for value in (-1,True,10001):
            with self.subTest(persistent=value),self.assertRaises(AssistantCondition):
                normalize('arena_batch',dict(tickets=1,persistent_tickets=value))

    def test_default_uses_free_only_fixed_boost_and_preserves_remainder(self):
        plan=arena_plan(facts(11),4,persistent_balance=999,persistent_balance_current=True)
        self.assertTrue(plan['available'])
        self.assertEqual(plan['multipliers'],[4,4])
        self.assertEqual((plan['battle_count'],plan['remainder'],plan['tickets_to_use']),(2,3,8))
        self.assertEqual((plan['free_tickets_to_use'],plan['persistent_tickets_to_use']),(8,0))

    def test_explicit_persistent_budget_is_a_cap_not_a_purchase(self):
        plan=arena_plan(facts(3),4,5,persistent_balance=20,persistent_balance_current=True)
        self.assertTrue(plan['available'])
        self.assertEqual((plan['battle_count'],plan['free_tickets_to_use'],plan['persistent_tickets_to_use']),(2,3,5))
        limited=arena_plan(facts(3),4,100,persistent_balance=2,persistent_balance_current=True)
        self.assertEqual((limited['battle_count'],limited['persistent_tickets_to_use'],limited['remainder']),(1,1,1))

    def test_snapshot_can_be_shown_but_cannot_authorize_payment(self):
        options=arena_options(facts(0),wallet=dict(observed_at='old',balances={'24':80}),refresh_available=True)
        self.assertEqual(options['available_persistent_tickets'],80)
        self.assertFalse(options['persistent_balance_current'])
        self.assertTrue(options['match_conditions_available'])
        self.assertFalse(arena_plan(facts(0),2,10,persistent_balance=80)['available'])
        self.assertFalse(arena_eligibility(facts(0),2,persistent_tickets=10,persistent_balance=80)['available'])

    def test_free_shortage_does_not_hide_matching_conditions(self):
        eligible=arena_eligibility(facts(0))
        self.assertFalse(eligible['available'])
        self.assertTrue(eligible['match_conditions_available'])

    def test_boost_uses_one_real_result_and_scaled_server_vp(self):
        checked=arena_postcheck(user(),3,3,pb.PvpBattleEndResponse(battle_result=1,change_vp=48),
                               pb.BattleVerifyStateResponse(state=3),user(148,1),tickets(0))
        self.assertTrue(checked['verified'])
        wrong=arena_postcheck(user(),3,3,pb.PvpBattleEndResponse(battle_result=1,change_vp=48),
                             pb.BattleVerifyStateResponse(state=3),user(148,3),tickets(0))
        self.assertFalse(wrong['checks']['wins'])

    def test_mixed_payment_requires_independent_stack_aftercheck(self):
        args=(user(),1,3,pb.PvpBattleEndResponse(battle_result=1,change_vp=48),
              pb.BattleVerifyStateResponse(state=3),user(148,1),tickets(0))
        self.assertFalse(arena_postcheck(*args)['verified'])
        self.assertFalse(arena_postcheck(*args,before_persistent=5,after_persistent=2)['verified'])
        checked=arena_postcheck(*args,before_persistent=5,after_persistent=3)
        self.assertTrue(checked['verified'])
        self.assertEqual([r['delta'] for r in checked['resource_changes'] if r.get('type') in (15,24)],[-1,-2])


class ArenaBoostFlowTests(unittest.TestCase):
    def test_free_only_does_not_refresh_login_or_use_persistent_tickets(self):
        api=match_api(3,0)
        flow=PvpFlow(api)
        flow.run(3,Mock(return_value=dict(battle_result=1,end_inven_index=[1])))
        self.assertTrue(flow.postcheck['verified'])
        api.pvp.pvp_battle_matching.assert_called_once_with(boost_pvp_ticket=3)
        self.assertIsNone(flow.before_persistent)

    def test_mixed_tickets_refresh_before_and_after_real_payment(self):
        api=match_api(1,0,[5,3])
        begin=Mock()
        flow=PvpFlow(api)
        flow.run(3,Mock(return_value=dict(battle_result=1,end_inven_index=[1])),persistent_tickets=2,on_matching=begin)
        self.assertTrue(flow.postcheck['verified'])
        self.assertEqual([c.args[0] for c in api.client.arena_refresh_wallet.call_args_list],['before','after'])
        begin.assert_called_once()

    def test_fresh_balance_cannot_expand_explicit_budget(self):
        api=match_api(1,0,[50])
        provider=Mock();begin=Mock()
        with self.assertRaises(WorkflowPrecondition):
            PvpFlow(api).run(3,provider,persistent_tickets=1,on_matching=begin)
        begin.assert_not_called();provider.assert_not_called();api.pvp.pvp_battle_matching.assert_not_called()

    def test_persistent_shortfall_never_uses_stale_snapshot(self):
        api=match_api(0,0)
        api.client.wallet_snapshot=dict(balances={'24':50})
        with self.assertRaises(WorkflowPrecondition):
            PvpFlow(api).run(2,Mock(),persistent_tickets=2)
        api.pvp.pvp_battle_matching.assert_not_called()

    def test_wrong_persistent_delta_keeps_uncertain_lock(self):
        api=match_api(1,0,[5,2])
        with self.assertRaises(WorkflowFailure) as caught:
            PvpFlow(api).run(3,Mock(return_value=dict(battle_result=1,end_inven_index=[1])),persistent_tickets=2)
        self.assertTrue(caught.exception.reconciliation_required)
        self.assertIn('persistent_tickets',caught.exception.phase)


class LocalJournal:
    def __init__(self,directory):
        self.directory=Path(directory);self.ledger=self.directory/'ledger.private.json'
        self.rows=[];self.verified=[];self.reward_responses=[]
        self.session_marker=object()
    def save(self):
        self.ledger.write_text(json.dumps(self.rows),encoding='utf-8')
    def record_verified(self,event):
        self.verified.append(event)


class ArenaBatchJournalTests(unittest.TestCase):
    def service(self,directory,free=5,stopped=None):
        client=LocalJournal(directory)
        api=SimpleNamespace(client=client,call=lambda name,**params:facts(free)[name])
        service=AssistantService(api,SimpleNamespace(tables=SimpleNamespace(rows=lambda name:{})),stopped=stopped)
        state={'free':free,'vp':100}
        def match(boost,persistent):
            service.begin()
            client.rows.append(dict(path='/PvpBattleMatching',prefix='001-PvpBattleMatching'))
            client.save()
            arena_claim_send(api,'end',details=dict(battle_result=1))
            arena_claim_send(api,'exit')
            before=state['free'];state['free']-=boost;state['vp']+=16*boost
            return service.verified('arena',dict(response={},post=dict(base_info=dict(vp=state['vp'])),exit_state={},
                checks=dict(tickets=True,wins=True),resource_changes=[dict(type=15,name='免费竞技场券',
                before=before,after=state['free'],delta=-boost)]),checks=['tickets','wins'])
        service.arena_match=Mock(side_effect=match)
        return service,client

    def test_distinct_claims_and_child_ledgers_are_aggregated_without_replay(self):
        with tempfile.TemporaryDirectory() as folder:
            service,client=self.service(folder)
            starts=[];ends=[]
            client.arena_match_started=lambda *args:starts.append(args)
            client.arena_match_verified=lambda *args:ends.append(args)
            result=service.run('arena_batch',dict(tickets=2,persistent_tickets=0))
            self.assertEqual(result['batch_summary']['completed_battles'],2)
            self.assertEqual(result['plan']['remainder'],1)
            self.assertEqual(result['batch_summary']['persistent_used'],0)
            self.assertEqual(client.directory,Path(folder))
            self.assertEqual([r['prefix'] for r in client.rows],
                             ['arena-match-0001/001-PvpBattleMatching','arena-match-0002/001-PvpBattleMatching'])
            self.assertEqual(len(starts),2);self.assertEqual(len(ends),2)
            for index in (1,2):
                child=Path(folder)/f'arena-match-{index:04d}'
                self.assertTrue((child/'arena-end-claim.private.json').is_file())
                self.assertTrue((child/'arena-exit-claim.private.json').is_file())
                self.assertEqual(json.loads((child/'ledger.private.json').read_text())[0]['prefix'],'001-PvpBattleMatching')
            self.assertEqual(json.loads((Path(folder)/'arena-batch.private.json').read_text())['status'],'completed')

    def test_failure_stops_later_matches_and_retains_failed_scope(self):
        with tempfile.TemporaryDirectory() as folder:
            service,client=self.service(folder,free=7)
            first=service.arena_match.side_effect
            def failing(boost,persistent):
                if len(client.directory.name) and client.directory.name.endswith('0002'):
                    service.begin();raise WorkflowFailure('timeout',reconciliation_required=True)
                return first(boost,persistent)
            service.arena_match.side_effect=failing
            with self.assertRaises(WorkflowFailure):service.run('arena_batch',dict(tickets=2,persistent_tickets=0))
            self.assertEqual(service.arena_match.call_count,2)
            self.assertFalse((Path(folder)/'arena-match-0003').exists())
            self.assertEqual(client.directory,Path(folder));self.assertTrue(service.pending)
            manifest=json.loads((Path(folder)/'arena-batch.private.json').read_text())
            self.assertEqual(manifest['status'],'failed')
            self.assertEqual(manifest['current_match']['index'],2)

    def test_stop_is_observed_between_confirmed_matches(self):
        with tempfile.TemporaryDirectory() as folder:
            stopped=Mock(side_effect=[False,True])
            service,client=self.service(folder,free=7,stopped=stopped)
            result=service.run('arena_batch',dict(tickets=2,persistent_tickets=0))
            self.assertEqual(service.arena_match.call_count,1)
            self.assertTrue(result['batch_summary']['stopped'])
            self.assertEqual(result['batch_summary']['completed_battles'],1)
            self.assertFalse(service.pending)

    def test_existing_match_evidence_is_never_reused_or_deleted(self):
        with tempfile.TemporaryDirectory() as folder:
            api=SimpleNamespace(client=LocalJournal(folder))
            with arena_match_scope(api,1):pass
            with self.assertRaises(FileExistsError):
                with arena_match_scope(api,1):pass

    def test_explicit_budget_runs_real_single_flows_with_fresh_stack_after_each_payment(self):
        with tempfile.TemporaryDirectory() as folder:
            script=[('BattleVerifyState',pb.BattleVerifyStateResponse(state=3)),
                    ('ChargeCostInfo',tickets(1)),
                    ('LoginUser',pb.LoginUserResponse(user_info=dict(pvp_ticket_stack=5))),
                    ('PvpBattleUserInfo',user())]
            for index,(free,stack,after_stack) in enumerate(((1,5,4),(0,4,2))):
                script.extend([
                    ('BattleVerifyState',pb.BattleVerifyStateResponse(state=3)),
                    ('ChargeCostInfo',tickets(free)),
                    ('LoginUser',pb.LoginUserResponse(user_info=dict(pvp_ticket_stack=stack))),
                    ('PvpBattleUserInfo',user(100+32*index,index)),
                    ('PvpBattleMatching',pb.PvpBattleMatchingResponse()),('BattleVerifyState',active()),
                    ('BattleVerifyState',active()),('PvpBattleEnd',pb.PvpBattleEndResponse(battle_result=1,change_vp=32)),
                    ('BattleVerifyState',active()),('BattleExit',pb.BattleExitResponse()),
                    ('LoginUser',pb.LoginUserResponse(user_info=dict(pvp_ticket_stack=after_stack))),
                    ('BattleVerifyState',pb.BattleVerifyStateResponse(state=3)),
                    ('PvpBattleUserInfo',user(132+32*index,index+1)),('ChargeCostInfo',tickets(0))])
            client=LocalJournal(folder)
            class OfflineAPI:
                def __init__(self):
                    self.client=client;self.calls=[];self.script=iter(script)
                    self.pvp=SimpleNamespace(pvp_battle_user_info=lambda:self.call('PvpBattleUserInfo'),
                        pvp_battle_matching=lambda **kw:self.call('PvpBattleMatching',**kw),
                        pvp_battle_end=lambda **kw:self.call('PvpBattleEnd',**kw))
                    self.battle=SimpleNamespace(battle_verify_state=lambda:self.call('BattleVerifyState'),
                                               battle_exit=lambda **kw:self.call('BattleExit',**kw))
                def call(self,name,**params):
                    self.calls.append((name,params));expected,response=next(self.script)
                    if name!=expected:raise AssertionError((name,expected))
                    prefix=f'{len(client.rows)+1:03d}-{name}'
                    request=getattr(pb,name+'Request')(**params)
                    client.rows.append(dict(path='/'+name,prefix=prefix,status='returned',decoded=True,
                                            transport=dict(http_status=200,error_type=0)))
                    (client.directory/(prefix+'.request.private.pb')).write_bytes(request.SerializeToString())
                    (client.directory/(prefix+'.response.private.pb')).write_bytes(response.SerializeToString())
                    client.save();return response
            api=OfflineAPI()
            client.arena_refresh_wallet=lambda phase:api.call('LoginUser').user_info
            catalog=SimpleNamespace(tables=SimpleNamespace(rows=lambda name:{}),
                                    annotate=lambda value:MessageToDict(value,preserving_proto_field_name=True))
            service=AssistantService(api,catalog)
            provider=Mock(return_value=dict(battle_result=1,end_inven_index=[1]))
            provider.client_skip.return_value=dict(battle_result=1,end_inven_index=[1])
            provider.report.return_value={};provider.preflight={}
            with patch('battle_engine.provider.PythonPvpResultProvider.capture',return_value=provider):
                result=service.run('arena_batch',dict(tickets=2,persistent_tickets=3))
            self.assertEqual(result['batch_summary'],dict(planned_battles=2,completed_battles=2,planned_tickets=4,
                              used_tickets=4,free_used=1,persistent_used=3,stopped=False))
            self.assertEqual([params['boost_pvp_ticket'] for name,params in api.calls if name=='PvpBattleMatching'],[2,2])
            self.assertEqual(sum(name=='LoginUser' for name,params in api.calls),5)
            from battle_charge import SOURCE_CHARGE_TYPES
            self.assertEqual(sum(params.get('element_type')==list(SOURCE_CHARGE_TYPES)
                                 for name,params in api.calls if name=='ChargeCostInfo'),3)
            self.assertEqual(provider.client_skip.call_count,2)
            self.assertTrue(all(battle['checks']['persistent_tickets'] for battle in result['battles']))
            for index in (1,2):
                rows=json.loads((Path(folder)/f'arena-match-{index:04d}'/'ledger.private.json').read_text())
                self.assertEqual(sum(row['path']=='/PvpBattleEnd' for row in rows),1)
                self.assertEqual(sum(row['path']=='/LoginUser' for row in rows),2)


if __name__=='__main__':
    unittest.main()
