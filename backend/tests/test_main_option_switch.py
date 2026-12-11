"""Current-table first-main switch and no-resend recovery."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from assistant_main_option import main_option_choices, normalize_main_option, run_main_option, reconcile_main_option, JOURNAL
from assistant_service import integer
from equipment_rules import equipment_fingerprint
from game_catalog import NameCatalog
from game_workflows import WorkflowFailure
from refinement_rules import option_rows


class MainOptionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.catalog=NameCatalog()
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        row=next(r for r in self.catalog.tables.rows('EquipmentTable').values() if r.privateUniqueCharId and r.mainOptionGroupId and len(option_rows(self.catalog.tables,r.mainOptionGroupId[0]))>=2)
        options=option_rows(self.catalog.tables,row.mainOptionGroupId[0])
        self.gear=pb.EquipDBInfo(inven_index=121,base_info=pb.EquipBaseInfo(id=row.id,level=9,rank=[1,1,1], main_option=[pb.EquipOptionInfo(group_id=options[0].groupId,id=options[0].id)]))
        self.params=normalize_main_option(dict(equipment='121',expected=equipment_fingerprint(self.gear),group_id=options[1].groupId,id=options[1].id),integer)
        self.target=deepcopy(self.gear);self.target.base_info.main_option[0].id=options[1].id
    def service(self, after=None, unknown=False):
        outer=self
        class Service:
            catalog=outer.catalog
            def __init__(self):
                self.sent=[];self.verified_calls=[]
                self.api=type('API',(),{'client':type('Client',(),{'directory':outer.temp.name,'state_context':dict(account='a',data_version='v')})()})()
            def read(self,name):
                self.reads=getattr(self,'reads',0)+1
                return pb.EquipInfoResponse(equip_info=[outer.gear if self.reads==1 else after or outer.target])
            def mutation(self,name,**params):
                self.sent.append((name,params))
                if unknown:raise WorkflowFailure('unknown',reconciliation_required=True)
                return pb.CharGrowthResponse()
            def verified(self,name,result,checks):self.verified_calls.append(name);return result
        return Service()
    def test_switch_only_first_attribute_and_single_send(self):
        service=self.service();self.assertTrue(run_main_option(service,self.params)['resolved'])
        self.assertEqual(len(service.sent),1);self.assertEqual(service.sent[0][0],'EquipMainOptChange')
    def test_non_exclusive_is_not_switchable(self):
        row=next(r for r in self.catalog.tables.rows('EquipmentTable').values() if not r.privateUniqueCharId)
        self.gear.base_info.id=row.id
        self.assertFalse(main_option_choices(self.gear,self.catalog)['available'])
    def test_source_option_tab_requires_max_level_for_display_and_direct_call(self):
        maximum=self.catalog.tables.rows('EquipmentTable')[self.gear.base_info.id].maxLevel
        self.gear.base_info.level=maximum-1
        self.params['expected']=equipment_fingerprint(self.gear)
        choices=main_option_choices(self.gear,self.catalog)
        self.assertFalse(choices['available']);self.assertIn('满级',choices['reason'])
        service=self.service()
        with self.assertRaisesRegex(ValueError,'满级'):run_main_option(service,self.params)
        self.assertFalse(service.sent)
    def test_source_max_level_remains_switchable(self):
        self.gear.base_info.level=self.catalog.tables.rows('EquipmentTable')[self.gear.base_info.id].maxLevel
        self.assertTrue(main_option_choices(self.gear,self.catalog)['available'])
    def test_pending_random_candidate_blocks_switch(self):
        service=self.service()
        service.read=lambda _:pb.EquipInfoResponse(equip_info=[self.gear],equip_option_re_roll_info=self.gear)
        with self.assertRaises(ValueError):run_main_option(service,self.params)
        self.assertFalse(service.sent)
    def test_stale_fingerprint_is_rejected(self):
        service=self.service();params=dict(self.params,expected='0'*64)
        with self.assertRaises(ValueError):run_main_option(service,params)
        self.assertFalse(service.sent)
    def test_unknown_send_recovers_only_by_final_inventory(self):
        service=self.service(unknown=True)
        with self.assertRaises(WorkflowFailure):run_main_option(service,self.params)
        service=self.service();service.read=lambda _:pb.EquipInfoResponse(equip_info=[self.target])
        result=reconcile_main_option(service,dict(evidence=self.temp.name,parameters=self.params,account='a',data_version='v'))
        self.assertTrue(result['resolved']);self.assertFalse(service.sent)
    def test_other_gear_change_keeps_lock(self):
        service=self.service();extra=pb.EquipDBInfo(inven_index=666,base_info=pb.EquipBaseInfo(id=1))
        calls=[]
        def read(_):
            calls.append(1);return pb.EquipInfoResponse(equip_info=[self.gear,extra] if len(calls)==1 else [self.target])
        service.read=read
        with self.assertRaises(WorkflowFailure):run_main_option(service,self.params)
        self.assertFalse(service.verified_calls)
    def test_recovery_rejects_wrong_or_missing_identity(self):
        service=self.service(unknown=True)
        with self.assertRaises(WorkflowFailure):run_main_option(service,self.params)
        for case in [dict(evidence=self.temp.name,parameters=self.params),dict(evidence=self.temp.name,parameters=self.params,account='b',data_version='v')]:
            with self.assertRaises(ValueError):reconcile_main_option(self.service(),case)
    def test_target_outside_group_is_rejected(self):
        service=self.service()
        with self.assertRaises(ValueError):run_main_option(service,dict(self.params,id=99999999))
        self.assertFalse(service.sent)


if __name__=='__main__':unittest.main()
