"""Offline end-to-end event daily budgets, progression and single-send adapters."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from test_daily_resources_v2 import LocalDailyV2, parameters
import protos_pb2 as pb
from assistant_daily import (run_daily,build_daily_plan,load_daily_checkpoint,validate_daily_resume,
                            resolve_daily_step,DailyExecutionFailure,DailyPlanError,_digest)
from assistant_daily_events import choose_stage,validate_event_state,resolve_event_step,verify_sweep_recovery
from assistant_event_combat import CombatAdapter
from assistant_events import EventAdapter
from assistant_service import settings,AssistantService,normalize
from assistant_event_recovery import reconcile_received
from assistant_recovery import recovery_descriptor
from captured_api import CapturedAPI
from event_combat import CombatPlan,CombatJournal,EVENT_MODE
from battle_engine.native_pve import encoded
from game_catalog import NameCatalog
from game_workflows import WorkflowFailure,WorkflowPrecondition,BattleTeamPrecondition
from daily_resources import REWARDS,normalize_daily_parameters
from webui import READ_ONLY


class LocalEvents(LocalDailyV2):
    """Synthetic transport; all real adapter calls remain local."""
    def __init__(self,directory,catalog,**kw):
        super().__init__(directory,catalog,**kw)
        self.balances[30]=5;self.stack=50;self.now=1794834111176
        self.schedules=pb.EventScheduleInfoResponse(event_schedule_info=[dict(id=uid,event_id=group,
            event_type=pb.EVENT_BATTLE,is_active=True,start_date=1,end_date=self.now+9999999)
            for uid,group in ((901,1),(902,2))])
        self.hubs=pb.EventHubInfoResponse(event_hub_info=[dict(uid=81,hub_id=1,start_time=1,
            play_end_time=self.now+9999999,end_time=self.now+9999999,setting_info=[
            dict(slot=1,event_uid=[901]),dict(slot=2,event_uid=[902])])])
        self.stage_progress={};self.wins=True;self.actions=0;self.fail_after=None;self.fail_unknown=False
        self.read_fail_at=None;self.no_stars=False;self.mini_states={};self.items={};self.mini_schedules={}
        self.reward_tokens=0;self.events_claims=0;self.disable_host=False
        self.api.client.event_refresh_wallet=self.wallet

    def wallet(self,phase):
        value=pb.UserDBInfo(event_ap_free=self.balances[30],event_ap_stack=self.stack)
        self.emit('LoginUser',pb.LoginUserResponse(user_info=value),pb.LoginUserRequest())
        return value

    def read(self,name,**params):
        if name=='EventScheduleInfo':value=deepcopy(self.schedules)
        elif name=='EventHubInfo':value=deepcopy(self.hubs)
        elif name=='PackEventBattleInfo':value=pb.PackEventBattleInfoResponse(info=[v for (uid,_,_),v in self.stage_progress.items() if uid in params['event_uid']])
        elif name=='ItemInfo':value=pb.ItemInfoResponse(item_info=[dict(type=k,item_id=i,item_count=n,item_unique_id=i) for (k,i),n in self.items.items()])
        elif name=='MiniGameRouletteInfo':value=pb.MiniGameRouletteInfoResponse(roulette_info=[self.mini_states[uid] for uid in params['event_schedule_id'] if uid in self.mini_states])
        elif name=='MiniPuzzleInfo':value=pb.MiniPuzzleInfoResponse(mini_puzzle_info=[self.mini_states[uid] for uid in params['event_schedule_id'] if uid in self.mini_states])
        elif name=='MiniGameBingoInfo':value=pb.MiniGameBingoInfoResponse(mini_game_bingo_info=[self.mini_states[uid] for uid in params['event_schedule_id'] if uid in self.mini_states])
        elif name=='BattleVerifyState':value=pb.BattleVerifyStateResponse(state=3)
        else:return super().read(name,**params)
        self.emit(name,value,getattr(pb,name+'Request')(**params));return value

    def verified(self,name,value,checks=None):self.pending=False;self.completed.append(name);return value
    def export(self,value):return AssistantService.export(self,value)
    def api_call(self,name,request=None,**kw):
        if request is not None:kw={f.name:list(v) if f.is_repeated else v for f,v in request.ListFields() if f.name!='seq'}
        return self.read(name,**kw)

    def mutation(self,name,**params):
        self.pending=True
        if name=='QuickBattle':
            self.balances[30]-=params['battle_count']
            row=self.tables.get('PackEventBattleTable',(params['stage_magic_group_id'],params['stage_magic_id']))
            gains=[]
            for kind,ident,n in zip(row.repeatRewardType,row.repeatRewardid,row.repeatRewardCount):
                self.items[(kind,ident)]=self.items.get((kind,ident),0)+n*params['battle_count']
                gains.append(dict(type=kind,item_id=ident,item_count=n*params['battle_count']))
            response=pb.QuickBattleResponse(reward_bundle=dict(item_info=gains))
        else:
            uid=params['event_schedule_id'];state=self.mini_states[uid];schedule=self.mini_schedules[uid]
            if name=='MiniGameRouletteDraw':
                state.try_count+=params['draw_count']
                if params['draw_type']==0:state.free_ap_count-=1
                response=pb.MiniGameRouletteDrawResponse(roulette_info=state)
            elif name in ('MiniPuzzleOpen','MiniPuzzleAllOpen'):
                opened=[params['puzzle_reward_id']] if name=='MiniPuzzleOpen' else [v for v in state.puzzle if v not in state.puzzle_open]
                state.puzzle_open.extend(opened)
                response=getattr(pb,name+'Response')(mini_puzzle_info=state)
            elif name=='MiniPuzzleRenew':
                state.clear_count+=1;state.puzzle_open[:]=[]
                row=self.tables.rows('MiniGamePuzzleEventTable')[schedule.event_id]
                state.puzzle[:]=[r.id for r in self.tables.rows('PuzzleRewardGroupTable').values() if r.groupId==row.puzzleRewardGroupId and r.clearCount==state.clear_count]
                response=pb.MiniPuzzleRenewResponse(mini_puzzle_info=state)
            elif name=='MiniGameBingoPlay':
                opened=[i for i in range(len(state.bingo_board)) if i not in state.open_bingo_board_index][:params['play_count']]
                state.open_bingo_board_index.extend(opened)
                response=pb.MiniGameBingoPlayResponse(mini_game_bingo_info=state,open_bingo_index=opened)
            else:raise AssertionError(name)
            for item in params.get('consume_item',[]):self.items[(item.type,item.item_id)]-=item.item_count
        self.actions+=1
        self.emit(name,response,getattr(pb,name+'Request')(**params),confirmed=not(self.fail_unknown and self.actions==self.fail_after))
        if self.actions==self.fail_after:raise WorkflowFailure('Injected postcheck failure',reconciliation_required=True)
        if self.stop_after=='event_mini':self.should_stop=True
        return response

    def run(self,name,params):
        if name in ('event_sweep','event_mini'):
            self.executed.append((name,dict(params)))
            if self.actions+1==self.read_fail_at:raise RuntimeError('Injected read-only failure')
            return CombatAdapter(self).run(name,params) if name=='event_sweep' else EventAdapter(self).mini(params)
        if name=='event_battle':
            self.executed.append((name,dict(params)))
            if self.actions+1==self.read_fail_at:raise RuntimeError('Injected read-only failure')
            uid=params['uid'];group=next(r.event_id for r in self.schedules.event_schedule_info if r.id==uid)
            row=self.tables.get('PackEventBattleTable',(group,params['id']));plan=CombatPlan(EVENT_MODE,row.battleDeckId,10001,uid,group,row.id)
            before=self.read('PackEventBattleInfo',event_uid=[uid]);wallet=dict(free=self.balances[30],stack=self.stack)
            d=self.api.client.directory;raw=b'{}';(d/'native-input.private.json').write_bytes(raw)
            (d/'combat-context.private.json').write_text(json.dumps(dict(plan=plan.__dict__,before=encoded(before),wallet=wallet,input_sha256=hashlib.sha256(raw).hexdigest())),encoding='utf-8')
            journal=CombatJournal(self.api.client,plan)
            self.pending=True
            for phase,route,request,response in [
                ('enter','BattleEnter',pb.BattleEnterRequest(**plan.enter_parameters()),pb.BattleEnterResponse()),
                ('turn-1','BattleStart',pb.BattleStartRequest(),pb.BattleStartResponse())]:
                journal.claim(phase,request);self.emit(route,response,request);journal.receive(phase,response)
            if self.wins:
                deck=self.tables.pack_row('BattleDeckTable',row.battleDeckId,pack_id='common')
                self.stage_progress[(uid,group,row.id)]=pb.PackEventBattleDBInfo(event_uid=uid,group_id=group,id=row.id,battle_challenge_index=[] if self.no_stars else range(len(deck.bonusRewardId)))
                self.balances[30]-=row.eventApCount
            ended=pb.BattleEndResponse(battle_result=1 if self.wins else 2,pack_event_battle_info=self.stage_progress.get((uid,group,row.id)))
            journal.claim('end',pb.BattleEndRequest(battle_result=ended.battle_result));self.emit('BattleEnd',ended,pb.BattleEndRequest(battle_result=ended.battle_result));journal.receive('end',ended)
            journal.claim('exit',pb.BattleExitRequest());self.emit('BattleExit',pb.BattleExitResponse(),pb.BattleExitRequest());journal.receive('exit',pb.BattleExitResponse())
            self.actions+=1
            if self.actions==self.fail_after:raise WorkflowFailure('Injected battle postcheck failure',reconciliation_required=True)
            self.pending=False
            value=dict(response=dict(battle_result=ended.battle_result),postcheck=dict(verified=True,checks=dict(progress=True),resource_changes=[dict(type=30,delta=-row.eventApCount if self.wins else 0)]))
            if name==self.stop_after:self.should_stop=True
            return value
        return super().run(name,params)

    def claim_ready_missions(self,name):
        self.events_claims+=1
        if self.reward_tokens:
            key=next(iter(self.items));self.items[key]+=self.reward_tokens;self.reward_tokens=0
        return super().claim_ready_missions(name)

    def fill_stages(self,normal=15,hard=15):
        for uid,group,limit in ((901,1,normal),(902,2,hard)):
            for i in range(1,limit+1):
                row=self.tables.get('PackEventBattleTable',(group,i));deck=self.tables.pack_row('BattleDeckTable',row.battleDeckId,pack_id='common')
                self.stage_progress[(uid,group,i)]=pb.PackEventBattleDBInfo(event_uid=uid,group_id=group,id=i,battle_challenge_index=range(len(deck.bonusRewardId)))

    def add_mini(self,kind=19,ident=8,uid=903,tokens=0,free=0):
        schedule=self.schedules.event_schedule_info.add(id=uid,event_type=kind,event_id=ident,start_date=1,end_date=self.now+999999,is_active=True)
        self.mini_schedules[uid]=schedule
        table={19:'MiniGameRouletteTable',17:'MiniGamePuzzleEventTable',13:'MiniGameBingoTable'}[kind]
        row=self.tables.rows(table)[ident];self.items[(row.itemType,row.itemId)]=tokens
        if kind==19:self.mini_states[uid]=pb.MiniGameRouletteDBInfo(event_schedule_id=uid,free_ap_count=free)
        elif kind==17:self.mini_states[uid]=pb.MiniPuzzleDBInfo(event_schedule_id=uid,puzzle=[1,2,3])
        else:self.mini_states[uid]=pb.MiniGameBingoDBInfo(event_schedule_id=uid,bingo_board=[1,2,3,4])
        return row


class DailyEventsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.catalog=NameCatalog()

    def test_thirty_first_clears_take_six_shared_five_ap_days_then_sweep(self):
        with tempfile.TemporaryDirectory() as d:
            saved={};played=[]
            for day in range(7):
                s=LocalEvents(Path(d)/str(day),self.catalog);s.stage_progress=saved
                result=run_daily(s,parameters('daily_event_battle'))
                self.assertEqual(result['summary']['free_event_ap_spent'],5)
                self.assertEqual(s.stack,50);self.assertEqual(s.balances[30],0)
                played.extend(p for name,p in s.executed if name=='event_battle')
                self.assertEqual(len(saved),min(30,(day+1)*5))
                if day==6:self.assertEqual([(name,p['uid'],p['id'],p['count']) for name,p in s.executed],[('event_sweep',902,15,5)])
            self.assertEqual([(p['uid'],p['id']) for p in played],[(uid,i) for uid in (901,902) for i in range(1,16)])

    def test_partial_day_crosses_normal_and_hard_without_new_pool(self):
        with tempfile.TemporaryDirectory() as d:
            s=LocalEvents(Path(d),self.catalog);s.fill_stages(normal=13,hard=0)
            run_daily(s,parameters('daily_event_battle'))
            self.assertEqual([(p['uid'],p['id']) for _,p in s.executed],[(901,14),(901,15),(902,1),(902,2),(902,3)])

    def test_loss_stops_without_spending_or_blocking_final_claims(self):
        with tempfile.TemporaryDirectory() as d:
            s=LocalEvents(Path(d),self.catalog);s.wins=False
            result=run_daily(s,parameters('daily_event_battle','daily'))
            self.assertEqual(s.actions,1);self.assertEqual(s.balances[30],5)
            self.assertEqual(result['summary']['free_event_ap_spent'],0)
            self.assertTrue(result['steps'][0]['result']['stopped_on_defeat'])
            self.assertEqual(s.executed[-1][0],'daily')

    def test_loss_on_challenge_15_falls_back_to_sweeping_challenge_10(self):
        with tempfile.TemporaryDirectory() as d:
            s=LocalEvents(Path(d),self.catalog);s.fill_stages(normal=15,hard=14);s.wins=False
            result=run_daily(s,parameters('daily_event_battle','daily'))
            self.assertEqual(s.executed,[('event_battle',dict(uid=902,id=15)),('event_sweep',dict(uid=902,id=10,count=5)),('daily',{})])
            self.assertEqual(result['summary']['free_event_ap_spent'],5)
            self.assertEqual(s.balances[30],0);self.assertEqual(s.stack,50)
            step=result['steps'][0]['result']
            self.assertEqual(step['fallback_sweep']['uid'],902);self.assertEqual(step['fallback_sweep']['id'],10)
            self.assertNotIn('stopped_on_defeat',step)

    def test_loss_skips_unsweepable_10_and_falls_back_to_5(self):
        with tempfile.TemporaryDirectory() as d:
            s=LocalEvents(Path(d),self.catalog);s.fill_stages(normal=15,hard=14);s.wins=False
            s.stage_progress[(902,2,10)].battle_challenge_index[:]=[0]
            result=run_daily(s,parameters('daily_event_battle'))
            self.assertEqual(s.executed,[('event_battle',dict(uid=902,id=15)),('event_sweep',dict(uid=902,id=5,count=5))])
            self.assertEqual(result['summary']['free_event_ap_spent'],5)

    def test_loss_on_challenge_falls_back_to_normal_15_when_no_challenge_sweepable(self):
        with tempfile.TemporaryDirectory() as d:
            s=LocalEvents(Path(d),self.catalog);s.fill_stages(normal=15,hard=4);s.wins=False
            result=run_daily(s,parameters('daily_event_battle'))
            self.assertEqual(s.executed,[('event_battle',dict(uid=902,id=5)),('event_sweep',dict(uid=901,id=15,count=5))])
            self.assertEqual(result['summary']['free_event_ap_spent'],5)

    def test_loss_with_large_free_pool_sweeps_fallback_in_chunks_without_retrying_defeated(self):
        with tempfile.TemporaryDirectory() as d:
            s=LocalEvents(Path(d),self.catalog);s.fill_stages(normal=15,hard=14);s.wins=False;s.balances[30]=205
            result=run_daily(s,parameters('daily_event_battle'))
            self.assertEqual(s.executed,[
                ('event_battle',dict(uid=902,id=15)),
                ('event_sweep',dict(uid=902,id=10,count=100)),
                ('event_sweep',dict(uid=902,id=10,count=100)),
                ('event_sweep',dict(uid=902,id=10,count=5)),
            ])
            self.assertEqual(result['summary']['free_event_ap_spent'],205)

    def test_sweep_needs_all_challenges_and_uses_highest_eligible_checkpoint(self):
        with tempfile.TemporaryDirectory() as d:
            s=LocalEvents(Path(d),self.catalog);s.fill_stages();s.stage_progress[(902,2,15)].battle_challenge_index[:]=[0]
            run_daily(s,parameters('daily_event_battle'))
            self.assertEqual(s.executed,[('event_sweep',dict(uid=902,id=10,count=5))])

    def test_large_free_pool_sweeps_in_client_chunks_of_100(self):
        with tempfile.TemporaryDirectory() as d:
            s=LocalEvents(Path(d),self.catalog);s.fill_stages();s.balances[30]=205
            result=run_daily(s,parameters('daily_event_battle'))
            self.assertEqual([p['count'] for _,p in s.executed],[100,100,5]);self.assertEqual(result['summary']['free_event_ap_spent'],205)

    def test_zero_free_ap_never_uses_stacked_ap(self):
        with tempfile.TemporaryDirectory() as d:
            s=LocalEvents(Path(d),self.catalog);s.balances[30]=0
            result=run_daily(s,parameters('daily_event_battle'))
            self.assertFalse(s.executed);self.assertEqual(result['steps'][0]['status'],'skipped');self.assertEqual(s.stack,50)

    def test_expired_inactive_and_unlinked_schedules_never_enter(self):
        for condition in ('expired','inactive','unlinked'):
            with self.subTest(condition=condition),tempfile.TemporaryDirectory() as d:
                s=LocalEvents(Path(d),self.catalog)
                for r in s.schedules.event_schedule_info:
                    if condition=='expired':r.end_date=s.now-1
                    if condition=='inactive':r.is_active=False
                if condition=='unlinked':s.hubs.ClearField('event_hub_info')
                run_daily(s,parameters('daily_event_battle'));self.assertFalse(s.executed)

    def test_pause_resume_uses_remaining_budget_and_independent_child_directories(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);s=LocalEvents(root/'first',self.catalog);s.stop_after='event_battle'
            result=run_daily(s,parameters('daily_event_battle'))
            self.assertEqual(result['summary']['free_event_ap_spent'],1)
            cp=load_daily_checkpoint(root/'first');validate_daily_resume(cp,cp['parameters'],account='test-a',data_version='v1')
            t=LocalEvents(root/'second',self.catalog);t.stage_progress=s.stage_progress;t.balances[30]=4
            result=run_daily(t,cp['parameters'],resume_from=root/'first')
            self.assertEqual([p['id'] for _,p in t.executed],[2,3,4,5]);self.assertEqual(result['summary']['free_event_ap_spent'],5)
            self.assertTrue((root/'second'/'event-battle-0002').is_dir())

    def test_read_failure_after_one_success_is_partial_and_does_not_repeat_first_stage(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);s=LocalEvents(root/'first',self.catalog);s.read_fail_at=2
            with self.assertRaises(DailyExecutionFailure) as error:run_daily(s,parameters('daily_event_battle'))
            self.assertFalse(error.exception.reconciliation_required)
            cp=load_daily_checkpoint(root/'first');self.assertEqual(cp['steps'][0]['status'],'partial')
            t=LocalEvents(root/'second',self.catalog);t.stage_progress=s.stage_progress;t.balances[30]=4
            run_daily(t,cp['parameters'],resume_from=root/'first')
            self.assertEqual([p['id'] for _,p in t.executed],[2,3,4,5])

    def test_invalid_team_keeps_zero_send_child_proof_and_can_resume_after_correction(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);s=LocalEvents(root/'first',self.catalog)
            with patch.object(s,'run',side_effect=BattleTeamPrecondition('temporary')):
                with self.assertRaises(DailyExecutionFailure):
                    run_daily(s,parameters('daily_event_battle'))
            cp=load_daily_checkpoint(root/'first');step=cp['steps'][0]
            self.assertEqual(step['status'],'failed_no_mutation')
            self.assertIn('剧情／试用临时角色',step['reason'])
            self.assertIsNone(step['event_state']['current'])
            self.assertEqual(step['event_state']['completed'],[])
            self.assertEqual(len(step['unstarted_child_resets']),1)
            self.assertEqual(cp['budget']['free_event_ap_spent'],0)
            self.assertFalse(s.pending)
            validate_daily_resume(cp,cp['parameters'],account='test-a',data_version='v1')
            t=LocalEvents(root/'second',self.catalog)
            result=run_daily(t,cp['parameters'],resume_from=root/'first')
            self.assertEqual([p['id'] for _,p in t.executed],[1,2,3,4,5])
            self.assertEqual(result['summary']['free_event_ap_spent'],5)
            self.assertTrue((root/'second'/'event-battle-0002').is_dir())

    def test_unknown_battle_stops_all_following_steps_and_cannot_restart(self):
        with tempfile.TemporaryDirectory() as d:
            s=LocalEvents(Path(d),self.catalog);s.fail_after=1
            with self.assertRaises(DailyExecutionFailure):run_daily(s,parameters('daily_event_battle','daily'))
            cp=load_daily_checkpoint(d);self.assertEqual(cp['steps'][0]['status'],'uncertain')
            with self.assertRaises(DailyPlanError):validate_daily_resume(cp,cp['parameters'],account='test-a',data_version='v1')
            self.assertEqual([name for name,_ in s.executed],['event_battle'])

    def test_minigames_precede_every_claim_and_final_missions_follow(self):
        plan=build_daily_plan(parameters('daily_event_mini','daily_event_battle','daily','passes'))
        names=[r['name'] for r in plan['steps']]
        self.assertEqual(names,['daily_event_battle','daily_event_mini','events','daily_event_rewards','daily','passes'])
        self.assertEqual(plan['schema'],3)
        all_claims=build_daily_plan(parameters('home','daily_event_mini',*REWARDS))
        all_names=[s['name']for s in all_claims['steps']]
        for step in all_claims['steps']:
            if step['name']in REWARDS:
                self.assertGreater(all_names.index(step['name']),all_names.index('daily_event_mini'))
                self.assertIn('daily_event_mini',step['after'])

    def test_roulette_spends_existing_tokens_and_keeps_new_claim_tokens_for_next_plan(self):
        with tempfile.TemporaryDirectory() as d:
            s=LocalEvents(Path(d),self.catalog);row=s.add_mini(tokens=2,free=1);s.reward_tokens=row.itemCount*3
            result=run_daily(s,parameters('daily_event_mini'))
            self.assertEqual(s.mini_states[903].try_count,1+2//row.itemCount)
            self.assertEqual(s.items[(row.itemType,row.itemId)],2%row.itemCount+row.itemCount*3)
            self.assertEqual([name for name,_ in s.executed][0],'event_mini');self.assertEqual(s.events_claims,2)
            self.assertEqual(result['summary']['uncertain'],0)

    def test_no_initial_mini_tokens_does_not_claim_early_or_reopen_after_final_claim(self):
        with tempfile.TemporaryDirectory() as d:
            s=LocalEvents(Path(d),self.catalog);row=s.add_mini(tokens=0,free=0);s.reward_tokens=row.itemCount*3
            result=run_daily(s,parameters('daily_event_mini'))
            self.assertEqual(s.mini_states[903].try_count,0)
            self.assertEqual(s.items[(row.itemType,row.itemId)],row.itemCount*3)
            self.assertFalse(any(name=='event_mini'for name,_ in s.executed))
            self.assertEqual(result['steps'][0]['name'],'daily_event_mini')
            self.assertEqual(result['steps'][0]['status'],'skipped')

    def test_tactics_bingo_is_reported_as_unimplemented_without_unknown_payment(self):
        with tempfile.TemporaryDirectory() as d:
            s=LocalEvents(Path(d),self.catalog)
            s.schedules.event_schedule_info.add(id=1776,event_type=pb.EVENT_TACTICS_BINGO,event_id=10,
                start_date=1,end_date=s.now+999999,is_active=True)
            result=run_daily(s,parameters('daily_event_mini'))
            step=result['steps'][0]
            self.assertIn('塔罗战术宾果',step['result']['reason'])
            self.assertEqual(step['result']['unsupported'][0]['uid'],1776)
            self.assertFalse(any(name=='event_mini' for name,_ in s.executed))
            self.assertFalse(step['event_state']['bindings'])

    def test_old_schema2_partial_minigame_resumes_its_recorded_graph_without_replaying_claims(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);p=parameters('daily_event_mini','daily');original=build_daily_plan
            s=LocalEvents(root/'first',self.catalog);row=s.add_mini(tokens=2,free=1)
            s.reward_tokens=row.itemCount*3;s.stop_after='event_mini'
            with patch('assistant_daily.build_daily_plan',side_effect=lambda p,**kw:original(p,schema=2,**kw)):
                run_daily(s,p)
            old=load_daily_checkpoint(root/'first')
            original_checkpoint_bytes=(root/'first'/'daily-checkpoint.private.json').read_bytes()
            self.assertEqual(old['schema'],2)
            self.assertEqual([r['name']for r in old['steps']],['events','daily_event_mini','daily_event_rewards','daily'])
            self.assertEqual(s.events_claims,1)
            validated=validate_daily_resume(old,p,account='test-a',data_version='v1')
            self.assertEqual(validated['graph_hash'],old['graph_hash'])
            t=LocalEvents(root/'next',self.catalog);t.add_mini(tokens=0)
            t.mini_states=deepcopy(s.mini_states);t.items=deepcopy(s.items)
            run_daily(t,p,resume_from=root/'first')
            latest=load_daily_checkpoint(root/'first')
            self.assertEqual(latest['schema'],2);self.assertEqual(latest['graph_hash'],old['graph_hash'])
            self.assertEqual((root/'first'/'daily-checkpoint.private.json').read_bytes(),original_checkpoint_bytes)
            self.assertEqual(t.events_claims,2) # final activity reward pass + daily
            self.assertEqual([name for name,_ in t.executed if name=='events'],['events'])
            self.assertTrue(all(v['mini_action']!='free'for name,v in t.executed if name=='event_mini'))
            self.assertEqual(t.mini_states[903].try_count,1+(2+row.itemCount*3)//row.itemCount)

    def test_old_schema2_unknown_sent_mini_receipt_cannot_resume_or_send_again(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);p=parameters('daily_event_mini');original=build_daily_plan
            s=LocalEvents(root/'first',self.catalog);s.add_mini(tokens=1,free=1)
            s.fail_after=1;s.fail_unknown=True
            with patch('assistant_daily.build_daily_plan',side_effect=lambda p,**kw:original(p,schema=2,**kw)):
                with self.assertRaises(DailyExecutionFailure):run_daily(s,p)
            saved=load_daily_checkpoint(root/'first');self.assertEqual(saved['schema'],2)
            self.assertEqual(next(v for v in saved['steps']if v['name']=='daily_event_mini')['status'],'uncertain')
            t=LocalEvents(root/'next',self.catalog)
            with self.assertRaisesRegex(DailyPlanError,'结果不明'):
                run_daily(t,p,resume_from=root/'first')
            self.assertEqual(t.executed,[]);self.assertEqual(t.api.client.rows,[])

    def test_old_schema2_graph_is_not_silently_rewritten_but_saved_selection_can_start_new_plan(self):
        p=parameters('mail','daily_event_mini','daily')
        old=build_daily_plan(p,account='test-a',data_version='v1',schema=2)
        current=build_daily_plan(normalize_daily_parameters(old['parameters']),account='test-a',data_version='v1')
        self.assertEqual(current['schema'],3)
        self.assertEqual(set(current['parameters']['steps']),set(old['parameters']['steps']))
        self.assertLess([s['name']for s in current['steps']].index('daily_event_mini'),[s['name']for s in current['steps']].index('mail'))
        changed=deepcopy(old);changed['steps']=deepcopy(current['steps']);changed['graph_hash']=current['graph_hash']
        with self.assertRaisesRegex(DailyPlanError,'步骤或依赖'):
            validate_daily_resume(changed,p,account='test-a',data_version='v1')

    def test_puzzle_insufficient_for_all_open_uses_exact_single_cell(self):
        with tempfile.TemporaryDirectory() as d:
            s=LocalEvents(Path(d),self.catalog);row=s.add_mini(kind=17,ident=1,tokens=1)
            s.items[(row.itemType,row.itemId)]=row.itemCount
            run_daily(s,parameters('daily_event_mini'))
            requests=[r for r in s.api.client.rows if r['path'].startswith('/MiniPuzzle')]
            self.assertTrue(any(r['path']=='/MiniPuzzleOpen' for r in requests));self.assertFalse(any(r['path']=='/MiniPuzzleAllOpen' for r in requests))

    def test_settings_upgrade_once_and_explicit_uncheck_survives(self):
        old=dict(routine_steps=[],daily=parameters('daily'))
        upgraded=settings(old);self.assertIn('daily_event_battle',upgraded['daily']['steps']);self.assertEqual(upgraded['daily_events_version'],1)
        upgraded['daily']['steps']=['daily'];again=settings(upgraded)
        self.assertEqual(again['daily']['steps'],['daily'])

    def test_sweep_request_requires_event_mode_current_ids_and_client_batch_limit(self):
        api=CapturedAPI(NS())
        for field,value in [('battle_mode',1),('battle_count',0),('battle_count',101),('battle_index',0)]:
            params=dict(battle_mode=17,battle_index=61112015,stage_magic_group_id=2,stage_magic_id=15,battle_count=5);params[field]=value
            with self.assertRaises(ValueError):api.build('QuickBattle',**params)
        self.assertEqual(normalize('event_sweep',dict(uid=1,id=5,count=5)),dict(uid=1,id=5,count=5))

    def test_puzzle_all_open_and_renew_spends_across_boards(self):
        with tempfile.TemporaryDirectory() as d:
            s=LocalEvents(Path(d),self.catalog);row=s.add_mini(kind=17,ident=1,tokens=50)
            s.mini_states[903].clear_count=1;s.mini_states[903].puzzle[:]=list(range(1,26))
            run_daily(s,parameters('daily_event_mini'))
            self.assertEqual([p['mini_action'] for name,p in s.executed if name=='event_mini'],['paid','renew','paid'])
            self.assertEqual(s.mini_states[903].clear_count,2);self.assertEqual(len(s.mini_states[903].puzzle_open),25)
            self.assertEqual(s.items[(row.itemType,row.itemId)],0)

    def test_bingo_spends_only_whole_token_cost(self):
        with tempfile.TemporaryDirectory() as d:
            s=LocalEvents(Path(d),self.catalog);row=s.add_mini(kind=13,ident=1,tokens=35)
            run_daily(s,parameters('daily_event_mini'))
            self.assertEqual(len(s.mini_states[903].open_bingo_board_index),3)
            self.assertEqual(s.items[(row.itemType,row.itemId)],5)

    def test_missing_minigame_state_is_blocked_and_not_assumed_finished(self):
        with tempfile.TemporaryDirectory() as d:
            s=LocalEvents(Path(d),self.catalog);s.add_mini(tokens=4);s.mini_states.clear()
            with self.assertRaises(DailyExecutionFailure):run_daily(s,parameters('daily_event_mini'))
            self.assertEqual(s.actions,0)

    def test_minigame_budget_survives_pause_without_reusing_free_draw(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);s=LocalEvents(root/'first',self.catalog);s.add_mini(tokens=3,free=1);s.stop_after='event_mini'
            result=run_daily(s,parameters('daily_event_mini'));self.assertEqual(result['summary']['partial'],1)
            cp=load_daily_checkpoint(root/'first');validate_daily_resume(cp,cp['parameters'],account='test-a',data_version='v1')
            t=LocalEvents(root/'next',self.catalog);t.add_mini(tokens=3);t.mini_states=deepcopy(s.mini_states);t.items=deepcopy(s.items)
            run_daily(t,cp['parameters'],resume_from=root/'first')
            self.assertTrue(all(p['mini_action']!='free' for name,p in t.executed if name=='event_mini'))
            self.assertEqual(t.mini_states[903].try_count,4)

    def test_battle_postcheck_recovery_counts_once_and_continues_next_stage(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);s=LocalEvents(root/'first',self.catalog);s.fail_after=1
            with self.assertRaises(DailyExecutionFailure):run_daily(s,parameters('daily_event_battle'))
            cp=load_daily_checkpoint(root/'first');current=cp['steps'][0]['event_state']['current']
            t=LocalEvents(root/'check',self.catalog);t.stage_progress=s.stage_progress;t.balances[30]=4
            t.emit('BattleVerifyState',pb.BattleVerifyStateResponse(state=3),pb.BattleVerifyStateRequest())
            t.read('PackEventBattleInfo',event_uid=[901]);t.wallet('check')
            resolve_daily_step(root/'first',evidence=root/'check',outcome='completed',result=dict(resolved=True),battle_source=current['evidence'])
            cp=load_daily_checkpoint(root/'first');self.assertEqual(cp['budget']['free_event_ap_spent'],1)
            validate_daily_resume(cp,cp['parameters'],account='test-a',data_version='v1')
            v=LocalEvents(root/'next',self.catalog);v.stage_progress=s.stage_progress;v.balances[30]=4
            result=run_daily(v,cp['parameters'],resume_from=root/'first')
            self.assertEqual([p['id'] for _,p in v.executed],[2,3,4,5]);self.assertEqual(result['summary']['free_event_ap_spent'],5)

    def test_received_sweep_recovers_without_resending_and_unknown_sweep_stays_locked(self):
        from assistant_daily_events import reconcile_sweep
        for unknown in (False,True):
            with self.subTest(unknown=unknown),tempfile.TemporaryDirectory() as d:
                root=Path(d);s=LocalEvents(root/'first',self.catalog);s.fill_stages();s.fail_after=1;s.fail_unknown=unknown
                with self.assertRaises(DailyExecutionFailure):run_daily(s,parameters('daily_event_battle'))
                cp=load_daily_checkpoint(root/'first');current=cp['steps'][0]['event_state']['current']
                case=dict(name='daily_run',daily_step='daily_event_battle',daily_action='event_sweep',daily_evidence=str(root/'first'),evidence=current['evidence'])
                self.assertEqual(recovery_descriptor(case,READ_ONLY)['action'],'events_check')
                t=LocalEvents(root/'check',self.catalog);t.fill_stages();t.balances[30]=0;t.items=deepcopy(s.items)
                t.api.call=t.api_call
                if unknown:
                    with self.assertRaises(DailyPlanError):reconcile_sweep(t.api,case,self.catalog)
                    self.assertFalse(t.api.client.rows);continue
                result=reconcile_received(t.api,case,self.catalog,READ_ONLY)
                self.assertTrue(result['resolved']);self.assertFalse(t.executed)
                resolve_daily_step(root/'first',evidence=root/'check',outcome='completed',result=result,battle_source=current['evidence'])
                cp=load_daily_checkpoint(root/'first');self.assertEqual(cp['budget']['free_event_ap_spent'],5)
                validate_daily_resume(cp,cp['parameters'],account='test-a',data_version='v1')

    def test_received_minigame_recheck_restores_budget_without_redrawing(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);s=LocalEvents(root/'first',self.catalog);s.add_mini(tokens=3,free=1);s.fail_after=1
            with self.assertRaises(DailyExecutionFailure):run_daily(s,parameters('daily_event_mini'))
            cp=load_daily_checkpoint(root/'first');step=next(r for r in cp['steps'] if r['name']=='daily_event_mini');current=step['event_state']['current']
            case=dict(name='daily_run',daily_step='daily_event_mini',daily_action='event_mini',daily_evidence=str(root/'first'),evidence=current['evidence'])
            t=LocalEvents(root/'check',self.catalog);t.add_mini(tokens=3);t.mini_states=deepcopy(s.mini_states);t.items=deepcopy(s.items)
            t.api.call=t.api_call
            result=reconcile_received(t.api,case,self.catalog,READ_ONLY);self.assertTrue(result['resolved']);self.assertFalse(t.executed)
            resolve_daily_step(root/'first',evidence=root/'check',outcome='completed',result=result,battle_source=current['evidence'])
            cp=load_daily_checkpoint(root/'first');validate_daily_resume(cp,cp['parameters'],account='test-a',data_version='v1')
            budget=next(r for r in cp['steps'] if r['name']=='daily_event_mini')['event_state']['mini_budgets']['903']
            self.assertEqual(budget['free_spent'],1)

    def test_crash_after_verified_child_uses_checkpoint_and_never_reaccounts(self):
        from assistant_daily import _save
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);s=LocalEvents(root/'first',self.catalog);s.stop_after='event_battle'
            run_daily(s,parameters('daily_event_battle'))
            cp=load_daily_checkpoint(root/'first');step=cp['steps'][0];step['status']='running';cp['status']='running';_save(cp)
            # The persisted UI case may point at the parent between children.
            case=dict(name='daily_run',evidence=str(root/'first'))
            self.assertEqual(recovery_descriptor(case,READ_ONLY)['action'],'events_check')
            t=LocalEvents(root/'check',self.catalog);t.api.call=t.api_call
            result=reconcile_received(t.api,case,self.catalog,READ_ONLY)
            self.assertTrue(result['accounted']);self.assertFalse(t.api.client.rows)
            resolve_daily_step(root/'first',evidence=root/'check',outcome='completed',result=result)
            cp=load_daily_checkpoint(root/'first');validate_daily_resume(cp,cp['parameters'],account='test-a',data_version='v1')
            self.assertEqual(cp['budget']['free_event_ap_spent'],1)

    def test_unstarted_child_crash_is_released_without_starting_battle(self):
        from assistant_daily import _save
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);s=LocalEvents(root/'first',self.catalog);s.fail_after=1
            with self.assertRaises(DailyExecutionFailure):run_daily(s,parameters('daily_event_battle'))
            cp=load_daily_checkpoint(root/'first');current=cp['steps'][0]['event_state']['current']
            # Represent a crash before any mutating send, with a saved empty journal.
            child=Path(current['evidence']);(child/'ledger.private.json').write_text('[]',encoding='utf-8')
            root_rows=s.api.client.rows;start=cp['steps'][0]['operation_start']
            root_rows[start:]=[];s.save();cp['steps'][0].pop('proof',None);_save(cp)
            case=dict(name='daily_run',evidence=str(root/'first'))
            self.assertEqual(recovery_descriptor(case,READ_ONLY)['action'],'events_check')
            t=LocalEvents(root/'check',self.catalog);result=reconcile_received(t.api,case,self.catalog,READ_ONLY)
            self.assertTrue(result['not_started']);self.assertFalse(t.api.client.rows)
            resolve_daily_step(root/'first',evidence=root/'check',outcome='completed',result=result,battle_source=str(child))
            cp=load_daily_checkpoint(root/'first');self.assertEqual(cp['budget']['free_event_ap_spent'],0)
            validate_daily_resume(cp,cp['parameters'],account='test-a',data_version='v1')

    def test_new_event_is_not_substituted_into_a_paused_old_plan(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);s=LocalEvents(root/'first',self.catalog);s.stop_after='event_battle'
            run_daily(s,parameters('daily_event_battle'));cp=load_daily_checkpoint(root/'first')
            t=LocalEvents(root/'next',self.catalog);t.balances[30]=4
            for schedule in t.schedules.event_schedule_info:schedule.id+=100
            for hub in t.hubs.event_hub_info:
                for setting in hub.setting_info:setting.event_uid[:]=[uid+100 for uid in setting.event_uid]
            result=run_daily(t,cp['parameters'],resume_from=root/'first')
            self.assertFalse(t.executed);self.assertEqual(result['summary']['free_event_ap_spent'],1)

    def test_active_battle_blocks_sweep_before_payment(self):
        with tempfile.TemporaryDirectory() as d:
            s=LocalEvents(Path(d),self.catalog);s.fill_stages();original=s.read
            s.read=lambda name,**kw:pb.BattleVerifyStateResponse(state=1) if name=='BattleVerifyState' else original(name,**kw)
            with self.assertRaises(WorkflowPrecondition):CombatAdapter(s).sweep(dict(uid=902,id=15,count=5))
            self.assertEqual(s.actions,0);self.assertEqual(s.balances[30],5)


if __name__=='__main__':unittest.main()
