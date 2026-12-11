"""Real Flask/controller integration with an entirely local journal API."""
from copy import deepcopy
import json
from pathlib import Path
import re
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock,patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from assistant_cache import QueryCache
from assistant_daily import DailyExecutionFailure, load_daily_checkpoint, run_daily
from assistant_service import AssistantService,DAILY_DEFAULTS
from game_catalog import NameCatalog, ROOT
from game_workflows import WorkflowFailure, BattleTeamPrecondition
from battle_engine.inputs import BattleInputError
from webui import WebController, create_app, READ_ONLY
from backend.tests.test_daily_plan import LocalService, params, record, free_cost, arena_user


class LocalJournalAPI:
    """Records real typed protobufs but never creates any network transport."""
    def __init__(self, directory, overrides=None):
        directory.mkdir(parents=True, exist_ok=False)
        self.overrides=overrides or {};self.calls=[]
        self.client=NS(directory=directory,rows=[],last_result={},owner_index='1',reward_responses=[],
                       on_event=None,on_response=None,close=lambda:None,record_verified=lambda value:None)
        self.mail=NS(mail_info=lambda **p:self.call('MailInfo',**p),mail_open=lambda **p:self.call('MailOpen',**p))
        self._save()

    def _save(self):
        (self.client.directory/'ledger.private.json').write_text(json.dumps(self.client.rows),encoding='utf-8')

    def call(self,name,**parameters):
        self.calls.append((name,parameters))
        request=getattr(pb,name+'Request')(**parameters)
        if name in self.overrides:
            response=self.overrides[name]
            response=response() if callable(response) else response
        elif name=='ServerNowTime':response=pb.ServerNowTimeResponse(server_time=1794787200000)
        else:response=getattr(pb,name+'Response')()
        prefix=f'{len(self.client.rows):03d}-{name}'
        self.client.last_result=dict(path='/'+name,http_status=200,error_type=0 if response is not None else None)
        row=dict(path='/'+name,prefix=prefix,status='returned',decoded=response is not None,transport=dict(self.client.last_result))
        self.client.rows.append(row)
        (self.client.directory/(prefix+'.request.private.pb')).write_bytes(request.SerializeToString())
        if response is not None:
            (self.client.directory/(prefix+'.response.private.pb')).write_bytes(response.SerializeToString())
            if self.client.on_response:self.client.on_response('/'+name,request,response)
        self._save()
        if self.client.on_event:self.client.on_event(dict(row))
        return response


class DailyWebUITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalog=NameCatalog()
        cls.base=ROOT/'local-validation/2026-11-16/webui-logic-replan/daily-webui-tests'
        cls.base.mkdir(parents=True,exist_ok=True)

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='case-',dir=self.base)
        self.root=Path(self.temp.name);self.created=[];self.overrides={}
        def connect(directory,**kwargs):
            if kwargs.get('refresh'):raise AssertionError('Daily must not log in')
            api=LocalJournalAPI(directory,self.overrides);self.created.append(api)
            return api,None
        self.connector=Mock(side_effect=connect)
        self.controller=WebController(self.catalog,self.connector,self.root/'live')
        self.controller.data_version='v1'
        self.controller.cache=QueryCache(self.root/'cache','test-owner','v1')
        self.controller.logged_in_at='synthetic-explicit-session'
        self.client=create_app(self.controller).test_client()
        self.host={'Host':'127.0.0.1:8772'}
        html=self.client.get('/',headers=self.host).text
        csrf=re.search(r'name="bd2-csrf" content="([^"]+)"',html).group(1)
        self.headers={**self.host,'X-BD2-CSRF':csrf}

    def tearDown(self):
        self.controller.close();self.temp.cleanup()

    def post(self,name,parameters=None):
        return self.client.post('/api/run',json=dict(kind='workflow' if name=='daily_run' else 'action',name=name,parameters=parameters or {}),headers=self.headers)

    def wait(self,response):
        self.assertEqual(response.status_code,202,response.text)
        self.controller.pool.submit(lambda:None).result(timeout=10)
        return self.controller.jobs[response.json['id']]

    def install(self,service,name='daily_run',state='failed'):
        ident='a'*16
        self.controller.jobs[ident]=dict(id=ident,name=name,state=state,label='本地模拟日常',
            started_at='2026-11-16T00:00:00+00:00',evidence=str(service.api.client.directory.relative_to(ROOT)))
        return ident

    def service(self):
        return LocalService(self.root/'source',account=self.controller.cache.account)

    def failed_read(self):
        service=self.service()
        def fail(v):service.emit('MyRoomUserInfo');raise WorkflowFailure('home read')
        service.handlers['home']=fail
        with self.assertRaises(DailyExecutionFailure):run_daily(service,params('mail','home','daily'))
        return service,self.install(service)

    def uncertain_arena(self,*,rejected=False):
        service=self.service()
        def fail(v):
            record(service,'PvpBattleUserInfo',arena_user());record(service,'ChargeCostInfo',free_cost(15,3))
            record(service,'PvpBattleMatching',None if rejected else pb.PvpBattleMatchingResponse(),
                pb.PvpBattleMatchingRequest(boost_pvp_ticket=1),error=19 if rejected else 0)
            raise WorkflowFailure('arena interrupted',reconciliation_required=True)
        service.handlers['arena']=fail
        with self.assertRaises(DailyExecutionFailure):run_daily(service,params('mail','arena','daily'))
        ident=self.install(service)
        self.controller.persist_pending(dict(name='daily_run',evidence=str(service.api.client.directory),
            account=self.controller.cache.account,data_version='v1',started_at='2026-11-16T00:00:00+00:00'))
        self.controller.reconciliation_required=True
        return service,ident

    def test_job_id_cannot_be_a_path_missing_id_or_extra_source(self):
        _,ident=self.failed_read()
        for parameters in ({'job_id':str(self.root/'source')},{'job_id':'../source'},{},
                           {'job_id':ident,'source':str(self.root/'source')}):
            with self.subTest(parameters=parameters):
                response=self.post('daily_resume',parameters)
                self.assertEqual(response.status_code,400)
        self.connector.assert_not_called()

    def test_unknown_or_non_daily_job_cannot_resume(self):
        self.controller.jobs['b'*16]=dict(id='b'*16,name='arena',state='failed',evidence=str(self.root))
        for ident in ('c'*16,'b'*16):self.assertEqual(self.post('daily_resume',{'job_id':ident}).status_code,400)
        self.connector.assert_not_called()

    def test_account_or_version_mismatch_rejected_before_connect(self):
        _,ident=self.failed_read();original=self.controller.cache
        self.controller.cache=QueryCache(self.root/'other-cache','other-owner','v1')
        self.assertEqual(self.post('daily_resume',{'job_id':ident}).status_code,400)
        self.controller.cache=original;self.controller.data_version='v2'
        self.assertEqual(self.post('daily_resume',{'job_id':ident}).status_code,400)
        self.connector.assert_not_called()

    def test_completed_daily_is_not_executed_again(self):
        service=self.service();run_daily(service,params('home'))
        ident=self.install(service,state='succeeded')
        response=self.post('daily_resume',{'job_id':ident})
        self.assertEqual(response.status_code,400)
        self.assertIsNone(self.client.get('/api/state',headers=self.host).json['daily_recovery'])
        self.connector.assert_not_called()

    def test_latest_completed_daily_hides_older_recovery_without_editing_history(self):
        older,older_id=self.failed_read()
        old_checkpoint=older.api.client.directory/'daily-checkpoint.private.json'
        original=old_checkpoint.read_bytes()
        latest=LocalService(self.root/'latest-completed',account=self.controller.cache.account)
        run_daily(latest,params('home'))
        ident='d'*16
        self.controller.jobs[ident]=dict(id=ident,name='daily_run',state='succeeded',label='本地模拟最新日常',
            started_at='2026-11-17T00:00:00+00:00',evidence=str(latest.api.client.directory.relative_to(ROOT)))
        response=self.client.get('/api/state',headers=self.host)
        self.assertEqual(response.status_code,200)
        self.assertIsNone(response.json['daily_recovery'])
        self.assertIn(older_id,self.controller.jobs)
        self.assertEqual(old_checkpoint.read_bytes(),original)
        self.connector.assert_not_called()

    def test_failed_read_resumes_remaining_steps_through_real_http_controller(self):
        service,ident=self.failed_read()
        self.assertTrue(self.client.get('/api/state',headers=self.host).json['daily_recovery']['can_resume'])
        job=self.wait(self.post('daily_resume',{'job_id':ident}))
        self.assertEqual(job['state'],'succeeded',job.get('error'))
        calls=[n for api in self.created for n,_ in api.calls]
        self.assertIn('MyRoomUserInfo',calls)
        self.assertNotIn('MailOpen',calls);self.assertNotIn('LoginUser',calls)
        self.assertTrue(all(n in READ_ONLY for n in calls))
        self.assertEqual(job['result']['daily_summary']['completed'],2)
        self.assertEqual(job['result']['daily_summary']['skipped'],1)
        self.assertIsNone(self.controller.pending_case)
        self.assertEqual(self.post('daily_resume',{'job_id':ident}).status_code,400)
        self.assertEqual(self.connector.call_count,1)

    def test_arena_input_failure_displays_safe_local_cause_without_matching_or_lock(self):
        for raw,expected in (('Multiply assigned PvP equipment','装备被重复分配'),
                             ('synthetic-private-inventory-value','队伍配置未通过本地校验')):
            with self.subTest(error=expected),patch.object(AssistantService,'arena_match',side_effect=BattleInputError(raw)):
                job=self.wait(self.post('daily_run',params('home','arena','daily')))
                self.assertEqual(job['state'],'failed',job)
                self.assertEqual(job['failure_category'],'local_validation')
                self.assertIn(expected,job['error'])
                self.assertIn('未发送该步骤变更请求',job['error'])
                self.assertNotIn(raw,job['error'])
                self.assertFalse(job['reconciliation_required'])
                self.assertIsNone(self.controller.pending_case)
                arena=next(v for v in job['step_results'] if v['name']=='arena')
                self.assertEqual(arena['status'],'failed_no_mutation')
                self.assertIn(expected,arena['reason'])
                self.assertFalse(any(n=='PvpBattleMatching' for api in self.created for n,_ in api.calls))

    def test_input_error_after_matching_still_preserves_original_battle_lock(self):
        self.journal_save_callback()
        def fail(assistant,*args,**kwargs):
            assistant.begin()
            assistant.api.call('PvpBattleMatching',boost_pvp_ticket=1)
            raise BattleInputError('synthetic-private-matched-input')
        with patch.object(AssistantService,'arena_match',fail):
            response=self.client.post('/api/run',json=dict(kind='workflow',name='arena',parameters={'tickets':1}),headers=self.headers)
            job=self.wait(response)
        self.assertEqual(job['state'],'failed')
        self.assertEqual(job['failure_category'],'post_query_failed')
        self.assertTrue(job['reconciliation_required'])
        self.assertIsNotNone(self.controller.pending_case)
        self.assertNotIn('未发送',job['error'])
        self.assertNotIn('synthetic-private',job['error'])
        self.assertEqual(sum(n=='PvpBattleMatching' for api in self.created for n,_ in api.calls),1)

    def test_event_team_failure_is_local_and_retains_previous_daily_steps(self):
        self.overrides['ChargeCostInfo']=free_cost(30,5)
        with patch('assistant_daily_events._battles',side_effect=BattleTeamPrecondition('temporary')):
            job=self.wait(self.post('daily_run',self.arena_daily_parameters('home','daily_event_battle','daily')))
        self.assertEqual(job['state'],'failed')
        self.assertEqual(job['failure_category'],'local_validation')
        self.assertIn('剧情／试用临时角色',job['error'])
        self.assertIn('未发送该步骤变更请求',job['error'])
        self.assertFalse(job['reconciliation_required'])
        self.assertIsNone(self.controller.pending_case)
        steps={s['name']:s for s in job['step_results']}
        self.assertEqual(steps['home']['status'],'completed')
        self.assertEqual(steps['daily_event_battle']['status'],'failed_no_mutation')
        self.assertIn('常驻角色',steps['daily_event_battle']['reason'])
        self.assertEqual(steps['daily']['status'],'pending')
        self.assertEqual(job['daily_summary']['free_event_ap_spent'],0)
        self.assertTrue(all(n in READ_ONLY for api in self.created for n,_ in api.calls))

    def test_team_precondition_after_matching_cannot_claim_nothing_was_sent(self):
        self.journal_save_callback()
        def fail(assistant,*args,**kwargs):
            assistant.begin()
            assistant.api.call('PvpBattleMatching',boost_pvp_ticket=1)
            raise BattleTeamPrecondition('temporary')
        with patch.object(AssistantService,'arena_match',fail):
            response=self.client.post('/api/run',json=dict(kind='workflow',name='arena',parameters={'tickets':1}),headers=self.headers)
            job=self.wait(response)
        self.assertEqual(job['state'],'failed')
        self.assertEqual(job['failure_category'],'post_query_failed')
        self.assertTrue(job['reconciliation_required'])
        self.assertIsNotNone(self.controller.pending_case)
        self.assertNotIn('未发送',job['error'])
        self.assertEqual(sum(n=='PvpBattleMatching' for api in self.created for n,_ in api.calls),1)

    def test_uncertain_step_cannot_resume_remaining_plan(self):
        _,ident=self.uncertain_arena()
        self.assertEqual(self.post('daily_resume',{'job_id':ident}).status_code,400)
        self.assertFalse(self.client.get('/api/state',headers=self.host).json['daily_recovery']['can_resume'])
        self.connector.assert_not_called();self.assertTrue(self.controller.reconciliation_required)

    def test_missing_state_blocked_step_resumes_with_read_only_zero_balance_skip(self):
        service=self.service();service.rice=None
        with self.assertRaises(DailyExecutionFailure):run_daily(service,params('mail','daily_hunt','daily'))
        ident=self.install(service)
        self.assertEqual(load_daily_checkpoint(service.api.client.directory)['steps'][1]['status'],'blocked')
        self.overrides=dict(ChargeCostInfo=free_cost(21,0))
        job=self.wait(self.post('daily_resume',{'job_id':ident}))
        self.assertEqual(job['state'],'succeeded',job.get('error'))
        self.assertEqual([s['status'] for s in job['result']['data']['steps']],['completed','skipped','skipped'])
        self.assertTrue(all(n in READ_ONLY for api in self.created for n,_ in api.calls))

    def test_version_change_after_prepare_does_not_create_zero_request_pending(self):
        _,ident=self.failed_read()
        prepared=self.client.post('/api/prepare',json=dict(kind='action',name='daily_resume',parameters={'job_id':ident}),headers=self.headers)
        self.assertEqual(prepared.status_code,200)
        self.controller.data_version='v2'
        response=self.client.post('/api/execute',json={'intent':prepared.json['intent']},headers=self.headers)
        job=self.wait(response)
        self.assertEqual(job['state'],'failed')
        self.assertEqual(self.created[0].calls,[])
        self.assertFalse(self.controller.reconciliation_required,'zero-request local refusal must not create an unknown mutation')
        self.assertIsNone(self.controller.pending_case)

    def test_scoped_arena_rejection_keeps_prior_mail_and_resumes_only_rewards(self):
        service,ident=self.uncertain_arena(rejected=True)
        original=(service.api.client.directory/'ledger.private.json').read_bytes()
        self.overrides=dict(BattleVerifyState=pb.BattleVerifyStateResponse(state=3),
                            PvpBattleUserInfo=arena_user(),ChargeCostInfo=free_cost(15,3))
        job=self.wait(self.post('arena_check'))
        self.assertEqual(job['state'],'succeeded',job.get('error'))
        self.assertFalse(self.controller.reconciliation_required)
        self.assertEqual(load_daily_checkpoint(service.api.client.directory)['steps'][1]['status'],'skipped')
        self.assertEqual((service.api.client.directory/'ledger.private.json').read_bytes(),original)
        continued=self.wait(self.post('daily_resume',{'job_id':ident}))
        self.assertEqual(continued['state'],'succeeded',continued.get('error'))
        calls=[n for api in self.created for n,_ in api.calls]
        self.assertNotIn('MailOpen',calls);self.assertNotIn('PvpBattleMatching',calls)
        self.assertTrue(all(n in READ_ONLY for n in calls))

    def test_scoped_hunt_rejection_uses_current_step_inventory_after_prior_mail(self):
        service=self.service()
        def fail(v):
            record(service,'HuntDispatchInfo',pb.HuntDispatchInfoResponse());record(service,'ItemInfo',pb.ItemInfoResponse())
            record(service,'HuntDispatch',request=pb.HuntDispatchRequest(hunt_dispatch_group_id=2,hunt_dispatch_id=4,count=2),error=-18,
                message="User's charge cost time has not yet been reset. (elementType: 21, lastChargeTime: 2026-11-16 00:00:00)")
            raise WorkflowFailure('hunt refused',reconciliation_required=True)
        service.handlers['hunt']=fail
        with self.assertRaises(DailyExecutionFailure):run_daily(service,params('mail','daily_hunt','daily'))
        self.install(service)
        self.controller.persist_pending(dict(name='daily_run',evidence=str(service.api.client.directory),
            account=self.controller.cache.account,data_version='v1'))
        self.controller.reconciliation_required=True
        self.overrides=dict(HuntDispatchInfo=pb.HuntDispatchInfoResponse(),ItemInfo=pb.ItemInfoResponse(),ChargeCostInfo=free_cost(21,90))
        job=self.wait(self.post('hunt_check'))
        self.assertEqual(job['state'],'succeeded',job.get('error'))
        self.assertIsNone(self.controller.pending_case)
        self.assertEqual([s['status'] for s in load_daily_checkpoint(service.api.client.directory)['steps']],['completed','skipped','pending'])
        self.assertEqual([n for n,_ in self.created[0].calls],['HuntDispatchInfo','ItemInfo','ChargeCostInfo'])

    def test_obsolete_attendance_stamp_recovers_readonly_and_resumes_only_remaining_steps(self):
        from backend.tests.test_attendance_recovery import source
        service=self.service()
        def fail(_):
            source(service.api.client.directory, service.api.client.rows)
            service.pending=True
            raise WorkflowFailure('EventReward',reconciliation_required=True)
        service.handlers['attendance']=fail
        with self.assertRaises(DailyExecutionFailure):
            run_daily(service,params('mail','attendance','daily'))
        ident=self.install(service)
        self.controller.persist_pending(dict(name='daily_run',evidence=str(service.api.client.directory),
            account=self.controller.cache.account,data_version='v1'))
        self.controller.reconciliation_required=True
        original=(service.api.client.directory/'ledger.private.json').read_bytes()
        before=load_daily_checkpoint(service.api.client.directory)
        self.overrides=dict(AttendanceInfo=pb.AttendanceInfoResponse(),
            ServerNowTime=pb.ServerNowTimeResponse(server_time=1100),
            EventRewardHistory=pb.EventRewardHistoryResponse())
        checked=self.wait(self.post('events_check'))
        self.assertEqual(checked['state'],'succeeded',checked.get('error'))
        self.assertFalse(self.controller.reconciliation_required)
        self.assertIsNone(self.controller.pending_case)
        self.assertEqual([n for n,_ in self.created[0].calls],
                         ['AttendanceInfo','ServerNowTime','EventRewardHistory'])
        self.assertEqual((service.api.client.directory/'ledger.private.json').read_bytes(),original)
        after=load_daily_checkpoint(service.api.client.directory)
        self.assertEqual(after['steps'][0],before['steps'][0])
        self.assertEqual([s['status'] for s in after['steps']],['completed','completed','pending'])
        continued=self.wait(self.post('daily_resume',{'job_id':ident}))
        self.assertEqual(continued['state'],'succeeded',continued.get('error'))
        calls=[n for api in self.created for n,_ in api.calls]
        self.assertTrue(all(n in READ_ONLY for n in calls))
        self.assertNotIn('Attendance',calls)
        self.assertNotIn('EventReward',calls)
        self.assertNotIn('MailOpen',calls)

    def test_failed_attendance_current_check_preserves_original_pending_and_checkpoint(self):
        from backend.tests.test_attendance_recovery import source
        service=self.service()
        def fail(_):
            source(service.api.client.directory, service.api.client.rows)
            service.pending=True
            raise WorkflowFailure('EventReward',reconciliation_required=True)
        service.handlers['attendance']=fail
        with self.assertRaises(DailyExecutionFailure):
            run_daily(service,params('attendance','daily'))
        self.install(service)
        pending=dict(name='daily_run',evidence=str(service.api.client.directory),
                     account=self.controller.cache.account,data_version='v1')
        self.controller.persist_pending(pending)
        self.controller.reconciliation_required=True
        checkpoint=service.api.client.directory/'daily-checkpoint.private.json'
        original=checkpoint.read_bytes()
        self.overrides=dict(ServerNowTime=pb.ServerNowTimeResponse(server_time=999))
        checked=self.wait(self.post('events_check'))
        self.assertEqual(checked['state'],'failed')
        self.assertTrue(self.controller.reconciliation_required)
        self.assertEqual(self.controller.pending_case,pending)
        self.assertEqual(checkpoint.read_bytes(),original)

    def test_scoped_mission_rejection_preserves_mail_and_only_resumes_weekly(self):
        service=self.service()
        def fail(v):
            record(service,'MissionInfo',pb.MissionInfoResponse())
            record(service,'MissionClear',request=pb.MissionClearRequest(group_type=0,group_id=1),error=19)
            record(service,'MissionInfo',pb.MissionInfoResponse())
            raise WorkflowFailure('mission rejected',reconciliation_required=True)
        service.handlers['daily']=fail
        with self.assertRaises(DailyExecutionFailure):run_daily(service,params('mail','daily','weekly'))
        ident=self.install(service)
        self.controller.persist_pending(dict(name='daily_run',evidence=str(service.api.client.directory),
            account=self.controller.cache.account,data_version='v1'))
        self.controller.reconciliation_required=True
        checked=self.wait(self.post('missions_check'))
        self.assertEqual(checked['state'],'succeeded',checked.get('error'))
        continued=self.wait(self.post('daily_resume',{'job_id':ident}))
        self.assertEqual(continued['state'],'succeeded',continued.get('error'))
        statuses=[s['status'] for s in continued['result']['data']['steps']]
        self.assertEqual(statuses,['completed','skipped','skipped'])
        self.assertNotIn('MailOpen',[n for api in self.created for n,_ in api.calls])

    def test_recovery_identity_mismatch_keeps_lock_without_game_query(self):
        _,_=self.uncertain_arena(rejected=True)
        self.controller.data_version='v2'
        job=self.wait(self.post('arena_check'))
        self.assertEqual(job['state'],'failed')
        self.assertTrue(self.controller.reconciliation_required)
        self.assertIsNotNone(self.controller.pending_case)
        self.assertEqual(self.created[0].calls,[])

    def test_missing_current_account_cannot_resolve_original_daily(self):
        self.uncertain_arena(rejected=True);self.controller.cache=None
        job=self.wait(self.post('arena_check'))
        self.assertEqual(job['state'],'failed')
        self.assertTrue(self.controller.reconciliation_required)
        self.assertEqual(self.created[0].calls,[])

    def arena_daily_parameters(self,*steps):
        value=deepcopy(DAILY_DEFAULTS)
        value.update(steps=list(steps),arena_tickets=40)
        return value

    def journal_save_callback(self):
        original=self.connector.side_effect
        def connect(directory,**kwargs):
            api,user=original(directory,**kwargs)
            api.client.save=api._save
            return api,user
        self.connector.side_effect=connect

    def test_v2_arena_child_pending_returns_to_parent_before_final_claims(self):
        self.journal_save_callback();free={'value':49};observed=[]
        self.overrides['ChargeCostInfo']=lambda:free_cost(15,free['value'])
        original=AssistantService.run
        def execute(assistant,name,value):
            if name=='arena':
                case=deepcopy(self.controller.pending_case)
                self.assertEqual(case['daily_step'],'arena')
                self.assertEqual(Path(case['evidence']),assistant.api.client.directory)
                self.assertEqual(Path(case['daily_evidence']),assistant.api.client.directory.parent)
                self.assertEqual(case['arena_parameters']['tickets'],value['tickets'])
                observed.append(value['tickets'])
                assistant.begin();assistant.api.call('PvpBattleMatching',boost_pvp_ticket=value['tickets'])
                free['value']-=value['tickets']
                return assistant.verified('arena',dict(resource_changes=[dict(type=15,delta=-value['tickets'])]))
            if name=='mail':
                case=self.controller.pending_case
                self.assertNotIn('daily_step',case)
                self.assertEqual(case['name'],'daily_run')
                self.assertEqual(Path(case['evidence']),assistant.api.client.directory)
                self.assertEqual(free['value'],0)
                observed.append('mail')
            return original(assistant,name,value)
        with patch.object(AssistantService,'run',execute):
            job=self.wait(self.post('daily_run',self.arena_daily_parameters('arena','mail')))
        self.assertEqual(job['state'],'succeeded',job.get('error'))
        self.assertEqual(observed,[40,9,'mail'])
        self.assertEqual(job['result']['daily_summary']['free_arena_tickets_spent'],49)
        self.assertIsNone(self.controller.pending_case)
        paths=[r['prefix'] for r in self.created[0].client.rows if r['path']=='/PvpBattleMatching']
        self.assertEqual([p.split('/')[0] for p in paths],['arena-match-0001','arena-match-0002'])

    def test_v2_arena_child_rejection_is_exposed_and_resolved_without_rematching(self):
        self.journal_save_callback();self.overrides['ChargeCostInfo']=free_cost(15,49)
        self.overrides.update(PvpBattleUserInfo=arena_user(),PvpBattleMatching=None)
        original=AssistantService.run
        def execute(assistant,name,value):
            if name!='arena':return original(assistant,name,value)
            assistant.read('PvpBattleUserInfo')
            assistant.read('ChargeCostInfo',element_type=[15])
            assistant.begin()
            assistant.api.call('PvpBattleMatching',boost_pvp_ticket=value['tickets'])
            assistant.api.client.rows[-1]['transport']['error_type']=19
            assistant.api.client.save()
            raise WorkflowFailure('synthetic matching rejection',reconciliation_required=True)
        with patch.object(AssistantService,'run',execute):
            failed=self.wait(self.post('daily_run',self.arena_daily_parameters('arena','mail')))
        self.assertEqual(failed['state'],'failed')
        self.assertTrue(failed['reconciliation_required'])
        case=deepcopy(self.controller.pending_case)
        self.assertEqual(case['daily_step'],'arena')
        state=self.client.get('/api/state',headers=self.host).json
        self.assertTrue(state['arena_pending']);self.assertEqual(state['recovery']['action'],'arena_check')
        self.overrides.update(BattleVerifyState=pb.BattleVerifyStateResponse(state=3),PvpBattleUserInfo=arena_user())
        checked=self.wait(self.post('arena_check'))
        self.assertEqual(checked['state'],'succeeded',checked.get('error'))
        self.assertIsNone(self.controller.pending_case)
        checkpoint=load_daily_checkpoint(case['daily_evidence'])
        self.assertEqual([s['status'] for s in checkpoint['steps']],['skipped','pending'])
        resumed=self.wait(self.post('daily_resume',{'job_id':failed['id']}))
        self.assertEqual(resumed['state'],'succeeded',resumed.get('error'))
        self.assertNotIn('PvpBattleMatching',[name for api in self.created[1:] for name,_ in api.calls])


if __name__=='__main__':unittest.main()
