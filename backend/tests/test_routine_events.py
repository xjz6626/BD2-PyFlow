"""Event local actions use real loads and current account/day scopes."""
import copy
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from assistant_routine_tasks import run, panel, reconcile_routine
from assistant_recovery import RecoveryCondition
from game_workflows import WorkflowFailure
from test_routine_tasks import Assistant, EvidenceAssistant, mission_row, NOW
from routine_mission_events import capture, records


class EventAssistant(EvidenceAssistant):
    def __init__(self, directory, condition=37, target=1):
        super().__init__([mission_row(999,condition,group_type=2,group=30016)],directory)
        self.info.ClearField('mission_info')
        row=self.tables.data['MissionTable'][30016,999]
        row.conditionValue=target
        self.tables.data['EventMissionGroupTable']={30016:NS(id=30016,missionGroupId=[30016],
            eventMissionType=1,scheduleType=1,usePass=0)}
        self.tables.data['PassTable']={}
        self.catalog=NS(tables=self.tables)
        self.events=pb.EventMissionInfoResponse(event_mission_info=[dict(event_id=30016,group_id=30016,id=999)])
        self.schedules=pb.EventScheduleInfoResponse(event_schedule_info=[dict(id=1,event_type=4,
            event_id=30016,start_date=NOW-1000,end_date=NOW+86400000,is_active=True)])
        self.passes=pb.PassInfoResponse()
        self.max_clear=pb.QuestMaxClearInfoResponse()
        self.ignore_event=False
        self.stop_after_send=False

    def read(self,name,**params):
        if name not in ('EventMissionInfo','EventScheduleInfo','PassInfo','QuestMaxClearInfo'):
            return super().read(name,**params)
        self.calls.append((name,copy.deepcopy(params)))
        if self.hook:self.hook(name,params)
        if name==self.fail_read:raise WorkflowFailure(name)
        response=copy.deepcopy({'EventMissionInfo':self.events,'EventScheduleInfo':self.schedules,
            'PassInfo':self.passes,'QuestMaxClearInfo':self.max_clear}[name])
        self.record(name,params,response)
        return response

    def mutation(self,name,**params):
        if name!='MissionUpdate':return super().mutation(name,**params)
        self.pending=True; self.calls.append((name,copy.deepcopy(params)))
        for update in params['update_info']:
            if update['event_id'] and not self.ignore_event:
                next(m for m in self.events.event_mission_info if
                    (m.event_id,m.group_id,m.id)==(update['event_id'],update['group_id'],update['id'])).value=update['value']
        response=pb.MissionUpdateResponse();self.record(name,params,response)
        if self.stop_after_send:self.fail_read='EventMissionInfo'
        return response


class EventActionsTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.a=EventAssistant(self.temp.name)

    def test_event_runs_when_daily_weekly_already_absent(self):
        result=run(self.a,'daily_arcade_menu')
        self.assertFalse(result['incomplete']);self.assertTrue(result['changed'])
        self.assertEqual(self.a.events.event_mission_info[0].value,1)
        self.assertEqual(self.a.mutations(),[('MissionUpdate',{'update_info':[
            dict(event_id=30016,group_id=30016,id=999,value=1)]})])
        names=[n for n,_ in self.a.calls]
        self.assertLess(names.index('MiniGameHubInfo'),names.index('MissionUpdate'))

    def test_expired_inactive_or_wrong_schedule_blocks(self):
        for field,value in [('end_date',NOW),('is_active',False),('event_id',1),('event_type',6)]:
            with self.subTest(field=field):
                a=EventAssistant(Path(self.temp.name)/field)
                setattr(a.schedules.event_schedule_info[0],field,value)
                result=run(a,'daily_arcade_menu')
                self.assertTrue(result['incomplete']);self.assertEqual(a.mutations(),[])
                self.assertNotIn('MiniGameHubInfo',[n for n,_ in a.calls])

    def test_newbie_pass_requires_current_step_without_invented_purchase_gate(self):
        a=self.a;g=a.tables.data['EventMissionGroupTable'][30016];g.usePass=1
        a.tables.data['PassTable'][103]=NS(id=103,expEventMissionGroupId=30016,newbiePassStep=2)
        self.assertFalse(records(a,capture(a),37,pending=True))
        a.passes.pass_info.add(id=103)
        self.assertFalse(records(a,capture(a),37,pending=True))
        a.api.client.login_context={'newbie_pass_step':2}
        self.assertTrue(records(a,capture(a),37,pending=True))
        a.passes.ClearField('pass_info')
        self.assertTrue(records(a,capture(a),37,pending=True))

    def test_locked_day_never_reports(self):
        a=self.a;g=a.tables.data['EventMissionGroupTable'][30016]
        g.eventMissionType=3;g.missionGroupId=[12,30016]
        self.assertTrue(run(a,'daily_arcade_menu')['incomplete'])
        self.assertEqual(a.mutations(),[])

    def test_real_visit_and_absolute_target(self):
        a=EventAssistant(Path(self.temp.name)/'visit',312,2);a.add_room(101);a.add_room(102)
        result=run(a,'daily_room_visit')
        self.assertEqual(a.events.event_mission_info[0].value,2)
        self.assertEqual(len(a.mutations()),2)
        self.assertEqual(len([n for n,_ in a.calls if n=='MyRoomUserInfo']),2)
        self.assertFalse(result['incomplete'])

    def test_natural_server_progress_never_added_twice(self):
        self.a.hook=lambda name,params:setattr(self.a.events.event_mission_info[0],'value',1) if name=='MiniGameHubInfo' else None
        run(self.a,'daily_arcade_menu');self.assertEqual(self.a.mutations(),[])

    def test_story_gate_uses_actual_pack_max_clear(self):
        row=self.a.tables.data['MissionTable'][30016,999];row.unlockPackId=1;row.unlockQuestId=1001
        run(self.a,'daily_arcade_menu');self.assertEqual(self.a.mutations(),[])
        self.a.max_clear.max_clear_info.add(pack_id=2,max_clear_id=9999)
        self.a.max_clear.max_clear_info.add(pack_id=1,max_clear_id=1000)
        run(self.a,'daily_arcade_menu');self.assertEqual(self.a.mutations(),[])
        self.a.max_clear.max_clear_info[1].max_clear_id=1001
        self.assertFalse(run(self.a,'daily_arcade_menu')['incomplete'])
        self.assertEqual(len(self.a.mutations()),1)

    def test_either_zero_unlock_id_is_ungated_like_source(self):
        for field in('unlockPackId','unlockQuestId'):
            a=EventAssistant(Path(self.temp.name)/field);setattr(a.tables.data['MissionTable'][30016,999],field,1)
            self.assertFalse(run(a,'daily_arcade_menu')['incomplete'])
            self.assertNotIn('QuestMaxClearInfo',[n for n,_ in a.calls])

    def test_current_free_pass_with_only_event_pass_schedule_runs(self):
        a=self.a;a.tables.data['EventMissionGroupTable'][30016].usePass=1
        a.tables.data['PassTable'][103]=NS(id=103,expEventMissionGroupId=30016,newbiePassStep=0)
        a.passes.pass_info.add(id=103,active_premium_1=False)
        a.schedules.event_schedule_info[0].event_type=5
        self.assertFalse(run(a,'daily_arcade_menu')['incomplete']);self.assertEqual(len(a.mutations()),1)
    def test_use_pass_category_without_pass_db_entry_is_still_reported(self):
        a=self.a;a.tables.data['EventMissionGroupTable'][30016].usePass=1
        a.tables.data['PassTable'][103]=NS(id=103,expEventMissionGroupId=30016,newbiePassStep=0)
        self.assertFalse(run(a,'daily_arcade_menu')['incomplete']);self.assertEqual(len(a.mutations()),1)

    def test_open_day_uses_elapsed_24h_and_event_mission_schedule(self):
        a=self.a;g=a.tables.data['EventMissionGroupTable'][30016];g.eventMissionType=3;g.missionGroupId=[12,30016]
        a.schedules.event_schedule_info[0].start_date=NOW-86400000+1
        self.assertTrue(run(a,'daily_arcade_menu')['incomplete']);self.assertEqual(a.mutations(),[])
        a.schedules.event_schedule_info[0].start_date-=1
        self.assertFalse(run(a,'daily_arcade_menu')['incomplete'])

    def test_day_unlock_does_not_use_pass_schedule_as_day_origin(self):
        a=self.a;g=a.tables.data['EventMissionGroupTable'][30016];g.eventMissionType=3;g.missionGroupId=[12,30016]
        a.schedules.event_schedule_info[0].start_date=NOW-86400000*2
        a.schedules.event_schedule_info[0].event_type=5
        self.assertTrue(run(a,'daily_arcade_menu')['incomplete']);self.assertEqual(a.mutations(),[])

    def test_ambiguous_current_schedule_is_not_silently_first_match(self):
        self.a.schedules.event_schedule_info.add().CopyFrom(self.a.schedules.event_schedule_info[0])
        self.a.schedules.event_schedule_info[1].id=2
        self.assertTrue(run(self.a,'daily_arcade_menu')['incomplete']);self.assertEqual(self.a.mutations(),[])

    def test_replacement_mission_source_date_window(self):
        a=self.a;a.tables.data['ChangeMissionTable']={1:NS(groupId=30016,id=999,startDate='1999-01-01',endDate='2026-11-17')}
        self.assertTrue(run(a,'daily_arcade_menu')['incomplete']);self.assertEqual(a.mutations(),[])
        a.tables.data['ChangeMissionTable'][1].endDate='2026-11-18'
        self.assertFalse(run(a,'daily_arcade_menu')['incomplete'])

    def test_unconfirmed_event_progress_stops_single_send(self):
        self.a.ignore_event=True
        with self.assertRaises(WorkflowFailure):run(self.a,'daily_arcade_menu')
        self.assertTrue(self.a.pending);self.assertEqual(len(self.a.mutations()),1)

    def test_scope_change_after_load_stops_before_mutation(self):
        self.a.hook=lambda name,params:setattr(self.a.schedules.event_schedule_info[0],'start_date',NOW-2000) if name=='MiniGameHubInfo' else None
        with self.assertRaises(WorkflowFailure):run(self.a,'daily_arcade_menu')
        self.assertEqual(self.a.mutations(),[])

    def interrupted(self):
        self.a.stop_after_send=True
        with self.assertRaises(WorkflowFailure):run(self.a,'daily_arcade_menu')
        self.a.fail_read=None
        return dict(name='daily_arcade_menu',evidence=self.temp.name,
                    account='offline-test-account',data_version='offline-v1')

    def test_event_read_only_recovery_without_pending_weekly_mission(self):
        case=self.interrupted();n=len(self.a.mutations())
        result=reconcile_routine(self.a,case)
        self.assertTrue(result['resolved']);self.assertFalse(result['incomplete'])
        self.assertEqual(len(self.a.mutations()),n);self.assertFalse(self.a.pending)

    def test_recovery_rejects_expired_event_and_unreached_value(self):
        case=self.interrupted();self.a.events.event_mission_info[0].value=0
        with self.assertRaises(RecoveryCondition):reconcile_routine(self.a,case)
        self.assertTrue(self.a.pending)
        self.a.events.event_mission_info[0].value=1
        self.a.schedules.event_schedule_info[0].end_date=NOW
        with self.assertRaises(WorkflowFailure):reconcile_routine(self.a,case)

    def test_gated_original_receipt_recovery_uses_raw_story_progress(self):
        row=self.a.tables.data['MissionTable'][30016,999];row.unlockPackId=1;row.unlockQuestId=1001
        self.a.max_clear.max_clear_info.add(pack_id=1,max_clear_id=1001)
        case=self.interrupted();count=len(self.a.mutations())
        self.assertTrue(reconcile_routine(self.a,case)['resolved']);self.assertEqual(len(self.a.mutations()),count)

    def test_recovery_rejects_menu_without_before_and_after_scope_order(self):
        case=self.interrupted()
        # Preserve each response but move the real menu query before the
        # source schedule reads. A historic menu load proves no current event.
        rows=self.a.api.client.rows;index=next(i for i,r in enumerate(rows)if r['path']=='/MiniGameHubInfo')
        rows.insert(0,rows.pop(index))
        (self.a.api.client.directory/'ledger.private.json').write_text(__import__('json').dumps(rows),encoding='utf8')
        with self.assertRaises(RecoveryCondition):reconcile_routine(self.a,case)

    def test_panel_includes_current_event_only_readonly(self):
        result=panel(self.a)
        task=next(t for t in result['tasks'] if t['id']=='daily_arcade_menu')
        self.assertEqual(task['remaining'],1);self.assertTrue(task['event_scope_checked'])
        self.assertEqual(task['missions'][0]['event_id'],'30016');self.assertEqual(self.a.mutations(),[])


if __name__=='__main__':unittest.main()
