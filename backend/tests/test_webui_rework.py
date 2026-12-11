"""New UI rules, fail-closed PvP and pure current-state metadata tests."""
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from assistant_metadata import adventure_details, checklist, equipment_details, event_mission_gate, pass_details
from assistant_service import AssistantService, normalize, settings, AssistantCondition
from captured_api import CapturedAPI
from game_catalog import NameCatalog
from game_workflows import PvpFlow, WorkflowFailure
from webui import WebController, READ_ONLY, create_app
from webui_support import collected_rewards, public_request, response_rewards


class ReworkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.catalog=NameCatalog()

    def matching(self,transport,state):
        api=Mock()
        def match(**params):
            api.client.last_result=dict(transport)
            return None
        api.pvp.pvp_battle_matching.side_effect=match
        queries=iter([pb.BattleVerifyStateResponse(state=3),state])
        def query():
            api.client.last_result={'path':'/BattleVerifyState','http_status':200,'error_type':0}
            return next(queries)
        api.battle.battle_verify_state.side_effect=query
        costs=pb.ChargeCostInfoResponse(cost_time_info=[dict(cost_item_info=dict(type=15,item_count=4))])
        api.call.side_effect=[costs,None]
        api.pvp.pvp_battle_user_info.return_value=pb.PvpBattleUserInfoResponse(engine_type=1)
        provider=Mock()
        with self.assertRaises(WorkflowFailure) as caught:PvpFlow(api).run(1,provider)
        provider.assert_not_called();api.pvp.pvp_battle_end.assert_not_called();api.battle.battle_exit.assert_not_called()
        api.pvp.pvp_battle_matching.assert_called_once()
        return caught.exception

    def test_rejected_matching_idle_without_payment_postcheck_still_locks(self):
        t={'path':'/PvpBattleMatching','http_status':200,'error_type':19,'error_message':'private'}
        e=self.matching(t,pb.BattleVerifyStateResponse(state=3))
        self.assertTrue(e.reconciliation_required);self.assertEqual(e.diagnostics,t)

    def test_rejected_matching_requires_unchanged_free_tickets_and_user_state(self):
        api=Mock();api.client.last_result=dict(path='/PvpBattleMatching',http_status=200,error_type=-18)
        api.pvp.pvp_battle_matching.return_value=None
        api.battle.battle_verify_state.return_value=pb.BattleVerifyStateResponse(state=3)
        costs=pb.ChargeCostInfoResponse(cost_time_info=[dict(cost_item_info=dict(type=15,item_count=4))])
        info=pb.PvpBattleUserInfoResponse(engine_type=1);info.base_info.vp=1600
        api.call.return_value=costs;api.pvp.pvp_battle_user_info.return_value=info
        flow=PvpFlow(api)
        with self.assertRaises(WorkflowFailure) as e:flow.run(1,Mock())
        self.assertFalse(e.exception.reconciliation_required)
        api.call.side_effect=[pb.ChargeCostInfoResponse(cost_time_info=[dict(cost_item_info=dict(type=15,item_count=5))]),costs]
        with self.assertRaises(WorkflowFailure) as e:flow.run(1,Mock())
        self.assertTrue(e.exception.reconciliation_required)

    def test_matching_timeout_remains_uncertain_even_if_idle(self):
        e=self.matching({'path':'/PvpBattleMatching','transport_error':'ReadTimeout'},pb.BattleVerifyStateResponse(state=3))
        self.assertTrue(e.reconciliation_required)

    def test_matching_rejection_with_existing_battle_keeps_lock(self):
        e=self.matching({'path':'/PvpBattleMatching','http_status':200,'error_type':19},pb.BattleVerifyStateResponse(state=1))
        self.assertTrue(e.reconciliation_required)

    def test_matching_rejection_failed_reconciliation_keeps_lock(self):
        e=self.matching({'path':'/PvpBattleMatching','http_status':200,'error_type':19},None)
        self.assertTrue(e.reconciliation_required)

    def test_undecoded_success_is_never_a_safe_rejection(self):
        e=self.matching({'path':'/PvpBattleMatching','http_status':200,'error_type':0},pb.BattleVerifyStateResponse(state=3))
        self.assertTrue(e.reconciliation_required)

    def test_public_log_uses_allowlist_and_preserves_failure(self):
        r=public_request(dict(path='/PvpBattleMatching',elapsed_ms=350,transport=dict(http_status=200,error_type=19,
            request_seq=123,error_message='cookie=not-public',user_key='not-public',packet_code=89)))
        self.assertEqual(r['client_text_id'],108919);self.assertEqual(r['elapsed_ms'],350)
        self.assertNotIn('not-public',json.dumps(r));self.assertEqual(r['request_seq'],123)

    def test_reward_bundle_does_not_count_view_original_or_post_inventory(self):
        item=pb.ItemDBInfo(type=8,item_id=111,item_count=10)
        bundle=pb.RewardDBInfoBundle(item_info=[item],view_item_info=[item],original_item_info=[item])
        rewards=collected_rewards([pb.HuntDispatchResponse(reward_info_bundle=bundle),pb.ItemInfoResponse(item_info=[item])],self.catalog)
        self.assertEqual(len(rewards),1);self.assertEqual(rewards[0]['count'],'10')

    def test_gacha_costumes_and_dispatch_items_have_reward_receipts(self):
        values=[pb.GachaBuyResponse(reward_info_bundle=pb.RewardDBInfoBundle(costume_info=[pb.CostumeDBInfo(id=101)])),
                pb.DispatchRewardResponse(item_info=[pb.ItemDBInfo(type=8,item_id=111,item_count=2)])]
        rewards=collected_rewards(values,self.catalog)
        self.assertEqual({(r['type'],r['id'],r['count']) for r in rewards},{('costume',101,'1'),(8,111,'2')})

    def test_query_reward_fields_are_not_popup_rewards(self):
        response=pb.HuntDispatchResponse(reward_info_bundle=pb.RewardDBInfoBundle(item_info=[pb.ItemDBInfo(type=8,item_id=111,item_count=2)]))
        client=SimpleNamespace(reward_responses=[('/EventRewardHistory',response)],login_response=None)
        self.assertEqual(response_rewards(client,self.catalog,READ_ONLY),[])

    def test_attendance_popup_only_lists_explicit_obtained_ids_once(self):
        response=pb.AttendanceResponse(
            attendance_always_info=[pb.AttendanceAlwaysInfo(event_schedule_id=1,attendance_group_id=4,attendance_count=6)],
            attendance_event_reward_obtain_info=[pb.AttendanceEventRewardObtainInfo(event_schedule_id=1,group_id=4,id=6)]*2)
        result=collected_rewards([response],self.catalog)
        self.assertEqual([(r['type'],r['id'],r['count']) for r in result],[(9,500027,'1')])
        response.ClearField('attendance_event_reward_obtain_info')
        self.assertEqual(collected_rewards([response],self.catalog),[])

    def test_event_unlock_uses_elapsed_full_days_and_schedule(self):
        start=1794700000000
        schedule=pb.EventScheduleInfoResponse(event_schedule_info=[pb.EventScheduleDBInfo(event_type=4,event_id=6,is_active=True,start_date=start,end_date=start+10*86400000)])
        context=dict(EventScheduleInfo=schedule,ServerNowTime=pb.ServerNowTimeResponse(server_time=start+3*86400000-1))
        self.assertFalse(event_mission_gate(6,204,context,self.catalog)[0])
        self.assertTrue(event_mission_gate(6,203,context,self.catalog)[0])
        context['ServerNowTime'].server_time+=1
        self.assertTrue(event_mission_gate(6,204,context,self.catalog)[0])
        schedule.event_schedule_info[0].is_active=False
        self.assertFalse(event_mission_gate(6,204,context,self.catalog)[0])

    def adventure(self,now):
        return adventure_details(dict(ServerNowTime=pb.ServerNowTimeResponse(server_time=now),
            ItemInfo=pb.ItemInfoResponse(item_info=[pb.ItemDBInfo(type=8,item_id=111,item_count=2),pb.ItemDBInfo(type=8,item_id=111,item_count=3)]),
            SkyWayScheduleInfo=pb.SkyWayScheduleInfoResponse(schedule_info=[pb.SkyWayScheduleDBInfo(group_id=1,day=[1],bonus_rate=50),pb.SkyWayScheduleDBInfo(group_id=2,day=[0],bonus_rate=100)])),self.catalog)

    def test_bonus_uses_server_clock_reset_boundary(self):
        before=self.adventure(1794787199999) # 2026-11-15 23:59:59.999 UTC
        after=self.adventure(1794787200000)  # Monday, 2026-11-16 UTC
        self.assertEqual(before['bonus_day'],'2026-11-15');self.assertEqual(after['bonus_day'],'2026-11-16')
        self.assertTrue(all(h['bonus_rate']==50 for h in after['hunts'] if h['category']=='金币'))
        self.assertTrue(all(h['bonus_rate']==0 for h in after['hunts'] if h['category']=='经验'))
        self.assertTrue(all(h['bonus_rate']==100 for h in before['hunts'] if h['category']=='经验'))

    def test_all_five_stones_include_zero_and_sum_inventory_stacks(self):
        data=self.adventure(1794787200000)
        self.assertEqual(len(data['stones']),5)
        self.assertEqual(next(r['count'] for r in data['stones'] if r['id']==111),'5')
        self.assertEqual(sum(r['count']=='0' for r in data['stones']),4)

    def test_equipment_metadata_matches_design_not_inventory_id(self):
        row=next(r for r in self.catalog.tables.rows('EquipmentTable').values() if r.privateUniqueCharId and r.qualityType==3)
        info=equipment_details(pb.EquipDBInfo(inven_index=9007199254740993,base_info=pb.EquipBaseInfo(id=row.id)),self.catalog)
        self.assertEqual(info['stars'],0);self.assertTrue(info['exclusive_star']);self.assertEqual(info['slot'],row.slotType)
        self.assertEqual(info['exclusive_character_id'],row.privateUniqueCharId);self.assertTrue(info['exclusive_character'])
        for quality in range(4):
            normal=next(r for r in self.catalog.tables.rows('EquipmentTable').values() if not r.privateUniqueCharId and r.qualityType==quality)
            meta=equipment_details(pb.EquipDBInfo(base_info=pb.EquipBaseInfo(id=normal.id)),self.catalog)
            self.assertEqual(meta['stars'],quality);self.assertFalse(meta['exclusive_star'])

    def test_task_checklist_preserves_claimable_manual_and_claimed(self):
        info=pb.MissionInfoResponse(mission_info=[pb.MissionDBInfo(group_type=0,group_id=1,id=101,value=1,is_complete=True),
            pb.MissionDBInfo(group_type=0,group_id=1,id=109,value=1),pb.MissionDBInfo(group_type=1,group_id=2,id=228,value=1)])
        data=checklist(dict(MissionInfo=info,EventMissionInfo=pb.EventMissionInfoResponse()),self.catalog)
        self.assertEqual([r['status'] for r in data['items']],['claimed','claimable','pending'])
        self.assertEqual(data['items'][1]['action'],'daily_hunt');self.assertIsNone(data['items'][2]['action'])

    def test_daily_plan_is_bounded_and_rejects_unknown_steps(self):
        config=dict(steps=['home','daily_hunt'],hunt_group_id=2,hunt_id=1,rice_budget=40)
        self.assertEqual(normalize('daily_run',config),config)
        for field,value in [('rice_budget',201),('steps',['unknown']),('steps',['home','home'])]:
            with self.assertRaises(AssistantCondition):normalize('daily_run',{**config,field:value})
        migrated=settings(dict(routine_steps=[],daily=config))['daily']
        self.assertEqual((migrated['hunt_group_id'],migrated['hunt_id'],migrated['rice_budget']),(2,1,40))
        self.assertEqual((migrated['rice_mode'],migrated['torch_mode'],migrated['arena_mode']),('all','all','all'))
        self.assertTrue({'daily_hunt','daily_torch','arena'}<=set(migrated['steps']))

    def test_daily_hunt_respects_free_rice_and_does_not_buy(self):
        service=AssistantService(Mock(),self.catalog)
        service.panel=Mock(return_value={'checklist':{}})
        costs=pb.ChargeCostInfoResponse(cost_time_info=[pb.CostTimeDBInfo(cost_item_info=pb.ItemDBInfo(type=21,item_count=17))])
        service.read=Mock(return_value=costs)
        original=service.run;executed=[]
        def run(name,v):
            if name=='hunt':
                executed.append(v)
                cost=self.catalog.tables.rows('HuntDispatchTable')[(v['group_id'],v['id'])].apPerTime*v['count']
                return {'ok':True,'resource_changes':[dict(type=21,delta=-cost)]}
            return original(name,v)
        service.run=run
        service.run('daily_run',dict(steps=['daily_hunt'],hunt_group_id=2,hunt_id=4,rice_budget=40))
        self.assertEqual(executed,[dict(group_id=2,id=4,count=2)])
        service.api.call.assert_not_called()

    def test_not_logged_in_rejects_direct_execution_without_connector(self):
        with tempfile.TemporaryDirectory() as d:
            connector=Mock();c=WebController(self.catalog,connector,Path(d))
            try:
                intent=c.prepare('route','CharInfo',{})
                with self.assertRaises(AssistantCondition):c.submit(intent['intent'])
                connector.assert_not_called()
                self.assertFalse(c.logged_in_at)
            finally:c.close()

    def test_later_operations_never_refresh_login(self):
        with tempfile.TemporaryDirectory() as d:
            api=Mock();api.client.rows=[];api.client.reward_responses=[];api.call.return_value=pb.ServerNowTimeResponse(server_time=123)
            def connector(directory,**kwargs):directory.mkdir();return api,None
            connect=Mock(side_effect=connector);c=WebController(self.catalog,connect,Path(d));c.logged_in_at='explicit-login'
            try:
                for _ in range(2):
                    p=c.prepare('route','ServerNowTime',{});c.submit(p['intent']);c.pool.submit(lambda:None).result(5)
                self.assertEqual([call.kwargs['refresh'] for call in connect.call_args_list],[False,False])
                self.assertTrue(all(j['state']=='succeeded' for j in c.jobs.values()))
            finally:c.close()

    def test_pending_and_history_survive_controller_restart(self):
        with tempfile.TemporaryDirectory() as d:
            c=WebController(self.catalog,Mock(),Path(d));c.persist_pending(dict(name='arena',evidence=d));c.close()
            c=WebController(self.catalog,Mock(),Path(d))
            try:self.assertTrue(c.reconciliation_required);self.assertEqual(c.pending_case['name'],'arena')
            finally:c.close()

    def test_polling_excludes_full_history_but_local_details_remain_readable(self):
        with tempfile.TemporaryDirectory() as d:
            connector=Mock();c=WebController(self.catalog,connector,Path(d))
            c.jobs['test']=dict(id='test',state='succeeded',name='panel',result=dict(validation='ok',data={'large':'x'*200000}))
            http=create_app(c).test_client();headers={'Host':'127.0.0.1:8772'}
            try:
                response=http.get('/api/state',headers=headers)
                # Version-adapter diagnostics are independent of job history;
                # the actual polling contract is the bounded job projection.
                self.assertLess(len(json.dumps(response.json['jobs'])),5000)
                self.assertNotIn('x'*200000,response.text)
                self.assertTrue(response.json['jobs'][0]['result_available'])
                self.assertEqual(http.get('/api/jobs/test',headers=headers).json['result']['data']['large'],'x'*200000)
                self.assertEqual(http.get('/api/jobs/missing',headers=headers).status_code,404)
                connector.assert_not_called()
            finally:c.close()

    def test_pass_level_boundaries_and_newbie_stage(self):
        info=pb.PassInfoResponse(pass_info=[pb.PassDBInfo(id=77)])
        for exp,level in [(0,1),(64,1),(65,2),(129,2),(130,3),(199,3),(200,4),(269,4),(270,5),(1000,5)]:
            info.pass_info[0].exp=exp
            plan=pass_details(77,info,self.catalog,{'newbie_pass_step':2})
            self.assertEqual(plan['level'],level,(exp,plan))
            self.assertEqual([r['level'] for r in plan['claimable']],list(range(1,level+1)))
        self.assertFalse(pass_details(77,info,self.catalog,{'newbie_pass_step':3})['claimable'])
        self.assertFalse(pass_details(77,info,self.catalog,{})['claimable'])

    def test_pass_premium_requires_activation_and_unclaimed_flag(self):
        info=pb.PassInfoResponse(pass_info=[pb.PassDBInfo(id=2,exp=100000)],
            pass_reward_info=[pb.PassRewardDBInfo(pass_id=2,id=r.id,basic=True) for r in self.catalog.tables.rows('PassLevelTable').values() if r.groupId==2])
        self.assertFalse(pass_details(2,info,self.catalog)['claimable'])
        info.pass_info[0].active_premium_1=True
        plan=pass_details(2,info,self.catalog)
        self.assertTrue(plan['claimable']);self.assertTrue(all(r['channel']=='premium_1' for r in plan['claimable']))
        for r in info.pass_reward_info:r.premium_1=True
        self.assertFalse(pass_details(2,info,self.catalog)['claimable'])

    def test_pass_runner_never_sends_for_completed_or_wrong_stage(self):
        api=Mock();api.client.login_context={'newbie_pass_step':2}
        info=pb.PassInfoResponse(pass_info=[pb.PassDBInfo(id=76,exp=10000),pb.PassDBInfo(id=77,exp=200)],
            pass_reward_info=[pb.PassRewardDBInfo(pass_id=77,id=i,basic=True) for i in range(1,5)])
        api.call.return_value=info
        service=AssistantService(api,self.catalog)
        result=service.run('passes',{})
        self.assertTrue(all(r['result']['skipped'] for r in result))
        api.missions.pass_reward.assert_not_called();self.assertFalse(service.pending)

    def test_newbie_mission_gate_cannot_bypass_stage_with_old_progress(self):
        now=1794787200000
        context=dict(EventScheduleInfo=pb.EventScheduleInfoResponse(event_schedule_info=[pb.EventScheduleDBInfo(
            event_type=4,event_id=7003,is_active=True,start_date=now-10*86400000,end_date=now+86400000)]),
            ServerNowTime=pb.ServerNowTimeResponse(server_time=now))
        self.assertFalse(event_mission_gate(7003,307,context,self.catalog,{'newbie_pass_step':2})[0])
        self.assertTrue(event_mission_gate(7003,307,context,self.catalog,{'newbie_pass_step':3})[0])

    def test_pass_reconciliation_requires_unchanged_before_after_and_current(self):
        for drift in (False,True):
            with self.subTest(drift=drift),tempfile.TemporaryDirectory() as d:
                directory=Path(d);info=pb.PassInfoResponse(pass_info=[pb.PassDBInfo(id=76,exp=270)])
                rows=[dict(path='/PassInfo',prefix='001-PassInfo',status='returned',decoded=True,transport={'error_type':0}),
                    dict(path='/PassReward',prefix='002-PassReward',status='returned',decoded=False,transport={'http_status':200,'error_type':-8}),
                    dict(path='/PassInfo',prefix='003-PassInfo',status='returned',decoded=True,transport={'error_type':0})]
                (directory/'ledger.private.json').write_text(json.dumps(rows),encoding='utf-8')
                for r in (rows[0],rows[2]):(directory/(r['prefix']+'.response.private.pb')).write_bytes(info.SerializeToString())
                current=pb.PassInfoResponse();current.CopyFrom(info)
                if drift:current.pass_info[0].exp+=1
                api=Mock();api.call.return_value=current
                c=WebController(self.catalog,Mock(),directory/'ui')
                try:
                    c.persist_pending(dict(name='daily_run',evidence=d));c.reconciliation_required=True
                    if drift:
                        with self.assertRaises(AssistantCondition):c.reconcile_missions(api)
                        self.assertTrue(c.reconciliation_required)
                    else:
                        c.reconcile_missions(api);self.assertFalse(c.reconciliation_required)
                    api.call.assert_called_once_with('PassInfo')
                finally:c.close()


if __name__=='__main__':unittest.main()
