"""Exact five-slot assignment, exclusive ownership and transfer source handling."""
from copy import deepcopy
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from assistant_service import integer
from assistant_loadouts import (normalize_loadout,loadout_fingerprint,compile_loadout,
    run_loadout,reconcile_loadout,loadout_options)
from game_catalog import NameCatalog
from game_workflows import WorkflowFailure


class LoadoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.catalog=NameCatalog();cls.tables=cls.catalog.tables
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        rows=[r for r in self.tables.rows('CharTable').values()if not r.type and not r.usePackTemporary]
        a=rows[0];b=next(r for r in rows if r.uniqueCharId!=a.uniqueCharId)
        self.characters=pb.CharInfoResponse(char_info=[pb.CharDBInfo(inven_index=1,id=a.id,expiry_time=-32400000),pb.CharDBInfo(inven_index=2,id=b.id,expiry_time=-32400000)])
        self.equipment=pb.EquipInfoResponse(equip_info=[pb.EquipDBInfo(inven_index=100+i,base_info=pb.EquipBaseInfo(id=next(r.id for r in self.tables.rows('EquipmentTable').values()if r.slotType==i and not r.privateUniqueCharId)))for i in range(5)])
    def params(self,loadouts=None,transfer=False):return normalize_loadout(dict(expected=loadout_fingerprint(self.equipment,self.characters),allow_transfer=transfer,loadouts=loadouts or [dict(character=1,equipment=[100,101,102,103,104])]),integer)
    def service(self,unknown=False,wrong=False):
        outer=self
        class Service:
            catalog=outer.catalog;tables=outer.tables
            def __init__(self):
                self.sent=[];self.pending=False;self.inventory=deepcopy(outer.equipment)
                self.api=type('API',(),{'client':type('Client',(),{'directory':outer.temp.name,'state_context':dict(account='a',data_version='v')})()})()
            def read(self,name):return deepcopy(self.inventory)if name=='EquipInfo'else deepcopy(outer.characters)
            def mutation(self,name,**params):
                self.sent.append((name,params));self.pending=True;selected=params['equip_batch_info'];chars={r['char_inven_index']for r in selected}
                for e in self.inventory.equip_info:
                    if e.use_char in chars:e.use_char=0
                    for r in selected:
                        if e.inven_index in r['equip_inven_index']:e.use_char=r['char_inven_index']
                if wrong:self.inventory.equip_info[0].keep_flag=1
                if unknown:raise WorkflowFailure('lost equipment batch',reconciliation_required=True)
                return pb.EquipBatchUseResponse()
            def verified(self,name,result,checks):self.pending=False;return result
        return Service()
    def test_one_batch_applies_all_five_slots(self):
        service=self.service();run_loadout(service,self.params())
        self.assertEqual(len(service.sent),1);self.assertTrue(all(e.use_char==1 for e in service.inventory.equip_info))
    def test_duplicate_assignment_rejected_in_normalization(self):
        for rows in [[dict(character=1,equipment=[100,100,0,0,0])],[dict(character=1,equipment=[100,0,0,0,0]),dict(character=2,equipment=[100,0,0,0,0])]]:
            with self.assertRaises(ValueError):self.params(rows)
    def test_wrong_slot_rejected(self):
        with self.assertRaises(ValueError):compile_loadout(self.equipment,self.characters,self.tables,self.params([dict(character=1,equipment=[101,100,102,103,104])]))
    def test_wrong_character_exclusive_rejected(self):
        exclusive=next(r for r in self.tables.rows('EquipmentTable').values()if r.privateUniqueCharId and r.privateUniqueCharId!=self.tables.get('CharTable',self.characters.char_info[0].id).uniqueCharId)
        self.equipment.equip_info[0].base_info.id=exclusive.id;ids=[0]*5;ids[exclusive.slotType]=100
        with self.assertRaises(ValueError):compile_loadout(self.equipment,self.characters,self.tables,self.params([dict(character=1,equipment=ids)]))
    def test_transfer_requires_explicit_flag(self):
        self.equipment.equip_info[0].use_char=2
        with self.assertRaises(ValueError):compile_loadout(self.equipment,self.characters,self.tables,self.params())
    def test_transfer_includes_source_retained_equipment(self):
        self.equipment.equip_info[0].use_char=2;self.equipment.equip_info[1].use_char=2
        p=self.params([dict(character=1,equipment=[100,0,0,0,0])],transfer=True)
        plan=compile_loadout(self.equipment,self.characters,self.tables,p)
        source=next(r for r in plan['request']if r['char_inven_index']==2)
        self.assertEqual(source['equip_inven_index'],[0,101,0,0,0])
        service=self.service();run_loadout(service,p);self.assertEqual(service.inventory.equip_info[1].use_char,2)
    def test_stale_inventory_does_not_send(self):
        p=self.params();self.equipment.equip_info[0].mark='changed';service=self.service()
        with self.assertRaises(ValueError):run_loadout(service,p)
        self.assertFalse(service.sent)
    def test_unknown_batch_recovers_without_sending(self):
        p=self.params();service=self.service(unknown=True)
        with self.assertRaises(WorkflowFailure):run_loadout(service,p)
        result=reconcile_loadout(service,dict(evidence=self.temp.name,parameters=p,account='a',data_version='v'))
        self.assertTrue(result['resolved']);self.assertEqual(len(service.sent),1)
    def test_unrelated_state_difference_keeps_pending(self):
        service=self.service(wrong=True)
        with self.assertRaises(WorkflowFailure):run_loadout(service,self.params())
        self.assertTrue(service.pending)
    def test_already_equipped_is_skipped(self):
        for e in self.equipment.equip_info:e.use_char=1
        service=self.service();self.assertTrue(run_loadout(service,self.params())['skipped']);self.assertFalse(service.sent)
    def test_panel_preserves_64_bit_inventory_indexes(self):
        self.equipment.equip_info[0].inven_index=2**60
        result=loadout_options(self.service());self.assertEqual(result['equipment'][0]['index'],str(2**60))
    def test_positive_expiry_still_rejects_temporary_character(self):
        self.characters.char_info[0].expiry_time=1000
        with self.assertRaises(ValueError):compile_loadout(self.equipment,self.characters,self.tables,self.params())


if __name__=='__main__':unittest.main()
