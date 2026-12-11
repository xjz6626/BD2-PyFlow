"""Offline source-contract tests; no login, real accounts or live mutations."""
import copy
import json
from datetime import datetime, timezone
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from assistant_routine_tasks import (run, panel, month_start_ms, reconcile_routine,
                                     resolve_routine_step, JOURNAL_NAME)
from game_workflows import WorkflowFailure
from assistant_recovery import RecoveryCondition


NOW = int(datetime(2026, 11, 17, 12, tzinfo=timezone.utc).timestamp()*1000)


def mission_row(ident, condition, target=1, group=2, group_type=1, **kwargs):
    return NS(id=ident, groupId=group, groupType=group_type, conditionType=condition,
              conditionSubType=kwargs.get('subtype', 0), conditionValue=target,
              unlockPackId=kwargs.get('unlock_pack', 0), unlockQuestId=0)


class Tables:
    def __init__(self, rows):
        self.data = {'MissionTable': {(r.groupId,r.id):r for r in rows}, 'TodayQuestTable': {}}
    def rows(self, name):
        return self.data[name]


class Assistant:
    def __init__(self, rows, values=None):
        self.tables=Tables(rows)
        self.api=NS(client=NS(owner_index=100))
        self.pending=False
        self.completed=[]
        self.calls=[]
        self.now=NOW
        self.info=pb.MissionInfoResponse(daily_mission_reset_time=111, weekly_mission_reset_time=222)
        values=values or {}
        for row in rows:
            self.info.mission_info.add(id=row.id,group_id=row.groupId,group_type=row.groupType,
                                       value=values.get(row.id,0))
        self.rooms={}
        self.recommendations=[]
        self.quest_info=pb.TodayQuestInfoResponse(today_end_time=3600)
        self.hook=None
        self.fail_read=None
        self.ignore_mutation=False
        self.bad_receipt=False
        self.like_advances_mission=True
        self.stopped=lambda:False

    def read(self, name, **params):
        self.calls.append((name,copy.deepcopy(params)))
        if self.hook:
            self.hook(name, params)
        if name==self.fail_read:
            raise WorkflowFailure(name)
        if name=='MissionInfo':return copy.deepcopy(self.info)
        if name=='MiniGameHubInfo':return pb.MiniGameHubInfoResponse()
        if name=='MyRoomSearchRecommend':
            return pb.MyRoomSearchRecommendResponse(room_info=[self.rooms[owner] for owner in self.recommendations])
        if name=='MyRoomUserInfo':return pb.MyRoomUserInfoResponse(room_info=self.rooms[params['target_owner_index']])
        if name=='ServerNowTime':return pb.ServerNowTimeResponse(server_time=self.now)
        if name=='TodayQuestInfo':return copy.deepcopy(self.quest_info)
        raise AssertionError(name)

    def mutation(self, name, **params):
        self.pending=True
        self.calls.append((name,copy.deepcopy(params)))
        if name=='MissionUpdate':
            if not self.ignore_mutation:
                for update in params['update_info']:
                    mission=next(m for m in self.info.mission_info
                                 if m.group_id==update['group_id'] and m.id==update['id'])
                    mission.value=update['value']
            return pb.MissionUpdateResponse()
        if name=='MyRoomLike':
            room=self.rooms[params['target_owner_index']]
            room.my_room_like_date=self.now
            room.my_room_like_count+=1
            if self.like_advances_mission:
                for m in self.info.mission_info:
                    row=self.tables.rows('MissionTable')[m.group_id,m.id]
                    if row.conditionType==36:m.value+=1
            return pb.MyRoomLikeResponse(date=self.now+(1 if self.bad_receipt else 0),
                                        total_count=room.my_room_like_count,monthly_count=1)
        if name=='QuestClear':
            current=next(q for q in self.quest_info.quest_info if q.id==params['quest_id'])
            row=self.tables.rows('TodayQuestTable')[current.id]
            self.quest_info.clear_quest_ids.append(current.id)
            self.quest_info.quest_info.remove(current)
            if row.nextQuestId:
                self.quest_info.quest_info.add(id=row.nextQuestId,pack_id=row.packId)
            else:
                for m in self.info.mission_info:
                    if self.tables.rows('MissionTable')[m.group_id,m.id].conditionType==1:m.value+=1
            return pb.QuestClearResponse(clear_quest_id=0 if self.bad_receipt else params['quest_id'])
        raise AssertionError(name)

    def verified(self, name, result, checks=None):
        self.pending=False
        self.completed.append((name,checks))
        return result

    def mutations(self):
        return [(n,p) for n,p in self.calls if n in ('MissionUpdate','MyRoomLike','QuestClear')]

    def add_room(self, owner, *, date=0, room_id=1):
        self.rooms[owner]=pb.MyRoomUserInfo(owner_index=owner,primary_my_room_id=room_id,
                                           my_room_like_date=date,my_room_like_count=10)
        self.recommendations.append(owner)


class RoutineTasksTests(unittest.TestCase):
    def test_arcade_opens_hub_and_sends_absolute_one_action_only(self):
        a=Assistant([mission_row(226,37,target=5),mission_row(220,312)], {226:4})
        result=run(a,'daily_arcade_menu')
        self.assertEqual(result['status'],'completed')
        self.assertEqual(a.mutations(), [('MissionUpdate',{'update_info':[
            {'group_id':2,'id':226,'value':5,'event_id':0}]})])
        self.assertLess([n for n,_ in a.calls].index('MiniGameHubInfo'),
                        [n for n,_ in a.calls].index('MissionUpdate'))
        self.assertFalse(a.pending)
        self.assertEqual(a.info.mission_info[1].value,0)

    def test_natural_server_count_is_not_added_twice(self):
        a=Assistant([mission_row(226,37)])
        a.hook=lambda name,params:setattr(a.info.mission_info[0],'value',1) if name=='MiniGameHubInfo' else None
        result=run(a,'daily_arcade_menu')
        self.assertEqual(result['status'],'completed')
        self.assertEqual(a.mutations(),[])

    def test_already_ready_does_not_open_menu(self):
        a=Assistant([mission_row(226,37)], {226:1})
        result=run(a,'daily_arcade_menu')
        self.assertTrue(result['skipped'])
        self.assertEqual([n for n,_ in a.calls],['MissionInfo'])

    def test_locked_subtyped_event_and_absent_design_missions_never_updated(self):
        a=Assistant([mission_row(1,37,unlock_pack=1),mission_row(2,37,subtype=1),
                     mission_row(3,37,group_type=2)])
        a.info.mission_info.add(group_type=1,group_id=2,id=999)
        result=run(a,'daily_arcade_menu')
        self.assertEqual(a.mutations(),[])
        self.assertTrue(result['incomplete'])
        self.assertFalse(result['partial'])

    def test_hub_read_failure_never_reports_a_visit(self):
        a=Assistant([mission_row(226,37)])
        a.fail_read='MiniGameHubInfo'
        with self.assertRaises(WorkflowFailure):run(a,'daily_arcade_menu')
        self.assertEqual(a.mutations(),[])
        self.assertFalse(a.pending)

    def test_cycle_change_stops_before_report(self):
        a=Assistant([mission_row(226,37)])
        a.hook=lambda n,p:setattr(a.info,'weekly_mission_reset_time',333) if n=='MiniGameHubInfo' else None
        with self.assertRaises(WorkflowFailure):run(a,'daily_arcade_menu')
        self.assertEqual(a.mutations(),[])

    def test_unconfirmed_report_preserves_pending_and_never_retries(self):
        a=Assistant([mission_row(226,37)])
        a.ignore_mutation=True
        with self.assertRaises(WorkflowFailure) as error:run(a,'daily_arcade_menu')
        self.assertTrue(error.exception.reconciliation_required)
        self.assertTrue(a.pending)
        self.assertEqual(len(a.mutations()),1)

    def test_visit_loads_other_recommended_room_before_report(self):
        a=Assistant([mission_row(220,312)])
        a.add_room(100);a.add_room(101,room_id=0);a.add_room(102)
        result=run(a,'daily_room_visit')
        self.assertEqual(result['status'],'completed')
        loaded=[p['target_owner_index'] for n,p in a.calls if n=='MyRoomUserInfo']
        self.assertNotIn(100,loaded)
        self.assertEqual(loaded,[101,102])
        self.assertEqual(result['events'][0]['target_owner_index'],'102')
        self.assertEqual(len(a.mutations()),1)

    def test_visit_wrong_returned_owner_does_not_count(self):
        a=Assistant([mission_row(220,312)])
        a.add_room(101)
        original_read=a.read
        a.read=lambda n,**p:pb.MyRoomUserInfoResponse(room_info=pb.MyRoomUserInfo(
            owner_index=999,primary_my_room_id=1)) if n=='MyRoomUserInfo' else original_read(n,**p)
        result=run(a,'daily_room_visit')
        self.assertEqual(result['status'],'partial')
        self.assertEqual(a.mutations(),[])

    def test_incomplete_todo_does_not_pause_following_daily_rewards(self):
        a=Assistant([mission_row(220,312)])
        result=run(a,'daily_room_visit')
        self.assertTrue(result['incomplete'])
        self.assertTrue(result['skipped'])
        self.assertFalse(result['partial'])

    def test_likes_three_different_month_eligible_targets_no_mission_update(self):
        a=Assistant([mission_row(225,36,target=3)])
        a.add_room(100)
        a.add_room(101,date=month_start_ms(NOW))
        for owner in (102,103,104):a.add_room(owner)
        result=run(a,'daily_room_like')
        self.assertEqual(result['status'],'completed')
        self.assertEqual([(n,p['target_owner_index']) for n,p in a.mutations()],
                         [('MyRoomLike',102),('MyRoomLike',103),('MyRoomLike',104)])
        self.assertFalse(a.pending)

    def test_likes_stop_exactly_at_current_remaining_progress(self):
        a=Assistant([mission_row(225,36,target=3)],{225:2})
        a.add_room(101);a.add_room(102)
        result=run(a,'daily_room_like')
        self.assertEqual(len(a.mutations()),1)
        self.assertEqual(result['items'][0]['value'],3)

    def test_like_missing_progress_keeps_lock(self):
        a=Assistant([mission_row(225,36,target=3)])
        a.add_room(101);a.add_room(102)
        a.like_advances_mission=False
        with self.assertRaises(WorkflowFailure) as error:run(a,'daily_room_like')
        self.assertTrue(error.exception.reconciliation_required)
        self.assertTrue(a.pending)
        self.assertEqual(len(a.mutations()),1)

    def test_like_receipt_mismatch_keeps_lock(self):
        a=Assistant([mission_row(225,36)])
        a.add_room(101);a.bad_receipt=True
        with self.assertRaises(WorkflowFailure):run(a,'daily_room_like')
        self.assertTrue(a.pending)

    def test_all_current_month_likes_return_partial_without_writes(self):
        a=Assistant([mission_row(225,36)])
        a.add_room(101,date=NOW)
        result=run(a,'daily_room_like')
        self.assertEqual(result['status'],'partial')
        self.assertFalse(result['changed'])
        self.assertEqual(a.mutations(),[])

    def test_month_boundary_is_utc_not_local_day(self):
        expected=int(datetime(2026,11,1,tzinfo=timezone.utc).timestamp()*1000)
        self.assertEqual(month_start_ms(NOW),expected)
        late=int(datetime(2026,11,30,22,tzinfo=timezone.utc).timestamp()*1000)
        self.assertEqual(month_start_ms(late),expected)

    def test_stop_does_not_mutate(self):
        a=Assistant([mission_row(225,36)])
        a.add_room(101);a.stopped=lambda:True
        result=run(a,'daily_room_like')
        self.assertEqual(a.mutations(),[])
        self.assertTrue(result['partial'])

    def explore(self, *, value=0, pack=1, next_id=0):
        a=Assistant([mission_row(202,1)])
        a.tables.data['TodayQuestTable'][100001]=NS(id=100001,type=2,conditionCount=1,
                                                   packId=1,nextQuestId=next_id)
        a.quest_info.quest_info.add(id=100001,value=value,pack_id=pack,quest_opt=2)
        a.quest_info.today_quest_id.append(100001)
        return a

    def test_incomplete_explore_is_partial_no_fake_progress(self):
        a=self.explore()
        result=run(a,'daily_explore')
        self.assertEqual(result['status'],'partial')
        self.assertEqual(a.mutations(),[])

    def test_fulfilled_explore_uses_normal_clear_current_pack_and_opt(self):
        a=self.explore(value=1)
        result=run(a,'daily_explore')
        self.assertEqual(result['status'],'completed')
        self.assertEqual(a.mutations(),[('QuestClear',dict(quest_id=100001,pack_id=1,
                                                        quest_opt=2,is_quick_play=False))])
        self.assertFalse(a.pending)

    def test_explore_wrong_pack_unknown_or_expired_not_sent(self):
        for which in ('pack','unknown','expired'):
            with self.subTest(which=which):
                a=self.explore(value=1,pack=2 if which=='pack' else 1)
                if which=='unknown':a.tables.data['TodayQuestTable'].clear()
                if which=='expired':a.quest_info.today_end_time=0
                self.assertEqual(run(a,'daily_explore')['status'],'partial')
                self.assertEqual(a.mutations(),[])

    def test_explore_next_stage_is_not_marked_full_completion(self):
        a=self.explore(value=1,next_id=100002)
        result=run(a,'daily_explore')
        self.assertEqual(result['status'],'partial')
        self.assertTrue(result['changed'])
        self.assertEqual(len(a.mutations()),1)
        self.assertEqual(a.quest_info.quest_info[0].id,100002)

    def test_explore_bad_receipt_is_uncertain_no_second_clear(self):
        a=self.explore(value=1);a.bad_receipt=True
        with self.assertRaises(WorkflowFailure):run(a,'daily_explore')
        self.assertTrue(a.pending)
        self.assertEqual(len(a.mutations()),1)

    def test_panel_is_read_only_current_account_coverage(self):
        a=Assistant([mission_row(225,36,3),mission_row(226,37)])
        result=panel(a)
        self.assertEqual(len(result['tasks']),5)
        like=next(t for t in result['tasks'] if t['id']=='daily_room_like')
        explore=next(t for t in result['tasks'] if t['id']=='daily_explore')
        self.assertEqual(like['remaining'],3)
        self.assertFalse(explore['automatic'])
        self.assertEqual(result['manual_conditions'],[])
        self.assertTrue(next(t for t in result['tasks']if t['condition_type']==343)['automatic'])
        self.assertEqual(a.mutations(),[])

    def test_rejects_generic_progress_and_extra_parameters(self):
        a=Assistant([])
        for name, values in [('MissionUpdate',{}),('daily_arcade_menu',{'value':999})]:
            with self.assertRaises(ValueError):run(a,name,values)
        self.assertEqual(a.calls,[])


class EvidenceAssistant(Assistant):
    def __init__(self, rows, directory):
        super().__init__(rows)
        self.api.client.directory=Path(directory)
        self.api.client.directory.mkdir(parents=True,exist_ok=True)
        self.api.client.rows=[]
        self.api.client.state_context=dict(account='offline-test-account',data_version='offline-v1')
        self.fail_after_mutations=None
        self.mutation_count=0
        (self.api.client.directory/'ledger.private.json').write_text('[]',encoding='utf-8')

    def record(self, name, params, response):
        prefix=str(len(self.api.client.rows))
        row=dict(path='/'+name,prefix=prefix,status='returned',decoded=True,
                 transport=dict(http_status=200,error_type=0))
        (self.api.client.directory/(prefix+'.request.private.pb')).write_bytes(
            getattr(pb,name+'Request')(**params).SerializeToString())
        (self.api.client.directory/(prefix+'.response.private.pb')).write_bytes(response.SerializeToString())
        self.api.client.rows.append(row)
        (self.api.client.directory/'ledger.private.json').write_text(json.dumps(self.api.client.rows),encoding='utf-8')

    def read(self, name, **params):
        if name=='MissionInfo' and self.fail_after_mutations is not None and self.mutation_count>=self.fail_after_mutations:
            raise WorkflowFailure('injected postcheck failure')
        response=super().read(name,**params)
        self.record(name,params,response)
        return response

    def mutation(self, name, **params):
        response=super().mutation(name,**params)
        self.mutation_count+=1
        self.record(name,params,response)
        return response


class RoutineRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

    def interrupted(self, name='daily_arcade_menu', *, after=1):
        condition={'daily_arcade_menu':37,'daily_room_visit':312,'daily_room_like':36,'daily_explore':1}[name]
        ident={37:226,312:220,36:225,1:202}[condition]
        a=EvidenceAssistant([mission_row(ident,condition,3 if condition==36 else 1)],self.temp.name)
        if condition in (36,312):
            a.add_room(101);a.add_room(102);a.add_room(103)
        if condition==1:
            a.tables.data['TodayQuestTable'][100001]=NS(id=100001,type=2,conditionCount=1,packId=1,nextQuestId=0)
            a.quest_info.quest_info.add(id=100001,value=1,pack_id=1,quest_opt=2)
        a.fail_after_mutations=after
        with self.assertRaises(WorkflowFailure):run(a,name)
        a.fail_after_mutations=None
        return a,dict(name=name,evidence=self.temp.name,account='offline-test-account',data_version='offline-v1')

    def recover(self, a, case):
        calls_before=len(a.mutations())
        result=reconcile_routine(a,case)
        self.assertEqual(len(a.mutations()),calls_before)
        self.assertEqual(result['mutation_requests_sent'],0)
        self.assertTrue(result['resolved'])
        self.assertFalse(a.pending)
        return result

    def test_arcade_read_only_recovery(self):
        a,case=self.interrupted()
        self.recover(a,case)

    def test_visit_read_only_recovery(self):
        a,case=self.interrupted('daily_room_visit')
        self.recover(a,case)

    def test_like_recovery_binds_only_latest_atomic_send(self):
        a,case=self.interrupted('daily_room_like',after=2)
        journal=json.loads((Path(self.temp.name)/JOURNAL_NAME).read_text(encoding='utf-8'))
        cp=dict(steps=[dict(name='daily_room_like',status='uncertain',ledger_start=0,
                           operation_start=journal['ledger_start'])])
        (Path(self.temp.name)/'daily-checkpoint.private.json').write_text(json.dumps(cp),encoding='utf-8')
        case['name']='daily_run'
        result=self.recover(a,case)
        self.assertEqual(result['name'],'daily_room_like')
        self.assertEqual(len(a.mutations()),2)

    def test_explore_read_only_recovery(self):
        a,case=self.interrupted('daily_explore')
        self.recover(a,case)

    def test_unknown_response_stays_locked(self):
        a,case=self.interrupted()
        rows=a.api.client.rows
        rows[-1]['status']='sent';rows[-1]['decoded']=False
        (Path(self.temp.name)/'ledger.private.json').write_text(json.dumps(rows),encoding='utf-8')
        with self.assertRaises(RecoveryCondition):reconcile_routine(a,case)
        self.assertTrue(a.pending)
        self.assertEqual(len(a.mutations()),1)

    def test_cross_account_stays_locked(self):
        a,case=self.interrupted()
        a.api.client.state_context['account']='other-offline-account'
        with self.assertRaises(RecoveryCondition):reconcile_routine(a,case)
        self.assertTrue(a.pending)

    def test_missing_or_drifted_case_identity_does_not_query_server(self):
        a,case=self.interrupted()
        for field in ('account','data_version'):
            for value in (None, '', 'wrong-offline-identity'):
                with self.subTest(field=field,value=value):
                    changed=dict(case)
                    if value is None:changed.pop(field)
                    else:changed[field]=value
                    count=len(a.calls)
                    with self.assertRaises(RecoveryCondition):reconcile_routine(a,changed)
                    self.assertEqual(len(a.calls),count)
                    self.assertTrue(a.pending)

    def test_not_started_also_requires_case_identity_before_server_queries(self):
        a=EvidenceAssistant([mission_row(226,37)],self.temp.name)
        a.read('MissionInfo')
        case=dict(name='daily_arcade_menu',evidence=self.temp.name,account='offline-test-account')
        count=len(a.calls)
        with self.assertRaises(RecoveryCondition):reconcile_routine(a,case)
        self.assertEqual(len(a.calls),count)

    def test_drifted_daily_boundary_stays_locked(self):
        a,case=self.interrupted()
        cp=dict(steps=[dict(name='daily_arcade_menu',status='uncertain',operation_start=0)])
        (Path(self.temp.name)/'daily-checkpoint.private.json').write_text(json.dumps(cp),encoding='utf-8')
        case['name']='daily_run'
        with self.assertRaises(RecoveryCondition):reconcile_routine(a,case)
        self.assertTrue(a.pending)

    def test_changed_period_stays_locked(self):
        a,case=self.interrupted()
        a.info.weekly_mission_reset_time+=1
        with self.assertRaises(WorkflowFailure):reconcile_routine(a,case)
        self.assertTrue(a.pending)

    def test_progress_not_met_stays_locked(self):
        a,case=self.interrupted()
        a.info.mission_info[0].value=0
        with self.assertRaises(RecoveryCondition):reconcile_routine(a,case)
        self.assertTrue(a.pending)

    def checkpoint(self, a, name):
        from assistant_daily import _digest, _save, build_daily_plan
        rows=a.api.client.rows
        journal_path=Path(self.temp.name)/JOURNAL_NAME
        journal=json.loads(journal_path.read_text(encoding='utf-8')) if journal_path.is_file() else {}
        step=dict(name=name,status='uncertain',ledger_start=0,
            operation_start=journal.get('ledger_start',0),attempts=1,
            result=dict(error_type='injected_postcheck_failure'))
        step['result_hash']=_digest(step['result'])
        step['proof']=dict(evidence=self.temp.name,start=0,end=len(rows),ledger_hash=_digest(rows))
        cp=build_daily_plan(dict(steps=[name],hunt_group_id=2,hunt_id=1,rice_budget=0),
                            account='offline-test-account',data_version='offline-v1')
        step['after']=cp['steps'][0]['after']
        cp.update(steps=[step],status='uncertain',initial_free_resources={},
                  _checkpoint_path=str(Path(self.temp.name)/'daily-checkpoint.private.json'))
        cp['budget']['frozen']=True
        cp['budget_source']=dict(evidence=self.temp.name,start=0,end=0,ledger_hash=_digest([]))
        _save(cp)
        return cp

    def recovery_service(self, a):
        b=EvidenceAssistant(list(a.tables.data['MissionTable'].values()),Path(self.temp.name)/'recovery')
        b.tables=a.tables;b.info=copy.deepcopy(a.info);b.rooms=copy.deepcopy(a.rooms)
        b.quest_info=copy.deepcopy(a.quest_info)
        return b

    def test_daily_resolution_independently_confirms_completed_progress(self):
        from assistant_daily import _step_proof,validate_daily_resume
        a,case=self.interrupted();cp=self.checkpoint(a,case['name']);case['name']='daily_run'
        b=self.recovery_service(a)
        result=reconcile_routine(b,case)
        resolved=resolve_routine_step(cp,evidence=b.api.client.directory,outcome='completed',result=result)
        self.assertEqual(cp['steps'][0]['status'],'completed')
        self.assertEqual(resolved['remaining'],0)
        _step_proof(cp['steps'][0])
        validate_daily_resume(cp,cp['parameters'],account=cp['account'],data_version=cp['data_version'])
        self.assertEqual(b.mutations(),[])

    def test_daily_resolution_keeps_remaining_likes_resumable(self):
        from assistant_daily import _step_proof,validate_daily_resume
        a,case=self.interrupted('daily_room_like');cp=self.checkpoint(a,case['name']);case['name']='daily_run'
        b=self.recovery_service(a)
        result=reconcile_routine(b,case)
        resolved=resolve_routine_step(cp,evidence=b.api.client.directory,outcome='completed',result=result)
        self.assertEqual(cp['steps'][0]['status'],'partial')
        self.assertEqual(resolved['remaining'],2)
        self.assertTrue(resolved['incomplete'])
        _step_proof(cp['steps'][0])
        validate_daily_resume(cp,cp['parameters'],account=cp['account'],data_version=cp['data_version'])
        self.assertEqual(b.mutations(),[])

    def test_daily_resolution_rejects_forged_completion(self):
        from assistant_daily import DailyPlanError
        a,case=self.interrupted('daily_room_like');cp=self.checkpoint(a,case['name']);case['name']='daily_run'
        b=self.recovery_service(a)
        result=reconcile_routine(b,case)
        result.update(incomplete=False,remaining=0)
        with self.assertRaises(DailyPlanError):
            resolve_routine_step(cp,evidence=b.api.client.directory,outcome='completed',result=result)
        self.assertEqual(cp['steps'][0]['status'],'uncertain')

    def test_daily_resolution_rejects_extra_recovery_mutation(self):
        from assistant_daily import DailyPlanError
        a,case=self.interrupted();cp=self.checkpoint(a,case['name']);case['name']='daily_run'
        b=self.recovery_service(a)
        result=reconcile_routine(b,case)
        rows=b.api.client.rows+[dict(path='/MissionUpdate',status='returned',decoded=True,
                                    transport=dict(http_status=200,error_type=0))]
        (b.api.client.directory/'ledger.private.json').write_text(json.dumps(rows),encoding='utf-8')
        with self.assertRaises(DailyPlanError):
            resolve_routine_step(cp,evidence=b.api.client.directory,outcome='completed',result=result)

    def test_daily_resolution_rejects_tampered_original_proof(self):
        from assistant_daily import DailyPlanError
        a,case=self.interrupted();cp=self.checkpoint(a,case['name']);case['name']='daily_run'
        b=self.recovery_service(a)
        result=reconcile_routine(b,case)
        cp['steps'][0]['proof']['ledger_hash']='invalid-offline-hash'
        with self.assertRaises(DailyPlanError):
            resolve_routine_step(cp,evidence=b.api.client.directory,outcome='completed',result=result)

    def test_not_started_daily_resolution_keeps_step_resumable(self):
        from assistant_daily import validate_daily_resume
        a=EvidenceAssistant([mission_row(226,37)],self.temp.name)
        a.read('MissionInfo');cp=self.checkpoint(a,'daily_arcade_menu')
        case=dict(name='daily_run',evidence=self.temp.name,account=cp['account'],data_version=cp['data_version'])
        b=self.recovery_service(a)
        result=reconcile_routine(b,case)
        resolved=resolve_routine_step(cp,evidence=b.api.client.directory,outcome='completed',result=result)
        self.assertTrue(result['not_started'])
        self.assertTrue(resolved['incomplete'])
        self.assertEqual(cp['steps'][0]['status'],'partial')
        validate_daily_resume(cp,cp['parameters'],account=cp['account'],data_version=cp['data_version'])


if __name__=='__main__':
    unittest.main()
