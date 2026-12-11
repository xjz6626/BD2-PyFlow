"""Exact partial-refresh/roster rejection recovery; no live game IO."""
import hashlib
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from assistant_permanent_combat import ModeLedger
from assistant_permanent_recovery import reconcile_permanent
from assistant_totalwar_rejection import DIRECT_READS
from battle_engine.inputs import clone
from battle_engine.native_pve import encoded
from permanent_combat_rules import signature

CONTEXT = dict(account='offline-owner', data_version='offline-tables')
CURRENT = ('PackInfo','PackInGameInfo','TotalWarInfo','TotalWarDeckInfo',
           'CharInfo','CostumeInfo','EquipInfo','CharAwakeInfo','BattleVerifyState')


class Service:
    def __init__(self, directory, baseline):
        self.api = NS(client=NS(directory=Path(directory), state_context=dict(CONTEXT)))
        self.baseline, self.reads, self.mutations = baseline, [], []
    def read(self, name, **params):
        self.reads.append((name,params))
        return clone(self.baseline[name])
    def mutation(self, name, **params):
        self.mutations.append(name)
        raise AssertionError('No game mutation permitted')


class TotalWarStartRejectionTests(unittest.TestCase):
    def create(self, root):
        root = Path(root)
        baseline = {n:getattr(pb,n+'Response')() for n in DIRECT_READS}
        baseline['BattleVerifyState'].state = 3
        baseline['PackInfo'].pack_info.add(id=3005)
        baseline['TotalWarInfo'].engine_type = pb.BATTLE_ENGINE_V2
        for ident in (21,22,23): baseline['CostumeInfo'].costume_info.add(inven_index=ident)
        for ident,play in ((21,0),(22,1)):
            baseline['TotalWarDeckInfo'].deck_info.add(inven_index=ident,char_inven_index=11,play_type=play)
        baseline['TotalWarDeckInfo'].contents_item_info.add(char_inven_index=11)
        refresh = pb.AllCharRefreshResponse(buff_stat_info=[dict(stat_type=1,stat_value=10)])
        start = pb.TotalWarBattleStartRequest(battle_index=1,red_char_info=[dict(id=96000)],
            blue_char_info=[dict(costume_inven_index=21,inven_index=11),
                            dict(costume_inven_index=22,inven_index=11,total_war_play_type=1)])
        rows = []
        for i,name in enumerate((*DIRECT_READS,'AllCharRefresh','TotalWarBattleStart'),1):
            rejected = name == 'TotalWarBattleStart'; prefix = f'{i:03d}-{name}'
            request = clone(start) if rejected else pb.PackInGameInfoRequest(pack_id=3005) if name == 'PackInGameInfo' else getattr(pb,name+'Request')()
            request.seq=100+i
            (root/(prefix+'.request.private.pb')).write_bytes(request.SerializeToString())
            response = None if rejected else refresh if name == 'AllCharRefresh' else baseline[name]
            if response is not None: (root/(prefix+'.response.private.pb')).write_bytes(response.SerializeToString())
            error = 'Not match cheer char list length. (client = 1, server(not in attack list) = 2)' if rejected else ''
            rows.append(dict(path='/'+name,prefix=prefix,status='returned',decoded=not rejected,
                transport=dict(path='/'+name,request_seq=100+i,http_status=200,error_type=-8 if rejected else 0,
                    error_message=error,packet_code=243 if rejected else 0,server_now_time=123456,
                    response_bytes=0 if rejected else len(response.SerializeToString()))))
        (root/'ledger.private.json').write_text(json.dumps(rows),'utf8')
        (root/'013-TotalWarBattleStart.wire-response.private.txt').write_text(json.dumps(dict(
            errorType=-8,packetCode=243,errorMessage=error,length=0,data='',serverNowTime=123456,notify=None)),'utf8')
        service=Service(root,baseline); ledger=ModeLedger(service,'totalwar_battle'); ledger.context_file(dict(parameters={}))
        service.mutation=lambda name,**params:clone(refresh)
        ledger.send('AllCharRefresh')
        service.mutation=lambda *a,**k:(_ for _ in ()).throw(AssertionError('Explicit reject'))
        with self.assertRaises(AssertionError): ledger.send('TotalWarBattleStart',**{f.name:v for f,v in start.ListFields()})
        data=dict(runtime=dict(mode=18,pack_id=3005,totalwar_deck=encoded(baseline['TotalWarDeckInfo']),totalwar_info=encoded(baseline['TotalWarInfo'])),
            party=dict(raw_messages={n:encoded(baseline[n])for n in ('CharInfo','CostumeInfo','EquipInfo','CharAwakeInfo')}))
        (root/'native-input.private.json').write_text(json.dumps(data),'utf8')
        (root/'permanent-totalwar-context.private.json').write_text(json.dumps(dict(
            context=CONTEXT,native_input_sha256=signature(data),entry_kind='totalwar_direct_start')),'utf8')
        return baseline,dict(name='totalwar_battle',parameters={},evidence=str(root),**CONTEXT)

    def test_acknowledged_refresh_remains_partial_and_originals_untouched(self):
        with tempfile.TemporaryDirectory()as source,tempfile.TemporaryDirectory()as target:
            baseline,case=self.create(source)
            before={p.name:hashlib.sha256(p.read_bytes()).hexdigest()for p in Path(source).iterdir()}
            service=Service(target,baseline); result=reconcile_permanent(service,case)
            self.assertTrue(result['resolved']); self.assertEqual(result['status'],'partial_completed_rejected')
            self.assertTrue(result['collection_refresh_completed']); self.assertTrue(result['battle_not_started'])
            self.assertEqual(result['original_successful_mutations'],1); self.assertEqual(result['mutation_requests_sent'],0)
            self.assertFalse(result['can_resume']); self.assertEqual(len(service.reads),9); self.assertEqual(service.mutations,[])
            self.assertEqual(before,{p.name:hashlib.sha256(p.read_bytes()).hexdigest()for p in Path(source).iterdir()})
            proof=json.loads((Path(target)/'permanent-totalwar-start-rejection-recovery.private.json').read_text('utf8'))
            self.assertEqual(proof['excluded_derived_files'],['totalwar-failure.private.json'])

    def test_each_current_surface_change_refuses_resolution(self):
        for name in CURRENT:
            with self.subTest(name=name),tempfile.TemporaryDirectory()as source,tempfile.TemporaryDirectory()as target:
                baseline,case=self.create(source)
                if name=='BattleVerifyState':baseline[name].state=1
                elif name=='PackInfo':baseline[name].pack_info[0].is_retry=True
                elif name=='PackInGameInfo':baseline[name].has_active_battle=True
                elif name=='TotalWarInfo':baseline[name].engine_type=0
                elif name=='TotalWarDeckInfo':baseline[name].deck_info[0].play_type=1
                elif name=='CharInfo':baseline[name].char_info.add(inven_index=100)
                elif name=='CostumeInfo':baseline[name].costume_info.add(inven_index=100)
                elif name=='EquipInfo':baseline[name].equip_info.add(inven_index=100)
                else:baseline[name].char_awake_info.add(unique_char_id=100)
                service=Service(target,baseline)
                with self.assertRaises(ValueError):reconcile_permanent(service,case)
                self.assertEqual(service.mutations,[])

    def test_passive_reputation_uses_exact_typed_server_clock(self):
        for elapsed,clock,valid in ((104,128000,True),(99,128000,False),(106,128000,False),(104,None,False)):
            with self.subTest(elapsed=elapsed,clock=clock),tempfile.TemporaryDirectory()as source,tempfile.TemporaryDirectory()as target:
                baseline,case=self.create(source); root=Path(source)
                before=pb.PackInGameInfoResponse(reputation_info=[dict(group_id=1,state=1,elapsed_seconds=100)])
                (root/'003-PackInGameInfo.response.private.pb').write_bytes(before.SerializeToString())
                after=clone(before);after.reputation_info[0].elapsed_seconds=elapsed
                baseline['PackInGameInfo']=after
                service=Service(target,baseline)
                if clock is not None:
                    prefix='001-PackInGameInfo'
                    (Path(target)/(prefix+'.response.private.pb')).write_bytes(after.SerializeToString())
                    service.api.client.rows=[dict(path='/PackInGameInfo',prefix=prefix,status='returned',decoded=True,
                        transport=dict(http_status=200,error_type=0,server_now_time=clock))]
                if valid:
                    result=reconcile_permanent(service,case)
                    self.assertTrue(result['checks']['reputation_passive_elapsed_within_server_interval'])
                else:
                    from game_workflows import WorkflowFailure
                    with self.assertRaises(WorkflowFailure):reconcile_permanent(service,case)
                self.assertEqual(service.mutations,[])

    def test_ambiguous_originals_never_unlock(self):
        for change in ('wire_error','wire_message','wire_data','missing_wire','success_receipt','refresh_receipt','seq','account','version','same_directory'):
            with self.subTest(change=change),tempfile.TemporaryDirectory()as source,tempfile.TemporaryDirectory()as target:
                baseline,case=self.create(source);root=Path(source)
                path=root/'013-TotalWarBattleStart.wire-response.private.txt';wire=json.loads(path.read_text('utf8'))
                if change.startswith('wire_'):
                    wire[dict(wire_error='errorType',wire_message='errorMessage',wire_data='data')[change]]=0 if change=='wire_error' else 'different'
                    path.write_text(json.dumps(wire),'utf8')
                elif change=='missing_wire':path.unlink()
                elif change=='success_receipt':(root/'013-TotalWarBattleStart.response.private.pb').write_bytes(b'')
                elif change=='refresh_receipt':(root/'permanent-001-AllCharRefresh-response.private.pb').unlink()
                elif change=='seq':(root/'013-TotalWarBattleStart.request.private.pb').write_bytes(pb.TotalWarBattleStartRequest(seq=999).SerializeToString())
                elif change=='account':case['account']='wrong'
                elif change=='version':case['data_version']='wrong'
                service=Service(source if change=='same_directory'else target,baseline)
                with self.assertRaises((ValueError,OSError)):reconcile_permanent(service,case)
                self.assertEqual(service.mutations,[])


if __name__=='__main__':unittest.main()
