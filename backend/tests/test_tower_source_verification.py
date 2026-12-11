"""Source terminal-only tower verification and immutable corrected replay proof."""
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from assistant_permanent_recovery import field_terminal_proof,resume_field
from battle_engine.native_pve import encoded
from battle_engine.permanent import FieldPlan,NativeFieldDriver,tower_terminal_state_matches,field_terminal_boundary
from event_combat import CombatJournal,EventCombatFlow
from permanent_combat_rules import signature
from game_workflows import WorkflowFailure
from backend.tests.test_field_death_events import snapshot,remote
from backend.tests.test_event_combat import ContractDriver,FakeAPI


class TowerSourceVerificationTests(unittest.TestCase):
    def test_empty_success_is_only_valid_after_a_real_terminal_snapshot(self):
        terminal=snapshot(2,0)
        self.assertTrue(tower_terminal_state_matches(pb.BattleVerifyStateResponse(state=3),terminal))
        for state in(0,1,2,4):self.assertFalse(tower_terminal_state_matches(pb.BattleVerifyStateResponse(state=state),terminal))
        terminal['result']=0
        self.assertFalse(tower_terminal_state_matches(pb.BattleVerifyStateResponse(state=3),terminal))
        self.assertFalse(tower_terminal_state_matches(pb.BattleVerifyStateResponse(state=3),{}))

    def test_server_calculated_units_still_require_exact_hp_and_identity(self):
        terminal=snapshot(2,0);state=remote(terminal)
        self.assertTrue(tower_terminal_state_matches(state,terminal))
        state.red_char_info[0].hp=1
        self.assertFalse(tower_terminal_state_matches(state,terminal))
        del state.red_char_info[:]
        self.assertFalse(tower_terminal_state_matches(state,terminal))

    def test_three_towers_and_original_field_modes_use_source_terminal_policy(self):
        for mode in(16,19,20):
            self.assertFalse(NativeFieldDriver(FieldPlan(mode,1,3003,0,0,1),{},'.').requires_round_verification)
        for mode in(4,7):
            self.assertFalse(NativeFieldDriver(FieldPlan(mode,1,3003,1,1,1),{},'.').requires_round_verification)

    def test_tower_flow_does_not_demand_a_nonexistent_per_round_server_roster(self):
        plan=FieldPlan(16,99,3003,0,0,1)
        driver=ContractDriver(plan,rounds=1);driver.requires_round_verification=False
        driver.verify_round_state=lambda state:(_ for _ in()).throw(AssertionError('tower source has no per-round poll'))
        api=FakeAPI([
            ('BattleVerifyState',pb.BattleVerifyStateResponse(state=3)),
            ('BattleEnter',pb.BattleEnterResponse(battle_deck=99,engine_type=pb.BATTLE_ENGINE_V2)),
            ('SupporterBattleInfo',pb.SupporterBattleInfoResponse()),
            ('BattleStart',pb.BattleStartResponse(battle_random_seed=-7)),
            ('BattleVerifyState',pb.BattleVerifyStateResponse(state=3)),
            ('BattleEnd',pb.BattleEndResponse(battle_result=1)),('BattleExit',pb.BattleExitResponse()),
            ('BattleVerifyState',pb.BattleVerifyStateResponse(state=3))])
        EventCombatFlow(api,plan,driver).run(lambda ended:dict(verified=True))
        self.assertEqual([name for name,_ in api.calls],['BattleVerifyState','BattleEnter','SupporterBattleInfo',
            'BattleStart','BattleVerifyState','BattleEnd','BattleExit','BattleVerifyState'])

    def test_native_begin_requires_the_actual_enter_world_buff_echo(self):
        entered=pb.BattleEnterResponse(event_schedule_info=dict(id=601,event_type=pb.EVENT_WORLD_BUFF,event_sub_id=3003,event_id=6))
        for echo in(None,encoded(entered.event_schedule_info)):
            driver=NativeFieldDriver(FieldPlan(16,1,3003,0,0,1),{},'.')
            def write(*args,**kwargs):driver.action=dict(kind='round',entry_world_buff=echo)
            with patch.object(driver,'_write',side_effect=write):
                if echo is None:
                    with self.assertRaisesRegex(ValueError,'world buff'):driver.begin(entered,pb.SupporterBattleInfoResponse())
                else:driver.begin(entered,pb.SupporterBattleInfoResponse())

    def source_terminal(self,base,won=True):
        root=base/'original';root.mkdir();target=base/'resume';target.mkdir()
        context=dict(account='offline-account',data_version='offline-version')
        plan=FieldPlan(16,10001,3003,0,0,1);data=dict(runtime=dict(mode=16))
        saved=dict(plan=plan.__dict__,context=context,native_input_sha256=signature(data),before=encoded(pb.EvilCastleTowerInfoResponse()))
        (root/'native-input.private.json').write_text(json.dumps(data),'utf8')
        (root/'permanent-field-context.private.json').write_text(json.dumps(saved),'utf8')
        (root/'native-boundary.private.json').write_text('{"unverified_legacy_boundary":true}','utf8')
        entered=pb.BattleEnterResponse(battle_deck=plan.battle_deck,engine_type=pb.BATTLE_ENGINE_V2,
            event_schedule_info=dict(id=601,event_type=pb.EVENT_WORLD_BUFF,event_sub_id=3003,event_id=6))
        request=pb.BattleStartRequest(battle_index=plan.battle_deck);response=pb.BattleStartResponse(battle_random_seed=-7)
        journal=CombatJournal(NS(directory=root,state_context=context),plan)
        for phase,req,resp in(('enter',pb.BattleEnterRequest(**plan.enter_parameters()),entered),('turn-1',request,response),
            ('end',pb.BattleEndRequest(pack_id=3003,battle_result=1 if won else 2),pb.BattleEndResponse(battle_result=1 if won else 2)),
            ('exit',pb.BattleExitRequest(),pb.BattleExitResponse())):
            journal.claim(phase,req);journal.receive(phase,resp)
        driver=NativeFieldDriver(plan,data,target);driver.boundary_directory=target;driver.source_original_directory=root
        driver.source_enter=entered;driver.source_entry_world_buff=encoded(entered.event_schedule_info)
        driver.last_request=request;driver.last_response=response
        terminal=snapshot(2,0)
        if not won:terminal['result']=2;terminal['teams']['blue']['units'][0]['hp']=0;terminal['teams']['red']['units'][0]['hp']=10
        driver.action=dict(kind='terminal',state=terminal,entry_world_buff=encoded(entered.event_schedule_info))
        driver._save_boundary()
        self.assertTrue(driver.verify_server_state(pb.BattleVerifyStateResponse(state=3)))
        return root,target,driver

    def test_corrected_source_terminal_links_new_evidence_without_overwriting_old_boundary(self):
        with tempfile.TemporaryDirectory()as temp:
            root,target,driver=self.source_terminal(Path(temp))
            self.assertEqual((root/'native-boundary.private.json').read_text('utf8'),'{"unverified_legacy_boundary":true}')
            boundary_root,boundary=field_terminal_boundary(root)
            self.assertEqual(boundary_root,target.resolve());self.assertEqual(boundary['source_entry_world_buff'],encoded(driver.source_enter.event_schedule_info))
            proof=field_terminal_proof(root)
            self.assertEqual(proof['battle_result'],1);self.assertEqual(proof['field_plan']['stage_index'],1)

    def test_changed_corrected_source_boundary_cannot_be_used_as_terminal_proof(self):
        with tempfile.TemporaryDirectory()as temp:
            root,target,_=self.source_terminal(Path(temp))
            value=json.loads((target/'native-boundary.private.json').read_text('utf8'));value['snapshot']['teams']['blue']['units'][0]['hp']=99
            (target/'native-boundary.private.json').write_text(json.dumps(value),'utf8')
            with self.assertRaisesRegex(ValueError,'boundary link'):field_terminal_proof(root)

    def test_empty_tower_terminal_never_accepts_an_unsourced_legacy_boundary(self):
        with tempfile.TemporaryDirectory()as temp:
            root,target,_=self.source_terminal(Path(temp))
            (root/'permanent-terminal-source-link.private.json').unlink()
            boundary=json.loads((target/'native-boundary.private.json').read_text('utf8'))
            boundary.pop('verification_policy')
            (root/'native-boundary.private.json').write_text(json.dumps(boundary),'utf8')
            (root/'permanent-final-verified.private.pb').write_bytes((target/'permanent-final-verified.private.pb').read_bytes())
            with self.assertRaisesRegex(ValueError,'源码策略'):field_terminal_proof(root)

    def test_original_tower_resume_replays_enter_start_locally_and_requires_active_pack(self):
        for changed in(None,'request','pack','progress'):
            with self.subTest(changed=changed),tempfile.TemporaryDirectory()as temp:
                base=Path(temp);root,_,_=self.source_terminal(base)
                for phase in('end','exit'):
                    for pattern in('combat-send-'+phase+'.private.json','combat-request-'+phase+'.private.pb','combat-received-'+phase+'.private.pb'):
                        (root/pattern).unlink()
                (root/'permanent-terminal-source-link.private.json').unlink()
                (root/'combat-observed-initial.private.pb').write_bytes(pb.BattleVerifyStateResponse(state=3).SerializeToString())
                (root/'combat-observed-supporter.private.pb').write_bytes(pb.SupporterBattleInfoResponse().SerializeToString())
                before={p.name:p.read_bytes()for p in root.iterdir()if p.is_file()}
                recovery=base/'current-resume';recovery.mkdir()
                api=FakeAPI([
                    ('BattleVerifyState',pb.BattleVerifyStateResponse(state=3)),
                    ('BattleEnd',pb.BattleEndResponse(battle_result=1)),('BattleExit',pb.BattleExitResponse()),
                    ('BattleVerifyState',pb.BattleVerifyStateResponse(state=3))],recovery)
                api.client.state_context=dict(account='offline-account',data_version='offline-version')
                reads=[]
                def read(name,**params):
                    reads.append((name,params))
                    if name=='BattleVerifyState':return pb.BattleVerifyStateResponse(state=3)
                    if name=='PackInfo':return pb.PackInfoResponse(pack_info=[dict(id=3003)])
                    if name=='PackInGameInfo':return pb.PackInGameInfoResponse(has_active_battle=changed!='pack')
                    if name=='EvilCastleTowerInfo':
                        completed=changed=='progress'or any(name=='BattleEnd'for name,_ in api.calls)
                        return pb.EvilCastleTowerInfoResponse(info=[dict(id=1,battle_mode=16)]if completed else[])
                    raise AssertionError(name)
                service=NS(api=api,read=read,stopped=lambda:False,begin=lambda:None,export=lambda value:value,
                    verified=lambda name,value,checks:dict(value,verification=dict(level='business_postconditions',checks=checks)))
                def write(driver,command,**params):
                    if command=='begin':
                        request=pb.BattleStartRequest.FromString((root/'combat-request-turn-1.private.pb').read_bytes())
                        if changed=='request':request.battle_index+=1
                        driver.action=dict(kind='round',turn=1,request=encoded(request),entry_world_buff=driver.source_entry_world_buff)
                    elif command=='round_accepted':
                        driver.action=dict(kind='terminal',state=snapshot(2,0),entry_world_buff=driver.source_entry_world_buff,
                            request=encoded(pb.BattleEndRequest(pack_id=3003,battle_result=1)))
                    else:raise AssertionError(command)
                with patch.object(NativeFieldDriver,'preflight',return_value=dict(mode=16,verified=True)),patch.object(NativeFieldDriver,'_write',autospec=True,side_effect=write):
                    if changed is None:
                        result=resume_field(service,root)
                        self.assertTrue(result['resumed']);self.assertTrue(result['postcheck']['verified'])
                        self.assertEqual([name for name,_ in api.calls if name in('BattleEnter','BattleStart','BattleEnd','BattleExit')],['BattleEnd','BattleExit'])
                        self.assertIn(('PackInGameInfo',dict(pack_id=3003)),reads)
                    else:
                        with self.assertRaises(WorkflowFailure):resume_field(service,root)
                        self.assertFalse(any(name in('BattleEnter','BattleStart','BattleEnd','BattleExit')for name,_ in api.calls))
                for name,raw in before.items():self.assertEqual((root/name).read_bytes(),raw)


if __name__=='__main__':unittest.main()
