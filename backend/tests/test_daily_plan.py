"""Daily dependency, budget and checkpoint tests; no network is available."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from assistant_daily import (DailyExecutionFailure, DailyPlanError, build_daily_plan,
                             load_daily_checkpoint, run_daily, validate_daily_resume, resolve_daily_step)
from assistant_service import AssistantCondition
from assistant_state import decision
from game_workflows import WorkflowFailure


def params(*steps, budget=40):
    return dict(steps=list(steps), hunt_group_id=2, hunt_id=4, rice_budget=budget)


class LocalService:
    def __init__(self, directory, *, account='account-a', rice=17):
        directory.mkdir(exist_ok=True)
        self.api=NS(client=NS(directory=directory, rows=[], state_context=dict(account=account,data_version='v1')))
        self.tables=NS(rows=lambda name:{(2,4):NS(typeGroupId=1,apPerTime=8)} if name=='HuntDispatchTable' else {})
        self.completed=[];self.pending=False;self.facts={};self.step_results=[]
        self.rice=rice;self.handlers={};self.executed=[];self.panels=0;self.progress_events=[];self.should_stop=False
        self.panel_failure=None;self.check_running=False
        self._save_rows()

    def _save_rows(self):
        (self.api.client.directory/'ledger.private.json').write_text(json.dumps(self.api.client.rows),encoding='utf-8')

    def emit(self,path):
        self.api.client.rows.append(dict(path='/'+path,prefix=str(len(self.api.client.rows)),
                                        status='returned',decoded=True,transport=dict(http_status=200,error_type=0)))
        self._save_rows()

    def panel(self,name):
        self.panels+=1;self.emit('ServerNowTime')
        if self.panels==self.panel_failure:raise WorkflowFailure('Panel read')
        return dict(checklist=dict(panel=self.panels))

    def read(self,name,**kwargs):
        if name!='ChargeCostInfo':raise AssertionError(name)
        self.emit(name)
        return pb.ChargeCostInfoResponse(cost_time_info=[] if self.rice is None else
            [dict(cost_item_info=dict(type=21,item_count=self.rice))])

    def run(self,name,value):
        self.executed.append((name,value))
        if self.check_running:
            saved=json.loads((self.api.client.directory/'daily-checkpoint.private.json').read_text(encoding='utf-8'))
            expected='daily_hunt' if name=='hunt' else name
            if next(s for s in saved['steps'] if s['name']==expected)['status']!='running':
                raise AssertionError('step was not durable before execution')
        if name in self.handlers:return self.handlers[name](value)
        routes=dict(home='MyRoomUserInfo',hunt='HuntDispatch',mail='MailOpen',free_all='GachaBuy',
                    cafeteria='CafeteriaCumulativeReward',arena='PvpBattleMatching',totalwar='TotalWarReward',
                    daily='MissionClear',weekly='MissionClear',events='MissionClear',passes='PassReward',dispatch_claim='DispatchReward')
        self.emit(routes[name]);self.pending=False
        if name=='hunt':return dict(resource_changes=[dict(type=21,delta=-8*value['count'])],requested_ap=8*value['count'])
        return dict(verification=dict(level='business_postconditions'),completed=name)

    def claim_ready_missions(self,name):return self.run(name,{})
    def export(self,value):return deepcopy(value)
    def stopped(self):return self.should_stop
    def progress(self,*args):self.progress_events.append(args)


class DailyPlanTests(unittest.TestCase):
    def test_explicit_dependencies_put_all_selected_activities_before_rewards(self):
        p=build_daily_plan(params('passes','daily','arena','totalwar','home'),account='a')
        names=[n['name'] for n in p['steps']]
        self.assertEqual(names,['home','arena','totalwar','daily','passes'])
        for n in p['steps']:
            if n['name'] in ('daily','passes'):self.assertEqual(n['after'],['home','arena','totalwar'])

    def test_parameter_hash_is_stable_for_checkbox_order(self):
        a=build_daily_plan(params('daily','home'),account='a')
        b=build_daily_plan(params('home','daily'),account='a')
        self.assertEqual(a['parameters_hash'],b['parameters_hash'])

    def test_invalid_parameters_are_rejected(self):
        for p in (params('home','home'),params('unknown'),params('home',budget=201),params({},budget=10)):
            with self.subTest(p=p),self.assertRaises(DailyPlanError):build_daily_plan(p)

    def test_steps_are_durable_before_execution_and_budget_uses_actual_receipt(self):
        with tempfile.TemporaryDirectory() as d:
            s=LocalService(Path(d));s.check_running=True
            result=run_daily(s,params('daily','daily_hunt'))
            self.assertEqual([n for n,_ in s.executed],['hunt','daily'])
            self.assertEqual(s.executed[0][1]['count'],2)
            self.assertEqual(result['summary']['free_rice_spent'],16)
            saved=load_daily_checkpoint(d)
            self.assertEqual(saved['steps'][0]['status'],'completed')
            self.assertTrue(result['summary']['all_steps_terminal'])
            self.assertFalse(result['summary']['business_goals_confirmed'])

    def test_missing_free_rice_blocks_and_does_not_become_zero_balance(self):
        with tempfile.TemporaryDirectory() as d:
            s=LocalService(Path(d),rice=None)
            with self.assertRaises(DailyExecutionFailure) as caught:run_daily(s,params('daily_hunt','daily'))
            self.assertFalse(caught.exception.reconciliation_required)
            self.assertEqual(caught.exception.step_results[0]['status'],'blocked')
            self.assertEqual(caught.exception.step_results[0]['result']['eligibility']['status'],'missing_state')
            self.assertEqual(s.executed,[])

    def test_zero_rice_skips_hunt_but_reward_dependency_can_continue(self):
        with tempfile.TemporaryDirectory() as d:
            s=LocalService(Path(d),rice=0)
            result=run_daily(s,params('daily_hunt','daily'))
            self.assertEqual([n for n,_ in s.executed],['daily'])
            self.assertEqual(result['steps'][0]['status'],'skipped')
            self.assertEqual(result['summary']['status'],'completed_with_skips')

    def test_local_unavailable_gate_skips_without_locking_even_if_begin_was_called(self):
        with tempfile.TemporaryDirectory() as d:
            s=LocalService(Path(d))
            def unavailable(v):
                s.pending=True
                gate=decision('unavailable','当前条件不足')
                raise AssistantCondition(gate['reason'],gate)
            s.handlers['arena']=unavailable
            result=run_daily(s,params('arena','daily'))
            self.assertEqual(result['steps'][0]['status'],'skipped');self.assertFalse(s.pending)
            self.assertEqual([n for n,_ in s.executed],['arena','daily'])

    def test_uncertain_mutation_stops_before_reward_and_preserves_success(self):
        with tempfile.TemporaryDirectory() as d:
            s=LocalService(Path(d))
            def fail(v):
                s.emit('PvpBattleMatching')
                raise WorkflowFailure('matching timeout',reconciliation_required=True)
            s.handlers['arena']=fail
            with self.assertRaises(DailyExecutionFailure) as caught:run_daily(s,params('mail','arena','daily'))
            self.assertTrue(caught.exception.reconciliation_required)
            self.assertEqual([n['status'] for n in caught.exception.step_results],['completed','uncertain','pending'])
            self.assertEqual([n for n,_ in s.executed],['mail','arena'])
            with self.assertRaises(DailyPlanError):validate_daily_resume(load_daily_checkpoint(d),params('mail','arena','daily'),account='account-a',data_version='v1')

    def test_successful_submutation_then_read_failure_cannot_replay_whole_step(self):
        with tempfile.TemporaryDirectory() as d:
            s=LocalService(Path(d))
            def partial(v):
                s.emit('GachaBuy');s.pending=False
                raise WorkflowFailure('GachaInfo read')
            s.handlers['free_all']=partial
            with self.assertRaises(DailyExecutionFailure) as caught:run_daily(s,params('free_all','daily'))
            self.assertTrue(caught.exception.reconciliation_required)
            self.assertEqual(caught.exception.step_results[0]['mutation_count'],1)

    def test_missing_hunt_receipt_keeps_lock_instead_of_guessing_spend(self):
        with tempfile.TemporaryDirectory() as d:
            s=LocalService(Path(d))
            def incomplete(v):s.emit('HuntDispatch');return dict(ok=True)
            s.handlers['hunt']=incomplete
            with self.assertRaises(DailyExecutionFailure) as caught:run_daily(s,params('daily_hunt'))
            self.assertTrue(caught.exception.reconciliation_required)

    def test_workflow_return_does_not_override_unconfirmed_mutation(self):
        with tempfile.TemporaryDirectory() as d:
            s=LocalService(Path(d))
            def false_success(v):
                s.emit('MailOpen');s.api.client.rows[-1]['decoded']=False;s._save_rows()
                return dict(success=True)
            s.handlers['mail']=false_success
            with self.assertRaises(DailyExecutionFailure) as caught:run_daily(s,params('mail','daily'))
            self.assertTrue(caught.exception.reconciliation_required)
            self.assertEqual([n for n,_ in s.executed],['mail'])

    def failed_read(self,root):
        s=LocalService(root/'first')
        def fail(v):s.emit('GachaInfo');raise WorkflowFailure('GachaInfo query')
        s.handlers['free_all']=fail
        with self.assertRaises(DailyExecutionFailure):run_daily(s,params('mail','free_all','daily'))
        return s

    def test_resume_only_unfinished_steps_with_identical_account_and_parameters(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);s=self.failed_read(root);second=LocalService(root/'second')
            result=run_daily(second,params('mail','free_all','daily'),resume_from=s.api.client.directory)
            self.assertEqual([n for n,_ in second.executed],['free_all','daily'])
            self.assertEqual(result['steps'][0]['proof']['evidence'],str(s.api.client.directory))
            self.assertEqual(load_daily_checkpoint(s.api.client.directory)['_checkpoint_path'],result['checkpoint'])

    def test_account_or_budget_change_refuses_before_any_query(self):
        for changed in ('account','budget'):
            with self.subTest(changed=changed),tempfile.TemporaryDirectory() as d:
                root=Path(d);s=self.failed_read(root)
                second=LocalService(root/'second',account='other' if changed=='account' else 'account-a')
                p=params('mail','free_all','daily',budget=41 if changed=='budget' else 40)
                with self.assertRaises(DailyPlanError):run_daily(second,p,resume_from=s.api.client.directory)
                self.assertEqual(second.panels,0);self.assertEqual(second.executed,[])

    def test_changed_completed_result_or_ledger_proof_refuses_resume(self):
        for changed in ('result','ledger'):
            with self.subTest(changed=changed),tempfile.TemporaryDirectory() as d:
                root=Path(d);s=self.failed_read(root);checkpoint=load_daily_checkpoint(s.api.client.directory)
                if changed=='result':checkpoint['steps'][0]['result']['completed']='changed'
                else:
                    path=s.api.client.directory/'ledger.private.json'
                    rows=json.loads(path.read_text());rows[checkpoint['steps'][0]['proof']['start']]['status']='changed'
                    path.write_text(json.dumps(rows))
                with self.assertRaises(DailyPlanError):validate_daily_resume(checkpoint,params('mail','free_all','daily'),account='account-a',data_version='v1')

    def test_unknown_running_step_never_automatically_retries(self):
        with tempfile.TemporaryDirectory() as d:
            s=self.failed_read(Path(d));checkpoint=load_daily_checkpoint(s.api.client.directory)
            checkpoint['steps'][1]['status']='running'
            with self.assertRaises(DailyPlanError):validate_daily_resume(checkpoint,params('mail','free_all','daily'),account='account-a',data_version='v1')

    def test_final_checklist_failure_resume_queries_only(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);first=LocalService(root/'first');first.panel_failure=2
            with self.assertRaises(DailyExecutionFailure):run_daily(first,params('mail','daily'))
            second=LocalService(root/'second')
            result=run_daily(second,params('mail','daily'),resume_from=first.api.client.directory)
            self.assertEqual(second.executed,[]);self.assertEqual(result['summary']['status'],'completed')

    def test_pause_keeps_completed_steps_and_resumes_remaining(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);first=LocalService(root/'first')
            def pause(v):first.emit('MyRoomUserInfo');first.should_stop=True;return dict(done=True)
            first.handlers['home']=pause
            with self.assertRaises(DailyExecutionFailure) as caught:run_daily(first,params('home','daily'))
            self.assertEqual(caught.exception.summary['status'],'paused')
            second=LocalService(root/'second')
            run_daily(second,params('home','daily'),resume_from=first.api.client.directory)
            self.assertEqual([n for n,_ in second.executed],['daily'])

    def test_new_run_cannot_overwrite_existing_checkpoint(self):
        with tempfile.TemporaryDirectory() as d:
            s=LocalService(Path(d));run_daily(s,params('home'))
            with self.assertRaises(DailyPlanError):run_daily(s,params('home'))

    def test_data_version_change_or_unconfirmed_version_cannot_resume(self):
        with tempfile.TemporaryDirectory() as d:
            s=self.failed_read(Path(d));checkpoint=load_daily_checkpoint(s.api.client.directory)
            for version in (None,'v2'):
                with self.subTest(version=version),self.assertRaises(DailyPlanError):
                    validate_daily_resume(checkpoint,params('mail','free_all','daily'),account='account-a',data_version=version)


def record(service,name,response=None,request=None,*,error=0,message=''):
    service.emit(name)
    row=service.api.client.rows[-1]
    row.update(decoded=error==0,transport=dict(http_status=200,error_type=error,error_message=message))
    service._save_rows()
    directory=service.api.client.directory
    if response is not None:(directory/(row['prefix']+'.response.private.pb')).write_bytes(response.SerializeToString())
    if request is not None:(directory/(row['prefix']+'.request.private.pb')).write_bytes(request.SerializeToString())


def arena_user(vp=100,wins=0):return pb.PvpBattleUserInfoResponse(engine_type=1,base_info=dict(vp=vp,win_count=wins))
def free_cost(kind,count):return pb.ChargeCostInfoResponse(cost_time_info=[dict(cost_item_info=dict(type=kind,item_count=count))])


class DailyResolutionTests(unittest.TestCase):
    def interrupted_arena(self,root,*,rejected=False,crashed=False):
        service=LocalService(root/'source')
        def fail(v):
            record(service,'PvpBattleUserInfo',arena_user())
            record(service,'ChargeCostInfo',free_cost(15,3))
            record(service,'PvpBattleMatching',None if rejected else pb.PvpBattleMatchingResponse(),
                   pb.PvpBattleMatchingRequest(boost_pvp_ticket=1),error=19 if rejected else 0)
            if crashed:raise SystemExit('simulated process exit')
            raise WorkflowFailure('arena interrupted',reconciliation_required=True)
        service.handlers['arena']=fail
        with self.assertRaises(SystemExit if crashed else DailyExecutionFailure):run_daily(service,params('arena','daily'))
        return service

    def arena_recovery(self,root,source,*,rejected=False,tickets=2):
        recovery=LocalService(root/'recovery')
        if not rejected:
            record(recovery,'PvpBattleEnd',pb.PvpBattleEndResponse(battle_result=1,change_vp=16),pb.PvpBattleEndRequest(battle_result=1))
            record(recovery,'BattleExit',pb.BattleExitResponse(),pb.BattleExitRequest())
            (source.api.client.directory/'resume-attempts.private.json').write_text(json.dumps([dict(evidence=str(recovery.api.client.directory))]))
        record(recovery,'BattleVerifyState',pb.BattleVerifyStateResponse(state=3))
        record(recovery,'PvpBattleUserInfo',arena_user() if rejected else arena_user(116,1))
        record(recovery,'ChargeCostInfo',free_cost(15,3 if rejected else tickets))
        return recovery

    def test_completed_arena_resolution_preserves_old_ledger_and_only_resumes_rewards(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);source=self.interrupted_arena(root);recovery=self.arena_recovery(root,source)
            old=load_daily_checkpoint(source.api.client.directory);ledger=(source.api.client.directory/'ledger.private.json').read_bytes()
            result=resolve_daily_step(source.api.client.directory,evidence=recovery.api.client.directory,outcome='completed',result=dict(recovery_mode='computed_and_settled'))
            current=load_daily_checkpoint(source.api.client.directory)
            self.assertEqual(result['operation'],'arena');self.assertEqual(current['steps'][0]['status'],'completed')
            self.assertEqual(current['steps'][0]['proof'],old['steps'][0]['proof'])
            self.assertEqual(current['steps'][0]['resolution']['original_state']['result_hash'],old['steps'][0]['result_hash'])
            self.assertEqual((source.api.client.directory/'ledger.private.json').read_bytes(),ledger)
            second=LocalService(root/'continued')
            run_daily(second,params('arena','daily'),resume_from=source.api.client.directory)
            self.assertEqual([n for n,_ in second.executed],['daily'])

    def test_rejected_arena_resolution_skips_instead_of_rematching(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);source=self.interrupted_arena(root,rejected=True);recovery=self.arena_recovery(root,source,rejected=True)
            resolve_daily_step(source.api.client.directory,evidence=recovery.api.client.directory,outcome='skipped',result=dict(business_code=19))
            second=LocalService(root/'continued');result=run_daily(second,params('arena','daily'),resume_from=source.api.client.directory)
            self.assertEqual(result['steps'][0]['status'],'skipped');self.assertEqual([n for n,_ in second.executed],['daily'])

    def test_claimed_boolean_success_cannot_override_failed_raw_payment_evidence(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);source=self.interrupted_arena(root);recovery=self.arena_recovery(root,source,tickets=3)
            with self.assertRaises(DailyPlanError):resolve_daily_step(source.api.client.directory,evidence=recovery.api.client.directory,
                outcome='completed',result=dict(success=True,checks=dict(all=True)))
            self.assertEqual(load_daily_checkpoint(source.api.client.directory)['steps'][0]['status'],'uncertain')

    def test_running_after_process_crash_can_only_resolve_from_raw_evidence(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);source=self.interrupted_arena(root,crashed=True);recovery=self.arena_recovery(root,source)
            before=load_daily_checkpoint(source.api.client.directory)
            self.assertEqual(before['steps'][0]['status'],'running');self.assertIsInstance(before['steps'][0]['ledger_start'],int)
            resolve_daily_step(source.api.client.directory,evidence=recovery.api.client.directory,outcome='completed',result={})
            validate_daily_resume(load_daily_checkpoint(source.api.client.directory),params('arena','daily'),account='account-a',data_version='v1')

    def test_recovery_evidence_tampering_blocks_later_resume(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);source=self.interrupted_arena(root);recovery=self.arena_recovery(root,source)
            resolve_daily_step(source.api.client.directory,evidence=recovery.api.client.directory,outcome='completed',result={})
            recovery.api.client.rows[0]['decoded']=False;recovery._save_rows()
            with self.assertRaises(DailyPlanError):validate_daily_resume(load_daily_checkpoint(source.api.client.directory),
                params('arena','daily'),account='account-a',data_version='v1')

    def test_exact_hunt_rejection_resolves_only_matching_daily_step(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);source=LocalService(root/'source')
            def fail(v):
                record(source,'HuntDispatchInfo',pb.HuntDispatchInfoResponse());record(source,'ItemInfo',pb.ItemInfoResponse())
                record(source,'HuntDispatch',request=pb.HuntDispatchRequest(hunt_dispatch_group_id=2,hunt_dispatch_id=4,count=2),error=-18,
                       message="User's charge cost time has not yet been reset. (elementType: 21, lastChargeTime: 2026-11-16 00:00:00)")
                raise WorkflowFailure('hunt reject',reconciliation_required=True)
            source.handlers['hunt']=fail
            with self.assertRaises(DailyExecutionFailure):run_daily(source,params('daily_hunt','daily'))
            recovery=LocalService(root/'recovery')
            record(recovery,'HuntDispatchInfo',pb.HuntDispatchInfoResponse());record(recovery,'ItemInfo',pb.ItemInfoResponse())
            record(recovery,'ChargeCostInfo',free_cost(21,90))
            result=resolve_daily_step(source.api.client.directory,evidence=recovery.api.client.directory,outcome='skipped',result={})
            self.assertEqual(result['operation'],'hunt');self.assertEqual(result['summary']['free_rice_spent'],0)

    def test_mission_rejection_preserves_prior_success_and_skips_only_failed_step(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);source=LocalService(root/'source')
            def fail(v):
                record(source,'MissionInfo',pb.MissionInfoResponse())
                record(source,'MissionClear',request=pb.MissionClearRequest(group_type=0,group_id=1),error=19)
                record(source,'MissionInfo',pb.MissionInfoResponse())
                raise WorkflowFailure('mission rejected',reconciliation_required=True)
            source.handlers['daily']=fail
            with self.assertRaises(DailyExecutionFailure):run_daily(source,params('mail','daily','weekly'))
            recovery=LocalService(root/'recovery');record(recovery,'MissionInfo',pb.MissionInfoResponse())
            resolve_daily_step(source.api.client.directory,evidence=recovery.api.client.directory,outcome='skipped',result={})
            continued=LocalService(root/'continued');run_daily(continued,params('mail','daily','weekly'),resume_from=source.api.client.directory)
            self.assertEqual([n for n,_ in continued.executed],['weekly'])


if __name__=='__main__':unittest.main()
