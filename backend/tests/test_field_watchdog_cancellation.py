"""Offline explicit abandonment: one original Exit(true), never battle replay."""
import hashlib
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from assistant_field_cancellation import PREFIX,STABLE,WATCHDOG,tower_watchdog_bundle,cancel_tower_watchdog
from assistant_permanent_recovery import permanent_recovery_status,cancel_permanent
from battle_engine.inputs import clone
from battle_engine.native_pve import encoded
from battle_engine.permanent import FieldPlan
from permanent_combat_rules import signature

CONTEXT=dict(account='offline-account',data_version='offline-version')

def save(path,value):path.write_text(json.dumps(value,sort_keys=True),'utf8')
def hashes(root):return{p.name:hashlib.sha256(p.read_bytes()).hexdigest()for p in root.iterdir()if p.is_file()}


def fixture(root):
    root.mkdir();plan=FieldPlan(20,30039,3003,0,0,39)
    baselines={name:getattr(pb,name+'Response')()for name in set(PREFIX)}
    baselines['BattleVerifyState'].state=3
    baselines['PackInfo'].pack_info.add(id=3003)
    baselines['EvilCastleTowerInfo'].info.add(id=38,battle_mode=20)
    baselines['CharInfo'].char_info.add(inven_index=10,id=100)
    entered=pb.BattleEnterResponse(battle_deck=30039,engine_type=pb.BATTLE_ENGINE_V2)
    baselines['BattleEnter'].CopyFrom(entered)
    data=dict(runtime=dict(mode=20,battle_enter_stage_id=39),party=dict(raw_messages={name:encoded(baselines[name])for name in('CharInfo','CostumeInfo','EquipInfo','CharAwakeInfo')}))
    save(root/'native-input.private.json',data)
    save(root/'permanent-field-context.private.json',dict(plan=plan.__dict__,context=CONTEXT,native_input_sha256=signature(data),before=encoded(baselines['EvilCastleTowerInfo'])))
    enter_request=pb.BattleEnterRequest(**plan.enter_parameters());start=pb.BattleStartRequest(battle_index=30039)
    actions=[]
    for number in range(201):
        phase='enter'if number==0 else'turn-'+str(number)
        request=enter_request if number==0 else start
        response=entered if number==0 else pb.BattleStartResponse(battle_random_seed=100+number)
        save(root/('combat-send-'+phase+'.private.json'),dict(phase=phase,plan=plan.__dict__,context=CONTEXT,request_sha256=signature(request)))
        (root/('combat-request-'+phase+'.private.pb')).write_bytes(request.SerializeToString(deterministic=True))
        (root/('combat-received-'+phase+'.private.pb')).write_bytes(response.SerializeToString(deterministic=True))
        actions.append((request,response))
    rows=[];action=0
    for number,name in enumerate(PREFIX+('BattleStart',)*200,1):
        if name in('BattleEnter','BattleStart'):request,response=map(clone,actions[action]);action+=1
        else:
            request=getattr(pb,name+'Request')(**(dict(pack_id=3003)if name=='PackInGameInfo'else dict(battle_mode=20)if name=='SupporterBattleInfo'else{}))
            response=clone(baselines[name])
        request.seq=1000+number;prefix=f'{number:03d}-{name}'
        (root/(prefix+'.request.private.pb')).write_bytes(request.SerializeToString())
        (root/(prefix+'.response.private.pb')).write_bytes(response.SerializeToString())
        rows.append(dict(path='/'+name,prefix=prefix,status='returned',decoded=True,
            transport=dict(path='/'+name,request_seq=request.seq,http_status=200,error_type=0)))
    save(root/'ledger.private.json',rows)
    states=[dict(result=0,turn=turn,teams=dict(blue=dict(units=[dict(unique_index=1,char=100,inventory=10,position=0,hp=10)]),red=dict(units=[dict(unique_index=2,char=200,inventory=0,position=0,hp=10)])))for turn in range(1,202)]
    save(root/'pve-rounds-failure.private.json',dict(exception=WATCHDOG,observations=[dict(phase='display_initialized',state=states[0])]+[
        dict(phase='turn_return',ended=False,state=state)for state in states[1:]]))
    save(root/'native-boundary.private.json',dict(request_sha256=signature(actions[199][0]),response_sha256=signature(actions[199][1]),snapshot=states[199],
        verification_policy='tower_terminal_06000AC2_06000AC9',source_enter=encoded(entered),source_entry_world_buff=None))
    case=dict(name='tower_battle',evidence=str(root),parameters=dict(mode=20,stage_index=39),**CONTEXT)
    return case,baselines


class Service:
    def __init__(self,directory,baselines,*,active=True,lost=False,retain=False,changed=False,terminal=None):
        directory.mkdir();self.api=NS(client=NS(directory=directory,state_context=dict(CONTEXT)))
        self.baselines=baselines;self.active=active;self.lost=lost;self.retain=retain;self.changed=changed;self.sent=[];self.calls=[];self.terminal=terminal
    def read(self,name,**params):
        self.calls.append((name,params))
        if name=='BattleVerifyState'and self.active and self.terminal is not None:return clone(self.terminal)
        if name=='PackInGameInfo':
            assert params==dict(pack_id=3003)
            return pb.PackInGameInfoResponse(has_active_battle=self.active)
        if name=='EvilCastleTowerInfo'and self.changed:return pb.EvilCastleTowerInfoResponse()
        return clone(self.baselines[name])
    def mutation(self,name,*,request):
        self.sent.append((name,clone(request)))
        if not self.retain:self.active=False
        if self.lost:raise TimeoutError('synthetic cancellation response lost')
        return pb.BattleExitResponse()
    def stopped(self):return False
    def export(self,value):return value
    def verified(self,name,value,checks):return dict(value,verification=dict(level='business_postconditions',checks=checks))


class TowerWatchdogCancellationTests(unittest.TestCase):
    def test_exact_200_watchdog_can_only_explicitly_abandon_once_without_source_changes(self):
        with tempfile.TemporaryDirectory()as temp:
            base=Path(temp);case,baselines=fixture(base/'original');before=hashes(base/'original')
            bundle=tower_watchdog_bundle(case['evidence'],CONTEXT)
            self.assertEqual(bundle['actual_nonterminal_turn'],201)
            status=permanent_recovery_status(case);self.assertTrue(status['can_cancel']);self.assertFalse(status['can_resume'])
            service=Service(base/'cancel',baselines);result=cancel_permanent(service,case)
            self.assertTrue(result['resolved']);self.assertTrue(result['cancelled']);self.assertFalse(result['stage_completed'])
            self.assertFalse(result['battle_completed']);self.assertIsNone(result['battle_result'])
            self.assertEqual(service.sent,[('BattleExit',pb.BattleExitRequest(is_resume_cancel=True))])
            self.assertEqual(before,hashes(base/'original'))
            again=Service(base/'check',baselines,active=False);checked=cancel_tower_watchdog(again,case)
            self.assertTrue(checked['cancelled']);self.assertEqual(again.sent,[]);self.assertEqual(checked['mutation_requests_sent'],0)

    def test_lost_cancel_receipt_is_only_postchecked_never_resent(self):
        with tempfile.TemporaryDirectory()as temp:
            base=Path(temp);case,baselines=fixture(base/'original')
            first=Service(base/'cancel',baselines,lost=True)
            with self.assertRaises(TimeoutError):cancel_permanent(first,case)
            self.assertEqual(len(first.sent),1)
            second=Service(base/'postcheck',baselines,active=False);result=cancel_permanent(second,case)
            self.assertTrue(result['cancelled']);self.assertFalse(result['typed_cancel_receipt']);self.assertEqual(second.sent,[])

    def test_claim_with_still_active_server_cannot_resend_the_exit(self):
        with tempfile.TemporaryDirectory()as temp:
            base=Path(temp);case,baselines=fixture(base/'original')
            first=Service(base/'cancel',baselines,retain=True)
            with self.assertRaisesRegex(ValueError,'not yet confirmed'):cancel_permanent(first,case)
            second=Service(base/'check',baselines,active=True)
            with self.assertRaisesRegex(ValueError,'never resend'):cancel_permanent(second,case)
            self.assertEqual(len(first.sent),1);self.assertEqual(second.sent,[])

    def test_no_send_for_changed_progress_context_or_unowned_original_state(self):
        for change in('progress','context','inactive'):
            with self.subTest(change=change),tempfile.TemporaryDirectory()as temp:
                base=Path(temp);case,baselines=fixture(base/'original')
                service=Service(base/'cancel',baselines,active=change!='inactive',changed=change=='progress')
                if change=='context':service.api.client.state_context['account']='another-account'
                with self.assertRaises(ValueError):cancel_permanent(service,case)
                self.assertEqual(service.sent,[])

    def test_changed_original_typed_request_seed_sequence_or_terminal_is_rejected(self):
        for change in('claim','seed','sequence','terminal','count','boundary'):
            with self.subTest(change=change),tempfile.TemporaryDirectory()as temp:
                base=Path(temp);case,baselines=fixture(base/'original');root=base/'original'
                if change=='claim':
                    path=root/'combat-send-turn-200.private.json';value=json.loads(path.read_text('utf8'));value['request_sha256']='wrong';save(path,value)
                elif change=='seed':(root/'combat-received-turn-200.private.pb').write_bytes(pb.BattleStartResponse(battle_random_seed=1).SerializeToString())
                elif change=='sequence':
                    path=root/'ledger.private.json';value=json.loads(path.read_text('utf8'));value[-1]['transport']['request_seq']=1;save(path,value)
                elif change=='terminal':
                    path=root/'pve-rounds-failure.private.json';value=json.loads(path.read_text('utf8'));value['observations'][-1]['state']['result']=1;save(path,value)
                elif change=='count':(root/'combat-send-turn-200.private.json').unlink()
                else:
                    path=root/'native-boundary.private.json';value=json.loads(path.read_text('utf8'));value['snapshot']['result']=1;save(path,value)
                service=Service(base/'cancel',baselines)
                with self.assertRaises(ValueError):cancel_permanent(service,case)
                self.assertEqual(service.sent,[])

    def test_source_popup_can_cancel_bound_server_terminal_without_claiming_its_result(self):
        with tempfile.TemporaryDirectory()as temp:
            base=Path(temp);case,baselines=fixture(base/'original')
            terminal=pb.BattleVerifyStateResponse(state=3,team_type=2,
                blue_char_info=[dict(unique_index=1,id=100,inven_index=10,hp=0)],red_char_info=[dict(unique_index=2,id=200,hp=10)])
            service=Service(base/'cancel',baselines,terminal=terminal)
            result=cancel_permanent(service,case)
            self.assertTrue(result['cancelled']);self.assertIsNone(result['battle_result']);self.assertFalse(result['stage_completed'])
            self.assertEqual(service.sent,[('BattleExit',pb.BattleExitRequest(is_resume_cancel=True))])
            self.assertTrue(result['checks']['idle_verifier'])

    def test_partial_other_identity_or_inconsistent_server_terminal_cannot_cancel(self):
        for change in('partial','identity','winner','state'):
            with self.subTest(change=change),tempfile.TemporaryDirectory()as temp:
                base=Path(temp);case,baselines=fixture(base/'original')
                terminal=pb.BattleVerifyStateResponse(state=3,team_type=2,
                    blue_char_info=[dict(unique_index=1,id=100,inven_index=10,hp=0)],red_char_info=[dict(unique_index=2,id=200,hp=10)])
                if change=='partial':del terminal.blue_char_info[:]
                elif change=='identity':terminal.blue_char_info[0].id=999
                elif change=='winner':terminal.team_type=1
                else:terminal.state=2
                service=Service(base/'cancel',baselines,terminal=terminal)
                with self.assertRaises(ValueError):cancel_permanent(service,case)
                self.assertEqual(service.sent,[])


if __name__=='__main__':unittest.main()
