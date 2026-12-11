"""Offline regression for current task metadata and bounded reward claims."""
from pathlib import Path
import sys
from copy import deepcopy
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from assistant_metadata import checklist
from assistant_service import AssistantService
from assistant_events import EventAdapter
from game_catalog import NameCatalog
from game_workflows import WorkflowFailure
from mission_rules import mission_index, mission_sections


def task(ident, value=1, claimed=False, gt=0, gid=1):
    return pb.MissionDBInfo(id=ident,group_id=gid,group_type=gt,value=value,is_complete=claimed)


class MissionAPI:
    def __init__(self, state, mode='ok'):
        self.state=state;self.mode=mode;self.sent=[];self.reads=0
        self.client=NS(last_result={},rows=[])
        self.missions=NS(mission_info=self.query,mission_clear=self.claim)
    def query(self):
        self.reads+=1
        if self.mode=='query-fails' and self.sent:return None
        return deepcopy(self.state)
    def call(self,name,**kwargs):
        if name=='MissionInfo':return self.query()
        if name=='MissionSectionReward':
            self.sent.append(('section',kwargs['group_type']))
            if self.mode!='no-section':
                for ident in (101,102,103):
                    if not any(s.id==ident for s in self.state.mission_section_reward_info):
                        self.state.mission_section_reward_info.add(group_type=0,id=ident)
            return pb.MissionSectionRewardResponse()
        raise AssertionError(name)
    def claim(self,**kwargs):
        self.sent.append(('mission',kwargs['group_type'],kwargs['group_id']))
        if self.mode=='rejected':
            self.client.last_result=dict(path='/MissionClear',http_status=200,error_type=19)
            return None
        if self.mode not in ('no-progress','query-fails'):
            for m in self.state.mission_info:
                if m.group_type==kwargs['group_type'] and m.group_id==kwargs['group_id'] and m.value>=1:
                    m.is_complete=True
            # Daily completion task becomes ready only after receipt of another.
            for m in self.state.mission_info:
                if m.id==110:m.value=1
        if self.mode=='reset':self.state.daily_mission_reset_time+=86400000
        if self.mode=='unknown':return None
        return pb.MissionClearResponse()


class RoutineWikiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.catalog=NameCatalog()
    def service(self,entries,mode='ok'):
        api=MissionAPI(pb.MissionInfoResponse(daily_mission_reset_time=100,weekly_mission_reset_time=200,mission_info=entries),mode)
        return AssistantService(api,self.catalog),api
    def test_real_table_has_two_part_key_and_event_rewards_use_it(self):
        rows=self.catalog.tables.rows('MissionTable')
        row=next(r for r in rows.values() if r.groupType==2)
        self.assertIn((row.groupId,row.id),rows)
        self.assertNotIn((2,row.groupId,row.id),rows)
        info=dict(MissionInfo=pb.MissionInfoResponse(),PassInfo=pb.PassInfoResponse(),
            EventMissionInfo=pb.EventMissionInfoResponse(event_mission_info=[dict(event_id=6,group_id=row.groupId,id=row.id,value=row.conditionValue)]))
        service,_=self.service([])
        with patch('assistant_service.event_mission_gate',return_value=(True,'')):
            self.assertEqual(service.reward_cards(info)['events'][0]['claimable'],1)
        self.assertIs(mission_index(self.catalog.tables)[(2,row.groupId,row.id)],row)
    def test_receipt_unblocks_completion_task_and_collects_stage(self):
        service,api=self.service([task(109),task(110,0)])
        service.claim_ready_missions('daily')
        self.assertEqual([x[0] for x in api.sent],['mission','mission','section'])
        self.assertTrue(all(m.is_complete for m in api.state.mission_info))
        self.assertFalse(service.pending)
    def test_activity_panel_resolves_real_event_task_title_and_target(self):
        row=next(r for r in self.catalog.tables.rows('MissionTable').values() if r.groupType==2)
        service,_=self.service([])
        values={n:getattr(pb,n+'Response')() for n in ('EventHubInfo','MiniEventHubInfo','EventMissionInfo',
            'EventRewardHistory','AttendanceInfo','ItemInfo','CashShopInfo','CashShopPurchaseCountInfo','FriendshipSpecialEpisodeInfo')}
        values['EventMissionInfo'].event_mission_info.add(event_id=6,group_id=row.groupId,id=row.id,value=row.conditionValue)
        service.read=lambda n,**kw:values[n]
        adapter=EventAdapter(service)
        with patch.object(adapter,'schedules',return_value=(pb.EventScheduleInfoResponse(),1000)),\
             patch.object(adapter,'stories',return_value=[]),patch.object(adapter,'shops',return_value=[]),\
             patch('assistant_events.event_mission_gate',return_value=(True,'')),\
             patch('assistant_event_combat.CombatAdapter.panel',return_value={}):
            result=adapter.panel()['missions'][0]
        self.assertEqual(result['name'],self.catalog.text('LocalTextTable',row.titleLocalTextId)[0])
        self.assertEqual(result['target'],row.conditionValue);self.assertTrue(result['claimable'])
    def test_no_progress_stops_after_single_send_and_retains_lock(self):
        service,api=self.service([task(109)],'no-progress')
        with self.assertRaisesRegex(WorkflowFailure,'claim postcheck'):service.claim_ready_missions('daily')
        self.assertEqual(len(api.sent),1);self.assertTrue(service.pending)
    def test_post_query_failure_never_resends(self):
        service,api=self.service([task(109)],'query-fails')
        with self.assertRaises(WorkflowFailure) as caught:service.claim_ready_missions('daily')
        self.assertTrue(caught.exception.reconciliation_required);self.assertEqual(len(api.sent),1)
    def test_reset_during_claim_stops_remaining_steps(self):
        service,api=self.service([task(109),task(110,0)],'reset')
        with self.assertRaisesRegex(WorkflowFailure,'period changed'):service.claim_ready_missions('daily')
        self.assertEqual(len(api.sent),1);self.assertTrue(service.pending)
    def test_unknown_receipt_never_counts_as_verified(self):
        service,api=self.service([task(109)],'unknown')
        with self.assertRaises(WorkflowFailure):service.claim_ready_missions('daily')
        self.assertEqual(len(api.sent),1);self.assertEqual(service.completed,[])
    def test_rejected_unchanged_claim_releases_pending_but_does_not_retry(self):
        service,api=self.service([task(109)],'rejected')
        with self.assertRaises(WorkflowFailure) as caught:service.claim_ready_missions('daily')
        self.assertFalse(caught.exception.reconciliation_required);self.assertFalse(service.pending);self.assertEqual(len(api.sent),1)
    def test_missing_section_receipt_is_not_success(self):
        service,api=self.service([task(109,claimed=True)],'no-section')
        with self.assertRaisesRegex(WorkflowFailure,'section reward postcheck'):service.claim_ready_missions('daily')
        self.assertEqual(api.sent,[('section',0)]);self.assertTrue(service.pending)
    def test_empty_or_not_ready_does_not_send(self):
        for entries in ([],[task(109,0)]):
            service,api=self.service(entries)
            self.assertTrue(service.claim_ready_missions('daily')['skipped']);self.assertEqual(api.sent,[])
    def test_weekly_does_not_claim_daily(self):
        service,api=self.service([task(109),task(209,5,gt=1,gid=2)])
        service.claim_ready_missions('weekly')
        self.assertEqual(api.sent,[('mission',1,2)])
        self.assertFalse(api.state.mission_info[0].is_complete)
    def test_preclaim_reset_sends_nothing(self):
        service,api=self.service([task(109)])
        original=api.query
        def query():
            v=original()
            if api.reads>1:v.daily_mission_reset_time+=1
            return v
        api.missions.mission_info=query
        with self.assertRaisesRegex(WorkflowFailure,'pre-state changed'):service.claim_ready_missions('daily')
        self.assertEqual(api.sent,[]);self.assertFalse(service.pending)
    def test_sections_count_received_only_and_do_not_assume_all_weeklies_exist(self):
        info=pb.MissionInfoResponse(mission_info=[task(109),task(110,claimed=True),task(209,5,True,1,2)])
        daily=mission_sections(info,self.catalog.tables,0)
        self.assertEqual([r['value'] for r in daily],[1,1,1]);self.assertEqual(daily[0]['status'],'claimable')
        self.assertEqual(mission_sections(info,self.catalog.tables,1)[-1]['remaining'],7)
    def test_guidance_distinguishes_reward_from_activity_and_unknown_condition(self):
        info=pb.MissionInfoResponse(mission_info=[task(228,1,gt=1,gid=2),task(229,0,gt=1,gid=2),task(224,6,gt=1,gid=2),task(999,0,gt=9,gid=99)])
        data=checklist(dict(MissionInfo=info,EventMissionInfo=pb.EventMissionInfoResponse()),self.catalog)
        statue,arcade,torch,unknown=data['items']
        self.assertEqual(statue['support'],'automatic');self.assertEqual(statue['suggested_steps'],['statue'])
        self.assertIn('SquareReward',statue['guidance'])
        self.assertIn('街机',arcade['guidance']);self.assertEqual(torch['suggested_steps'],['daily_torch']);self.assertEqual(torch['remaining'],54)
        self.assertEqual(unknown['support'],'unknown');self.assertEqual(unknown['category'],'其他')
        self.assertEqual(data['audit']['periods'][1]['total'],3)

    def test_local_browser_actions_support_source_gated_event_tasks(self):
        from routine_guidance import mission_guidance
        for condition in (37,312):
            row=NS(conditionType=condition,conditionSubType=0,groupType=2)
            guide=mission_guidance(row)
            self.assertEqual(guide['support'],'automatic')
            self.assertEqual(guide['suggested_steps'],['daily_arcade_menu' if condition==37 else 'daily_room_visit'])


if __name__=='__main__':unittest.main()
