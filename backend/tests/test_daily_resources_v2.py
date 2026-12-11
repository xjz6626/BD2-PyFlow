"""Daily resource defaults, fresh target selection, batching and exact recovery."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from assistant_daily import (build_daily_plan,run_daily,load_daily_checkpoint,validate_daily_resume,
    resolve_daily_step,reset_daily_unstarted_arena,DailyExecutionFailure,DailyPlanError,_digest,_save)
from daily_resources import DAILY_V2_DEFAULTS,normalize_daily_parameters,torch_target,REWARDS
from game_catalog import NameCatalog
from game_workflows import WorkflowFailure,arena_claim_send


def parameters(*steps,**overrides):
    return dict(dict(steps=list(steps),hunt_group_id=2,hunt_id=1,rice_budget=40,**DAILY_V2_DEFAULTS),**overrides)


def active():
    return pb.BattleVerifyStateResponse(state=3,team_type=1,blue_char_info=[pb.BattleCharDBInfo()],red_char_info=[pb.BattleCharDBInfo()])


class LocalDailyV2:
    def __init__(self,directory,catalog,*,rice=49,torch=49,arena=49):
        directory.mkdir(exist_ok=True)
        self.api=NS(client=NS(directory=directory,ledger=directory/'ledger.private.json',rows=[],verified=[],reward_responses=[],
            state_context=dict(account='test-a',data_version='v1')))
        self.api.client.save=self.save
        self.catalog=catalog;self.tables=catalog.tables
        self.balances={21:rice,32:torch,15:arena}
        self.inventory={111:50,112:40,113:5,114:30,115:10}
        self.user=pb.PvpBattleUserInfoResponse(engine_type=1,base_info=dict(vp=100,win_count=0,lose_count=0))
        self.completed=[];self.pending=False;self.step_results=[];self.executed=[]
        self.stop_after=None;self.should_stop=False;self.fail_arena_at=None;self.read_fail_arena_at=None;self.arena_count=0
        self.fail_hunt_at=None;self.hunt_count=0
        self.reward_rice=0;self.progress_events=[]
        self.save()

    def save(self):self.api.client.ledger.write_text(json.dumps(self.api.client.rows),encoding='utf-8')

    def emit(self,name,response=None,request=None,*,confirmed=True):
        client=self.api.client;prefix=str(len(client.rows)+1)+'-'+name
        row=dict(path='/'+name,prefix=prefix,status='returned' if confirmed else 'pending',decoded=confirmed,
                 transport=dict(http_status=200,error_type=0) if confirmed else {})
        client.rows.append(row);self.save()
        if response is not None:(client.directory/(prefix+'.response.private.pb')).write_bytes(response.SerializeToString())
        if request is not None:(client.directory/(prefix+'.request.private.pb')).write_bytes(request.SerializeToString())
        return row

    def read(self,name,**kwargs):
        if name=='ChargeCostInfo':
            value=pb.ChargeCostInfoResponse(cost_time_info=[dict(cost_item_info=dict(type=k,item_count=self.balances[k]))
                for k in kwargs.get('element_type',self.balances) if k in self.balances and self.balances[k] is not None])
        elif name=='ItemInfo':value=pb.ItemInfoResponse(item_info=[dict(type=8,item_id=i,item_count=n) for i,n in self.inventory.items()])
        elif name=='PackInfo':value=pb.PackInfoResponse(pack_info=[dict(id=i,is_pack_complete=True) for i in sorted({r.packId for r in self.tables.rows('HuntDispatchTable').values()})])
        elif name=='SkyWayInfo':value=pb.SkyWayInfoResponse(sky_way_info=[dict(group_id=i,max_clear_level=2) for i in range(1,8)])
        elif name=='HuntingGroundInfoList':value=pb.HuntingGroundInfoListResponse()
        elif name=='PvpBattleUserInfo':value=type(self.user).FromString(self.user.SerializeToString())
        elif name=='ServerNowTime':value=pb.ServerNowTimeResponse(server_time=1794834111176)
        else:raise AssertionError(name)
        self.emit(name,value,getattr(pb,name+'Request')(**kwargs))
        return value

    def panel(self,name):self.read('ServerNowTime');return dict(checklist={})
    def export(self,value):return deepcopy(value)
    def stopped(self):return self.should_stop
    def progress(self,*args):self.progress_events.append(args)
    def claim_ready_missions(self,name):return self.run(name,{})

    def run(self,name,params):
        self.executed.append((name,dict(params)))
        if name=='hunt':
            self.hunt_count+=1
            row=self.tables.rows('HuntDispatchTable')[(params['group_id'],params['id'])]
            kind=32 if row.typeGroupId>=3 else 21
            self.read('ChargeCostInfo',element_type=[kind])
            self.emit('HuntDispatchInfo',pb.HuntDispatchInfoResponse())
            self.read('ItemInfo')
            self.emit('HuntDispatch',pb.HuntDispatchResponse(),pb.HuntDispatchRequest(hunt_dispatch_group_id=params['group_id'],hunt_dispatch_id=params['id'],count=params['count']))
            spent=params['count']*row.apPerTime;self.balances[kind]-=spent
            if self.hunt_count==self.fail_hunt_at:
                self.pending=True;raise WorkflowFailure('Injected hunt postcheck failure',reconciliation_required=True)
            self.read('ChargeCostInfo',element_type=[kind])
            result=dict(resource_changes=[dict(type=kind,delta=-spent)])
        elif name=='arena':
            self.arena_count+=1
            before_user=self.read('PvpBattleUserInfo');self.read('ChargeCostInfo',element_type=[15])
            if self.arena_count==self.read_fail_arena_at:raise RuntimeError('Injected arena read failure')
            tickets=params['tickets'];self.emit('PvpBattleMatching',pb.PvpBattleMatchingResponse(),pb.PvpBattleMatchingRequest(boost_pvp_ticket=tickets))
            self.emit('BattleVerifyState',active())
            self.balances[15]-=tickets;self.user.base_info.vp+=16*tickets;self.user.base_info.win_count+=1
            if self.arena_count==self.fail_arena_at:
                self.pending=True;raise WorkflowFailure('Injected calculation failure',reconciliation_required=True)
            self.emit('PvpBattleEnd',pb.PvpBattleEndResponse(battle_result=1,change_vp=16*tickets),pb.PvpBattleEndRequest(battle_result=1))
            self.emit('BattleVerifyState',active())
            self.emit('BattleExit',pb.BattleExitResponse(),pb.BattleExitRequest())
            self.emit('BattleVerifyState',pb.BattleVerifyStateResponse(state=3))
            self.read('PvpBattleUserInfo');self.read('ChargeCostInfo',element_type=[15])
            result=dict(resource_changes=[dict(type=15,delta=-tickets)],checks=dict(tickets=True,idle=True))
        else:
            route=dict(mail='MailOpen',daily='MissionClear',weekly='MissionClear',passes='PassReward',
                events='MissionClear',cafeteria='CafeteriaCumulativeReward',dispatch_claim='DispatchReward',
                attendance='Attendance',totalwar='TotalWarReward',free_all='GachaBuy',home='MyRoomUserInfo',relationship_claim='DatingMessageReward')[name]
            self.emit(route,getattr(pb,route+'Response')())
            if name=='mail':self.balances[21]+=self.reward_rice
            result=dict(completed=name)
        self.pending=False
        if self.stop_after and name==self.stop_after:self.should_stop=True
        return result


class DailyResourceV2Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.catalog=NameCatalog()

    def test_legacy_request_remains_schema_one(self):
        p=dict(steps=['arena','daily_hunt'],hunt_group_id=2,hunt_id=1,rice_budget=40)
        self.assertEqual(normalize_daily_parameters(p),p|{'steps':['daily_hunt','arena']})
        self.assertEqual(build_daily_plan(p)['schema'],1)

    def test_all_resource_modes_default_without_coin_purchase(self):
        p=normalize_daily_parameters(parameters('daily_hunt','daily_torch','arena'))
        self.assertEqual((p['rice_mode'],p['torch_mode'],p['arena_mode']),('all','all','all'))
        self.assertFalse(p['dating_buy_deco']);self.assertEqual(p['arena_tickets'],1)

    def test_claims_are_all_last_and_pass_after_daily_weekly(self):
        p=build_daily_plan(parameters('mail','daily','passes','daily_hunt','arena','attendance','daily_dating','weekly','events'))
        names=[s['name'] for s in p['steps']]
        self.assertIn('relationship_claim',names)
        last_activity=max(i for i,name in enumerate(names) if name not in REWARDS)
        self.assertTrue(all(i>last_activity for i,name in enumerate(names) if name in REWARDS))
        self.assertGreater(names.index('passes'),names.index('daily'))
        self.assertGreater(names.index('passes'),names.index('weekly'))

    def test_invalid_modes_flags_steps_and_budgets_fail_closed(self):
        for updates in (dict(steps=None),dict(steps=True),dict(torch_auto='true'),dict(dating_buy_deco=1),
            dict(arena_tickets=41),dict(rice_mode='stack'),dict(torch_auto=False,torch_hunt_id=0),dict(arena_ticket_budget=-1)):
            with self.subTest(updates=updates),self.assertRaises(ValueError):normalize_daily_parameters(parameters('arena',**updates))

    def test_torch_auto_uses_fresh_least_inventory_and_highest_cleared(self):
        with tempfile.TemporaryDirectory() as d:
            s=LocalDailyV2(Path(d),self.catalog)
            observations={n:s.read(n) for n in ('ItemInfo','PackInfo','SkyWayInfo','HuntingGroundInfoList')}
            chosen=torch_target(s.tables,observations)
            self.assertTrue(chosen['available']);self.assertEqual(chosen['reward_id'],113)
            self.assertEqual((chosen['group_id'],chosen['id']),(2,15))
            self.assertEqual(chosen['observed_stock'],5)

    def test_torch_manual_wrong_currency_does_not_fallback(self):
        with tempfile.TemporaryDirectory() as d:
            s=LocalDailyV2(Path(d),self.catalog)
            chosen=torch_target(s.tables,{},auto=False,group_id=2,hunt_id=1)
            self.assertFalse(chosen['available']);self.assertIn('不消耗火炬',chosen['reason'])

    def test_all_rice_and_torch_are_spent_before_any_claim(self):
        with tempfile.TemporaryDirectory() as d:
            s=LocalDailyV2(Path(d),self.catalog,rice=49,torch=37)
            result=run_daily(s,parameters('daily','mail','daily_hunt','daily_torch'))
            self.assertEqual([name for name,_ in s.executed],['hunt','hunt','mail','daily'])
            self.assertEqual(result['summary']['free_rice_spent'],48)
            self.assertEqual(result['summary']['free_torch_spent'],36)
            self.assertEqual(s.balances[21],1);self.assertEqual(s.balances[32],1)
            torch_step=next(n for n in result['steps'] if n['name']=='daily_torch')
            self.assertEqual(torch_step['target']['reward_id'],113)

    def test_large_free_rice_uses_multiple_verified_chunks_without_cap_200(self):
        with tempfile.TemporaryDirectory() as d:
            s=LocalDailyV2(Path(d),self.catalog,rice=1450)
            result=run_daily(s,parameters('daily_hunt'))
            self.assertEqual([p['count'] for name,p in s.executed if name=='hunt'],[100,100,41])
            self.assertEqual(result['summary']['free_rice_spent'],1446)
            self.assertEqual(s.balances[21],4)

    def test_custom_budget_is_a_cap_and_claimed_resources_are_not_reconsumed(self):
        with tempfile.TemporaryDirectory() as d:
            s=LocalDailyV2(Path(d),self.catalog,rice=49);s.reward_rice=100
            result=run_daily(s,parameters('daily_hunt','mail',rice_mode='budget',rice_budget=13))
            self.assertEqual(result['summary']['free_rice_spent'],12)
            self.assertEqual(len([1 for name,_ in s.executed if name=='hunt']),1)
            self.assertEqual(s.balances[21],137)

    def test_all_arena_uses_reduced_tail_and_never_persistent(self):
        with tempfile.TemporaryDirectory() as d:
            s=LocalDailyV2(Path(d),self.catalog,arena=49)
            result=run_daily(s,parameters('arena','daily',arena_tickets=40))
            self.assertEqual([p['tickets'] for name,p in s.executed if name=='arena'],[40,9])
            self.assertEqual(result['summary']['free_arena_tickets_spent'],49)
            self.assertEqual(s.balances[15],0)
            self.assertTrue((Path(d)/'arena-match-0001'/'ledger.private.json').is_file())
            self.assertTrue((Path(d)/'arena-match-0002'/'ledger.private.json').is_file())
            self.assertFalse(any('LoginUser'==row['path'].lstrip('/') for row in s.api.client.rows))

    def test_budget_arena_retains_fixed_multiplier_remainder(self):
        with tempfile.TemporaryDirectory() as d:
            s=LocalDailyV2(Path(d),self.catalog,arena=49)
            result=run_daily(s,parameters('arena',arena_mode='budget',arena_ticket_budget=49,arena_tickets=40))
            self.assertEqual([p['tickets'] for name,p in s.executed if name=='arena'],[40])
            self.assertEqual(result['summary']['free_arena_tickets_spent'],40)
            self.assertEqual(s.balances[15],9)

    def test_arena_pause_resume_preserves_done_match_and_frozen_budget(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);first=LocalDailyV2(root/'first',self.catalog,arena=49);first.stop_after='arena'
            p=parameters('arena','daily',arena_tickets=40)
            result=run_daily(first,p)
            self.assertEqual(result['summary']['status'],'paused')
            self.assertEqual(first.balances[15],9)
            self.assertFalse(any(name=='daily' for name,_ in first.executed))
            second=LocalDailyV2(root/'second',self.catalog,arena=109)
            result=run_daily(second,p,resume_from=root/'first')
            self.assertEqual([v['tickets'] for name,v in second.executed if name=='arena'],[9])
            self.assertEqual(result['summary']['free_arena_tickets_spent'],49)
            self.assertEqual(second.balances[15],100)
            self.assertEqual(result['summary']['status'],'completed')

    def test_unknown_arena_stops_before_claim_and_binds_current_child(self):
        with tempfile.TemporaryDirectory() as d:
            s=LocalDailyV2(Path(d),self.catalog,arena=49);s.fail_arena_at=2
            with self.assertRaises(DailyExecutionFailure):run_daily(s,parameters('arena','daily',arena_tickets=40))
            checkpoint=load_daily_checkpoint(d);step=checkpoint['steps'][0]
            self.assertEqual(step['status'],'uncertain')
            self.assertEqual(step['arena_state']['current']['tickets'],9)
            self.assertEqual(len(step['arena_state']['completed']),1)
            self.assertEqual(checkpoint['budget']['free_arena_tickets_spent'],40)
            self.assertFalse(any(name=='daily' for name,_ in s.executed))

    def test_readonly_arena_failure_clears_current_and_resumes_remaining(self):
        for failed_match in (1,2):
            with self.subTest(failed_match=failed_match),tempfile.TemporaryDirectory() as d:
                root=Path(d);first=LocalDailyV2(root/'first',self.catalog,arena=49)
                first.read_fail_arena_at=failed_match;p=parameters('arena','daily',arena_tickets=40)
                with self.assertRaises(DailyExecutionFailure):run_daily(first,p)
                checkpoint=load_daily_checkpoint(root/'first');step=checkpoint['steps'][0]
                self.assertIsNone(step['arena_state']['current'])
                self.assertEqual(step['status'],'failed_no_mutation' if failed_match==1 else 'partial')
                self.assertEqual(len(step['unstarted_child_resets']),1)
                self.assertFalse(first.pending)
                proof=step['unstarted_child_resets'][0]['proof']
                self.assertTrue((Path(proof['evidence'])/'ledger.private.json').is_file())
                second=LocalDailyV2(root/'second',self.catalog,arena=first.balances[15])
                result=run_daily(second,p,resume_from=root/'first')
                self.assertEqual([v['tickets'] for n,v in second.executed if n=='arena'],[40,9] if failed_match==1 else [9])
                self.assertEqual(result['summary']['free_arena_tickets_spent'],49)

    def arena_recovery(self,root,original,child,*,send_end=True):
        recovery=LocalDailyV2(root/'recovery',self.catalog,arena=original.balances[15])
        recovery.user.CopyFrom(original.user)
        if send_end:
            arena_claim_send(recovery.api,'end',source=child)
            recovery.emit('PvpBattleEnd',pb.PvpBattleEndResponse(battle_result=1,change_vp=144),pb.PvpBattleEndRequest(battle_result=1))
            arena_claim_send(recovery.api,'exit',source=child)
            recovery.emit('BattleExit',pb.BattleExitResponse(),pb.BattleExitRequest())
        recovery.emit('BattleVerifyState',pb.BattleVerifyStateResponse(state=3))
        recovery.read('PvpBattleUserInfo');recovery.read('ChargeCostInfo',element_type=[15])
        return recovery

    def test_second_arena_recovery_accounts_only_current_tail_then_claims(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);first=LocalDailyV2(root/'first',self.catalog,arena=49);first.fail_arena_at=2
            p=parameters('arena','daily',arena_tickets=40)
            with self.assertRaises(DailyExecutionFailure):run_daily(first,p)
            checkpoint=load_daily_checkpoint(root/'first');child=Path(checkpoint['steps'][0]['arena_state']['current']['evidence'])
            recovery=self.arena_recovery(root,first,child)
            resolve_daily_step(root/'first',evidence=recovery.api.client.directory,outcome='completed',result={},battle_source=child)
            checkpoint=load_daily_checkpoint(root/'first')
            self.assertEqual(checkpoint['budget']['free_arena_tickets_spent'],49)
            self.assertEqual(len(checkpoint['steps'][0]['arena_state']['completed']),2)
            second=LocalDailyV2(root/'second',self.catalog,arena=0)
            result=run_daily(second,p,resume_from=root/'first')
            self.assertEqual([n for n,_ in second.executed],['daily'])
            self.assertEqual(result['summary']['free_arena_tickets_spent'],49)

    def test_crash_after_accounting_arena_does_not_double_charge_budget(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);first=LocalDailyV2(root/'first',self.catalog,arena=49)
            def interrupted_callback(index,*args):
                if index==2:raise RuntimeError('Injected crash after accounting')
            first.api.client.arena_match_verified=interrupted_callback
            p=parameters('arena','daily',arena_tickets=40)
            with self.assertRaises(DailyExecutionFailure):run_daily(first,p)
            checkpoint=load_daily_checkpoint(root/'first');step=checkpoint['steps'][0]
            self.assertIsNone(step['arena_state']['current'])
            self.assertEqual(checkpoint['budget']['free_arena_tickets_spent'],49)
            child=Path(step['arena_state']['completed'][-1]['evidence'])
            recovery=self.arena_recovery(root,first,child,send_end=False)
            resolve_daily_step(root/'first',evidence=recovery.api.client.directory,outcome='completed',result={},battle_source=child)
            checkpoint=load_daily_checkpoint(root/'first')
            self.assertEqual(checkpoint['budget']['free_arena_tickets_spent'],49)
            self.assertEqual(len(checkpoint['steps'][0]['arena_state']['completed']),2)
            second=LocalDailyV2(root/'second',self.catalog,arena=0)
            self.assertEqual(run_daily(second,p,resume_from=root/'first')['summary']['status'],'completed')
            self.assertEqual([n for n,_ in second.executed],['daily'])

    def test_unstarted_arena_reset_preserves_completed_match_and_proof(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);first=LocalDailyV2(root/'first',self.catalog,arena=49);first.read_fail_arena_at=2
            p=parameters('arena','daily',arena_tickets=40)
            with self.assertRaises(DailyExecutionFailure):run_daily(first,p)
            checkpoint=load_daily_checkpoint(root/'first');step=checkpoint['steps'][0]
            reset=step['unstarted_child_resets'].pop();child=Path(reset['evidence'])
            step['arena_state']['current']=dict(index=2,evidence=str(child),tickets=9)
            step['status']='running';_save(checkpoint)
            reset_daily_unstarted_arena(root/'first',child)
            checkpoint=load_daily_checkpoint(root/'first');step=checkpoint['steps'][0]
            self.assertEqual(step['status'],'partial');self.assertIsNone(step['arena_state']['current'])
            self.assertEqual(checkpoint['budget']['free_arena_tickets_spent'],40)
            self.assertEqual(len(step['arena_state']['completed']),1)
            second=LocalDailyV2(root/'second',self.catalog,arena=9)
            self.assertEqual(run_daily(second,p,resume_from=root/'first')['summary']['free_arena_tickets_spent'],49)
            self.assertEqual([v['tickets'] for n,v in second.executed if n=='arena'],[9])

    def test_attempted_arena_matching_can_never_be_reset_as_unstarted(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);first=LocalDailyV2(root/'first',self.catalog,arena=49);first.fail_arena_at=2
            with self.assertRaises(DailyExecutionFailure):run_daily(first,parameters('arena',arena_tickets=40))
            checkpoint=load_daily_checkpoint(root/'first');child=checkpoint['steps'][0]['arena_state']['current']['evidence']
            with self.assertRaises(DailyPlanError):reset_daily_unstarted_arena(root/'first',child)
            self.assertEqual(load_daily_checkpoint(root/'first')['budget']['free_arena_tickets_spent'],40)

    def test_hunt_second_chunk_recovery_does_not_repeat_first_chunk(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);first=LocalDailyV2(root/'first',self.catalog,rice=1450);first.fail_hunt_at=2
            p=parameters('daily_hunt','daily')
            with self.assertRaises(DailyExecutionFailure):run_daily(first,p)
            recovery=LocalDailyV2(root/'recovery',self.catalog,rice=250)
            recovery.emit('HuntDispatchInfo',pb.HuntDispatchInfoResponse());recovery.read('ItemInfo');recovery.read('ChargeCostInfo',element_type=[21])
            resolve_daily_step(root/'first',evidence=recovery.api.client.directory,outcome='completed',result={})
            checkpoint=load_daily_checkpoint(root/'first')
            self.assertEqual(checkpoint['budget']['free_rice_spent'],1200)
            self.assertEqual(checkpoint['steps'][0]['status'],'partial')
            second=LocalDailyV2(root/'second',self.catalog,rice=250)
            result=run_daily(second,p,resume_from=root/'first')
            self.assertEqual([v['count'] for n,v in second.executed if n=='hunt'],[41])
            self.assertEqual(result['summary']['free_rice_spent'],1446)

    def test_torch_recovery_uses_its_frozen_target_and_currency(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);first=LocalDailyV2(root/'first',self.catalog,torch=37);first.fail_hunt_at=1
            p=parameters('daily_torch','daily')
            with self.assertRaises(DailyExecutionFailure):run_daily(first,p)
            recovery=LocalDailyV2(root/'recovery',self.catalog,torch=1)
            recovery.emit('HuntDispatchInfo',pb.HuntDispatchInfoResponse());recovery.read('ItemInfo');recovery.read('ChargeCostInfo',element_type=[32])
            resolve_daily_step(root/'first',evidence=recovery.api.client.directory,outcome='completed',result={})
            checkpoint=load_daily_checkpoint(root/'first')
            self.assertEqual(checkpoint['budget']['free_torch_spent'],36)
            self.assertEqual(checkpoint['steps'][0]['target']['reward_id'],113)
            second=LocalDailyV2(root/'second',self.catalog,torch=1)
            result=run_daily(second,p,resume_from=root/'first')
            self.assertEqual(result['summary']['free_torch_spent'],36)
            self.assertEqual([n for n,_ in second.executed],['daily'])

    def test_relationship_partial_stops_claims_and_resume_uses_cumulative_totals(self):
        class Relationships(LocalDailyV2):
            pause=True
            def run(self,name,params):
                if name!='daily_dating':return super().run(name,params)
                self.executed.append((name,dict(params)))
                step=next(s for s in self.daily_checkpoint['steps'] if s['name']==name)
                actual=2 if self.pause else 5
                remaining=dict(free=3 if self.pause else 0,stacked=0,purchases=0)
                step['relationship_state']=dict(remaining_budget=remaining,completed_actions=actual,actual_free_dating=actual)
                self.emit('LoginUser',pb.LoginUserResponse())
                self.emit('DatingEpisodeClear',pb.DatingEpisodeClearResponse())
                return dict(actual_free_dating=actual,summary=dict(stopped=self.pause,remaining_budget=remaining))
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);first=Relationships(root/'first',self.catalog);p=parameters('daily_dating','daily',dating_buy_deco=True)
            result=run_daily(first,p)
            self.assertEqual(result['summary']['status'],'paused')
            self.assertEqual(result['summary']['actual_free_dating'],2)
            self.assertEqual([n for n,_ in first.executed],['daily_dating'])
            second=Relationships(root/'second',self.catalog);second.pause=False
            result=run_daily(second,p,resume_from=root/'first')
            self.assertEqual(result['summary']['actual_free_dating'],5)
            self.assertEqual(second.executed[0],('daily_dating',dict(buy_deco=True,budget_remaining=dict(free=3,stacked=0,purchases=0))))
            self.assertEqual([n for n,_ in second.executed],['daily_dating','relationship_claim','daily'])

    def test_login_snapshot_is_not_counted_as_mutating_daily_action(self):
        class SnapshotFailure(LocalDailyV2):
            def run(self,name,params):
                self.emit('LoginUser',pb.LoginUserResponse())
                raise RuntimeError('Injected relationship snapshot read failure')
        with tempfile.TemporaryDirectory() as d:
            first=SnapshotFailure(Path(d),self.catalog)
            with self.assertRaises(DailyExecutionFailure):run_daily(first,parameters('daily_dating','daily'))
            checkpoint=load_daily_checkpoint(d)
            self.assertEqual(checkpoint['steps'][0]['status'],'failed_no_mutation')
            self.assertEqual(checkpoint['steps'][0]['mutation_count'],0)
            self.assertFalse(first.pending)

    def test_budget_tampering_is_rejected_before_any_new_query(self):
        with tempfile.TemporaryDirectory() as d:
            s=LocalDailyV2(Path(d),self.catalog);p=parameters('daily_hunt')
            run_daily(s,p);checkpoint=load_daily_checkpoint(d)
            checkpoint['budget']['free_rice_limit']+=1
            with self.assertRaises(DailyPlanError):validate_daily_resume(checkpoint,p,account='test-a',data_version='v1')


if __name__=='__main__':unittest.main()
