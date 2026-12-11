"""Enhancement-rank refinement rules, finite sends and evidence-bound recovery."""
from copy import deepcopy
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/'backend'))
import protos_pb2 as pb
from equipment_rules import equipment_fingerprint
from smelting_rules import normalize_smelt, smelt_quote, smelting_options, upper_cost, verify_smelt
from assistant_smelting import original_receipt, run_smelt, reconcile_smelt, JOURNAL, RECOVERY
from game_workflows import WorkflowFailure


class Tables:
    def rows(self, name):
        return {
            'EquipmentTable': {10: NS(maxLevel=9, grade=1, rankGroupId=10)},
            'EquipmentGradeTable': {1: NS(rankSmeltItemType=[4,8], rankSmeltItemId=[0,10], rankSmeltItemCount=[20,1])},
            'EquipmentRankTable': {(10, pos): NS(rankValue=[pos*i for i in range(1,5)]) for pos in (1,2,3)},
        }[name]


def integer(value, minimum=1, maximum=2**63-1):
    value = int(value)
    if not minimum <= value <= maximum:
        raise ValueError('integer range')
    return value


def fixture():
    tables = Tables()
    original = pb.EquipDBInfo(inven_index=1, base_info=pb.EquipBaseInfo(id=10, level=9, rank=[1,1,1]))
    other = pb.EquipDBInfo(inven_index=2, base_info=pb.EquipBaseInfo(id=10, level=9, rank=[1,1,1]))
    params = dict(equipment=1, expected=equipment_fingerprint(original), attempts=3,
                  target_score=18, gold_budget=60, material_budget={'8:10':3})
    before = dict(kinds=[68], wallet={'4:0':1000,'68:0':0}, items={'8:10':100},
                  char_info={}, costume_info={}, equip_info={str(e.inven_index):e.SerializeToString().hex() for e in (original,other)},
                  mileage_gage=500, pending=False)
    result = pb.EquipSequenceSmeltingResponse(equip_info=original, try_count=1, success_count=0,
                result_type=7, equip_mileage_exchange_gage=501,
                consume_item_info=[pb.ItemDBInfo(type=4,item_count=20),pb.ItemDBInfo(type=8,item_id=10,item_count=1)])
    after = deepcopy(before)
    after['wallet']['4:0'] -= 20
    after['items']['8:10'] -= 1
    after['mileage_gage'] = 501
    request = pb.EquipSequenceSmeltingRequest(inven_index=1,smelting_count=3,target_score=18)
    journal = dict(schema=1, operation='smelt', parameters=params, original=original.SerializeToString().hex(),
                   before=before, quote=smelt_quote(original,tables), request=request.SerializeToString().hex(),
                   response=result.SerializeToString().hex())
    return tables, journal, result, after


class SmeltTests(unittest.TestCase):
    def test_normalizes_only_complete_fixed_parameters(self):
        _, j, _, _ = fixture()
        self.assertEqual(normalize_smelt(j['parameters'], integer),j['parameters'])
        for field in j['parameters']:
            value = dict(j['parameters']); value.pop(field)
            with self.assertRaises(ValueError): normalize_smelt(value, integer)
        for field, value in [('target_score',25),('attempts',101),('expected','x'),('material_budget',{'4:0':2})]:
            params = dict(j['parameters']); params[field] = value
            with self.assertRaises(ValueError): normalize_smelt(params,integer)

    def test_full_max_attempt_budget_required(self):
        _, j, _, _ = fixture()
        self.assertEqual(upper_cost(j['quote'],j['parameters']), {'4:0':60,'8:10':3})
        for key, value in [('gold_budget',59),('material_budget',{'8:10':2})]:
            params = dict(j['parameters']); params[key]=value
            with self.assertRaises(ValueError): upper_cost(j['quote'],params)

    def test_unchanged_score_is_valid_server_result(self):
        t,j,r,a=fixture()
        result=verify_smelt(j,r,a,t)
        self.assertEqual(result['attempts'],1)
        self.assertEqual(result['score_before'],result['score_after'])
        self.assertFalse(result['target_reached'])
        self.assertEqual(result['spent'],{'4:0':20,'8:10':1})

    def test_valid_target_hit_with_exact_returned_equipment(self):
        t,j,r,a=fixture()
        r.equip_info.base_info.rank[:]=[3,3,3]
        r.result_type=6; r.success_count=1
        a['equip_info']['1']=r.equip_info.SerializeToString().hex()
        result=verify_smelt(j,r,a,t)
        self.assertTrue(result['target_reached'])
        self.assertEqual(result['score_after'],18)

    def test_mileage_reward_not_counted_twice(self):
        t,j,r,a=fixture()
        r.reward_info_bundle.item_info.add(type=68,item_count=1)
        a['wallet']['68:0']=1
        self.assertTrue(verify_smelt(j,r,a,t)['verified'])
        a['wallet']['68:0']=2
        with self.assertRaises(Exception):verify_smelt(j,r,a,t)

    def test_wrong_equipment_attempt_cost_or_gage_rejected(self):
        for change in ('target','attempts','successes','cost','gage','target_stop'):
            t,j,r,a=fixture()
            if change=='target':r.equip_info.inven_index=2
            elif change=='attempts':r.try_count=4
            elif change=='successes':r.success_count=2
            elif change=='cost':r.consume_item_info[0].item_count=19
            elif change=='gage':a['mileage_gage']=500
            elif change=='target_stop':r.result_type=6
            with self.subTest(change=change),self.assertRaises(Exception): verify_smelt(j,r,a,t)

    def test_changed_options_or_other_inventory_rejected(self):
        for change in ('options','unrelated_equip','unrelated_wallet','unrelated_item','pending'):
            t,j,r,a=fixture()
            if change=='options':r.equip_info.base_info.main_option.add(group_id=1,id=3)
            elif change=='unrelated_equip':a['equip_info'].pop('2')
            elif change=='unrelated_wallet':a['wallet']['16:0']=1
            elif change=='unrelated_item':a['items']['8:999']=1
            else:a['pending']=True
            with self.subTest(change=change),self.assertRaises(Exception): verify_smelt(j,r,a,t)

    def test_non_fulllevel_or_incomplete_rank_rejected(self):
        t,j,r,a=fixture()
        gear=pb.EquipDBInfo.FromString(bytes.fromhex(j['original']))
        gear.base_info.level=8
        with self.assertRaises(ValueError):smelt_quote(gear,t)
        gear.base_info.level=9;gear.base_info.rank[0]=0
        with self.assertRaises(ValueError):smelt_quote(gear,t)

    def test_recovery_reads_bound_raw_request_and_receipt(self):
        _,j,r,_=fixture()
        with TemporaryDirectory() as directory:
            root=Path(directory)
            request=pb.EquipSequenceSmeltingRequest.FromString(bytes.fromhex(j['request']));request.seq=123
            (root/'one.request.private.pb').write_bytes(request.SerializeToString())
            (root/'one.response.private.pb').write_bytes(r.SerializeToString())
            row=dict(path='/EquipSequenceSmelting',prefix='one',status='returned',decoded=True,
                     transport=dict(http_status=200,error_type=0))
            (root/'ledger.private.json').write_text(json.dumps([row]),encoding='utf8')
            receipt,proof=original_receipt(root,j,set())
            self.assertEqual(receipt,r);self.assertEqual(proof['prefix'],'one')
            request.target_score=22
            (root/'one.request.private.pb').write_bytes(request.SerializeToString())
            with self.assertRaises(WorkflowFailure): original_receipt(root,j,set())

    def test_unknown_lost_or_rejected_receipt_never_authorizes_recovery(self):
        for override in ({'status':'sending'},{'decoded':False},{'transport':{'http_status':200,'error_type':-1}}):
            _,j,_,_=fixture()
            with TemporaryDirectory() as directory:
                root=Path(directory)
                row=dict(path='/EquipSequenceSmelting',prefix='one',status='returned',decoded=True,
                         transport=dict(http_status=200,error_type=0));row.update(override)
                (root/'ledger.private.json').write_text(json.dumps([row]),encoding='utf8')
                with self.assertRaises(WorkflowFailure): original_receipt(root,j,set())


class SmeltService:
    """An in-memory server and raw receipt writer; deliberately no HTTP."""
    def __init__(self, directory, fault=None, hit=False):
        _,j,_,_=fixture()
        self.tables=Tables()
        self.catalog=NS(tables=self.tables,item=lambda t,i:dict(display_name=f'{t}:{i}'))
        self.gears=[pb.EquipDBInfo.FromString(bytes.fromhex(value)) for value in j['before']['equip_info'].values()]
        self.user=pb.UserDBInfo(gold=1000,equip_mileage_exchange_gage=500)
        self.items=pb.ItemInfoResponse(item_info=[pb.ItemDBInfo(type=8,item_id=10,item_unique_id=100,item_count=100)])
        self.chars=pb.CharInfoResponse(char_info=[pb.CharDBInfo(inven_index=99,id=1,hp=100)])
        self.costumes=pb.CostumeInfoResponse()
        self.pending_candidate=False
        self.calls=[];self.sent=[];self.verified_calls=[];self.pending=False;self.fault=fault;self.hit=hit
        self.api=NS(client=NS(directory=directory,state_context=dict(account='test',data_version='v'),
                              managed_refresh_wallet=self.wallet))
    def wallet(self, phase):
        self.calls.append(('wallet',phase))
        if self.fault=='pre_wallet_drift' and phase=='smelt_precheck':self.gears[0].mark='changed'
        if self.fault=='post_wallet_failure' and phase=='smelt_postcheck':
            raise WorkflowFailure('simulated postcheck lost',reconciliation_required=True)
        return deepcopy(self.user)
    def read(self,name):
        self.calls.append((name,{}))
        if name=='ServerNowTime':return pb.ServerNowTimeResponse(server_time=1000)
        if name=='ItemInfo':return deepcopy(self.items)
        if name=='CharInfo':return deepcopy(self.chars)
        if name=='CostumeInfo':return deepcopy(self.costumes)
        if name=='EquipInfo':
            result=pb.EquipInfoResponse(equip_info=self.gears)
            if self.pending_candidate:result.equip_option_re_roll_info.CopyFrom(self.gears[0])
            return result
        raise AssertionError(name)
    def mutation(self,name,**params):
        root=Path(self.api.client.directory)
        journal=json.loads((root/JOURNAL).read_text('utf8'))
        assert journal['status']=='sending','Mutation must have a durable original checkpoint'
        self.pending=True;self.sent.append((name,params))
        assert name=='EquipSequenceSmelting'
        count=1 if self.hit else params['smelting_count']
        gear=self.gears[0]
        if self.hit:gear.base_info.rank[:]=[3,3,3]
        self.user.gold-=20*count;self.items.item_info[0].item_count-=count
        meter=self.user.equip_mileage_exchange_gage+count
        self.user.equip_mileage_exchange_gage=meter%1000
        award=meter//1000
        self.user.equip_mileage+=award
        response=pb.EquipSequenceSmeltingResponse(equip_info=gear,try_count=count,success_count=int(self.hit),
            result_type=6 if self.hit else 7,equip_mileage_exchange_gage=self.user.equip_mileage_exchange_gage,
            consume_item_info=[pb.ItemDBInfo(type=4,item_count=20*count),pb.ItemDBInfo(type=8,item_id=10,item_count=count)])
        if award:response.reward_info_bundle.item_info.add(type=68,item_count=award)
        if gear.use_char:
            self.chars.char_info[0].hp=120
            response.char_info.CopyFrom(self.chars.char_info[0])
        request=pb.EquipSequenceSmeltingRequest(seq=123,**params)
        row=dict(path='/EquipSequenceSmelting',prefix='one',status='returned',decoded=True,
                 transport=dict(http_status=200,error_type=0))
        (root/'one.request.private.pb').write_bytes(request.SerializeToString())
        if self.fault=='lost_without_receipt':
            row.update(status='error',decoded=False,transport=dict(http_status=None,error_type=None))
        else:(root/'one.response.private.pb').write_bytes(response.SerializeToString())
        (root/'ledger.private.json').write_text(json.dumps([row]),encoding='utf8')
        if self.fault=='wrong_gold':self.user.gold+=1
        if self.fault in ('lost_success','lost_without_receipt'):
            raise WorkflowFailure('simulated lost response',reconciliation_required=True)
        return response
    def verified(self,name,result,checks):
        self.pending=False;self.verified_calls.append((name,checks))
        return dict(result,verification=dict(level='business_postconditions',checks=checks))


class SmeltWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.temp=TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.service=SmeltService(self.temp.name)
        self.params=fixture()[1]['parameters']
    def case(self):return dict(evidence=self.temp.name,parameters=self.params,account='test',data_version='v')
    def test_one_finite_request_and_exact_actual_attempt_cost(self):
        result=run_smelt(self.service,self.params)
        self.assertEqual(len(self.service.sent),1)
        self.assertEqual(result['attempts'],3)
        self.assertEqual(result['spent'],{'4:0':60,'8:10':3})
        self.assertFalse(result['target_reached']);self.assertFalse(self.service.pending)
        journal=json.loads((Path(self.temp.name)/JOURNAL).read_text('utf8'))
        self.assertEqual(journal['status'],'verified')
        self.assertEqual(self.service.sent[0][1],dict(inven_index=1,smelting_count=3,target_score=18))
    def test_server_target_early_stop_charges_actual_count_only(self):
        self.service.hit=True
        result=run_smelt(self.service,self.params)
        self.assertTrue(result['target_reached']);self.assertEqual(result['attempts'],1)
        self.assertEqual(result['spent'],{'4:0':20,'8:10':1})
    def test_original_checkpoint_cannot_be_overwritten_or_sent_twice(self):
        run_smelt(self.service,self.params)
        before=(Path(self.temp.name)/JOURNAL).read_bytes()
        with self.assertRaises(ValueError):run_smelt(self.service,self.params)
        self.assertEqual(len(self.service.sent),1)
        self.assertEqual((Path(self.temp.name)/JOURNAL).read_bytes(),before)
    def test_stop_before_send_does_not_create_a_paid_request(self):
        self.service.stopped=lambda:True
        result=run_smelt(self.service,self.params)
        self.assertTrue(result['skipped']);self.assertFalse(self.service.sent)
    def test_already_reached_target_or_max_score_sends_nothing(self):
        result=run_smelt(self.service,dict(self.params,target_score=6))
        self.assertTrue(result['skipped']);self.assertFalse(self.service.sent)
        self.service.gears[0].base_info.rank[:]=[4,4,4]
        result=run_smelt(self.service,dict(self.params,target_score=0,expected=equipment_fingerprint(self.service.gears[0])))
        self.assertTrue(result['skipped']);self.assertFalse(self.service.sent)
    def test_budget_shortage_protected_or_expired_materials_never_send(self):
        for change in ('budget','gold','materials','protected','expired'):
            service=SmeltService(self.temp.name);params=deepcopy(self.params)
            if change=='budget':params['gold_budget']=59
            elif change=='gold':service.user.gold=59
            elif change=='materials':service.items.item_info[0].item_count=2
            elif change=='protected':service.items.item_info[0].keep_flag=1
            elif change=='expired':service.items.item_info[0].expiry_time=999
            with self.subTest(change=change),self.assertRaises(ValueError):run_smelt(service,params)
            self.assertFalse(service.sent)
    def test_pending_candidate_stale_fingerprint_and_wallet_drift_never_send(self):
        for change in ('candidate','fingerprint','wallet'):
            service=SmeltService(self.temp.name)
            if change=='candidate':service.pending_candidate=True
            elif change=='fingerprint':service.gears[0].mark='changed'
            else:service.fault='pre_wallet_drift'
            with self.subTest(change=change),self.assertRaises(ValueError):run_smelt(service,self.params)
            self.assertFalse(service.sent)
    def test_mileage_award_and_equipped_character_receipt_verified(self):
        self.service.gears[0].use_char=99
        self.service.user.equip_mileage_exchange_gage=999
        params=dict(self.params,expected=equipment_fingerprint(self.service.gears[0]))
        result=run_smelt(self.service,params)
        self.assertTrue(result['verified']);self.assertEqual(self.service.user.equip_mileage,1)
    def test_postcheck_failure_then_readonly_recovery_preserves_original(self):
        self.service.fault='post_wallet_failure'
        with self.assertRaises(WorkflowFailure):run_smelt(self.service,self.params)
        source=Path(self.temp.name)/JOURNAL
        original=source.read_bytes()
        with TemporaryDirectory() as recovery:
            self.service.api.client.directory=recovery
            self.service.fault=None
            result=reconcile_smelt(self.service,self.case(),set())
            self.assertTrue(result['resolved']);self.assertEqual(result['mutation_requests_sent'],0)
            self.assertEqual(len(self.service.sent),1);self.assertEqual(source.read_bytes(),original)
            self.assertTrue((Path(recovery)/RECOVERY).is_file())
    def test_lost_return_with_raw_server_receipt_recovers_without_resend(self):
        self.service.fault='lost_success'
        with self.assertRaises(WorkflowFailure):run_smelt(self.service,self.params)
        self.assertNotIn('response',json.loads((Path(self.temp.name)/JOURNAL).read_text('utf8')))
        with TemporaryDirectory() as recovery:
            self.service.api.client.directory=recovery
            result=reconcile_smelt(self.service,self.case(),set())
        self.assertTrue(result['resolved']);self.assertEqual(len(self.service.sent),1)
    def test_lost_without_raw_receipt_keeps_lock_and_never_resends(self):
        self.service.fault='lost_without_receipt'
        with self.assertRaises(WorkflowFailure):run_smelt(self.service,self.params)
        with self.assertRaises(WorkflowFailure):reconcile_smelt(self.service,self.case(),set())
        self.assertTrue(self.service.pending);self.assertEqual(len(self.service.sent),1)
    def test_wrong_cost_never_verifies_and_recovery_cannot_erase_mismatch(self):
        self.service.fault='wrong_gold'
        with self.assertRaises(WorkflowFailure):run_smelt(self.service,self.params)
        with self.assertRaises(WorkflowFailure):reconcile_smelt(self.service,self.case(),set())
        self.assertTrue(self.service.pending);self.assertEqual(len(self.service.sent),1)
    def test_recovery_rejects_wrong_account_data_or_parameters(self):
        run_smelt(self.service,self.params)
        for change in ({'account':'other'},{'data_version':'other'},{'parameters':dict(self.params,target_score=22)}):
            with self.subTest(change=change),self.assertRaises((ValueError,WorkflowFailure)):
                reconcile_smelt(self.service,self.case()|change,set())
        self.assertEqual(len(self.service.sent),1)
    def test_display_quote_preserves_defaults_and_marks_max_or_unready(self):
        info=smelting_options(self.service.gears[0],self.service.catalog)
        self.assertTrue(info['available']);self.assertEqual(info['score'],6)
        self.assertEqual(info['unit_cost'],{'4:0':20,'8:10':1})
        self.service.gears[0].base_info.rank[:]=[4,4,4]
        self.assertFalse(smelting_options(self.service.gears[0],self.service.catalog)['available'])
        self.service.gears[0].base_info.level=8
        self.assertIn('满级',smelting_options(self.service.gears[0],self.service.catalog)['reason'])


class SmeltIntegrationTests(unittest.TestCase):
    def test_service_normalizes_new_fixed_fields_and_rejects_legacy_unbound_payment(self):
        from assistant_service import normalize, AssistantCondition
        params=fixture()[1]['parameters']
        self.assertEqual(normalize('smelt',params),params)
        with self.assertRaises(AssistantCondition):
            normalize('smelt',{k:params[k] for k in ('equipment','attempts','target_score')})
    def test_recovery_descriptor_and_controller_prepare_are_readonly_and_bound(self):
        from assistant_recovery import recovery_descriptor
        from game_catalog import NameCatalog
        from webui import WebController
        case=dict(name='smelt',evidence='original',parameters=fixture()[1]['parameters'])
        self.assertEqual(recovery_descriptor(case,set())['action'],'smelt_check')
        with TemporaryDirectory() as directory:
            connector=Mock(side_effect=AssertionError('No connector permitted in preview'))
            controller=WebController(NameCatalog(),connector,Path(directory))
            try:
                controller.logged_in_at='test';controller.pending_case=case;controller.reconciliation_required=True
                prepared=controller.prepare('action','smelt_check',{})
                self.assertFalse(prepared['mutation']);self.assertEqual(prepared['network_requests_sent'],0)
                self.assertTrue(prepared['recovery_binding']);connector.assert_not_called()
                with self.assertRaises(ValueError):controller.normalize_action('smelt_check',{'equipment':1})
            finally:controller.close()
    def test_service_dispatch_uses_new_adapter_and_not_legacy_smelt_flow(self):
        from assistant_service import AssistantService
        service=AssistantService(NS(client=NS()),NS(tables=Tables()))
        service.snapshot=lambda:NS(equipment=pb.EquipInfoResponse())
        with patch('assistant_smelting.run_smelt',return_value={'verified':True}) as run, \
                patch('game_workflows.EquipmentFlow.smelt',side_effect=AssertionError('Legacy path')):
            params=fixture()[1]['parameters']
            self.assertEqual(service.run('smelt',params),{'verified':True});run.assert_called_once_with(service,params)
    def test_smelting_invalidates_every_verified_entity_and_mission(self):
        from assistant_cache import INVALIDATIONS
        self.assertTrue({'EquipInfo','CharInfo','CostumeInfo','ItemInfo','MissionInfo','EventMissionInfo'}<=INVALIDATIONS['smelt'])


if __name__=='__main__':unittest.main(verbosity=2)
