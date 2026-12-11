"""Authoritative dispatch payment, selected targets and restart recovery."""
import copy
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
sys.path.insert(0,str(Path(__file__).resolve().parent))
import protos_pb2 as pb
from assistant_field_tasks import run, plan, normalize, reconcile,JOURNAL,RECOVERY
from game_workflows import WorkflowFailure
from test_routine_tasks import EvidenceAssistant,NOW


class DispatchAssistant(EvidenceAssistant):
    def __init__(self,directory):
        super().__init__([],directory)
        self.chars=pb.CharInfoResponse(char_info=[dict(inven_index=10,id=1,hp=100,talent_level=1)])
        self.dispatches=pb.DispatchInfoResponse()
        self.items=pb.ItemInfoResponse(item_info=[dict(item_unique_id=1,type=8,item_id=2,item_count=5)])
        self.catalyst=1000;self.receipts=[];self.refresh_calls=[]
        self.bad_charge=False;self.bad_start=False;self.bad_claim=False;self.fail_after_send=False;self.reject=False
        self.pack_id=3009;self.active_pack=0;self.pack_owned=True;self.active_battle=False;self.position=dict(MapId=30091)
        self.api.client.managed_refresh_wallet=self.refresh
        self.tables.data.update(CharTable={1:NS(talentId=18)},TalentTable={18:NS(classType=18,talentSkillGroupId=18,growthGroupId=18)},
            TalentSkillTable={(18,1):NS(groupId=18,id=1,classType=18,catalystValue=50,valueList=[1,2,3],getExp=0)},
            TalentGrowthTable={(18,1):NS(groupId=18,id=1,needExp=100)},PackTable={3009:NS(id=3009)},
            DispatchTable={i:NS(id=i,prefabName='pet'+str(i),dispatchTime=79200) for i in (1,2,3)})

    def record(self,name,params,response):
        seq=100+len(self.api.client.rows)
        prefix=f'wallet-refresh-{len(self.refresh_calls):04d}/login'if name=='LoginUser'else f'{seq}-{name}'
        row=dict(path='/'+name,prefix=prefix,status='returned',decoded=True,
            transport=dict(path='/'+name,request_seq=seq,http_status=200,error_type=0,packet_code=0))
        directory=Path(self.api.client.directory);target=directory/prefix;target.parent.mkdir(parents=True,exist_ok=True)
        (directory/(prefix+'.request.private.pb')).write_bytes(getattr(pb,name+'Request')(seq=seq,**params).SerializeToString())
        (directory/(prefix+'.response.private.pb')).write_bytes(response.SerializeToString())
        self.api.client.rows.append(row)
        (directory/'ledger.private.json').write_text(json.dumps(self.api.client.rows),'utf-8')

    def refresh(self,phase):
        self.refresh_calls.append(phase);self.active_pack=0
        user=pb.UserDBInfo(owner_index=100,catalyst=self.catalyst,last_play_pack_id=self.pack_id)
        self.record('LoginUser',{},pb.LoginUserResponse(user_info=user))
        return user

    def read(self,name,**params):
        if name not in ('CharInfo','DispatchInfo','ItemInfo','PackInfo','PackInGameInfo'):return super().read(name,**params)
        self.calls.append((name,copy.deepcopy(params)))
        if name==self.fail_read:raise WorkflowFailure(name)
        if name=='PackInfo':response=pb.PackInfoResponse(pack_info=[dict(id=self.pack_id)]if self.pack_owned else[])
        elif name=='PackInGameInfo':
            assert params==dict(pack_id=self.pack_id);self.active_pack=self.pack_id
            response=pb.PackInGameInfoResponse(position=json.dumps(self.position),has_active_battle=self.active_battle)
        else:response=copy.deepcopy({'CharInfo':self.chars,'DispatchInfo':self.dispatches,'ItemInfo':self.items}[name])
        # Every query gets a new observation clock; end times stay stable.
        if name=='DispatchInfo':
            for r in response.dispatch_info:r.server_now_time=self.now+3
        self.record(name,params,response);return response

    def mutation(self,name,**params):
        self.pending=True;self.calls.append((name,copy.deepcopy(params)))
        if name=='TalentSkillUse':assert self.active_pack==self.pack_id>0
        if self.reject and name=='TalentSkillUse':
            self.record(name,params,pb.TalentSkillUseResponse());row=self.api.client.rows[-1]
            row.update(decoded=False);row['transport']['error_type']=10
            directory=Path(self.api.client.directory)
            (directory/(row['prefix']+'.response.private.pb')).unlink()
            (directory/(row['prefix']+'.wire-response.private.txt')).write_text(json.dumps(dict(errorType=10,packetCode=0,length=0,data='')),'utf-8')
            (directory/'ledger.private.json').write_text(json.dumps(self.api.client.rows),'utf-8')
            raise WorkflowFailure('TalentSkillUse explicit rejection',reconciliation_required=True)
        if name=='CharHealing':
            self.catalyst-=10*len(params['char_inven'])
            response=pb.CharHealingResponse()
            for char in self.chars.char_info:
                if char.inven_index in params['char_inven']:
                    char.hp=1
                    response.char_info.add().CopyFrom(char)
        elif name=='DispatchReward':
            for ident in params['dispatch_id']:
                row=next(r for r in self.dispatches.dispatch_info if r.id==ident)
                self.dispatches.dispatch_info.remove(row)
            if not self.bad_claim:self.items.item_info[0].item_count+=2
            response=pb.DispatchRewardResponse(item_info=[dict(type=8,item_id=2,item_count=2)])
        elif name=='TalentSkillUse':
            response=pb.TalentSkillUseResponse()
            for ident in params['object_id']:
                # The real server can finish at the next daily reset, sooner
                # than DispatchTable's full maximum duration.
                row=pb.DispatchDBInfo(id=ident,server_now_time=self.now,end_time=self.now+3600000)
                response.dispatch_info.add().CopyFrom(row)
                if not self.bad_start:self.dispatches.dispatch_info.add().CopyFrom(row)
            self.catalyst-=0 if self.bad_charge else 50*len(params['object_id'])
        else:raise AssertionError(name)
        self.record(name,params,response)
        if self.fail_after_send:self.fail_read='DispatchInfo'
        return response

    def mutations(self):
        return [(n,p) for n,p in self.calls if n in ('DispatchReward','TalentSkillUse')]


class FieldDispatchTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.a=DispatchAssistant(self.temp.name)
        self.value=dict(character=10,ids=[1,2],restart_completed=False,max_catalyst=100,reserve_catalyst=100)

    def test_finite_selection_exact_catalyst_and_server_reset_end(self):
        result=run(self.a,self.value)
        self.assertEqual(result['cost'],100);self.assertEqual(self.a.catalyst,900)
        self.assertEqual(self.a.mutations(),[('TalentSkillUse',dict(inven_index=10,object_id=[1,2],food_index=0))])
        self.assertFalse(self.a.pending)
        names=[r['path'].lstrip('/')for r in self.a.api.client.rows]
        at=names.index('TalentSkillUse')
        self.assertEqual(names[at-7:at],['LoginUser','CharInfo','DispatchInfo','ServerNowTime','ItemInfo','PackInfo','PackInGameInfo'])

    def test_revives_only_selected_dispatcher_and_preserves_catalyst_reserve(self):
        a=self.a
        a.chars.char_info[0].hp=0
        a.chars.char_info.add(inven_index=20,id=2,hp=100,talent_level=1)
        a.tables.data['CharTable']={1:NS(talentId=18,type=0,usePackTemporary=0),2:NS(talentId=10,type=0,usePackTemporary=0)}
        a.tables.data['TalentTable'][10]=NS(classType=10,talentSkillGroupId=10,growthGroupId=10,banPackId=[])
        a.tables.data['TalentSkillTable'][(10,1)]=NS(classType=10,catalystValue=10,groupId=10,getExp=0)
        a.tables.data['PackTable'][3009].packType=0
        value=dict(self.value,max_catalyst=110)
        a.catalyst=209
        with self.assertRaisesRegex(ValueError,'补血需 10'):run(a,value)
        self.assertFalse(a.mutations())
        self.assertEqual(a.chars.char_info[0].hp,0)
        a.catalyst=210
        run(a,value)
        self.assertEqual([name for name,_ in a.calls if name in ('CharHealing','TalentSkillUse')],['CharHealing','TalentSkillUse'])
        self.assertEqual(a.catalyst,100)

    def test_missing_pack_ownership_or_unfinished_battle_blocks_before_dispatch(self):
        for key,value in [('pack_id',0),('pack_owned',False),('active_battle',True)]:
            with self.subTest(key=key):
                a=DispatchAssistant(Path(self.temp.name)/key);setattr(a,key,value)
                with self.assertRaises(ValueError):run(a,self.value)
                self.assertEqual(a.mutations(),[])

    def test_later_login_invalidates_dispatch_pack_precondition(self):
        read=self.a.read
        def reset(name,**params):
            response=read(name,**params)
            if name=='PackInGameInfo':self.a.refresh('unexpected_login')
            return response
        self.a.read=reset
        with self.assertRaisesRegex(ValueError,'后续登录失效'):run(self.a,self.value)
        self.assertEqual(self.a.mutations(),[])

    def rejected(self,legacy=False):
        self.a.reject=True
        with self.assertRaises(WorkflowFailure):run(self.a,self.value)
        directory=Path(self.temp.name);journal=json.loads((directory/JOURNAL).read_text('utf-8'))
        rows=json.loads((directory/'ledger.private.json').read_text('utf-8'))
        if legacy:
            context=journal['current']['context']
            for key in ('characters','items_before','pack_context','exp_cap','exp_limit'):context.pop(key,None)
            rows=[r for r in rows if r['path']not in ('/PackInfo','/PackInGameInfo','/ItemInfo')]
            journal['current']['ledger_start']=len(rows)-1
            (directory/JOURNAL).write_text(json.dumps(journal),'utf-8');(directory/'ledger.private.json').write_text(json.dumps(rows),'utf-8')
        self.a.api.client.directory=directory/'recovery';self.a.api.client.directory.mkdir()
        self.a.api.client.rows=[];self.a.reject=False
        case=dict(evidence=str(directory),account='offline-test-account',data_version='offline-v1',parameters=copy.deepcopy(self.value))
        return case,journal,rows

    def test_explicit_rejected_dispatch_recovers_zero_effect_preserving_all_original_files(self):
        for legacy in (False,True):
            with self.subTest(legacy=legacy):
                self.setUp();case,_,_=self.rejected(legacy);source=Path(case['evidence'])
                originals={str(p.relative_to(source)):p.read_bytes()for p in source.rglob('*')if p.is_file()}
                result=reconcile(self.a,case)
                self.assertTrue(result['resolved']);self.assertEqual(result['status'],'rejected_no_effect')
                self.assertEqual(result['mutation_requests_sent'],0);self.assertEqual(len(self.a.mutations()),1);self.assertFalse(self.a.pending)
                self.assertTrue(all((source/n).read_bytes()==data for n,data in originals.items()))
                proof=json.loads((Path(self.a.api.client.directory)/RECOVERY).read_text('utf-8'))
                self.assertEqual(proof['catalyst_before'],proof['catalyst_after'])
                self.assertEqual(proof['item_inventory'],'not_a_dispatch_start_input_or_output_class18'if legacy else'full_original_snapshot_unchanged')

    def test_rejected_dispatch_requires_original_typed_request_rejection_and_plan(self):
        for change in ('sequence','request_object','request_food','request_hash','journal_cost','journal_character','journal_targets','journal_catalyst','http','code','packet','nonempty','duplicate','later_write','login_after_pack','pack_context'):
            with self.subTest(change=change):
                self.setUp();case,journal,rows=self.rejected();source=Path(case['evidence'])
                record=journal['current'];row=rows[-1];prefix=row['prefix']
                request_path=source/(prefix+'.request.private.pb');q=pb.TalentSkillUseRequest.FromString(request_path.read_bytes())
                wire_path=source/(prefix+'.wire-response.private.txt');wire=json.loads(wire_path.read_text('utf-8'))
                if change=='sequence':q.seq+=1
                elif change=='request_object':q.object_id[0]=3
                elif change=='request_food':q.food_index=1
                elif change=='request_hash':record['request_sha256']='0'*64
                elif change=='journal_cost':record['context']['expected_cost']+=1
                elif change=='journal_character':journal['parameters']['character']+=1
                elif change=='journal_targets':journal['frozen_ids']=[3]
                elif change=='journal_catalyst':record['context']['catalyst_before']+=1
                elif change=='http':row['transport']['http_status']=500
                elif change=='code':row['transport']['error_type']=11
                elif change=='packet':wire['packetCode']=1
                elif change=='nonempty':wire['data']='AA=='
                elif change=='duplicate':rows.append(copy.deepcopy(row))
                elif change=='later_write':rows.append(dict(path='/Alchemy'))
                elif change=='login_after_pack':rows.insert(len(rows)-1,copy.deepcopy(next(r for r in reversed(rows)if r['path']=='/LoginUser')))
                else:record['context']['pack_context']['position']['MapId']+=1
                request_path.write_bytes(q.SerializeToString());wire_path.write_text(json.dumps(wire),'utf-8')
                (source/JOURNAL).write_text(json.dumps(journal),'utf-8');(source/'ledger.private.json').write_text(json.dumps(rows),'utf-8')
                with self.assertRaises((ValueError,WorkflowFailure)):reconcile(self.a,case)
                self.assertTrue(self.a.pending);self.assertEqual(len(self.a.mutations()),1)

    def test_rejected_dispatch_changed_effect_surface_or_full_new_inventory_keeps_lock(self):
        for change in ('catalyst','characters','dispatch','items','owner','version','parameters'):
            with self.subTest(change=change):
                self.setUp();case,_,_=self.rejected()
                if change=='catalyst':self.a.catalyst-=1
                elif change=='characters':self.a.chars.char_info[0].talent_exp+=1
                elif change=='dispatch':self.a.dispatches.dispatch_info.add(id=3,end_time=NOW+60000)
                elif change=='items':self.a.items.item_info[0].item_count+=1
                elif change=='owner':self.a.api.client.owner_index+=1
                elif change=='version':case['data_version']='other'
                else:case['parameters']['ids']=[3]
                with self.assertRaises((ValueError,WorkflowFailure)):reconcile(self.a,case)
                self.assertTrue(self.a.pending);self.assertEqual(len(self.a.mutations()),1)

    def test_ordinary_character_negative_expiry_sentinel_remains_eligible(self):
        self.a.chars.char_info[0].expiry_time=-32400000
        self.assertEqual(plan(self.a,self.value)['expected_cost'],100)
        self.assertEqual(run(self.a,self.value)['cost'],100)

    def test_positive_expired_character_stays_ineligible(self):
        self.a.chars.char_info[0].expiry_time=NOW-1
        with self.assertRaisesRegex(ValueError,'到期'):plan(self.a,self.value)
        self.assertEqual(self.a.mutations(),[])

    def test_budget_and_reserve_reject_before_send(self):
        for changes in (dict(max_catalyst=99),dict(reserve_catalyst=950)):
            with self.subTest(changes=changes):
                with self.assertRaises(ValueError):run(self.a,dict(self.value,**changes))
                self.assertEqual(self.a.mutations(),[])

    def test_current_running_target_is_preserved_and_not_charged(self):
        self.a.dispatches.dispatch_info.add(id=1,end_time=NOW+50000)
        result=run(self.a,self.value)
        self.assertEqual(result['cost'],50);self.assertEqual(result['running'],[1])
        self.assertEqual(self.a.mutations()[0][1]['object_id'],[2])

    def test_all_running_is_noop_without_wallet_refresh(self):
        for i in (1,2):self.a.dispatches.dispatch_info.add(id=i,end_time=NOW+50000)
        self.assertTrue(run(self.a,self.value)['skipped'])
        self.assertEqual(self.a.refresh_calls,[]);self.assertEqual(self.a.mutations(),[])

    def test_restart_requires_explicit_option(self):
        self.a.dispatches.dispatch_info.add(id=1,end_time=NOW-1)
        with self.assertRaises(ValueError):run(self.a,self.value)
        self.assertEqual(self.a.mutations(),[])

    def test_restart_claims_only_selected_due_then_dispatches_once(self):
        self.a.dispatches.dispatch_info.add(id=1,end_time=NOW-1)
        self.a.dispatches.dispatch_info.add(id=3,end_time=NOW-1)
        result=run(self.a,dict(self.value,restart_completed=True))
        self.assertEqual(self.a.mutations()[0],('DispatchReward',{'dispatch_id':[1]}))
        self.assertEqual([n for n,_ in self.a.mutations()],['DispatchReward','TalentSkillUse'])
        self.assertEqual(next(r.end_time for r in self.a.dispatches.dispatch_info if r.id==3),NOW-1)
        self.assertEqual(len(result['completed']),2)

    def test_bad_reward_delta_stops_before_restart(self):
        self.a.dispatches.dispatch_info.add(id=1,end_time=NOW-1);self.a.bad_claim=True
        with self.assertRaises(WorkflowFailure):run(self.a,dict(self.value,restart_completed=True))
        self.assertTrue(self.a.pending);self.assertEqual(len(self.a.mutations()),1)

    def test_bad_charge_or_missing_start_remains_locked_no_retry(self):
        for flag in ('bad_charge','bad_start'):
            with self.subTest(flag=flag):
                a=DispatchAssistant(Path(self.temp.name)/flag);setattr(a,flag,True)
                with self.assertRaises(WorkflowFailure):run(a,self.value)
                self.assertTrue(a.pending);self.assertEqual(len(a.mutations()),1)

    def test_wallet_refresh_rechecks_frozen_targets(self):
        original=self.a.refresh
        def refresh(phase):
            if phase=='dispatch_start_precheck':self.a.dispatches.dispatch_info.add(id=1,end_time=NOW+50000)
            return original(phase)
        self.a.api.client.managed_refresh_wallet=refresh
        with self.assertRaises(ValueError):run(self.a,self.value)
        self.assertEqual(self.a.mutations(),[])

    def test_readonly_recovery_original_received_start(self):
        self.a.fail_after_send=True
        with self.assertRaises(WorkflowFailure):run(self.a,self.value)
        self.a.fail_read=None;n=len(self.a.mutations())
        result=reconcile(self.a,dict(evidence=self.temp.name,account='offline-test-account',data_version='offline-v1'))
        self.assertTrue(result['resolved']);self.assertEqual(result['mutation_requests_sent'],0)
        self.assertEqual(len(self.a.mutations()),n);self.assertFalse(self.a.pending)

    def test_recovery_identity_or_request_drift_retains_lock(self):
        self.a.fail_after_send=True
        with self.assertRaises(WorkflowFailure):run(self.a,self.value)
        self.a.fail_read=None
        case=dict(evidence=self.temp.name,account='wrong',data_version='offline-v1')
        with self.assertRaises(ValueError):reconcile(self.a,case)
        self.assertTrue(self.a.pending);self.assertEqual(len(self.a.mutations()),1)

    def test_normalization_rejects_duplicate_and_defaults_to_zero_spend(self):
        def integer(v,minimum=0,maximum=2**63-1):
            n=int(v)
            if isinstance(v,bool) or not minimum<=n<=maximum:raise ValueError()
            return n
        self.assertEqual(normalize({'character':'10','ids':['1']},integer)['max_catalyst'],0)
        with self.assertRaises(ValueError):normalize({'character':10,'ids':[1,1]},integer)


if __name__=='__main__':unittest.main()
