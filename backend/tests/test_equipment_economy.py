"""Economic salvage uses real cost tables and bounded individual requests."""
from copy import deepcopy
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from assistant_economy import normalize_economy,plan_economy,run_economy,reconcile_economy
from asset_plan_common import costs
from assistant_service import integer
from equipment_rules import equipment_fingerprint
from game_catalog import NameCatalog
from game_workflows import WorkflowFailure


class EconomyService:
    def __init__(self,catalog,directory,gear,fail=False,unknown=False):
        self.catalog=catalog;self.tables=catalog.tables;self.gears=[deepcopy(gear)];self.items={};self.gold=1000000
        self.fail=fail;self.unknown=unknown;self.sent=[];self.completed=[];self.pending=False
        self.api=type('API',(),{'client':type('Client',(),{'directory':directory,'state_context':dict(account='a',data_version='v')})()})()
        self.api.client.managed_refresh_wallet=lambda _:pb.UserDBInfo(gold=self.gold)
        self.stopped=lambda:False;self.progress=lambda *a:None
    def read(self,name):
        if name=='EquipInfo':return pb.EquipInfoResponse(equip_info=self.gears)
        if name=='ItemInfo':return pb.ItemInfoResponse(item_info=[pb.ItemDBInfo(type=int(k.split(':')[0]),item_id=int(k.split(':')[1]),item_count=n,item_unique_id=i+1)for i,(k,n)in enumerate(self.items.items())])
        if name=='ServerNowTime':return pb.ServerNowTimeResponse(server_time=1000)
        raise AssertionError(name)
    def mutation(self,name,**params):
        self.pending=True;self.sent.append((name,params));gear=self.gears[0]
        growth=self.tables.rows('EquipmentGrowthTable')[self.tables.rows('EquipmentTable')[gear.base_info.id].growthGroupId,gear.base_info.level]
        if name=='EquipUpgrade':
            for k,n in costs(growth,'upgradeItem').items():
                if k=='4:0':self.gold-=n
                else:self.items[k]-=n
            if not self.fail:gear.base_info.level+=1
            result=pb.EquipUpgradeResponse(equip_info=gear,result_type=1 if self.fail else 0)
        elif name=='EquipBreak':
            self.gears=[]
            for k,n in costs(growth,'breakResultItem').items():self.items[k]=self.items.get(k,0)+n
            result=pb.EquipBreakResponse()
        else:raise AssertionError(name)
        if self.unknown:raise WorkflowFailure('lost response',reconciliation_required=True)
        return result
    def verified(self,name,result,checks):self.pending=False;self.completed.append(name);return result


class EconomyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.catalog=NameCatalog()
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        row=next(r for r in self.catalog.tables.rows('EquipmentTable').values()if r.grade==4 and not r.privateUniqueCharId)
        self.gear=pb.EquipDBInfo(inven_index=111,base_info=pb.EquipBaseInfo(id=row.id,level=0,rank=[0,0,0]))
        self.params=normalize_economy(dict(ids=['111'],expected={'111':equipment_fingerprint(self.gear)},include_exclusive=False,gold_budget=100000,material_budget={},max_level=2,max_attempts=100),integer)
    def service(self,**kw):return EconomyService(self.catalog,self.temp.name,self.gear,**kw)
    def test_zero_budget_still_dismantles_at_current_level(self):
        p=dict(self.params,gold_budget=0);service=self.service();result=run_economy(service,p)
        self.assertEqual(result['attempts'],0);self.assertEqual(result['dismantled'],1)
        self.assertEqual([n for n,_ in service.sent],['EquipBreak'])
    def test_reaches_reviewed_target_then_dismantles(self):
        service=self.service();result=run_economy(service,self.params)
        self.assertEqual(result['attempts'],2);self.assertEqual(result['dismantled'],1)
        self.assertEqual([n for n,_ in service.sent],['EquipUpgrade','EquipUpgrade','EquipBreak'])
    def test_repeated_failure_stops_before_next_cost_exceeds_budget(self):
        service=self.service(fail=True)
        cost=costs(self.catalog.tables.rows('EquipmentGrowthTable')[self.catalog.tables.rows('EquipmentTable')[self.gear.base_info.id].growthGroupId,0],'upgradeItem')['4:0']
        p=dict(self.params,gold_budget=cost*2,max_level=1)
        result=run_economy(service,p)
        self.assertEqual(result['spent']['4:0'],cost*2);self.assertEqual(result['attempts'],2);self.assertEqual(result['dismantled'],1)
    def test_attempt_cap_is_shared_across_failures(self):
        service=self.service(fail=True);result=run_economy(service,dict(self.params,max_attempts=1))
        self.assertEqual(result['attempts'],1);self.assertEqual(len(service.sent),2)
    def test_protected_equipment_is_not_sent(self):
        self.gear.keep_flag=1;self.params['expected']['111']=equipment_fingerprint(self.gear);service=self.service()
        with self.assertRaises(ValueError):run_economy(service,self.params)
        self.assertFalse(service.sent)
    def test_stale_equipment_is_not_sent(self):
        service=self.service();service.gears[0].mark='changed'
        with self.assertRaises(ValueError):run_economy(service,self.params)
        self.assertFalse(service.sent)
    def test_unknown_upgrade_recovery_checks_payment_and_does_not_resend(self):
        service=self.service(unknown=True)
        with self.assertRaises(WorkflowFailure):run_economy(service,self.params)
        service.unknown=False
        result=reconcile_economy(service,dict(evidence=self.temp.name,parameters=self.params,account='a',data_version='v'))
        self.assertTrue(result['resolved']);self.assertEqual(len(service.sent),1)
    def test_unknown_dismantle_recovery_checks_exact_rewards(self):
        service=self.service(unknown=True);p=dict(self.params,gold_budget=0)
        with self.assertRaises(WorkflowFailure):run_economy(service,p)
        result=reconcile_economy(service,dict(evidence=self.temp.name,parameters=p,account='a',data_version='v'))
        self.assertTrue(result['resolved']);self.assertEqual(len(service.sent),1)
    def test_wrong_post_gold_does_not_verify(self):
        service=self.service();original=service.mutation
        def mutation(*a,**kw):
            response=original(*a,**kw);service.gold+=1;return response
        service.mutation=mutation
        with self.assertRaises(WorkflowFailure):run_economy(service,self.params)
        self.assertTrue(service.pending);self.assertEqual(len(service.sent),1)
    def test_preview_is_expected_cost_and_uses_current_table(self):
        service=self.service();plan=plan_economy(service.read('EquipInfo'),service.tables,self.params)
        self.assertEqual(plan['rows'][0]['target_level'],2);self.assertTrue(plan['expected_cost']);self.assertFalse(service.sent)


if __name__=='__main__':unittest.main()
