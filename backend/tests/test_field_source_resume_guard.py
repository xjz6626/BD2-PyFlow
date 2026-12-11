"""Source-mode resume replays acknowledged work and guards every new mutation."""
from contextlib import ExitStack
from copy import deepcopy
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from backend.tests.test_event_combat import FakeAPI
from backend.tests.test_field_source_deaths import snapshot
from assistant_permanent_recovery import resume_field
from battle_engine.initialization import INITIALIZATION_PROOF
from battle_engine.native_pve import encoded
from battle_engine.permanent import FieldPlan,NativeFieldDriver,death_fingerprint
from battle_engine.roguelike import RoguePlan,NativeRogueDriver
from event_combat import CombatJournal,fingerprint
from game_workflows import WorkflowFailure
from permanent_combat_rules import signature
import protos_pb2 as pb


def save(path,value):path.write_text(json.dumps(value),'utf8')


class SourceResumeGuardTests(unittest.TestCase):
    def setUp(self):
        guard=patch('socket.socket',side_effect=AssertionError('Resume guard tests cannot access the game'))
        guard.start();self.addCleanup(guard.stop)

    def create(self,base,mode):
        root=base/'original';root.mkdir();recovery=base/'recovery';recovery.mkdir()
        context=dict(account='offline-account',data_version='offline-version')
        if mode in(21,27):
            plan=RoguePlan(mode,206,stage_index=1)
            before=pb.EvilCastleRogueLikeInfoResponse(level=10,battle_level=1,season=2,
                state_info=dict(state=3 if mode==21 else 9,floor=1,room=1))
            data=dict(runtime=dict(mode=mode,battle_index=1,roguelike=encoded(before)))
        else:
            plan=FieldPlan(mode,206,1 if mode in(2,4,5)else 3003,1 if mode==4 or mode==7 else 0,206,1)
            before=pb.TodayQuestInfoResponse(today_end_time=500,quest_info=[dict(id=123,pack_id=1,value=0)])if mode in(2,4,5)else pb.EvilCastleInfoResponse(season=2)
            data=dict(runtime=dict(mode=mode))
            if mode==7:
                data['party']=dict(raw_messages=dict(CharInfo=encoded(pb.CharInfoResponse(
                    char_info=[dict(inven_index=10,id=100,hp=10,level=100,use_costume=11)]))))
        save(root/'native-input.private.json',data)
        save(root/'permanent-field-context.private.json',dict(plan=plan.__dict__,context=context,
            native_input_sha256=signature(data),before=encoded(before)))
        save(root/'native-boundary.private.json',dict(legacy_unverified=True))
        entered=pb.BattleEnterResponse(battle_deck=206,engine_type=pb.BATTLE_ENGINE_V2,
            event_schedule_info=dict(id=601,event_type=pb.EVENT_WORLD_BUFF,event_sub_id=plan.pack_id,event_id=6))
        start=pb.BattleStartRequest(battle_index=206)
        journal=CombatJournal(NS(directory=root,state_context=context),plan)
        for phase,request,response in(('enter',pb.BattleEnterRequest(**plan.enter_parameters()),entered),
                ('turn-1',start,pb.BattleStartResponse(battle_random_seed=-7))):
            journal.claim(phase,request);journal.receive(phase,response)
        (root/'combat-observed-initial.private.pb').write_bytes(pb.BattleVerifyStateResponse(state=3).SerializeToString())
        (root/'combat-observed-supporter.private.pb').write_bytes(pb.SupporterBattleInfoResponse().SerializeToString())
        if mode in(2,4,5):
            save(root/'permanent-selection-turn-1.private.json',dict(schema=1,phase='turn-1',draws=[49],
                previous_sha256=None,request_sha256=fingerprint(start)))
        return root,recovery,plan,before,context

    def run_case(self,base,mode,changed):
        root,recovery,plan,before,context=self.create(base,mode)
        original={p.name:p.read_bytes()for p in root.iterdir()if p.is_file()}
        api=FakeAPI([('BattleVerifyState',pb.BattleVerifyStateResponse(state=3)),
            ('BattleEnd',pb.BattleEndResponse(battle_result=1)),('BattleExit',pb.BattleExitResponse()),
            ('BattleVerifyState',pb.BattleVerifyStateResponse(state=3))],recovery)
        api.client.state_context=dict(context);reads=[]
        def read(name,**params):
            reads.append((name,params))
            if name=='BattleVerifyState':
                count=sum(n==name for n,_ in reads)
                return pb.BattleVerifyStateResponse(state=4 if changed=='verifier'and count==2 else 3)
            if name=='PackInfo':return pb.PackInfoResponse(pack_info=[dict(id=plan.pack_id,is_retry=changed=='retry')])
            if name=='PackInGameInfo':
                self.assertEqual(params,dict(pack_id=plan.pack_id))
                return pb.PackInGameInfoResponse(has_active_battle=changed!='inactive')
            expected='TodayQuestInfo'if mode in(2,4,5)else'EvilCastleInfo'if mode==7 else'EvilCastleRogueLikeInfo'
            self.assertEqual(name,expected)
            if mode==7:self.assertEqual(params,dict(pack_id=plan.pack_id))
            value=deepcopy(before)
            if mode in(2,4,5):
                value.today_end_time-=1
                if changed=='progress':value.quest_info[0].value+=1
                elif changed=='expired':value.today_end_time=0
            elif changed=='progress':
                if mode==7:value.season+=1
                else:value.state_info.room+=1
            return value
        service=NS(api=api,read=read,stopped=lambda:False,begin=lambda:None,export=lambda value:value,
            verified=lambda name,value,checks:dict(value,verification=dict(level='business_postconditions',checks=checks)))
        def write(driver,command,**params):
            common=dict(entry_world_buff=driver.source_entry_world_buff,source_initialization=dict(INITIALIZATION_PROOF))
            if command=='begin':
                if mode in(2,4,5):self.assertEqual(params['selection_draws'],[49])
                request=pb.BattleStartRequest(battle_index=206+(changed=='request'))
                driver.action=dict(common,kind='round',turn=1,request=encoded(request),selection_draws=[49])
            elif command=='round_accepted':
                driver.action=dict(common,kind='terminal',state=snapshot(2,0,1),death_event_schema=1,
                    death_events=[dict(ordinal=1,turn=1,batch=1,unique_index=2,char=80060,team=2)],
                    request=encoded(pb.BattleEndRequest(pack_id=plan.pack_id,battle_result=1)))
            else:raise AssertionError(command)
        with ExitStack()as stack:
            for typ in(NativeFieldDriver,NativeRogueDriver):
                stack.enter_context(patch.object(typ,'preflight',autospec=True,side_effect=lambda driver,plan:dict(mode=plan.mode,verified=True)))
            stack.enter_context(patch.object(NativeFieldDriver,'_write',autospec=True,side_effect=write))
            stack.enter_context(patch('assistant_permanent_recovery._field_postcheck',return_value=dict(verified=True,checks=dict(guard_isolated=True))))
            # Castle local history/parent/inventory proof has dedicated tests;
            # this fixture isolates seed replay and mode-specific field guard.
            stack.enter_context(patch('assistant_permanent_recovery._castle_original_resume',return_value=True))
            if changed is None or mode==7 and changed in('inactive','retry'):
                result=resume_field(service,root);self.assertTrue(result['resumed'])
                self.assertEqual([n for n,_ in api.calls if n in('BattleEnter','BattleStart','BattleEnd','BattleExit')],['BattleEnd','BattleExit'])
                if mode==7:
                    self.assertFalse(any(n in('PackInfo','PackInGameInfo')for n,_ in reads))
                else:self.assertIn(('PackInGameInfo',dict(pack_id=plan.pack_id)),reads)
            else:
                with self.assertRaises(WorkflowFailure):resume_field(service,root)
                self.assertFalse(any(n in('BattleEnter','BattleStart','BattleEnd','BattleExit')for n,_ in api.calls))
        for name,raw in original.items():self.assertEqual((root/name).read_bytes(),raw)

    def test_all_source_modes_replay_enter_start_locally_and_only_send_new_end_exit(self):
        for mode in(2,4,5,7,21,27):
            with self.subTest(mode=mode),tempfile.TemporaryDirectory()as temp:self.run_case(Path(temp),mode,None)

    def test_drift_inactive_retry_changed_progress_or_unstable_verifier_prevents_mutation(self):
        for mode in(2,4,5,7,21,27):
            for changed in('request','inactive','retry','progress','verifier'):
                with self.subTest(mode=mode,changed=changed),tempfile.TemporaryDirectory()as temp:
                    self.run_case(Path(temp),mode,changed)

    def test_today_quest_countdown_cannot_cross_its_actual_reset(self):
        for mode in(2,4,5):
            with self.subTest(mode=mode),tempfile.TemporaryDirectory()as temp:self.run_case(Path(temp),mode,'expired')


if __name__=='__main__':unittest.main()
