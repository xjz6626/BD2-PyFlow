"""Explicit short-window research pairs: actual scene targets, zero game HTTP."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
sys.path.insert(0,str(Path(__file__).resolve().parent))
import protos_pb2 as pb
from assistant_field_talents import (normalize_field_research_talent,run_field_research_talent,
    reconcile_field_talent,field_talent_options,JOURNAL,_RESEARCH_LEASES)
from assistant_service import normalize,integer,OPERATIONS
from assistant_recovery import recovery_descriptor
from assistant_cache import INVALIDATIONS
from game_workflows import WorkflowFailure
from routine_design import PackDesign,SceneCatalog
import test_field_talents as fixtures


class ComboAssistant(fixtures.FieldAssistant):
    def __init__(self,*args):
        super().__init__(*args);self.clock=1000000;self.expire=False;self.rewind=False;self.unknown=False;self.unknown_target=False;self.lost=None
        self.info.reputation_info.add(group_id=1,state=1,elapsed_seconds=100)
    def record(self,name,params,response):
        if name=='FieldObjectResearch'and self.unknown_target:response.MergeFromString(b'\xa0\x06\x01')
        result=super().record(name,params,response)
        self.api.client.rows[-1]['transport']['server_now_time']=self.clock
        self.clock+=100
        (self.api.client.directory/'ledger.private.json').write_text(json.dumps(self.api.client.rows),'utf8')
        return result
    def read(self,name,**params):
        if name=='ServerNowTime':
            self.calls.append((name,params))
            if self.expire and any(n=='TalentSkillUse'for n,_ in self.calls):self.clock=self.deadline
            if self.rewind and any(n=='TalentSkillUse'for n,_ in self.calls):self.clock=self.deadline-6100
            return self.record(name,params,pb.ServerNowTimeResponse(server_time=self.clock))
        if name=='PackInGameInfo':self.info.reputation_info[0].elapsed_seconds=100+(self.clock-1000000)//1000
        return super().read(name,**params)
    def mutation(self,name,**params):
        if name=='TalentSkillUse':
            self.calls.append((name,deepcopy(params)));self.pending=True;self.writes+=1
            char=next(c for c in self.chars.char_info if c.inven_index==params['inven_index'])
            talent=self.tables.rows('TalentTable')[self.tables.rows('CharTable')[char.id].talentId]
            skill=self.tables.rows('TalentSkillTable')[talent.talentSkillGroupId,char.talent_level]
            self.deadline=self.clock+6000
            response=pb.TalentSkillUseResponse(is_success=True,add_talent_exp=1,
                talent_skill_info=dict(group_id=skill.groupId,end_time=self.deadline))
            if not self.bad_exp:char.talent_exp+=1
            if not self.bad_charge:self.catalyst-=skill.catalystValue
            if self.bad_other:self.equips.equip_info.add(inven_index=999)
            if self.unknown:response.MergeFromString(b'\xa0\x06\x01')
            result=self.record(name,params,response)
        else:result=super().mutation(name,**params)
        if name==self.lost:raise WorkflowFailure('offline uncertain reply',reconciliation_required=True)
        return result


class FieldResearchComboTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalog=fixtures.NameCatalog();design=PackDesign(cls.catalog.tables,1);scenes=SceneCatalog(cls.catalog.tables)
        cls.target=None
        for map_id,row in cls.catalog.tables.rows('MapTable').items():
            if row.packId!=1:continue
            for obj in scenes.objects(1,map_id,'research'):
                definition=design.rows('FieldResearchObjectTable').get(obj['id'])
                if (definition is not None and definition.type==1 and obj['authored_active']
                        and list(definition.questRange)in([], [0]) and(definition.rewardType or definition.collectionId)):
                    cls.target=(map_id,obj['id']);break
            if cls.target:break
        if not cls.target:raise AssertionError('Current client has no authored special research fixture')
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.s=ComboAssistant(self.catalog,self.temp.name);self.s.position['MapId']=self.target[0]
        self.addCleanup(_RESEARCH_LEASES.clear)
    def value(self):
        data=field_talent_options(self.s)
        char=next(c for c in data['characters']if c['class_type']==6)
        target=next(o for o in data['research']if o['id']==self.target[1])
        self.assertTrue(target['combo_available']);self.assertFalse(target['available'])
        return dict(character=char['index'],pack_id=1,map_id=self.target[0],object_id=self.target[1],
            catalyst_budget=char['cost'],reserve_catalyst=100,expected=data['expected'])
    def case(self,value):
        return dict(name='field_research_talent',parameters=value,evidence=self.temp.name,
            account='exploration-offline',data_version='current-offline')
    def run_combo(self,value):return run_field_research_talent(self.s,normalize_field_research_talent(value,integer))
    def test_explicit_normalization_registry_cache_and_existing_check_entry(self):
        value=self.value();normalized=normalize('field_research_talent',value)
        self.assertEqual(normalized,normalize_field_research_talent(value,integer))
        self.assertIn('field_research_talent',OPERATIONS);self.assertIn('FieldObjectInfo',INVALIDATIONS['field_research_talent'])
        self.assertEqual(recovery_descriptor(self.case(normalized),set())['action'],'field_talent_check')
        for update in ({'character':True},{'object_id':0},{'catalyst_budget':-1},{'unknown':1}):
            with self.subTest(update=update),self.assertRaises(ValueError):normalize_field_research_talent(dict(value,**update),integer)
    def test_moves_first_then_immediate_single_pair_and_combined_postcheck(self):
        value=self.value();result=self.run_combo(value)
        self.assertTrue(result['resolved']);self.assertFalse(result['partial']);self.assertFalse(self.s.pending)
        writes=[name for name,_ in self.s.mutations()]
        self.assertEqual(writes,['SaveUserPosition','TalentSkillUse','FieldObjectResearch'])
        names=[name for name,_ in self.s.calls];a=names.index('TalentSkillUse');b=names.index('FieldObjectResearch')
        self.assertEqual(names[a+1:b],['ServerNowTime'])
        self.assertEqual(result['researched'],value['object_id']);self.assertEqual(self.s.catalyst,1000-value['catalyst_budget'])
        self.assertEqual(result['completed_goals'],['activation','selected_research'])
        self.assertEqual(len(self.s.info.research_object_id),1)
    def test_expired_window_is_explicit_verified_partial_without_second_activation(self):
        value=self.value();self.s.expire=True;result=self.run_combo(value)
        self.assertTrue(result['resolved']);self.assertTrue(result['partial']);self.assertFalse(self.s.pending)
        self.assertEqual(result['goals_incomplete'],['selected_research'])
        self.assertEqual([n for n,_ in self.s.mutations()],['SaveUserPosition','TalentSkillUse'])
        self.assertFalse(self.s.info.research_object_id)
    def test_unknown_activation_stops_before_target_and_keeps_original_lock(self):
        value=self.value();self.s.unknown=True
        with self.assertRaisesRegex(WorkflowFailure,'unknown'):self.run_combo(value)
        self.assertTrue(self.s.pending)
        self.assertEqual([n for n,_ in self.s.mutations()],['SaveUserPosition','TalentSkillUse'])
        with self.assertRaises(WorkflowFailure):reconcile_field_talent(self.s,self.case(normalize_field_research_talent(value,integer)))
        self.assertEqual(len(self.s.mutations()),2)
    def test_preconditions_never_activate_wrong_character_target_budget_or_snapshot(self):
        value=self.value()
        for changes in (dict(character='4'),dict(object_id=2147483647),dict(catalyst_budget=0),dict(expected='a'*64),dict(reserve_catalyst=1000)):
            with self.subTest(changes=changes),self.assertRaises(ValueError):self.run_combo(dict(value,**changes))
            self.assertFalse(self.s.mutations())
    def test_target_known_receipt_can_recover_only_reads_and_never_reactivate(self):
        value=normalize_field_research_talent(self.value(),integer);self.s.fail_route='FieldObjectResearch'
        with self.assertRaises(WorkflowFailure):run_field_research_talent(self.s,value)
        self.s.fail_after=None;count=len(self.s.mutations());result=reconcile_field_talent(self.s,self.case(value))
        self.assertTrue(result['resolved']);self.assertFalse(result['partial']);self.assertEqual(result['mutation_requests_sent'],0)
        self.assertEqual(len(self.s.mutations()),count);self.assertFalse(self.s.pending)
    def test_unknown_sent_activation_or_target_never_resends_or_unlocks(self):
        for route in ('TalentSkillUse','FieldObjectResearch'):
            with self.subTest(route=route),tempfile.TemporaryDirectory()as directory:
                self.s=ComboAssistant(self.catalog,directory);self.s.position['MapId']=self.target[0]
                value=normalize_field_research_talent(self.value(),integer);self.s.lost=route
                with self.assertRaises(WorkflowFailure):run_field_research_talent(self.s,value)
                count=len(self.s.mutations());case=dict(self.case(value),evidence=directory)
                with self.assertRaisesRegex(ValueError,'明确单发回执'):reconcile_field_talent(self.s,case)
                self.assertTrue(self.s.pending);self.assertEqual(len(self.s.mutations()),count)
    def test_deadline_context_tampering_and_unrelated_drift_are_not_ignored(self):
        value=normalize_field_research_talent(self.value(),integer);self.s.fail_route='FieldObjectResearch'
        with self.assertRaises(WorkflowFailure):run_field_research_talent(self.s,value)
        self.s.fail_after=None;path=Path(self.temp.name)/JOURNAL;journal=json.loads(path.read_text('utf8'))
        journal['actions'][-1]['context']['interaction_server_time']-=1;path.write_text(json.dumps(journal),'utf8')
        with self.assertRaisesRegex(WorkflowFailure,'bound to original'):reconcile_field_talent(self.s,self.case(value))
        self.assertTrue(self.s.pending)
    def test_exact_payment_exp_reward_objects_and_unrelated_inventory_are_required(self):
        for flag in ('bad_charge','bad_exp','bad_inventory','bad_objects','bad_other','unknown_target'):
            with self.subTest(flag=flag),tempfile.TemporaryDirectory()as directory:
                self.s=ComboAssistant(self.catalog,directory);self.s.position['MapId']=self.target[0]
                value=self.value();setattr(self.s,flag,True)
                with self.assertRaises(WorkflowFailure):self.run_combo(value)
                self.assertTrue(self.s.pending)
                self.assertEqual([n for n,_ in self.s.mutations()].count('TalentSkillUse'),1)
                self.assertEqual([n for n,_ in self.s.mutations()].count('FieldObjectResearch'),1)
    def test_known_activation_only_recovery_stays_partial_and_does_not_send_target(self):
        value=normalize_field_research_talent(self.value(),integer);self.s.expire=True
        result=run_field_research_talent(self.s,value);self.assertTrue(result['partial'])
        count=len(self.s.mutations());checked=reconcile_field_talent(self.s,self.case(value))
        self.assertTrue(checked['partial']);self.assertTrue(checked['incomplete'])
        self.assertEqual(checked['mutation_requests_sent'],0);self.assertEqual(len(self.s.mutations()),count)

    def test_clock_earlier_than_original_activation_never_sends_selected_target(self):
        value=self.value();self.s.rewind=True
        with self.assertRaisesRegex(WorkflowFailure,'clock before original activation'):self.run_combo(value)
        self.assertTrue(self.s.pending)
        self.assertEqual([n for n,_ in self.s.mutations()],['SaveUserPosition','TalentSkillUse'])


if __name__=='__main__':unittest.main()
