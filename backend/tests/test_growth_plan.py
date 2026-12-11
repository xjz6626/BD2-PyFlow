"""Table-backed development targets, cost gates, and no-resend reconciliation."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from assistant_growth_plan import (normalize_growth,compile_growth,read_growth,
    growth_fingerprint,growth_options,run_growth,reconcile_growth,view,JOURNAL,REJECTED_PROOF)
from assistant_service import integer
from asset_plan_common import costs,payment
from game_catalog import NameCatalog
from game_workflows import WorkflowFailure


class GrowthService:
    def __init__(self,catalog,directory,char,costume):
        self.catalog=catalog;self.tables=catalog.tables;self.char=deepcopy(char);self.costume=deepcopy(costume)
        self.gold=10**9;self.materials={};self.sent=[];self.pending=False;self.unknown=False;self.wrong=False
        self.api=type('API',(),{'client':type('Client',(),{'directory':directory,'state_context':dict(account='a',data_version='v')})()})()
        self.api.client.managed_refresh_wallet=lambda _:pb.UserDBInfo(gold=self.gold)
        self.progress=lambda *a:None;self.stopped=lambda:False
    def read(self,name):
        if name=='CharInfo':return pb.CharInfoResponse(char_info=[self.char])
        if name=='CostumeInfo':return pb.CostumeInfoResponse(costume_info=[self.costume])
        if name=='CharAwakeInfo':return pb.CharAwakeInfoResponse()
        if name=='ServerNowTime':return pb.ServerNowTimeResponse(server_time=1000)
        if name=='ItemInfo':return pb.ItemInfoResponse(item_info=[pb.ItemDBInfo(type=int(k.split(':')[0]),item_id=int(k.split(':')[1]),item_count=n,item_unique_id=i+1,expiry_time=-32400000)for i,(k,n)in enumerate(self.materials.items())])
        raise AssertionError(name)
    def mutation(self,name,**params):
        self.pending=True;self.sent.append((name,params))
        for item in params.get('item_info',params.get('item_material_info',params.get('holy_water_info',params.get('use_item_info',[])))):
            key=f'{item.type}:{item.item_id}'
            if item.type==4:self.gold-=item.item_count
            else:self.materials[key]-=item.item_count
        if name=='CostumeUpgrade':self.costume.level+=1;response=pb.CostumeUpgradeResponse()
        elif name=='CharClassUp':
            self.char.id=self.tables.get('CharTable',self.char.id).nextCharId
            response=pb.CharClassUpResponse(char_info=self.char)
        elif name=='CharLevelUp':
            xp=sum(self.tables.get('ResourceTable',i.item_id).magicValue*i.item_count for i in params['holy_water_info'])+self.char.exp
            growth=self.tables.get('CharGrowthTable',self.tables.get('CharTable',self.char.id).charGrowthId)
            while self.char.level<growth.maxLevel:
                need=self.tables.get('CharLevelTable',(growth.charLevelGroupId,self.char.level)).levelupExp
                if xp<need:break
                self.char.level+=1;xp-=need
            self.char.exp=xp if self.char.level<growth.maxLevel else 0
            response=pb.CharLevelUpResponse(char_info=self.char)
        else:raise AssertionError(name)
        if self.wrong:self.costume.burst_level+=1
        if self.unknown:raise WorkflowFailure('lost development response',reconciliation_required=True)
        return response
    def verified(self,name,result,checks):self.pending=False;return result


class GrowthTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.catalog=NameCatalog();cls.tables=cls.catalog.tables
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        row=next(r for r in self.tables.rows('CharTable').values()if not r.type and not r.usePackTemporary and r.nextCharId and self.tables.get('CharGrowthTable',r.charGrowthId).maxLevel==20)
        cr=next(r for r in self.tables.rows('CostumeTable').values()if r.useUniqueCharId==row.uniqueCharId and r.maxLevel>=2)
        self.char=pb.CharDBInfo(inven_index=11,id=row.id,level=1,talent_level=1,expiry_time=-32400000)
        self.costume=pb.CostumeDBInfo(inven_index=22,id=cr.id,level=0)
        self.service=GrowthService(self.catalog,self.temp.name,self.char,self.costume)
    def params(self,actions,**kw):
        raw=dict(expected=growth_fingerprint(read_growth(self.service),self.tables),actions=actions,gold_budget=10**8,material_budget={k:10**8 for k in self.service.materials})
        raw.update(kw);return normalize_growth(raw,integer)
    def fund(self,cost):
        for k,n in cost.items():
            if k!='4:0':self.service.materials[k]=self.service.materials.get(k,0)+n*10
    def compile(self,params):return compile_growth(read_growth(self.service),self.tables,params,self.service.read('ItemInfo'),1000)
    def test_costume_upgrade_executes_to_fixed_target_with_exact_materials(self):
        cr=self.tables.get('CostumeTable',self.costume.id)
        for level in (1,2):self.fund(costs(self.tables.get('CostumeGrowthTable',(cr.growthGroupId,level)),'growthItem'))
        result=run_growth(self.service,self.params([dict(kind='costume',costume=22,target=2)]))
        self.assertEqual(result['completed'],2);self.assertEqual(self.service.costume.level,2)
        self.assertEqual([n for n,_ in self.service.sent],['CostumeUpgrade']*2)
    def test_full_plan_material_shortfall_sends_nothing(self):
        p=self.params([dict(kind='costume',costume=22,target=2)])
        with self.assertRaises(ValueError):run_growth(self.service,p)
        self.assertFalse(self.service.sent)
    def test_zero_budget_cannot_buy_growth(self):
        cr=self.tables.get('CostumeTable',self.costume.id)
        self.fund(costs(self.tables.get('CostumeGrowthTable',(cr.growthGroupId,1)),'growthItem'))
        with self.assertRaises(ValueError):run_growth(self.service,self.params([dict(kind='costume',costume=22,target=1)],material_budget={}))
        self.assertFalse(self.service.sent)
    def test_phase_leveling_then_class_then_next_level(self):
        self.service.char.level=19;self.service.materials={'8:7':10000,'8:8':10000,'8:9':10000}
        growth=self.tables.get('CharGrowthTable',self.tables.get('CharTable',self.char.id).charGrowthId)
        self.fund(costs(growth,'classupItem'))
        p=self.params([dict(kind='level',character=11,target=21)])
        plan=self.compile(p)
        self.assertEqual([s['route']for s in plan['steps']],['CharLevelUp','CharClassUp','CharLevelUp'])
        run_growth(self.service,p)
        self.assertGreaterEqual(self.service.char.level,21)
        self.assertEqual(self.service.char.id,self.tables.get('CharTable',self.char.id).nextCharId)
    def test_class_before_cap_is_rejected(self):
        with self.assertRaises(ValueError):self.compile(self.params([dict(kind='class',character=11)]))
    def test_positive_expiry_still_blocks_temporary_character(self):
        self.service.char.expiry_time=1000
        with self.assertRaisesRegex(ValueError,'常驻'):self.compile(self.params([dict(kind='class',character=11)]))
    def test_payment_uses_positive_expiry_before_negative_and_zero_sentinels(self):
        items=pb.ItemInfoResponse(item_info=[pb.ItemDBInfo(type=8,item_id=7,item_unique_id=i,item_count=1,expiry_time=expiry)for i,expiry in [(1,-32400000),(2,0),(3,1100),(4,999)]])
        selected=payment(dict(items=items,now=1000),{'8:7':3})
        self.assertEqual([r.item_unique_id for r in selected],[3,1,2])
    def test_talent_experience_is_a_required_gate(self):
        row=next(r for r in self.tables.rows('CharTable').values()if self.tables.get('TalentTable',r.talentId).maxLevel>1 and not r.type and not r.usePackTemporary)
        self.service.char.id=row.id
        with self.assertRaisesRegex(ValueError,'经验'):self.compile(self.params([dict(kind='talent',character=11,target=2)]))
    def test_skill_nodes_need_real_prerequisites_and_correct_owner(self):
        nodes=[n for n in self.tables.rows('CostumeNodeTable').values()if n.groupId==self.costume.id and n.conditionNodeId]
        self.assertTrue(nodes)
        with self.assertRaises(ValueError):self.compile(self.params([dict(kind='nodes',character=11,costume=22,ids=[nodes[-1].id])]))
    def test_awaken_needs_all_three_full_imprints(self):
        row=self.imprint_character(final=True)
        self.service.char.level=self.tables.get('CharGrowthTable',row.charGrowthId).maxLevel
        with self.assertRaisesRegex(ValueError,'刻印槽'):self.compile(self.params([dict(kind='awaken',character=11)]))
    def imprint_character(self,*,final):
        row=next(r for r in self.tables.rows('CharTable').values()if
            r.uniqueCharId in self.tables.rows('CharAwakeTable')and
            self.tables.get('CharAwakeTable',r.uniqueCharId).active and not r.type and not r.usePackTemporary and
            (r.growthgrade==r.grade)==final)
        self.service.char.id=row.id
        return row
    def test_imprint_rejects_intermediate_cap_and_final_underlevel_before_send(self):
        row=self.imprint_character(final=False)
        self.service.char.level=self.tables.get('CharGrowthTable',row.charGrowthId).maxLevel
        for kind in ('imprint','awaken'):
            action=dict(kind=kind,character=11)
            if kind=='imprint':action['levels']=[0,0,1]
            with self.assertRaisesRegex(ValueError,'全部突破'):run_growth(self.service,self.params([action]))
        row=self.imprint_character(final=True)
        self.service.char.level=self.tables.get('CharGrowthTable',row.charGrowthId).maxLevel-1
        with self.assertRaisesRegex(ValueError,'最终等级'):self.compile(self.params([dict(kind='imprint',character=11,levels=[1,0,0])]))
        self.assertFalse(self.service.sent)
        self.assertFalse(growth_options(self.service)['characters'][0]['can_imprint'])
    def test_imprint_wire_slots_are_one_based_and_total_cost_covers_each_target_level(self):
        row=self.imprint_character(final=True);ar=self.tables.get('CharAwakeTable',row.uniqueCharId)
        self.service.char.level=self.tables.get('CharGrowthTable',row.charGrowthId).maxLevel
        expected={}
        for slot,target in enumerate((1,2,3)):
            imprint=self.tables.get('CharImprintTable',getattr(ar,f'imprintSlot{slot+1}'))
            for ident in imprint.growthId[:target]:
                for k,n in costs(self.tables.get('CharAwakeGrowthTable',ident),'growthItem').items():expected[k]=expected.get(k,0)+n
        self.fund(expected)
        plan=self.compile(self.params([dict(kind='imprint',character=11,levels=[1,2,3])]))
        self.assertEqual(plan['cost'],expected)
        request=pb.CharImprintLevelUpRequest(**plan['steps'][0]['request'])
        self.assertEqual([(v.slot,v.target_level)for v in request.level_up_info],[(1,1),(2,2),(3,3)])
        self.assertTrue(growth_options(self.service)['characters'][0]['can_imprint'])
    def rejected_imprint(self,*,code=-8,historical=True):
        row=self.imprint_character(final=False);ar=self.tables.get('CharAwakeTable',row.uniqueCharId)
        cost=costs(self.tables.get('CharAwakeGrowthTable',self.tables.get('CharImprintTable',ar.imprintSlot3).growthId[0]),'growthItem')
        self.fund(cost);params=self.params([dict(kind='imprint',character=11,levels=[0,0,1])])
        state=read_growth(self.service);items=self.service.read('ItemInfo');before=view(state,self.tables);after=deepcopy(before)
        after['awakening'][str(row.uniqueCharId)]['levels']=[0,0,1]
        wallet={'4:0':self.service.gold,'12:0':0};balances={k:wallet.get(k,self.service.materials.get(k,0))for k in cost}
        record=dict(route='CharImprintLevelUp',cost=cost,before=before,after=after,balances=balances,status='sending',label='角色刻印',server_exp=None)
        request=pb.CharImprintLevelUpRequest(char_inven_index=11,
            level_up_info=[dict(slot=2 if historical else 3,target_level=1)],
            item_info=payment(dict(items=items,now=1000,balances=wallet),cost))
        if not historical:record['request_hex']=request.SerializeToString(deterministic=True).hex()
        source=Path(self.temp.name);rows=[]
        for i,(name,response)in enumerate(list(state.items())+[
                ('ServerNowTime',pb.ServerNowTimeResponse(server_time=1000)),('ItemInfo',items)],1):
            seq=100+i;prefix=f'{i:03d}-{name}'
            (source/(prefix+'.request.private.pb')).write_bytes(getattr(pb,name+'Request')(seq=seq).SerializeToString())
            (source/(prefix+'.response.private.pb')).write_bytes(response.SerializeToString())
            rows.append(dict(path='/'+name,prefix=prefix,status='returned',decoded=True,
                transport=dict(path='/'+name,request_seq=seq,http_status=200,error_type=0)))
        (source/'wallet-refresh-0001').mkdir()
        (source/'wallet-refresh-0001/login.response.private.pb').write_bytes(pb.LoginUserResponse(user_info=pb.UserDBInfo(gold=self.service.gold)).SerializeToString())
        rows.append(dict(path='/LoginUser',prefix='wallet-refresh-0001/login',status='returned',decoded=True,
            transport=dict(http_status=200,error_type=0)))
        request.seq=200;prefix='007-CharImprintLevelUp'
        (source/(prefix+'.request.private.pb')).write_bytes(request.SerializeToString())
        rows.append(dict(path='/CharImprintLevelUp',prefix=prefix,status='returned',decoded=False,
            transport=dict(path='/CharImprintLevelUp',http_status=200,error_type=code,request_seq=200)))
        journal=dict(schema=1,operation='growth_plan',account='a',data_version='v',parameters=params,actions=[record],spent={},status='precheck')
        (source/JOURNAL).write_text(json.dumps(journal),encoding='utf8')
        (source/'ledger.private.json').write_text(json.dumps(rows),encoding='utf8')
        self.recovery=tempfile.TemporaryDirectory();self.addCleanup(self.recovery.cleanup)
        self.service.api.client.directory=self.recovery.name
        return dict(evidence=str(source),parameters=params,account='a',data_version='v'),source,rows
    def test_negative_imprint_business_rejection_proves_zero_effect_without_rewriting_original(self):
        case,source,_=self.rejected_imprint();original={n:(source/n).read_bytes()for n in (JOURNAL,'ledger.private.json')}
        result=reconcile_growth(self.service,case)
        self.assertEqual(result['status'],'rejected_no_effect');self.assertEqual(result['error_type'],-8)
        proof=json.loads((Path(self.recovery.name)/REJECTED_PROOF).read_text('utf8'))
        self.assertTrue(proof['historical_zero_based_slot_request']);self.assertEqual(proof['full_before'],proof['full_after'])
        self.assertEqual(proof['wallet_before'],proof['wallet_after']);self.assertFalse(self.service.sent)
        self.assertEqual(original,{n:(source/n).read_bytes()for n in original})
    def test_positive_rejection_with_correct_one_based_request_is_also_eligible_for_zero_effect_check(self):
        case,_,_=self.rejected_imprint(code=9001,historical=False)
        result=reconcile_growth(self.service,case)
        self.assertEqual(result['status'],'rejected_no_effect');self.assertFalse(self.service.sent)
    def test_rejected_imprint_cannot_hide_unrelated_asset_change_or_payment(self):
        case,_,_=self.rejected_imprint();self.service.costume.burst_level+=1
        with self.assertRaises(WorkflowFailure):reconcile_growth(self.service,case)
        self.assertFalse((Path(self.recovery.name)/REJECTED_PROOF).exists());self.assertFalse(self.service.sent)
    def test_rejected_imprint_changed_gold_keeps_unresolved(self):
        case,_,_=self.rejected_imprint();self.service.gold-=1
        with self.assertRaises(WorkflowFailure):reconcile_growth(self.service,case)
        self.assertFalse((Path(self.recovery.name)/REJECTED_PROOF).exists());self.assertFalse(self.service.sent)
    def test_rejected_imprint_changed_unrelated_item_stack_keeps_unresolved(self):
        case,_,_=self.rejected_imprint();self.service.materials['8:99999']=1
        with self.assertRaises(WorkflowFailure):reconcile_growth(self.service,case)
        self.assertFalse((Path(self.recovery.name)/REJECTED_PROOF).exists());self.assertFalse(self.service.sent)
    def test_rejected_imprint_missing_raw_wallet_or_request_does_not_resolve(self):
        case,source,_=self.rejected_imprint()
        (source/'wallet-refresh-0001/login.response.private.pb').unlink()
        with self.assertRaises(FileNotFoundError):reconcile_growth(self.service,case)
        self.assertFalse((Path(self.recovery.name)/REJECTED_PROOF).exists());self.assertFalse(self.service.sent)
    def test_rejected_imprint_success_payload_or_extra_send_cannot_be_ignored(self):
        case,source,rows=self.rejected_imprint()
        (source/'007-CharImprintLevelUp.response.private.pb').write_bytes(pb.CharImprintLevelUpResponse().SerializeToString())
        with self.assertRaises(WorkflowFailure):reconcile_growth(self.service,case)
        (source/'007-CharImprintLevelUp.response.private.pb').unlink()
        rows.append(dict(path='/CostumeUpgrade',status='raised',decoded=False))
        (source/'ledger.private.json').write_text(json.dumps(rows),encoding='utf8')
        with self.assertRaises(WorkflowFailure):reconcile_growth(self.service,case)
        self.assertFalse((Path(self.recovery.name)/REJECTED_PROOF).exists());self.assertFalse(self.service.sent)
    def test_rejected_imprint_cannot_accept_wrong_typed_payment(self):
        case,source,_=self.rejected_imprint()
        path=source/'007-CharImprintLevelUp.request.private.pb';request=pb.CharImprintLevelUpRequest.FromString(path.read_bytes())
        request.item_info[0].item_count+=1;path.write_bytes(request.SerializeToString())
        with self.assertRaises(WorkflowFailure):reconcile_growth(self.service,case)
        self.assertFalse(self.service.sent)
    def test_code_zero_without_decoded_receipt_is_not_explicit_rejection(self):
        case,_,_=self.rejected_imprint(code=0)
        with self.assertRaises(WorkflowFailure):reconcile_growth(self.service,case)
        self.assertFalse((Path(self.recovery.name)/REJECTED_PROOF).exists());self.assertFalse(self.service.sent)
    def test_inactive_stat_node_cannot_be_skill_locked(self):
        node=next(n for n in self.tables.rows('CostumeNodeTable').values()if n.groupId==self.costume.id and n.nodeType in (1,2))
        self.service.costume.potential_id.append(node.id)
        with self.assertRaises(ValueError):self.compile(self.params([dict(kind='node_lock',costume=22,node=node.id,locked=True)]))
    def test_stale_or_temporary_character_never_sends(self):
        p=self.params([dict(kind='level',character=11,target=2)])
        self.service.char.exp=1
        with self.assertRaises(ValueError):run_growth(self.service,p)
        self.service.char.expiry_time=999999
        with self.assertRaises(ValueError):self.compile(self.params([dict(kind='level',character=11,target=2)]))
        self.assertFalse(self.service.sent)
    def test_unknown_send_reconciles_without_resending(self):
        cr=self.tables.get('CostumeTable',self.costume.id);self.fund(costs(self.tables.get('CostumeGrowthTable',(cr.growthGroupId,1)),'growthItem'))
        p=self.params([dict(kind='costume',costume=22,target=1)]);self.service.unknown=True
        with self.assertRaises(WorkflowFailure):run_growth(self.service,p)
        result=reconcile_growth(self.service,dict(evidence=self.temp.name,parameters=p,account='a',data_version='v'))
        self.assertTrue(result['resolved']);self.assertEqual(len(self.service.sent),1)
    def test_unrelated_growth_change_keeps_pending(self):
        cr=self.tables.get('CostumeTable',self.costume.id);self.fund(costs(self.tables.get('CostumeGrowthTable',(cr.growthGroupId,1)),'growthItem'))
        p=self.params([dict(kind='costume',costume=22,target=1)]);self.service.wrong=True
        with self.assertRaises(WorkflowFailure):run_growth(self.service,p)
        self.assertTrue(self.service.pending);self.assertEqual(len(self.service.sent),1)
    def test_missing_recovery_identity_rejected_before_reads(self):
        cr=self.tables.get('CostumeTable',self.costume.id);self.fund(costs(self.tables.get('CostumeGrowthTable',(cr.growthGroupId,1)),'growthItem'))
        p=self.params([dict(kind='costume',costume=22,target=1)]);run_growth(self.service,p)
        self.service.read=lambda _:(_ for _ in ()).throw(AssertionError('should not read'))
        with self.assertRaises(ValueError):reconcile_growth(self.service,dict(evidence=self.temp.name,parameters=p))
    def test_options_exposes_actual_caps_and_fingerprint(self):
        options=growth_options(self.service)
        self.assertEqual(options['characters'][0]['max_level'],20)
        self.assertEqual(len(options['expected']),64)


if __name__=='__main__':unittest.main()
