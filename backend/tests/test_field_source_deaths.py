"""Mode4 source-terminal ECB evidence, entirely synthetic and network-free."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from assistant_permanent_recovery import _field_session
from battle_engine.native_pve import encoded
from battle_engine.permanent import FieldPlan, death_fingerprint
from event_combat import CombatJournal, fingerprint
from field_source_deaths import source_death_events, FIELD_POLICY, DEATH_POLICY
from permanent_combat_rules import signature


def snapshot(turn,hp,result):
    return dict(turn=turn,result=result,teams=dict(
        blue=dict(units=[dict(unique_index=1,char=100,inventory=10,position=0,hp=10)]),
        red=dict(units=[dict(unique_index=2,char=80060,inventory=0,position=0,hp=hp)])))


def remote(value):
    return pb.BattleVerifyStateResponse(state=3,team_type=1,**{side+'_char_info':[
        dict(unique_index=u['unique_index'],id=u['char'],inven_index=u['inventory'],grid_index=u['position'],hp=u['hp'])
        for u in value['teams'][side]['units']]for side in('blue','red')})


class Fixture:
    """Explicit synthetic IO; never runs a native process or calls the game."""
    def __init__(self,base,*,split=True,won=True,full_final=False,round_proof=None,final_poll=True,nested=False,mode=4):
        self.root=base/'original';self.root.mkdir();self.target=base/'recovery'if split else self.root
        self.target.mkdir(exist_ok=True);self.seq=100;self.rows={self.root:[]}
        self.rows.setdefault(self.target,[]);self.nested=nested
        self.context=dict(account='offline-account',data_version='offline-version')
        self.plan=FieldPlan(mode,206,1,1 if mode==4 else 0,206);data=dict(runtime=dict(mode=mode))
        self.save(self.root/'native-input.private.json',data)
        self.save(self.root/'permanent-field-context.private.json',dict(plan=self.plan.__dict__,context=self.context,
            native_input_sha256=signature(data),before=encoded(pb.TodayQuestInfoResponse(today_end_time=50000,
                quest_info=[dict(id=123,pack_id=1,value=0)]))))
        if split:self.save(self.target/'native-input.private.json',data)
        self.journal=CombatJournal(SimpleNamespace(directory=self.root,state_context=self.context),self.plan)
        self.poll(self.root,pb.BattleVerifyStateResponse(state=3))
        entered=pb.BattleEnterResponse(battle_deck=206,engine_type=pb.BATTLE_ENGINE_V2,
            event_schedule_info=dict(id=601,event_type=pb.EVENT_WORLD_BUFF,event_sub_id=1,event_id=6))
        self.send(self.root,'enter',pb.BattleEnterRequest(**self.plan.enter_parameters()),entered)
        previous=None;previous_selection=None
        events=[dict(ordinal=1,turn=1,batch=1,unique_index=2,char=80060,team=2)]
        for turn in(1,2):
            phase='turn-'+str(turn);request=pb.BattleStartRequest(battle_index=206)
            response=pb.BattleStartResponse(battle_random_seed=-7-turn)
            self.send(self.root if turn==1 else self.target,phase,request,response)
            selection=dict(schema=1,phase=phase,draws=[49]if turn==1 else[49,80],
                previous_sha256=death_fingerprint(previous_selection)if previous_selection is not None else None,
                request_sha256=fingerprint(request))
            self.save(self.target/('permanent-selection-'+phase+'.private.json'),selection)
            if split and turn==1:self.save(self.root/('permanent-selection-'+phase+'.private.json'),selection)
            state=snapshot(turn+1,0 if turn==1 else 5,0 if turn==1 else 1 if won else 2)
            if not won and turn==2:state['teams']['blue']['units'][0]['hp']=0
            trace=dict(schema=1,phase=phase,events=deepcopy(events),
                previous_sha256=death_fingerprint(previous)if previous is not None else None,
                request_sha256=fingerprint(request),response_sha256=fingerprint(response),
                snapshot_sha256=death_fingerprint(state),snapshot=state,selection_sha256=death_fingerprint(selection))
            self.save(self.target/('permanent-deaths-'+phase+'.private.json'),trace)
            if turn==1 and round_proof is not None:
                verified=remote(state)if round_proof=='full'else pb.BattleVerifyStateResponse(state=3)
                self.poll(self.root,verified)
                (self.target/('permanent-round-verified-'+phase+'.private.pb')).write_bytes(verified.SerializeToString(deterministic=True))
            previous=trace;previous_selection=selection
        self.boundary=dict(request_sha256=previous['request_sha256'],response_sha256=previous['response_sha256'],
            snapshot=previous['snapshot'],death_event_schema=1,death_events=previous['events'],death_trace_sha256=death_fingerprint(previous),
            verification_policy=FIELD_POLICY,death_verification_policy=DEATH_POLICY,
            source_enter=encoded(entered),source_entry_world_buff=encoded(entered.event_schedule_info))
        self.save(self.target/'native-boundary.private.json',self.boundary)
        if split:(self.root/'native-boundary.private.json').write_text('{"legacy_unverified":true}','utf8')
        if final_poll:
            verified=remote(previous['snapshot'])if full_final else pb.BattleVerifyStateResponse(state=3)
            self.poll(self.target,verified)
            (self.target/'permanent-final-verified.private.pb').write_bytes(verified.SerializeToString(deterministic=True))
        self.send(self.target,'end',pb.BattleEndRequest(pack_id=1,battle_result=1 if won else 2),
            pb.BattleEndResponse(battle_result=1 if won else 2))
        self.send(self.target,'exit',pb.BattleExitRequest(),pb.BattleExitResponse())
        self.poll(self.target,pb.BattleVerifyStateResponse(state=3))
        self.flush();self.claims=_field_session(self.root)[4]

    def save(self,path,value):path.write_text(json.dumps(value),'utf8')
    def flush(self):
        for root,rows in self.rows.items():self.save(root/'ledger.private.json',rows)
    def send(self,directory,phase,request,response):
        route='BattleEnter'if phase=='enter'else'BattleStart'if phase.startswith('turn-')else'BattleEnd'if phase=='end'else'BattleExit'
        self.journal.claim(phase,request);self.journal.receive(phase,response);self.record(directory,route,request,response)
    def poll(self,directory,response):self.record(directory,'BattleVerifyState',pb.BattleVerifyStateRequest(),response)
    def record(self,directory,route,request,response):
        self.seq+=1;request=type(request).FromString(request.SerializeToString());request.seq=self.seq
        prefix=('scoped-child/'if self.nested else'')+str(len(self.rows[directory])+1).zfill(3)+'-'+route
        path=directory/prefix;path.parent.mkdir(exist_ok=True)
        Path(str(path)+'.request.private.pb').write_bytes(request.SerializeToString(deterministic=True))
        Path(str(path)+'.response.private.pb').write_bytes(response.SerializeToString(deterministic=True))
        self.rows[directory].append(dict(path='/'+route,prefix=prefix,status='returned',decoded=True,
            transport=dict(path='/'+route,http_status=200,error_type=0,request_seq=self.seq)))
    def result(self):return source_death_events(self.root,self.target,self.claims,self.boundary)
    def state_file(self,name,change):
        path=self.target/name;value=pb.BattleVerifyStateResponse.FromString(path.read_bytes());change(value)
        path.write_bytes(value.SerializeToString(deterministic=True))


class FieldSourceDeathTests(unittest.TestCase):
    def setUp(self):
        guard=patch('socket.socket',side_effect=AssertionError('No HTTP or game transport in these tests'))
        guard.start();self.addCleanup(guard.stop)
    def test_source_terminal_empty_success_keeps_real_dead_then_revived_event(self):
        with tempfile.TemporaryDirectory()as temp:
            f=Fixture(Path(temp));before={str(p):p.read_bytes()for p in Path(temp).rglob('*')if p.is_file()}
            proof=f.result();self.assertEqual(proof['defeated_chars'],[80060]);self.assertTrue(proof['terminal_verified'])
            self.assertEqual(f.boundary['snapshot']['teams']['red']['units'][0]['hp'],5)
            self.assertFalse(proof['quest_completion_claimed']);self.assertEqual(proof['exact_round_verifications'],[])
            self.assertTrue(all(Path(p).read_bytes()==raw for p,raw in before.items()))
    def test_normal_hunt_and_hunting_ground_keep_the_same_exact_death_selection_and_transport_chain(self):
        for mode in(2,5):
            for split,full_final in((False,True),(True,False)):
                with self.subTest(mode=mode,split=split),tempfile.TemporaryDirectory()as temp:
                    f=Fixture(Path(temp),mode=mode,split=split,full_final=full_final,round_proof='empty')
                    before={str(p):p.read_bytes()for p in Path(temp).rglob('*')if p.is_file()}
                    proof=f.result();self.assertEqual(proof['defeated_chars'],[80060]);self.assertTrue(proof['terminal_verified'])
                    self.assertFalse(proof['quest_completion_claimed']);self.assertEqual(f.plan.group_id,0)
                    self.assertTrue(all(Path(p).read_bytes()==raw for p,raw in before.items()))
    def test_hunting_source_cannot_use_a_different_native_runtime_mode(self):
        for mode in(2,5):
            with self.subTest(mode=mode),tempfile.TemporaryDirectory()as temp:
                f=Fixture(Path(temp),mode=mode);data=dict(runtime=dict(mode=4))
                f.save(f.root/'native-input.private.json',data)
                saved=json.loads((f.root/'permanent-field-context.private.json').read_text('utf8'));saved['native_input_sha256']=signature(data)
                f.save(f.root/'permanent-field-context.private.json',saved)
                with self.assertRaisesRegex(ValueError,'exact original field mode'):f.result()
    def test_direct_directory_full_real_terminal_and_legacy_full_round_remain_exact(self):
        with tempfile.TemporaryDirectory()as temp:
            f=Fixture(Path(temp),split=False,full_final=True,round_proof='full',nested=True)
            self.assertEqual(f.result()['exact_round_verifications'],[1])
    def test_empty_round_is_status_only_and_never_hp_proof(self):
        with tempfile.TemporaryDirectory()as temp:
            f=Fixture(Path(temp),round_proof='empty');proof=f.result()
            self.assertEqual(proof['exact_round_verifications'],[]);self.assertEqual(proof['status_only_round_verifications'],[1])
    def test_source_defeat_may_omit_final_bvs_but_requires_real_end_result(self):
        with tempfile.TemporaryDirectory()as temp:
            f=Fixture(Path(temp),won=False,final_poll=False);proof=f.result()
            self.assertEqual(proof['battle_result'],2);self.assertFalse(proof['terminal_verified'])
    def test_victory_cannot_reuse_initial_idle_as_terminal_success(self):
        with tempfile.TemporaryDirectory()as temp:
            f=Fixture(Path(temp),final_poll=False)
            (f.target/'permanent-final-verified.private.pb').write_bytes(pb.BattleVerifyStateResponse(state=3).SerializeToString())
            with self.assertRaisesRegex(ValueError,'between final Start and End'):f.result()
    def test_explicit_error4_cannot_be_hidden_by_later_empty_success(self):
        with tempfile.TemporaryDirectory()as temp:
            f=Fixture(Path(temp));rows=f.rows[f.target]
            row=next(row for row in rows if row['path']=='/BattleVerifyState')
            path=f.target/(row['prefix']+'.response.private.pb');path.write_bytes(pb.BattleVerifyStateResponse(state=4).SerializeToString())
            with self.assertRaisesRegex(ValueError,'Error4'):f.result()
    def test_all_non_success_proof_states_are_rejected(self):
        for state in(0,1,2,4):
            with self.subTest(state=state),tempfile.TemporaryDirectory()as temp:
                f=Fixture(Path(temp));f.state_file('permanent-final-verified.private.pb',lambda value:setattr(value,'state',state))
                with self.assertRaises(ValueError):f.result()
    def test_partial_or_changed_full_terminal_rosters_are_rejected(self):
        for change in('partial','hp','identity'):
            with self.subTest(change=change),tempfile.TemporaryDirectory()as temp:
                f=Fixture(Path(temp),full_final=True)
                def alter(value):
                    if change=='partial':del value.red_char_info[:]
                    elif change=='hp':value.red_char_info[0].hp+=1
                    else:value.red_char_info[0].id+=1
                f.state_file('permanent-final-verified.private.pb',alter)
                with self.assertRaises(ValueError):f.result()
    def test_legacy_round_hp_mismatch_is_not_ignored(self):
        with tempfile.TemporaryDirectory()as temp:
            f=Fixture(Path(temp),round_proof='full')
            row=next(row for row in f.rows[f.root]if row['path']=='/BattleVerifyState'and row!=f.rows[f.root][0])
            path=f.root/(row['prefix']+'.response.private.pb');value=pb.BattleVerifyStateResponse.FromString(path.read_bytes())
            value.red_char_info[0].hp+=1;path.write_bytes(value.SerializeToString())
            with self.assertRaisesRegex(ValueError,'teams/HP'):f.result()
    def test_request_seed_selection_trace_and_context_changes_are_rejected(self):
        for change in('request','seed','draw','trace','context','input','enter','end','world','policy','ledger','extra_round'):
            with self.subTest(change=change),tempfile.TemporaryDirectory()as temp:
                f=Fixture(Path(temp))
                if change=='request':
                    path=f.root/'combat-request-turn-1.private.pb';path.write_bytes(pb.BattleStartRequest(battle_index=999).SerializeToString())
                elif change=='seed':
                    path=f.root/'combat-received-turn-1.private.pb';path.write_bytes(pb.BattleStartResponse(battle_random_seed=100).SerializeToString())
                elif change=='draw':
                    path=f.target/'permanent-selection-turn-2.private.json';value=json.loads(path.read_text());value['draws'][0]=50;f.save(path,value)
                elif change=='trace':
                    path=f.target/'permanent-deaths-turn-2.private.json';value=json.loads(path.read_text());value['events']=[];f.save(path,value)
                elif change=='context':
                    path=f.root/'combat-send-turn-1.private.json';value=json.loads(path.read_text());value['context']['account']='other';f.save(path,value)
                elif change=='input':f.save(f.target/'native-input.private.json',dict(runtime=dict(mode=7)))
                elif change=='enter':f.boundary['source_enter']=encoded(pb.BattleEnterResponse(battle_deck=206,engine_type=pb.BATTLE_ENGINE_V2))
                elif change=='end':
                    path=f.root/'combat-received-end.private.pb';path.write_bytes(pb.BattleEndResponse(battle_result=2).SerializeToString())
                elif change=='world':f.boundary['source_entry_world_buff']=None
                elif change=='policy':f.boundary.pop('death_verification_policy')
                elif change=='ledger':f.rows[f.target][0]['transport']['request_seq']+=1000;f.flush()
                else:f.save(f.target/'permanent-deaths-turn-3.private.json',{})
                with self.assertRaises((ValueError,OSError)):f.result()
    def test_missing_real_ledger_or_end_receipt_never_proves_deaths(self):
        for name in('ledger.private.json','combat-received-end.private.pb'):
            with self.subTest(name=name),tempfile.TemporaryDirectory()as temp:
                f=Fixture(Path(temp));(f.target/name if name=='ledger.private.json'else f.root/name).unlink()
                with self.assertRaises((ValueError,OSError)):f.result()


if __name__=='__main__':unittest.main()
