"""Real design/scene candidates and offline durable field talent contracts."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
sys.path.insert(0,str(Path(__file__).resolve().parent))
import protos_pb2 as pb
from assistant_field_talents import (field_talent_options,run_field_talent,run_field_research,run_field_reward,
    reconcile_field_talent,normalize_field_talent,normalize_field_research,JOURNAL)
from assistant_service import integer,normalize,AssistantService
from game_catalog import NameCatalog
from game_workflows import WorkflowFailure
from routine_design import PackDesign,SceneCatalog
from test_exploration_workflow import Service


class FieldAssistant(Service):
    def __init__(self,catalog,directory):
        super().__init__(catalog,directory)
        self.api.client.current_pack_id=1;self.api.client.managed_refresh_wallet=self.wallet
        self.api.client.managed_refresh_wallet_available=True
        self.info=pb.PackInGameInfoResponse();self.chars=pb.CharInfoResponse();self.catalyst=1000;self.gold=0;self.gems=0
        self.items=pb.ItemInfoResponse();self.costumes=pb.CostumeInfoResponse();self.equips=pb.EquipInfoResponse()
        self.bad_charge=False;self.bad_inventory=False;self.bad_objects=False;self.bad_other=False;self.bad_exp=False
        self.current_pack=1;self.receipts=[]
        for kind in (4,6,20):
            row=next(r for r in self.tables.rows('CharTable').values() if r.type==0 and not r.usePackTemporary and r.talentId in self.tables.rows('TalentTable')
                and self.tables.rows('TalentTable')[r.talentId].classType==kind)
            self.chars.char_info.add(inven_index=kind,id=row.id,hp=100,talent_level=1,expiry_time=-32400000)
        design=PackDesign(self.tables,1);scenes=SceneCatalog(self.tables)
        # Find an authored map containing ordinary/special research and reward
        # monsters. All server state below is synthetic, no game IO.
        for map_id,row in self.tables.rows('MapTable').items():
            if row.packId!=1:continue
            ids={o['id']for o in scenes.objects(1,map_id,'monster')}
            if any(r.type==2 and r.id in ids for r in design.rows('FieldMonsterTable').values()):break
        self.position['MapId']=map_id;self.monsters=pb.MonsterInfoResponse()
        for obj in scenes.objects(1,map_id,'monster'):
            definition=design.rows('FieldMonsterTable').get(obj['id'])
            if definition is not None:
                self.monsters.monster_info.add(monster_id=obj['id'],active_flag=True,respawn_time=1,
                    group_id=self.tables.rows('PackTable')[1].fieldMonsterGroupId[0])
    def wallet(self,phase):return pb.UserDBInfo(owner_index=self.api.client.owner_index,last_play_pack_id=self.current_pack,catalyst=self.catalyst,gold=self.gold,free_jewelry=self.gems)
    def read(self,name,**params):
        if name not in ('CharInfo','CostumeInfo','EquipInfo','ItemInfo','MonsterInfo','PackInGameInfo'):return super().read(name,**params)
        self.calls.append((name,deepcopy(params)))
        if self.fail_after is not None and self.writes>=self.fail_after:raise WorkflowFailure('offline injected field postcheck')
        if name=='PackInGameInfo':
            response=deepcopy(self.info);response.position=json.dumps(self.position)
        else:response=deepcopy(dict(CharInfo=self.chars,CostumeInfo=self.costumes,EquipInfo=self.equips,ItemInfo=self.items,MonsterInfo=self.monsters)[name])
        return self.record(name,params,response)
    def reward(self,row):
        if row.type==4:self.gold+=row.item_count
        elif row.type==3:self.gems+=row.item_count
        else:
            old=next((i for i in self.items.item_info if (i.type,i.item_id)==(row.type,row.item_id)),None)
            if old is None:self.items.item_info.add().CopyFrom(row)
            else:old.item_count+=row.item_count
    def mutation(self,name,**params):
        if name=='SaveUserPosition':return super().mutation(name,**params)
        self.calls.append((name,deepcopy(params)));self.pending=True;self.writes+=1
        if name=='CharHealing':
            actor=next(c for c in self.chars.char_info if c.inven_index==params['inven_index'])
            talent=self.tables.rows('TalentTable')[self.tables.rows('CharTable')[actor.id].talentId]
            skill=self.tables.rows('TalentSkillTable')[talent.talentSkillGroupId,actor.talent_level]
            self.catalyst-=skill.catalystValue*len(params['char_inven'])
            response=pb.CharHealingResponse()
            for char in self.chars.char_info:
                if char.inven_index in params['char_inven']:
                    char.hp=1
                    response.char_info.add().CopyFrom(char)
        elif name=='TalentSkillUse':
            char=next(c for c in self.chars.char_info if c.inven_index==params['inven_index'])
            talent=self.tables.rows('TalentTable')[self.tables.rows('CharTable')[char.id].talentId]
            skill=self.tables.rows('TalentSkillTable')[talent.talentSkillGroupId,char.talent_level]
            row=next((r for r in self.info.talent_skill_info if r.group_id==skill.groupId),None)
            if row is None:row=self.info.talent_skill_info.add(group_id=skill.groupId)
            row.use_count+=1
            if skill.classType==6:row.end_time=20000
            response=pb.TalentSkillUseResponse(talent_skill_info=row,add_talent_exp=1,is_success=True)
            if not self.bad_exp:char.talent_exp+=1
            if not self.bad_charge:self.catalyst-=skill.catalystValue
            if skill.classType==4:
                response.item_info.add(type=8,item_id=1,item_count=2)
                if not self.bad_inventory:self.reward(response.item_info[0])
                if not self.bad_objects:
                    for ident in params['object_id']:self.objects.field_reward_obtain_info.add(id=ident)
            elif skill.classType==20:
                for ident in params['object_id']:
                    monster=next(m for m in self.monsters.monster_info if m.monster_id==ident)
                    if not self.bad_objects:monster.respawn_time=50000
                    changed=deepcopy(monster);changed.respawn_time=50000
                    response.monster_info.add().CopyFrom(changed)
            if self.bad_other:self.equips.equip_info.add(inven_index=999)
        elif name=='FieldObjectResearch':
            definition=PackDesign(self.tables,1).rows('FieldResearchObjectTable')[params['object_id']]
            response=pb.FieldObjectResearchResponse()
            if definition.rewardType:response.reward_item.add(type=definition.rewardType,item_id=definition.rewardId,item_count=definition.rewardCount)
            if definition.collectionId:response.reward_item.add(type=17,item_id=definition.collectionId,item_count=1)
            for reward in response.reward_item:
                if not self.bad_inventory:self.reward(reward)
            if not self.bad_objects:self.info.research_object_id.append(params['object_id'])
        else:raise AssertionError(name)
        self.receipts.append(response);result=self.record(name,params,response)
        if name==self.fail_route:self.fail_after=self.writes
        return result
    def mutations(self):return [(n,p)for n,p in self.calls if n in ('TalentSkillUse','SaveUserPosition','FieldObjectResearch')]


class FieldTalentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.catalog=NameCatalog()
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.s=FieldAssistant(self.catalog,self.temp.name)
    def value(self,kind,**changes):
        options=field_talent_options(self.s);self.assertTrue(options['available'],options.get('reason'))
        c=next(c for c in options['characters']if c['class_type']==kind)
        result=dict(character=int(c['index']),pack_id=options['pack_id'],map_id=options['map_id'],
            object_ids=[o['id']for o in c['objects']],catalyst_budget=c['cost']+(c['healing_cost'] or 0),expected=options['expected'],reserve_catalyst=100)
        result.update(changes);return result
    def research(self):
        # Pick a real ordinary reward point on any authored map, no fake IDs.
        design=PackDesign(self.s.tables,1);scenes=SceneCatalog(self.s.tables)
        for row in self.s.tables.rows('MapTable').values():
            if row.packId!=1:continue
            for obj in scenes.objects(1,row.id,'research'):
                definition=design.rows('FieldResearchObjectTable').get(obj['id'])
                if definition is not None and obj['authored_active'] and list(definition.questRange)==[0] and (definition.rewardType or definition.collectionId):
                    self.s.position['MapId']=row.id
                    if definition.type==1:self.s.info.talent_skill_info.add(group_id=601,end_time=20000)
                    options=field_talent_options(self.s)
                    selected=next((r for r in options['research']if r['id']==obj['id']and r['available']),None)
                    if selected:return dict(pack_id=1,map_id=row.id,object_id=obj['id'],expected=options['expected'])
        raise AssertionError('missing real research fixture')
    def case(self,name,value):return dict(name=name,parameters=value,evidence=self.temp.name,account='exploration-offline',data_version='current-offline')
    def test_normalization_strict_exact_indices_and_no_implicit_spend(self):
        value=self.value(4);self.assertEqual(normalize_field_talent(value,integer),normalize('field_talent',value))
        for changes in (dict(object_ids=[1,1]),dict(object_ids=[True]),dict(catalyst_budget=-1),dict(expected='bad'),dict(unknown=True)):
            with self.subTest(changes=changes):
                with self.assertRaises(ValueError):normalize_field_talent(dict(value,**changes),integer)
        research=self.research();self.assertEqual(normalize_field_research(research,integer),normalize('field_research',research))
    def test_absorption_charges_once_for_all_actual_objects(self):
        value=self.value(4);self.assertGreater(len(value['object_ids']),1)
        result=run_field_talent(self.s,value)
        self.assertTrue(result['resolved']);self.assertEqual(self.s.catalyst,1000-value['catalyst_budget'])
        self.assertEqual(len(self.s.mutations()),1);self.assertEqual(result['objects'],value['object_ids'])
        self.assertEqual(result['add_talent_exp'],1);self.assertFalse(self.s.pending)
    def test_selected_subset_is_not_silently_expanded(self):
        value=self.value(4);value['object_ids']=value['object_ids'][:1]
        result=run_field_talent(self.s,value)
        self.assertEqual(result['objects'],value['object_ids']);self.assertEqual(len(self.s.objects.field_reward_obtain_info),1)
    def test_gathering_uses_monster_field_reward_not_battle_monsters(self):
        value=self.value(20);self.assertTrue(value['object_ids'])
        result=run_field_talent(self.s,value);self.assertTrue(result['resolved'])
        self.assertEqual(self.s.catalyst,998);self.assertEqual(len(self.s.mutations()),1)
        after=field_talent_options(self.s);self.assertFalse(next(c for c in after['characters']if c['class_type']==20)['available'])
    def test_investigation_activates_buff_without_target_ids(self):
        value=self.value(6);self.assertEqual(value['object_ids'],[])
        result=run_field_talent(self.s,value);self.assertEqual(result['class_type'],6)
        after=field_talent_options(self.s);self.assertIn('生效',next(c for c in after['characters']if c['class_type']==6)['reason'])
    def test_investigation_rejects_object_ids(self):
        with self.assertRaisesRegex(ValueError,'不传'):run_field_talent(self.s,self.value(6,object_ids=[1]))
        self.assertFalse(self.s.mutations())
    def test_stale_targets_invalid_monster_budget_and_reserve_are_preconditions(self):
        for kind,changes in ((4,dict(object_ids=[2147483647])),(20,dict(object_ids=[2147483647])),(4,dict(catalyst_budget=0)),(6,dict(reserve_catalyst=1000))):
            with self.subTest(kind=kind,changes=changes):
                with self.assertRaises(ValueError):run_field_talent(self.s,self.value(kind,**changes))
                self.assertFalse(self.s.mutations())
    def test_current_pack_is_authoritative_from_managed_login(self):
        value=self.value(4);self.s.current_pack=2
        with self.assertRaisesRegex(ValueError,'卡带'):run_field_talent(self.s,value)
        self.assertFalse(self.s.mutations())
    def test_changed_character_or_map_rejects_stale_panel(self):
        value=self.value(4);self.s.chars.char_info[0].talent_exp+=1
        with self.assertRaisesRegex(ValueError,'变化'):run_field_talent(self.s,value)
        self.assertFalse(self.s.mutations())
    def test_exhausted_cooldown_and_expired_are_unavailable(self):
        for condition in ('exhausted','cooldown','dead','expired'):
            with self.subTest(condition=condition):
                s=FieldAssistant(self.catalog,Path(self.temp.name)/condition);old=self.s;self.s=s
                ch=next(c for c in s.chars.char_info if c.inven_index==4)
                skill=s.tables.rows('TalentSkillTable')[s.tables.rows('TalentTable')[s.tables.rows('CharTable')[ch.id].talentId].talentSkillGroupId,1]
                if condition=='exhausted':s.info.talent_skill_info.add(group_id=skill.groupId,use_count=100)
                if condition=='cooldown':s.info.talent_skill_info.add(group_id=skill.groupId,cool_time=20000)
                if condition=='dead':ch.hp=0
                if condition=='expired':ch.expiry_time=5000
                options=field_talent_options(s)
                entry=next(c for c in options['characters']if c['class_type']==4)
                self.assertFalse(entry['available'])
                self.assertEqual(entry['needs_healing'],condition=='dead')
                self.s=old

    def test_map_talent_revives_the_selected_actor_before_use(self):
        s=self.s
        talent=s.tables.rows('TalentTable')
        row=next(r for r in s.tables.rows('CharTable').values() if not r.type and not r.usePackTemporary
                 and r.talentId in talent and talent[r.talentId].classType==10 and s.current_pack not in talent[r.talentId].banPackId)
        s.chars.char_info.add(inven_index=100,id=row.id,hp=100,talent_level=1)
        s.chars.char_info[0].hp=0
        value=self.value(4)
        result=run_field_talent(s,value)
        self.assertTrue(result['resolved'])
        self.assertEqual([(name,args) for name,args in s.calls if name=='CharHealing'],
                         [('CharHealing',dict(inven_index=100,char_inven=[4]))])
        self.assertEqual(s.chars.char_info[0].hp,1)
    def test_payment_inventory_object_experience_or_unrelated_drift_keeps_lock(self):
        for flag in ('bad_charge','bad_inventory','bad_objects','bad_exp','bad_other'):
            with self.subTest(flag=flag):
                s=FieldAssistant(self.catalog,Path(self.temp.name)/flag);old=self.s;self.s=s
                value=self.value(4);setattr(s,flag,True)
                with self.assertRaises(WorkflowFailure):run_field_talent(s,value)
                self.assertTrue(s.pending);self.assertEqual(len(s.mutations()),1);self.s=old
    def test_research_moves_to_authored_point_then_claims_actual_reward(self):
        value=self.research();result=run_field_research(self.s,value)
        self.assertTrue(result['resolved']);self.assertEqual(result['researched'],value['object_id'])
        self.assertEqual([n for n,_ in self.s.mutations()],['SaveUserPosition','FieldObjectResearch'])
        self.assertNotIn('QuestUpdate',[n for n,_ in self.s.calls]);self.assertEqual(self.s.catalyst,1000)
    def test_research_requires_active_investigation_for_special_point(self):
        value=self.research();self.s.info.ClearField('talent_skill_info')
        options=field_talent_options(self.s)
        special=next((r for r in options['research'] if r['type']==1),None)
        if special:
            self.assertFalse(special['available']);value.update(object_id=special['id'],expected=options['expected'])
            with self.assertRaisesRegex(ValueError,'开启'):run_field_research(self.s,value)
        self.assertFalse(self.s.mutations())
    def test_postcheck_failure_reconciles_original_receipt_without_resending(self):
        value=self.value(4);self.s.fail_route='TalentSkillUse'
        with self.assertRaises(WorkflowFailure):run_field_talent(self.s,value)
        self.s.fail_after=None;count=len(self.s.mutations())
        result=reconcile_field_talent(self.s,self.case('field_talent',value))
        self.assertTrue(result['resolved']);self.assertEqual(len(self.s.mutations()),count);self.assertEqual(result['mutation_requests_sent'],0)
    def test_recovery_rejects_tampered_request_and_wrong_account(self):
        value=self.value(4);self.s.fail_route='TalentSkillUse'
        with self.assertRaises(WorkflowFailure):run_field_talent(self.s,value)
        self.s.fail_after=None;case=self.case('field_talent',value)
        with self.assertRaises(ValueError):reconcile_field_talent(self.s,dict(case,account='other'))
        journal=json.loads((Path(self.temp.name)/JOURNAL).read_text('utf8'));start=journal['actions'][-1]['ledger_start']
        prefix=self.s.api.client.rows[start]['prefix'];path=Path(self.temp.name)/(prefix+'.request.private.pb')
        request=pb.TalentSkillUseRequest.FromString(path.read_bytes());request.object_id.append(999);path.write_bytes(request.SerializeToString())
        with self.assertRaisesRegex(ValueError,'不符'):reconcile_field_talent(self.s,case)
        self.assertEqual(len(self.s.mutations()),1)

    def test_quest_range_is_exact_set_and_monster_range_type_is_only_effect(self):
        from assistant_field_talents import _quest_visible
        info=pb.PackInGameInfoResponse(quest_info=[dict(id=15)])
        self.assertFalse(_quest_visible(NS(questRange=[10,20],rangeType=2),None,info,None))
        self.assertTrue(_quest_visible(NS(questRange=[10,15,20],rangeType=2),None,info,None))
        self.assertTrue(_quest_visible(NS(questRange=[],rangeType=0),None,info,None))

    def test_recovery_rejects_missing_send_in_the_saved_action_chain(self):
        value=self.value(4);self.s.fail_route='TalentSkillUse'
        with self.assertRaises(WorkflowFailure):run_field_talent(self.s,value)
        self.s.fail_after=None;path=Path(self.temp.name)/JOURNAL
        journal=json.loads(path.read_text('utf8'));journal['actions']=[];path.write_text(json.dumps(journal),'utf8')
        with self.assertRaisesRegex(ValueError,'缺项'):reconcile_field_talent(self.s,self.case('field_talent',value))
        self.assertEqual(len(self.s.mutations()),1)

    def test_field_cache_dependencies_and_recovery_descriptor_are_connected(self):
        from assistant_cache import QueryCache,INVALIDATIONS
        from assistant_recovery import recovery_descriptor
        cache=QueryCache(Path(self.temp.name)/'cache','offline','v1')
        cache.data['panels']['life']=dict(responses={'FishingInfo':{}},dependent_queries=['PackInGameInfo'])
        cache.invalidate(INVALIDATIONS['field_talent'])
        self.assertTrue(cache.data['panels']['life']['stale'])
        case=self.case('field_talent',self.value(4))
        descriptor=recovery_descriptor(case,set())
        self.assertEqual(descriptor['action'],'field_talent_check');self.assertFalse(descriptor['can_resume'])

    def test_empty_monster_scope_never_sends_an_invalid_empty_group_query(self):
        from assistant_field_talents import _read_state,_read_monsters
        pack=deepcopy(self.s.tables.rows('PackTable')[1]);pack.ClearField('fieldMonsterGroupId')
        original=self.s.tables.rows
        with patch.object(self.s.tables,'rows',side_effect=lambda name: {1:pack} if name=='PackTable' else original(name)):
            state=_read_state(self.s,1)
        self.assertEqual(state['MonsterInfo'],pb.MonsterInfoResponse())
        self.assertNotIn('MonsterInfo',[name for name,_ in self.s.calls])
        pack.fieldMonsterGroupId.append(123)
        self.assertEqual(_read_monsters(self.s,pack),self.s.monsters)
        self.assertEqual(self.s.calls[-1],('MonsterInfo',dict(group_id=[123])))

    def test_unsupported_current_pack_disables_only_map_talents_without_extra_queries(self):
        self.s.api.client.current_pack_id=3009
        with patch('assistant_field_talents._world',side_effect=ValueError('卡带 3009 缺少测试场景')):
            options=field_talent_options(self.s)
        self.assertFalse(options['available']);self.assertIn('3009',options['reason'])
        self.assertEqual(options['characters'],[]);self.assertEqual(options['research'],[])
        self.assertEqual(self.s.calls,[]);self.assertEqual(self.s.mutations(),[])


class HubAssistant(FieldAssistant):
    """Synthetic server, real hub DB/scene; never sends game requests."""
    def __init__(self,catalog,directory):
        super().__init__(catalog,directory)
        self.api.client.current_pack_id=3009;self.current_pack=3009
        self.packs=pb.PackInfoResponse(pack_info=[dict(id=3009,is_buy=True,active_time=1)])
        self.position['MapId']=30091
        self.box_award_types={4};self.room=pb.MyRoomUserInfo(owner_index=1);self.fish=pb.FishingItemInfoResponse()
        self.monster_sidecar=pb.MonsterDBInfo(active_flag=True)
    def read(self,name,**params):
        if name not in ('MyRoomUserInfo','FishingItemInfo'):return super().read(name,**params)
        self.calls.append((name,deepcopy(params)))
        if self.fail_after is not None and self.writes>=self.fail_after:raise WorkflowFailure('offline injected field postcheck')
        response=pb.MyRoomUserInfoResponse(room_info=self.room) if name=='MyRoomUserInfo' else deepcopy(self.fish)
        return self.record(name,params,response)
    def mutation(self,name,**params):
        if name!='FieldObjectReward':return super().mutation(name,**params)
        self.calls.append((name,deepcopy(params)));self.pending=True;self.writes+=1
        row=PackDesign(self.tables,3009).rows('FieldRewardObjectTable')[params['field_object_id']]
        assert params['pack_id']==3009 and params['field_object_group_id']==row.fieldObjectGroupId
        response=pb.FieldObjectRewardResponse()
        response.monster_info.CopyFrom(self.monster_sidecar)
        if 4 in self.box_award_types:
            response.reward_info_bundle.item_info.add(type=4,item_count=100)
            if not self.bad_inventory:self.gold+=100
        if 28 in self.box_award_types:
            trophy=response.reward_info_bundle.my_room_trophy_info.add(inven_index=701)
            if not self.bad_inventory:self.room.trophy_info.add().CopyFrom(trophy)
        if 56 in self.box_award_types:
            fish=response.reward_info_bundle.fish_info.add(inven_index=702)
            if not self.bad_inventory:self.fish.fish_info.add().CopyFrom(fish)
        if self.bad_charge:self.catalyst-=1
        if not self.bad_objects:self.objects.field_reward_obtain_info.add(id=row.id)
        result=self.record(name,params,response)
        if name==self.fail_route:self.fail_after=self.writes
        return result
    def mutations(self):
        return [(n,p)for n,p in self.calls if n in ('TalentSkillUse','SaveUserPosition','FieldObjectResearch','FieldObjectReward')]


class HubRewardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.catalog=NameCatalog()
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.s=HubAssistant(self.catalog,self.temp.name)
    def value(self):
        options=field_talent_options(self.s)
        self.assertTrue(options['available'],options.get('reason'))
        return dict(pack_id=3009,map_id=30091,object_id=options['manual_rewards'][0]['id'],expected=options['expected'])
    def test_zero_pack_id_hub_uses_unique_global_map_ownership(self):
        design=PackDesign(self.catalog.tables,3009)
        self.assertEqual(design.path.name,'F70669FA68A204EF6E598D41C06213B22631F986.db')
        options=field_talent_options(self.s)
        self.assertEqual([r['id']for r in options['manual_rewards']],[5031,5032,5033])
        self.assertTrue(all(r['type']==2 and r['available']for r in options['manual_rewards']))
        self.assertEqual(next(c for c in options['characters']if c['class_type']==4)['objects'],[])
        self.assertNotIn('MonsterInfo',[n for n,_ in self.s.calls])
    def test_hub_claim_moves_and_sends_exact_unique_box_without_catalyst(self):
        value=self.value();self.assertEqual(normalize('field_reward',value),value)
        result=run_field_reward(self.s,value)
        self.assertTrue(result['resolved']);self.assertEqual(result['obtained'],5031)
        self.assertEqual(self.s.catalyst,1000);self.assertEqual(self.s.gold,100)
        self.assertEqual([n for n,_ in self.s.mutations()],['SaveUserPosition','FieldObjectReward'])
        self.assertEqual(self.s.mutations()[-1][1],dict(pack_id=3009,field_object_group_id=101,field_object_id=5031))
        self.assertEqual([r['id']for r in field_talent_options(self.s)['manual_rewards']],[5032,5033])
    def test_hub_claim_rejects_non_source_or_stale_target_before_mutating(self):
        value=self.value();value['object_id']=2147483647
        with self.assertRaises(ValueError):run_field_reward(self.s,value)
        self.assertFalse(self.s.mutations())
        value=self.value();self.s.objects.field_reward_obtain_info.add(id=value['object_id'])
        with self.assertRaises(ValueError):run_field_reward(self.s,value)
        self.assertFalse(self.s.mutations())
    def test_hub_claim_requires_actual_inventory_object_and_zero_cost_postchecks(self):
        for flag in ('bad_inventory','bad_objects','bad_charge'):
            with self.subTest(flag=flag):
                s=HubAssistant(self.catalog,Path(self.temp.name)/flag);old=self.s;self.s=s
                value=self.value();setattr(s,flag,True)
                with self.assertRaises(WorkflowFailure):run_field_reward(s,value)
                self.assertTrue(s.pending);self.assertEqual(len(s.mutations()),2)
                self.s=old
    def test_hub_claim_reconciles_original_receipt_without_reopening_box(self):
        value=self.value();self.s.fail_route='FieldObjectReward'
        with self.assertRaises(WorkflowFailure):run_field_reward(self.s,value)
        self.s.fail_after=None;count=len(self.s.mutations())
        case=dict(name='field_reward',parameters=value,evidence=self.temp.name,account='exploration-offline',data_version='current-offline')
        result=reconcile_field_talent(self.s,case)
        self.assertTrue(result['resolved']);self.assertEqual(len(self.s.mutations()),count)
        self.assertEqual(result['mutation_requests_sent'],0)
    def test_unique_box_rejects_real_or_unknown_monster_side_effects(self):
        for case in ('identity','state','unknown'):
            s=HubAssistant(self.catalog,Path(self.temp.name)/case);self.s=s
            value=self.value()
            if case=='identity':s.monster_sidecar.monster_id=42
            elif case=='state':s.monster_sidecar.life_end_time=1
            else:s.monster_sidecar.MergeFromString(b'\xa0\x06\x01')
            with self.subTest(case=case),self.assertRaises(WorkflowFailure):run_field_reward(s,value)
            self.assertTrue(s.pending)
    def test_nested_box_trophy_and_fish_take_full_snapshots_and_recover_without_resend(self):
        original=self.s.tables.rows
        root=NS(itemType=[9],itemId=[9000000],itemCount=[1])
        nested=NS(itemType=[28,56],itemId=[1,2],itemCount=[1,1])
        def rows(table):
            if table=='RewardGroupTable':return dict(original(table))|{240003:root,9000001:nested}
            if table=='RandomBoxTable':return dict(original(table))|{9000000:NS(rewardGroupId=9000001)}
            return original(table)
        self.s.box_award_types={28,56};self.s.fail_route='FieldObjectReward'
        with patch.object(self.s.tables,'rows',side_effect=rows):
            value=self.value()
            with self.assertRaises(WorkflowFailure):run_field_reward(self.s,value)
            self.s.fail_after=None;count=len(self.s.mutations())
            case=dict(name='field_reward',parameters=value,evidence=self.temp.name,account='exploration-offline',data_version='current-offline')
            result=reconcile_field_talent(self.s,case)
        self.assertTrue(result['resolved']);self.assertEqual(len(self.s.mutations()),count)
        self.assertEqual(result['mutation_requests_sent'],0)
        self.assertEqual([c['category']for c in result['result']['inventory']['changes']],['my_room_trophy_info','fish_info'])
        self.assertEqual(sum(n=='MyRoomUserInfo'for n,_ in self.s.calls),2)
        self.assertEqual(sum(n=='FishingItemInfo'for n,_ in self.s.calls),2)
    def test_missing_malformed_or_cyclic_box_metadata_blocks_before_moving(self):
        value=self.value();original=self.s.tables.rows
        for group in (None,NS(itemType=[4],itemId=[],itemCount=[100]),NS(itemType=[9],itemId=[9000000],itemCount=[1])):
            def rows(table):
                if table=='RewardGroupTable':return dict(original(table))|{240003:group}
                if table=='RandomBoxTable':return dict(original(table))|{9000000:NS(rewardGroupId=240003)}
                return original(table)
            with self.subTest(group=group),patch.object(self.s.tables,'rows',side_effect=rows):
                with self.assertRaises(ValueError):run_field_reward(self.s,value)
            self.assertFalse(self.s.mutations())
    def test_map_owner_fallback_rejects_ambiguous_conflicting_and_mixed_sources(self):
        import sqlite3
        from contextlib import closing
        from google.protobuf import message_factory
        original=self.catalog.tables
        cls=message_factory.GetMessageClass(original.pool.FindMessageTypeByName('Proto.Design.pack3009.FieldNpcTable'))
        other_map=next(r.id for r in original.rows('MapTable').values()if r.packId==1)
        for case,records,duplicate in [('ambiguous',[(0,30091)],True),('conflicting',[(1,30091)],False),('mixed',[(0,30091),(0,other_map)],False)]:
            paths=[]
            for number in range(2 if duplicate else 1):
                path=Path(self.temp.name)/(case+str(number)+'.db')
                with closing(sqlite3.connect(path))as db:
                    db.execute('CREATE TABLE FieldNpcTable(ProtoBuf BLOB)')
                    db.executemany('INSERT INTO FieldNpcTable VALUES(?)',[(cls(id=i+1,packId=pack,mapId=map_id).SerializeToString(),)for i,(pack,map_id)in enumerate(records)])
                    db.commit()
                paths.append(path.resolve())
            tables=NS(cache={},databases={'FieldNpcTable':paths},pool=original.pool,rows=original.rows)
            with self.subTest(case=case),self.assertRaisesRegex(ValueError,'唯一'):PackDesign(tables,3009)


if __name__=='__main__':unittest.main()
