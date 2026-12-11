from copy import deepcopy
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from assistant_arcade import arcade_options,board_input,normalize_arcade,run_arcade,reconcile_arcade,arcade_case,resolve_arcade_step,JOURNAL
from assistant_service import integer
from game_catalog import NameCatalog
from game_workflows import WorkflowFailure


class Driver:
    def __init__(self,board,directory):self.board=board
    def prepare(self):return dict(phase='ready',blocks=[dict(id=1001,count=24)],actions=[[1,2]]*12)
    def play(self,service,on_progress):
        on_progress(dict(completed=12,total=12))
        return dict(cleared=True,score=3300,turns=[dict(turn=i,id=[1001,1001],magic_value='{}')for i in range(1,13)])
    def close(self):pass


class Service:
    def __init__(self,catalog,directory):
        self.catalog=catalog;self.tables=catalog.tables;self.calls=[];self.ended=False;self.bad=False
        self.api=NS(client=NS(directory=directory,rows=[],state_context=dict(account='test-account',data_version='test-version')))
        Path(directory).mkdir(parents=True,exist_ok=True)
        (Path(directory)/'ledger.private.json').write_text('[]',encoding='utf8')
        self.reset=1000000;self.schedule=pb.EventScheduleDBInfo(id=33,event_type=11,event_id=18,start_date=1,end_date=10**12,is_active=True)
    def stopped(self):return False
    def progress(self,*args):pass
    def export(self,value):return dict(type=value.DESCRIPTOR.name)
    def verified(self,name,result,checks=None):return result
    def record(self,name,params,response):
        root=Path(self.api.client.directory);prefix=str(len(self.api.client.rows))
        (root/(prefix+'.request.private.pb')).write_bytes(getattr(pb,name+'Request')(**params).SerializeToString())
        (root/(prefix+'.response.private.pb')).write_bytes(response.SerializeToString())
        self.api.client.rows.append(dict(path='/'+name,prefix=prefix,status='returned',decoded=True,transport=dict(http_status=200,error_type=0)))
        (root/'ledger.private.json').write_text(json.dumps(self.api.client.rows),encoding='utf8')
        return response
    def read(self,name,**kwargs):
        result=self.read_value(name,**kwargs)
        return self.record(name,kwargs,result)
    def read_value(self,name,**kwargs):
        self.calls.append((name,kwargs))
        if name=='ServerNowTime':return pb.ServerNowTimeResponse(server_time=10000)
        if name=='EventScheduleInfo':return pb.EventScheduleInfoResponse(event_schedule_info=[self.schedule])
        if name=='MiniGameHubInfo':return pb.MiniGameHubInfoResponse(mini_game_hub_info=[pb.MiniGameHubDBInfo(slot=1,event_uid=33)])
        if name=='MissionInfo':return pb.MissionInfoResponse(daily_mission_reset_time=self.reset,weekly_mission_reset_time=self.reset,
            mission_info=[pb.MissionDBInfo(group_type=1,group_id=2,id=229,value=1 if self.ended and not self.bad else 0)])
        if name=='MiniGameSichuanInfo':
            self.last_uids=kwargs['event_schedule_id']
            return pb.MiniGameSichuanInfoResponse(info=[pb.MiniGameSichuanScheduleInfo(event_schedule_id=33,
                info=[pb.MiniGameSichuanDBInfo(group_id=1,id=1,challenge_index=[1,2])]if self.ended else[])])
        raise AssertionError(name)
    def mutation(self,name,**kwargs):
        self.calls.append((name,kwargs))
        # Validate every submitted property against the actual typed contract.
        getattr(pb,name+'Request')(**kwargs)
        if name=='MiniGameSichuanStart':return self.record(name,kwargs,pb.MiniGameSichuanStartResponse())
        if name=='MiniGameSichuanEnd':self.ended=True;return self.record(name,kwargs,pb.MiniGameSichuanEndResponse())
        raise AssertionError(name)


class ArcadeWorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.catalog=NameCatalog()
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.s=Service(self.catalog,self.temp.name)
    def test_source_layout_is_decrypted_and_has_actual_24_tiles(self):
        board=board_input(self.catalog.tables)
        self.assertEqual((board['width'],board['height'],board['blocks'].count(1)),(18,9,24))
        self.assertEqual(board['types'],[dict(group=1,count=2),dict(group=2,count=5)])
    def test_selection_requires_server_hub_and_active_schedule(self):
        self.assertTrue(arcade_options(self.s)['games'][0]['available'])
        self.s.schedule.is_active=False
        self.assertEqual(arcade_options(self.s)['games'],[])
    def test_real_start_and_end_wire_and_actual_server_task_increment(self):
        result=run_arcade(self.s,{},daily=True,driver_factory=Driver)
        self.assertTrue(result['cleared']);self.assertEqual(result['mission_progress'][0]['after'],1)
        writes=[(n,p)for n,p in self.s.calls if n in ('MiniGameSichuanStart','MiniGameSichuanEnd')]
        self.assertEqual([n for n,_ in writes],['MiniGameSichuanStart','MiniGameSichuanEnd'])
        self.assertEqual(writes[1][1]['game_id'],3300*13+7);self.assertEqual(writes[1][1]['score'],3300%11)
        self.assertFalse(writes[1][1]['is_force_end']);self.assertEqual(len(writes[1][1]['turn_info']),12)
        self.assertNotIn('MissionUpdate',[n for n,_ in self.s.calls])
    def test_capped_weekly_task_does_not_play_again(self):
        self.s.ended=True
        self.assertTrue(run_arcade(self.s,{},daily=True,driver_factory=Driver)['skipped'])
        self.assertFalse(any(n.endswith('Start')for n,_ in self.s.calls))
    def test_postcheck_failure_keeps_journal_and_recovery_does_not_resend(self):
        self.s.bad=True
        with self.assertRaises(WorkflowFailure):run_arcade(self.s,{},daily=True,driver_factory=Driver)
        count=len([1 for n,_ in self.s.calls if n.endswith('End')])
        self.s.bad=False
        result=reconcile_arcade(self.s,dict(evidence=self.temp.name,parameters={},account='test-account',data_version='test-version'))
        self.assertTrue(result['resolved']);self.assertEqual(result['mutation_requests_sent'],0)
        self.assertEqual(len([1 for n,_ in self.s.calls if n.endswith('End')]),count)
    def test_no_complete_receipt_never_restarts_or_trusts_an_old_clear(self):
        run_arcade(self.s,{},driver_factory=Driver)
        path=Path(self.temp.name)/JOURNAL;j=json.loads(path.read_text());del j['end_response'];path.write_text(json.dumps(j))
        with self.assertRaisesRegex(ValueError,'结束回执'):reconcile_arcade(self.s,dict(evidence=self.temp.name,parameters={},account='test-account',data_version='test-version'))
    def test_arbitrary_score_or_stage_cannot_be_submitted(self):
        self.assertEqual(normalize_arcade({},integer),{})
        for p in (dict(uid=33,score=1),dict(uid=33,id=99),dict(uid=True)):
            with self.assertRaises(ValueError):normalize_arcade(p,integer)

    def case(self,name='daily_arcade'):
        return dict(name=name,evidence=self.temp.name,parameters={},account='test-account',data_version='test-version')

    def test_empty_typed_receipts_are_present_and_accepted(self):
        run_arcade(self.s,{},daily=True,driver_factory=Driver)
        journal=json.loads((Path(self.temp.name)/JOURNAL).read_text())
        self.assertEqual(journal['start_response'],'');self.assertEqual(journal['end_response'],'')
        self.assertTrue(reconcile_arcade(self.s,self.case())['resolved'])

    def test_raw_request_or_response_drift_stays_unresolved(self):
        for suffix in ('.request.private.pb','.response.private.pb'):
            with self.subTest(suffix=suffix):
                run_arcade(self.s,{},driver_factory=Driver)
                row=next(r for r in reversed(self.s.api.client.rows)if r['path']=='/MiniGameSichuanEnd')
                path=Path(self.temp.name)/(row['prefix']+suffix)
                if suffix.startswith('.request'):
                    p=pb.MiniGameSichuanEndRequest.FromString(path.read_bytes());p.game_id+=1
                else:p=pb.MiniGameSichuanEndResponse(is_block=True)
                path.write_bytes(p.SerializeToString())
                with self.assertRaisesRegex(ValueError,'请求或响应'):reconcile_arcade(self.s,self.case('arcade_play'))

    def test_forged_preconditions_and_old_clear_cannot_resolve(self):
        run_arcade(self.s,{},daily=True,driver_factory=Driver)
        path=Path(self.temp.name)/JOURNAL;j=json.loads(path.read_text())
        before=pb.MissionInfoResponse.FromString(bytes.fromhex(j['mission_before']));before.mission_info[0].value=1
        j['mission_before']=before.SerializeToString().hex();j['missions']=[];path.write_text(json.dumps(j))
        with self.assertRaisesRegex(ValueError,'前查'):reconcile_arcade(self.s,self.case())

    def test_duplicate_start_or_other_mutation_never_resolves(self):
        run_arcade(self.s,{},daily=True,driver_factory=Driver)
        self.s.record('MiniGameSichuanStart',dict(event_schedule_id=33,group_id=1,id=1),pb.MiniGameSichuanStartResponse())
        with self.assertRaisesRegex(ValueError,'唯一开始和结束'):reconcile_arcade(self.s,self.case())

    def checkpoint(self):
        from assistant_daily import _digest,_save
        rows=self.s.api.client.rows
        step=dict(name='daily_arcade',status='uncertain',ledger_start=0,operation_start=0,
            result=dict(error_type='injected_postcheck_failure'))
        step['result_hash']=_digest(step['result'])
        step['proof']=dict(evidence=self.temp.name,start=0,end=len(rows),ledger_hash=_digest(rows))
        cp=dict(schema=2,account='test-account',data_version='test-version',steps=[step],status='uncertain',
            budget=dict(free_rice_limit=0,free_rice_spent=0),_checkpoint_path=str(Path(self.temp.name)/'daily-checkpoint.private.json'))
        _save(cp);return cp

    def test_daily_whole_round_is_bound_and_independently_replayed(self):
        from assistant_daily import _step_proof
        run_arcade(self.s,{},daily=True,driver_factory=Driver);cp=self.checkpoint()
        case,rows,boundary=arcade_case(self.case('daily_run'))
        self.assertEqual((case['name'],boundary),('daily_arcade',0));self.assertEqual(len(rows),len(self.s.api.client.rows))
        b=Service(self.catalog,Path(self.temp.name)/'recovery');b.ended=True
        result=reconcile_arcade(b,self.case('daily_run'))
        resolved=resolve_arcade_step(cp,evidence=b.api.client.directory,outcome='completed',result=result)
        self.assertFalse(resolved['incomplete']);self.assertEqual(cp['steps'][0]['status'],'completed')
        _step_proof(cp['steps'][0]);self.assertFalse(any(n.endswith(('Start','End'))for n,_ in b.calls))

    def test_daily_rejects_boundary_on_end_or_tampered_result(self):
        from assistant_daily import _save,DailyPlanError
        run_arcade(self.s,{},daily=True,driver_factory=Driver);cp=self.checkpoint()
        b=Service(self.catalog,Path(self.temp.name)/'recovery');b.ended=True
        result=reconcile_arcade(b,self.case('daily_run'));result['remaining']=99
        with self.assertRaises(DailyPlanError):resolve_arcade_step(cp,evidence=b.api.client.directory,outcome='completed',result=result)
        cp['steps'][0]['operation_start']=len(self.s.api.client.rows)-3;_save(cp)
        with self.assertRaisesRegex(ValueError,'边界'):reconcile_arcade(b,self.case('daily_run'))

    def test_daily_recovery_with_mutation_or_wrong_period_is_rejected(self):
        from assistant_daily import DailyPlanError
        run_arcade(self.s,{},daily=True,driver_factory=Driver);cp=self.checkpoint()
        b=Service(self.catalog,Path(self.temp.name)/'recovery');b.ended=True
        result=reconcile_arcade(b,self.case('daily_run'))
        b.record('MiniGameSichuanStart',dict(event_schedule_id=33,group_id=1,id=1),pb.MiniGameSichuanStartResponse())
        with self.assertRaises(DailyPlanError):resolve_arcade_step(cp,evidence=b.api.client.directory,outcome='completed',result=result)
        b.reset+=1
        with self.assertRaises(WorkflowFailure):reconcile_arcade(b,self.case('daily_run'))


if __name__=='__main__':unittest.main()
