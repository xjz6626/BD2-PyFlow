"""Real recipe material/catalyst costs, dependency order and no-resend recovery."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from assistant_service import integer
from assistant_crafting_plan import (normalize_crafting,crafting_fingerprint,compile_crafting,
    recipe_cost,equipment_outputs,run_crafting,reconcile_crafting,crafting_options,
    _asset_state,_complete_assets,_batch_definition,JOURNAL,RECOVERY)
from asset_plan_common import costs, payment
from assistant_monster_equipment import monster_plan, run_monster_equipment, upgrade_steps
from assistant_target_crafting import normalize_target_crafting, run_target_crafting
from captured_api import CapturedAPI
from game_catalog import NameCatalog
from game_workflows import WorkflowFailure


class CraftService:
    def __init__(self,catalog,directory):
        self.catalog=catalog;self.tables=catalog.tables;self.materials={};self.gears=[];self.chars=[]
        self.gold=10**9;self.catalyst=10**9;self.capacity=10000;self.sent=[];self.pending=False;self.unknown=False;self.wrong=None
        self.pack_id=3009;self.active_pack=0;self.pack_owned=True;self.pack_retry=False;self.active_battle=False
        self.pack_position=dict(MapId=30091,PlayerPosition=dict(x=0,y=0,z=0));self.sequence=[];self.capture=False;self.login_count=0;self.reject=False
        self.crafted_designs=[];self.next_gear=1001;self.craft_lock_quality=None
        self.smelting_results=[]
        self.recycle_partial=False
        for kind,ident in [(9,11),(8,22)]:
            row=next(r for r in self.tables.rows('CharTable').values()if r.talentId and not r.type and not r.usePackTemporary and self.tables.get('TalentTable',r.talentId).classType==kind and self.tables.get('TalentTable',r.talentId).maxLevel==5)
            self.chars.append(pb.CharDBInfo(inven_index=ident,id=row.id,level=1,talent_level=5,hp=100,expiry_time=-32400000))
        self.api=type('API',(),{'client':type('Client',(),{'directory':directory,'state_context':dict(account='a',data_version='v')})()})()
        self.api.client.rows=[];self.api.client.owner_index=1
        self.api.client.managed_refresh_wallet=self.refresh
        self.progress=lambda *a:None;self.stopped=lambda:False
    def _capture(self,name,params,response=None,prefix=None):
        seq=1000+len(self.api.client.rows)
        prefix=prefix or f'{seq}-{name}'
        request=getattr(pb,name+'Request')(seq=seq,**params)
        row=dict(path='/'+name,prefix=prefix,status='returned'if response is not None else'sent',decoded=response is not None,
            transport=dict(path='/'+name,request_seq=seq,http_status=200,error_type=0))
        self.api.client.rows.append(row)
        if self.capture:
            directory=Path(self.api.client.directory);target=directory/prefix;target.parent.mkdir(parents=True,exist_ok=True)
            (directory/(prefix+'.request.private.pb')).write_bytes(request.SerializeToString())
            if response is not None:(directory/(prefix+'.response.private.pb')).write_bytes(response.SerializeToString())
            (directory/'ledger.private.json').write_text(json.dumps(self.api.client.rows),'utf-8')
        return row
    def refresh(self,phase):
        if phase=='crafting_full_precheck':self.capture=True
        self.login_count+=1;self.active_pack=0;self.sequence.append('LoginUser')
        user=pb.UserDBInfo(owner_index=1,gold=self.gold,catalyst=self.catalyst,equip_slot=self.capacity,last_play_pack_id=self.pack_id)
        self._capture('LoginUser',{},pb.LoginUserResponse(user_info=user),f'wallet-refresh-{self.login_count:04d}/login')
        return user
    def read(self,name,**params):
        result=self._read(name,**params);self.sequence.append(name);self._capture(name,params,result)
        return result
    def add_reviver(self):
        self.pack_id=3
        for row in self.tables.rows('CharTable').values():
            talent=self.tables.rows('TalentTable').get(row.talentId)
            skill=self.tables.rows('TalentSkillTable').get((talent.talentSkillGroupId,1)) if talent else None
            if not row.type and not row.usePackTemporary and skill and skill.classType==10 and self.pack_id not in talent.banPackId:
                self.chars.append(pb.CharDBInfo(inven_index=33,id=row.id,hp=100,talent_level=1))
                return skill.catalystValue
        raise AssertionError('Missing current revival talent fixture')
    def _read(self,name,**params):
        if name=='EquipInfo':return pb.EquipInfoResponse(equip_info=self.gears)
        if name=='CharInfo':return pb.CharInfoResponse(char_info=self.chars)
        if name=='ItemInfo':return pb.ItemInfoResponse(item_info=[pb.ItemDBInfo(type=int(k.split(':')[0]),item_id=int(k.split(':')[1]),item_count=n,item_unique_id=i+1,expiry_time=-32400000)for i,(k,n)in enumerate(self.materials.items())])
        if name=='ServerNowTime':return pb.ServerNowTimeResponse(server_time=1000)
        if name in ('PresetInfo','EquipPresetInfo','PvpBattleDeckInfo','MonsterHuntPresetInfo','CostumeInfo'):
            return getattr(pb,name+'Response')()
        if name=='PackInfo':return pb.PackInfoResponse(pack_info=[pb.PackDBInfo(id=self.pack_id,is_retry=self.pack_retry)]if self.pack_owned else[])
        if name=='PackInGameInfo':
            assert params==dict(pack_id=self.pack_id)
            self.active_pack=self.pack_id
            return pb.PackInGameInfoResponse(position=json.dumps(self.pack_position),has_active_battle=self.active_battle)
        raise AssertionError(name)
    def mutation(self,name,**params):
        if name in ('Alchemy','AlchemyBatch'):assert self.active_pack==self.pack_id>0,'Alchemy without a server current-pack context'
        self.sequence.append(name);entry=self._capture(name,params);self.sent.append((name,params));self.pending=True
        if self.reject:
            entry.update(status='returned',decoded=False);entry['transport']['error_type']=10
            (Path(self.api.client.directory)/'ledger.private.json').write_text(json.dumps(self.api.client.rows),'utf-8')
            raise WorkflowFailure('explicit business rejection',reconciliation_required=True)
        if name=='CharHealing':
            assert self.active_pack==self.pack_id and not params.get('food_index')
            caster=next(char for char in self.chars if char.inven_index==params['inven_index'])
            talent=self.tables.get('TalentTable',self.tables.get('CharTable',caster.id).talentId)
            skill=self.tables.get('TalentSkillTable',(talent.talentSkillGroupId,caster.talent_level))
            self.catalyst-=skill.catalystValue*len(params['char_inven'])
            response=pb.CharHealingResponse()
            for char in self.chars:
                if char.inven_index in params['char_inven']:
                    assert char.hp==0
                    char.hp=1
                    response.char_info.add().CopyFrom(char)
            return response
        if name in ('EquipBreak','EquipUpgradeToBreakAuto'):
            indices=params['inven_index'] if name=='EquipBreak' else params['equip_inven_index']
            gears=[next(g for g in self.gears if g.inven_index==index) for index in indices]
            upgrade=name=='EquipUpgradeToBreakAuto'
            response=(pb.EquipUpgradeToBreakAutoResponse(result_type=4 if self.recycle_partial else 6)
                      if upgrade else pb.EquipBreakResponse())
            table=self.tables.rows('EquipmentGrowthTable')
            for gear in gears:
                design=self.tables.rows('EquipmentTable')[gear.base_info.id]
                if upgrade:
                    target=params['upgrade_target_level']
                    assert target==design.maxLevel
                    partial=self.recycle_partial and gear==gears[-1]
                    final=min(target,gear.base_info.level+1) if partial else target
                    paid=sum(round(table[design.growthGroupId,l].upgradeItemCount[0]/round(table[design.growthGroupId,l].upgradeSuccessRatio,6))
                             for l in range(gear.base_info.level,final))
                    assert self.gold>=paid
                    self.gold-=paid
                    gear.base_info.level=final
                    response.try_count+=1
                    response.upgrade_used_gold+=paid
                    if partial:
                        response.equip_info.add().CopyFrom(gear)
                        break
                growth=table[design.growthGroupId,gear.base_info.level]
                for key,amount in costs(growth,'breakResultItem').items():
                    kind,item=map(int,key.split(':'))
                    self.materials[key]=self.materials.get(key,0)+amount
                    response.reward_info_bundle.item_info.add(type=kind,item_id=item,item_count=amount)
                self.gears.remove(gear)
            return response
        if name=='EquipSequenceUpgrade':
            gear=next(g for g in self.gears if g.inven_index==params['inven_index'])
            design=self.tables.get('EquipmentTable',gear.base_info.id)
            target=min(params['upgrade_target_level'],gear.base_info.level+params['upgrade_count'])
            tries=target-gear.base_info.level
            gold=sum(costs(self.tables.get('EquipmentGrowthTable',(design.growthGroupId,level)),'upgradeItem')['4:0']
                     for level in range(gear.base_info.level,target))
            assert self.gold>=gold
            self.gold-=gold
            gear.base_info.level=target
            del gear.base_info.rank[:]
            gear.base_info.rank.extend([1]*(target//3))
            return pb.EquipSequenceUpgradeResponse(equip_info=gear,try_count=tries,upgrade_used_gold=gold,
                result_type=6 if target==params['upgrade_target_level'] else 7)
        if name=='EquipSequenceSmelting':
            from smelting_rules import smelt_quote
            gear=next(g for g in self.gears if g.inven_index==params['inven_index'])
            quote=smelt_quote(gear,self.tables)
            result_type,qty,ranks=self.smelting_results.pop(0) if self.smelting_results else (6,1,[3,3,3])
            assert 0<=qty<=params['smelting_count']
            response=pb.EquipSequenceSmeltingResponse(try_count=qty,success_count=int(ranks is not None),
                                                       result_type=result_type)
            if qty:
                for key,unit in quote['unit_cost'].items():
                    kind,ident=map(int,key.split(':'))
                    amount=unit*qty
                    if kind==4:self.gold-=amount
                    else:self.materials[key]-=amount
                    response.consume_item_info.add(type=kind,item_id=ident,item_count=amount)
            if ranks is not None:
                del gear.base_info.rank[:]
                gear.base_info.rank.extend(ranks)
            response.equip_info.CopyFrom(gear)
            return response
        if name=='EquipUpgrade':
            gear=next(g for g in self.gears if g.inven_index==params['inven_index'])
            for item in params['item_info']:
                self.materials[f'{item.type}:{item.item_id}']-=item.item_count
            gear.base_info.level+=1
            if gear.base_info.level%3==0:
                while len(gear.base_info.sub_option)<gear.base_info.level//3:
                    gear.base_info.sub_option.add(id=1+len(gear.base_info.sub_option))
            return pb.EquipUpgradeResponse(equip_info=gear,result_type=0)
        kind='equipment'if name=='EquipMaking'else'alchemy'
        table='EquipmentMakingTable'if kind=='equipment'else'AlchemyTable';row=self.tables.get(table,params['making_id'if kind=='equipment'else'alchemy_id'])
        # Independent fixture payment checks include the implicit wallet fee.
        char=next(c for c in self.chars if c.inven_index==params['inven_index']);talent=self.tables.get('TalentTable',self.tables.get('CharTable',char.id).talentId)
        skill=self.tables.get('TalentSkillTable',(talent.talentSkillGroupId,row.talentLevel))
        count=params.get('making_count',1) if kind=='equipment' else params.get('alchemy_count',1)
        catalyst=skill.catalystValue*(row.resultItemCount if kind=='alchemy'and row.alchemyCategory==2 else 1)*count
        if name=='AlchemyBatch':
            # A server fixture consumes the explicit submitted material pool,
            # recursively synthesizing deficits; unrelated owned stock is not
            # magically selected by the fake server.
            supplied={}
            for item in params['item_info']:
                key=f'{item.type}:{item.item_id}';supplied[key]=supplied.get(key,0)+item.item_count
            def convert(recipe,amount):
                fee=self.tables.get('TalentSkillTable',(talent.talentSkillGroupId,recipe.talentLevel)).catalystValue*amount
                for typ,ident,n in zip(recipe.materialItemType,recipe.materialItemId,recipe.materialItemCount):
                    key=f'{typ}:{ident}';required=n*amount;take=min(supplied.get(key,0),required)
                    supplied[key]=supplied.get(key,0)-take
                    if take<required:
                        child=next(r for r in self.tables.rows('AlchemyTable').values()if r.alchemyCategory==1 and(r.resultItemType,r.resultItemId)==(typ,ident))
                        fee+=convert(child,required-take)
                return fee
            catalyst=convert(row,count)
            if any(supplied.values()):raise AssertionError('Batch submitted unused materials')
        self.catalyst-=catalyst
        for item in params['item_info']:
            if item.type==12:raise AssertionError('Catalyst is implicit, not submitted ItemInfo')
            self.materials[f'{item.type}:{item.item_id}']-=item.item_count
        cap=sum(g.needExp for g in self.tables.rows('TalentGrowthTable').values()if g.groupId==talent.growthGroupId and g.id<=char.talent_level)
        raw_exp=15;char.talent_exp+=max(0,min(raw_exp,cap-char.talent_exp))
        if kind=='equipment':
            allowed,per_craft=equipment_outputs(self.tables,row)
            new=[]
            for _ in range(per_craft*count):
                design=self.crafted_designs.pop(0) if self.crafted_designs else min(allowed)
                quality=self.tables.get('EquipmentTable',design).qualityType
                new.append(pb.EquipDBInfo(inven_index=self.next_gear,base_info=pb.EquipBaseInfo(id=design,level=0),
                                          lock_flag=int(quality==self.craft_lock_quality)))
                self.next_gear+=1
            self.gears.extend(new);response=pb.EquipMakingResponse(equip_info=new,add_talent_exp=raw_exp)
        else:
            key=f'{row.resultItemType}:{row.resultItemId}';amount=row.resultItemCount*count;self.materials[key]=self.materials.get(key,0)+amount
            response=getattr(pb,name+'Response')(item_info=[pb.ItemDBInfo(type=row.resultItemType,item_id=row.resultItemId,item_count=amount)],add_talent_exp=raw_exp)
        if self.wrong=='catalyst':self.catalyst+=1
        if self.wrong=='unrelated_item':self.materials['8:999999']=1
        if self.wrong=='equipment':self.gears[-1].base_info.id=999999
        if self.wrong=='pack':self.pack_position['MapId']+=1
        if self.unknown:raise WorkflowFailure('lost craft response',reconciliation_required=True)
        return response
    def verified(self,name,result,checks):self.pending=False;return result


class CraftingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.catalog=NameCatalog();cls.tables=cls.catalog.tables
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.service=CraftService(self.catalog,self.temp.name)
        # All raw input types, with real table IDs. Tests remove selected stock.
        for name in ['AlchemyTable','EquipmentMakingTable']:
            for r in self.tables.rows(name).values():
                for typ,ident in zip(r.materialItemType,r.materialItemId):self.service.materials[f'{typ}:{ident}']=100000
    def params(self,**kw):
        s=self.service
        raw=dict(expected=crafting_fingerprint(s.read('EquipInfo'),s.read('CharInfo'),s.read('ItemInfo')),recipe_type='equipment',recipe=1,character=11,alchemy_character=22,count=1,auto_alchemy=False,gold_budget=10**9,material_budget={k:10**9 for k in s.materials}|{'12:0':10**9})
        raw.update(kw);return normalize_crafting(raw,integer)
    def compile(self,p):
        s=self.service;return compile_crafting(s.read('EquipInfo'),s.read('CharInfo'),s.read('ItemInfo'),self.tables,p,1000,dict(gold=s.gold,catalyst=s.catalyst,equip_slot=s.capacity))

    def test_ancient_crystal_options_count_compatible_gear_and_only_usable_crystals(self):
        service=self.service
        gear_ids=(42013,43013,43034,42024,43124,42011,41011,42112,43012,42010,43110)
        service.gears.extend(pb.EquipDBInfo(inven_index=i+1,base_info=pb.EquipBaseInfo(id=ident))
                             for i,ident in enumerate(gear_ids))
        items=service.read('ItemInfo')
        for stack in items.item_info:
            if (stack.type,stack.item_id)==(8,603):
                stack.item_count=11
        items.item_info.add(type=8,item_id=603,item_unique_id=9991,item_count=100,keep_flag=1)
        items.item_info.add(type=8,item_id=603,item_unique_id=9992,item_count=100,expiry_time=900)
        options=crafting_options(service,items=items)['ancient_crystal']
        self.assertEqual(options['stock']['8:603'],11)
        self.assertEqual(options['materials']['8:603'],'远古水晶')
        recipes={r['id']:r for r in options['recipes']}
        self.assertEqual(list(recipes),[325,301,308,313,319,315,321,304,311,316,322,318,324])
        self.assertEqual([recipes[i]['owned'] for i in (325,308,311,301,304,313,319,322)],[1,0,1,0,1,0,1,0])
        self.assertEqual({r['min_stars'] for r in recipes.values()},{3})
        self.assertEqual({r['cost']['8:603'] for r in recipes.values()},{5})
        self.assertEqual(recipes[325]['recycle_gold'],163829)
        self.assertEqual(recipes[325]['worker']['index'],'11')
        self.assertFalse(service.sent)

    def test_ancient_crystal_recipe_visible_before_worker_and_uses_existing_hard_budget(self):
        service=self.service
        service.chars[0].talent_level=4
        guide=crafting_options(service)['ancient_crystal']['recipes'][0]
        self.assertIsNone(guide['worker'])
        self.assertEqual(guide['level'],5)
        service.chars[0].talent_level=5
        options=crafting_options(service)
        ring=options['ancient_crystal']['recipes'][0]
        params=self.params(expected=options['expected'],recipe=ring['id'],character=ring['worker']['index'],
                           gold_budget=0,material_budget=ring['cost'])
        self.assertTrue(self.compile(params)['available'])
        self.assertFalse(self.compile(dict(params,count=2))['available'])
        result=run_crafting(service,params)
        self.assertEqual(result['completed'],1)
        self.assertEqual(result['spent']['8:603'],5)
        self.assertEqual([name for name,_ in service.sent],['EquipMaking'])

    def test_target_crafting_only_recycles_new_below_threshold_and_counters_use_held_stock(self):
        s=self.service
        s.gears=[pb.EquipDBInfo(inven_index=i,base_info=pb.EquipBaseInfo(id=design))
                 for i,design in enumerate((43013,42013),1)]
        s.crafted_designs=[42013,43013,43011]
        p=normalize_target_crafting(dict(expected=self.params()['expected'],goals=[
            dict(recipe=325,target=2,character=11),dict(recipe=313,target=1,character=11)]),integer)
        result=run_target_crafting(s,p)
        self.assertEqual([name for name,_ in s.sent],['EquipMaking','EquipUpgradeToBreakAuto','EquipMaking','EquipMaking'])
        self.assertEqual(s.sent[1][1]['upgrade_target_level'],9)
        self.assertEqual(s.sent[1][1]['equip_inven_index'],[1001])
        self.assertEqual([(r['held'],r['dismantled']) for r in result['targets']],[(2,1),(1,0)])
        self.assertEqual(result['spent']['8:603'],15)
        self.assertEqual(result['spent']['4:0'],163829)
        self.assertEqual(result['recycle_rewards']['8:10'],1368)
        self.assertEqual([g.base_info.id for g in s.gears],[43013,42013,43013,43011])

    def test_target_crafting_stops_when_retry_cannot_be_paid(self):
        s=self.service
        s.materials['8:603']=6
        s.crafted_designs=[42010]
        p=normalize_target_crafting(dict(expected=self.params()['expected'],goals=[dict(recipe=301,target=3,character=11)]),integer)
        result=run_target_crafting(s,p)
        self.assertEqual(result['targets'][0]['held'],0)
        self.assertEqual(result['spent']['8:603'],5)
        self.assertEqual(s.materials['8:603'],1)
        self.assertIn('远古水晶不足',result['validation'])
        self.assertEqual([route for route,_ in s.sent],['EquipMaking','EquipUpgradeToBreakAuto'])

    def test_target_crafting_recursively_tops_up_only_missing_materials(self):
        s=self.service
        s.materials.update({'8:603':5,'8:224':6,'8:214':5,'8:204':25,'8:521':6,'8:511':10})
        s.crafted_designs=[43010]
        p=normalize_target_crafting(dict(expected=self.params()['expected'],goals=[dict(recipe=301,target=1,character=11)]),integer)
        result=run_target_crafting(s,p)
        self.assertEqual([name for name,_ in s.sent],['AlchemyBatch','AlchemyBatch','EquipMaking'])
        self.assertEqual([(q['alchemy_id'],q['alchemy_count'],q['inven_index']) for _,q in s.sent[:2]],
                         [(305,1,22),(306,1,22)])
        self.assertEqual({f'{i.type}:{i.item_id}':i.item_count for i in s.sent[0][1]['item_info']},
                         {'8:214':5,'8:204':25})
        self.assertEqual(result['alchemy_batches'],2)
        self.assertEqual(result['targets'][0]['held'],1)
        self.assertEqual(s.materials['8:603'],0)

    def test_target_crafting_revives_selected_smith_and_needed_alchemist(self):
        s=self.service
        cost=s.add_reviver()
        for char in s.chars[:2]:char.hp=0
        s.chars.append(pb.CharDBInfo(inven_index=44,id=s.chars[2].id,hp=0,talent_level=1))
        s.materials['8:224']=6
        s.crafted_designs=[43010]
        expected=self.params()['expected']
        guide=crafting_options(s)['ancient_crystal']
        self.assertTrue(next(r for r in guide['recipes'] if r['id']==301)['worker']['needs_healing'])
        p=normalize_target_crafting(dict(expected=expected,goals=[dict(recipe=301,target=1,character=11)]),integer)
        before=s.catalyst
        result=run_target_crafting(s,p)
        self.assertEqual([route for route,_ in s.sent],['CharHealing','AlchemyBatch','EquipMaking'])
        self.assertEqual(s.sent[0][1],dict(inven_index=33,char_inven=[22,11]))
        self.assertEqual(s.chars[-1].hp,0)
        self.assertEqual(result['spent']['12:0'],before-s.catalyst)
        self.assertGreater(result['spent']['12:0'],2*cost)
        self.assertIn('为 2 名角色补血',result['validation'])

    def test_target_crafting_skips_healing_when_recipe_does_not_need_alchemy(self):
        s=self.service
        s.chars[1].hp=0
        s.crafted_designs=[43010]
        p=normalize_target_crafting(dict(expected=self.params()['expected'],goals=[dict(recipe=301,target=1,character=11)]),integer)
        run_target_crafting(s,p)
        self.assertEqual([route for route,_ in s.sent],['EquipMaking'])
        self.assertEqual(s.chars[1].hp,0)

    def test_target_crafting_batches_screen_new_armor_and_finish_only_kept_gear(self):
        s=self.service
        s.gears=[pb.EquipDBInfo(inven_index=1,base_info=pb.EquipBaseInfo(id=42011))]
        s.craft_lock_quality=3
        s.crafted_designs=[42011,41011,43011,43011,43011,43011]
        p=normalize_target_crafting(dict(expected=self.params()['expected'],batch_size=3,finish_gear=True,
            goals=[dict(recipe=313,target=2,character=11)]),integer)
        result=run_target_crafting(s,p)
        self.assertEqual([q['making_count'] for route,q in s.sent if route=='EquipMaking'],[3,3])
        self.assertEqual([q for route,q in s.sent if route=='EquipUpgradeToBreakAuto'],
                         [dict(equip_inven_index=[1001,1002],upgrade_target_level=9)])
        self.assertEqual([q['inven_index'] for route,q in s.sent if route=='EquipSequenceUpgrade'],[1003,1004,1005,1006])
        self.assertEqual([q['target_score'] for route,q in s.sent if route=='EquipSequenceSmelting'],[18,18,18,18])
        self.assertEqual([(g.inven_index,g.base_info.level) for g in s.gears],[(1,0),(1003,9),(1004,9),(1005,9),(1006,9)])
        self.assertTrue(all(g.lock_flag for g in s.gears[1:]))
        self.assertEqual(result['targets'][0],dict(recipe=313,goal=2,held=4,crafted=6,dismantled=2,upgraded=4,refined=4))

    def test_target_crafting_does_not_disassemble_protected_low_star_gear(self):
        s=self.service
        s.craft_lock_quality=2
        s.crafted_designs=[42011]
        params=normalize_target_crafting(dict(expected=self.params()['expected'],finish_gear=True,
            goals=[dict(recipe=313,target=1,character=11)]),integer)
        with self.assertRaisesRegex(ValueError,'新装备状态已经变化'):
            run_target_crafting(s,params)
        self.assertEqual([route for route,_ in s.sent],['EquipMaking'])
        self.assertTrue(s.gears[0].lock_flag)

    def test_target_crafting_shrinks_batch_and_preplans_aggregate_alchemy(self):
        s=self.service
        s.materials.update({'8:603':100,'8:521':0,'8:511':400,'8:501':0})
        s.crafted_designs=[43013]*2
        p=normalize_target_crafting(dict(expected=self.params()['expected'],batch_size=6,
            goals=[dict(recipe=325,target=6,character=11)]),integer)
        result=run_target_crafting(s,p)
        self.assertEqual([route for route,_ in s.sent],['AlchemyBatch','EquipMaking'])
        self.assertEqual(s.sent[0][1]['alchemy_count'],40)
        self.assertEqual(s.sent[1][1]['making_count'],2)
        self.assertEqual(result['targets'][0]['held'],2)
        self.assertEqual(result['spent']['8:603'],10)
        self.assertIn('不足',result['validation'])

    def test_target_crafting_verifies_partial_batch_dismantling(self):
        s=self.service
        s.recycle_partial=True
        s.crafted_designs=[42011,42011]
        p=normalize_target_crafting(dict(expected=self.params()['expected'],batch_size=2,
            goals=[dict(recipe=313,target=2,character=11)]),integer)
        result=run_target_crafting(s,p)
        self.assertEqual([route for route,_ in s.sent],['EquipMaking','EquipUpgradeToBreakAuto'])
        self.assertEqual([(g.inven_index,g.base_info.level) for g in s.gears],[(1002,1)])
        self.assertEqual(result['targets'][0]['dismantled'],1)
        self.assertIn('保留剩余 1 件装备',result['validation'])

    def test_target_crafting_continues_after_100_smelts_below_target(self):
        s=self.service
        s.materials['8:10']=6000
        s.smelting_results=[(pb.UPGRADE_SUCCESS,100,[2,2,3]),(pb.UPGRADE_STOP_TARGET_LEVEL,5,[3,3,3])]
        s.crafted_designs=[43010]
        p=normalize_target_crafting(dict(expected=self.params()['expected'],finish_gear=True,
            goals=[dict(recipe=301,target=1,character=11)]),integer)
        result=run_target_crafting(s,p)
        smelting=[q for route,q in s.sent if route=='EquipSequenceSmelting']
        self.assertEqual([(q['smelting_count'],q['target_score']) for q in smelting],[(100,18),(100,18)])
        self.assertEqual(smelting[0]['inven_index'],smelting[1]['inven_index'])
        self.assertEqual(result['targets'][0]['refined'],1)
        self.assertEqual(result['spent']['8:10'],3150)

    def test_target_crafting_pauses_after_using_available_smelting_materials(self):
        s=self.service
        s.materials['8:10']=3030
        s.smelting_results=[(pb.UPGRADE_STOP_MAX_TRY_COUNT,100,None),(pb.UPGRADE_STOP_MAX_TRY_COUNT,1,None)]
        s.crafted_designs=[43010]
        p=normalize_target_crafting(dict(expected=self.params()['expected'],finish_gear=True,
            goals=[dict(recipe=301,target=2,character=11)]),integer)
        result=run_target_crafting(s,p)
        self.assertEqual([route for route,_ in s.sent],['EquipMaking','EquipSequenceUpgrade','EquipSequenceSmelting','EquipSequenceSmelting'])
        self.assertEqual([q['smelting_count'] for _,q in s.sent[-2:]],[100,1])
        self.assertEqual(result['targets'][0]['refined'],0)
        self.assertEqual(s.gears[0].base_info.level,9)
        self.assertIn('金币或精炼粉末不足',result['validation'])

    def test_target_crafting_stops_on_smelting_response_with_zero_attempts(self):
        s=self.service
        s.materials['8:10']=6000
        s.smelting_results=[(pb.UPGRADE_STOP_MAX_TRY_COUNT,0,None)]
        s.crafted_designs=[43010]
        p=normalize_target_crafting(dict(expected=self.params()['expected'],finish_gear=True,
            goals=[dict(recipe=301,target=2,character=11)]),integer)
        result=run_target_crafting(s,p)
        self.assertEqual([route for route,_ in s.sent],['EquipMaking','EquipSequenceUpgrade','EquipSequenceSmelting'])
        self.assertEqual(s.materials['8:10'],6000)
        self.assertIn('游戏停止精炼',result['validation'])

    def test_target_crafting_checks_raw_material_for_all_batches_before_sending(self):
        s=self.service
        s.materials.update({'8:224':6,'8:521':6,'8:511':0,'8:501':49})
        p=normalize_target_crafting(dict(expected=self.params()['expected'],goals=[dict(recipe=301,target=1,character=11)]),integer)
        result=run_target_crafting(s,p)
        self.assertIn(s.catalog.item(8,501)['display_name'],result['validation'])
        self.assertFalse(s.sent)

    def test_target_crafting_checks_combined_catalyst_before_sending(self):
        s=self.service
        s.materials['8:224']=6
        s.catalyst=10
        p=normalize_target_crafting(dict(expected=self.params()['expected'],goals=[dict(recipe=301,target=1,character=11)]),integer)
        result=run_target_crafting(s,p)
        self.assertIn('催化剂',result['validation'])
        self.assertFalse(s.sent)

    def test_target_crafting_keeps_low_quality_gear_if_full_upgrade_gold_is_short(self):
        s=self.service
        s.gold=1
        s.crafted_designs=[42010]
        p=normalize_target_crafting(dict(expected=self.params()['expected'],goals=[dict(recipe=301,target=1,character=11)]),integer)
        result=run_target_crafting(s,p)
        self.assertEqual([route for route,_ in s.sent],['EquipMaking'])
        self.assertEqual([(g.base_info.id,g.base_info.level) for g in s.gears],[(42010,0)])
        self.assertIn('金币不足',result['validation'])
        self.assertFalse(result['recycle_rewards'])

    def test_target_crafting_does_not_disassemble_if_bulk_upgrade_stops_below_max(self):
        s=self.service
        s.recycle_partial=True
        s.crafted_designs=[42010]
        p=normalize_target_crafting(dict(expected=self.params()['expected'],goals=[dict(recipe=301,target=1,character=11)]),integer)
        result=run_target_crafting(s,p)
        self.assertEqual([route for route,_ in s.sent],['EquipMaking','EquipUpgradeToBreakAuto'])
        self.assertEqual([(g.base_info.id,g.base_info.level) for g in s.gears],[(42010,1)])
        self.assertFalse(result['recycle_rewards'])
        self.assertIn('保留剩余 1 件装备',result['validation'])

    def test_monster_equipment_funds_full_upgrade_and_recycles_only_unprotected_shortage(self):
        s=self.service
        design=next(r for r in self.tables.rows('EquipmentTable').values() if r.isMonsterHunt and r.grade==4)
        s.gears=[pb.EquipDBInfo(inven_index=i,base_info=pb.EquipBaseInfo(id=design.id,level=level),lock_flag=lock)
                 for i,level,lock in ((1,7,0),(2,0,0),(3,0,1))]
        for step in upgrade_steps(s.gears[0],self.tables,design):
            for key,count in step.items():s.materials[key]=s.materials.get(key,0)+count
        info=s.read('EquipInfo')
        plan=monster_plan(info,s.read('ItemInfo'),1000,self.tables,set())
        self.assertEqual([r['action'] for r in plan['rows']],['upgrade','break','keep'])
        result=run_monster_equipment(s,dict(expected=plan['expected']))
        self.assertEqual((result['upgraded'],result['dismantled']),(1,1))
        self.assertEqual([route for route,_ in s.sent],['EquipUpgrade','EquipUpgrade','EquipBreak'])
        self.assertEqual([(g.inven_index,g.base_info.level) for g in s.gears],[(1,9),(3,0)])

    def test_monster_upgrade_can_open_the_previously_absent_suboption_slots(self):
        s=self.service
        design=next(r for r in self.tables.rows('EquipmentTable').values() if r.isMonsterHunt and r.grade==4)
        s.gears=[pb.EquipDBInfo(inven_index=1,base_info=pb.EquipBaseInfo(id=design.id,level=2))]
        for step in upgrade_steps(s.gears[0],self.tables,design):
            for key,count in step.items():s.materials[key]=s.materials.get(key,0)+count
        plan=monster_plan(s.read('EquipInfo'),s.read('ItemInfo'),1000,self.tables,set())
        result=run_monster_equipment(s,dict(expected=plan['expected']))
        self.assertEqual(result['upgraded'],1)
        self.assertEqual(s.gears[0].base_info.level,9)
        self.assertEqual(len(s.sent),7)
        self.assertEqual(len(s.gears[0].base_info.sub_option),3)

    def rejected_source(self,route='AlchemyBatch',legacy=False,batch=False):
        directory=Path(self.temp.name)/('rejected-'+str(getattr(self,'rejection_counter',0)))
        self.rejection_counter=getattr(self,'rejection_counter',0)+1
        directory.mkdir()
        stocks=dict(self.service.materials)
        if batch:stocks['8:511']=390
        self.service=CraftService(self.catalog,str(directory));self.service.materials=stocks;s=self.service
        s.gears=[pb.EquipDBInfo(inven_index=400,base_info=pb.EquipBaseInfo(id=10010,level=0))]
        params=self.params(recipe_type='alchemy_batch'if batch else'alchemy',recipe=306 if batch else 101,character=22,count=46 if batch else 1)
        plan=self.compile(params);plan['steps'][0]['route']=route
        record=deepcopy(plan['steps'][0]);record.update(status='sending',exp_cap=2083,exp_limit=60)
        e,c,i=(s.read(n)for n in ('EquipInfo','CharInfo','ItemInfo'))
        balances={'4:0':s.gold,'12:0':s.catalyst}
        record['before']=_asset_state(e,c,i,balances)
        selection=[v for v in payment(dict(items=i,now=1000,balances=balances),record['cost'])if v.type!=12]
        request=getattr(pb,route+'Request')(seq=105,inven_index=22,alchemy_id=params['recipe'],alchemy_count=params['count'],item_info=selection)
        if not legacy:
            no_seq=deepcopy(request);no_seq.ClearField('seq')
            record.update(request_hex=no_seq.SerializeToString(deterministic=True).hex(),full_before=_complete_assets(e,c,i))
        journal=dict(schema=1,operation='crafting_plan',account='a',data_version='v',parameters=params,
            actions=[record],spent={},status='precheck',plan=plan)
        (directory/JOURNAL).write_text(json.dumps(journal),'utf-8')
        rows=[]
        for seq,name,response in [(101,'EquipInfo',e),(102,'CharInfo',c),(103,'ItemInfo',i),
                (104,'ServerNowTime',pb.ServerNowTimeResponse(server_time=1000)),(105,route,None)]:
            prefix=f'{seq}-{name}';q=request if response is None else getattr(pb,name+'Request')(seq=seq)
            (directory/(prefix+'.request.private.pb')).write_bytes(q.SerializeToString())
            if response is not None:(directory/(prefix+'.response.private.pb')).write_bytes(response.SerializeToString())
            rows.append(dict(path='/'+name,prefix=prefix,status='returned',decoded=response is not None,
                transport=dict(path='/'+name,request_seq=seq,http_status=200,error_type=10 if response is None else 0)))
        (directory/'ledger.private.json').write_text(json.dumps(rows),'utf-8')
        case=dict(evidence=str(directory),parameters=params,account='a',data_version='v')
        return case,rows,request,journal
    def save_rejected_ledger(self,case,rows):
        (Path(case['evidence'])/'ledger.private.json').write_text(json.dumps(rows),'utf-8')
    def test_two_equipment_crafts_single_send_each_and_exact_catalyst(self):
        before=self.service.catalyst;result=run_crafting(self.service,self.params(count=2))
        self.assertEqual(result['completed'],2);self.assertEqual(len(self.service.gears),2);self.assertEqual(before-self.service.catalyst,6)
        self.assertEqual([n for n,_ in self.service.sent],['EquipMaking']*2)
        self.assertTrue(all(params['making_count']==1 for _,params in self.service.sent))
    def test_fee_uses_recipe_required_talent_rank_not_worker_highest_rank(self):
        r=self.tables.get('EquipmentMakingTable',1);cost=recipe_cost(self.tables,'equipment',r,self.service.read('CharInfo'),11)
        self.assertEqual(self.service.chars[0].talent_level,5);self.assertEqual(cost['12:0'],3)
    def test_conversion_charges_catalyst_per_output_unit(self):
        p=self.params(recipe_type='alchemy',recipe=1001,character=22);before=self.service.catalyst;items=dict(self.service.materials)
        result=run_crafting(self.service,p)
        self.assertEqual(before-self.service.catalyst,20);self.assertEqual(result['spent']['12:0'],20)
        self.assertEqual(self.service.materials['8:301'],items['8:301']+10)
        self.assertEqual([name for name,_ in self.service.sent],['Alchemy'])
    def test_ordinary_alchemy_uses_real_atomic_route_and_exact_typed_schema(self):
        p=self.params(recipe_type='alchemy',recipe=101,character=22)
        result=run_crafting(self.service,p)
        self.assertEqual(result['completed'],1)
        name,params=self.service.sent[0]
        self.assertEqual(name,'Alchemy');self.assertEqual(params['alchemy_count'],1)
        self.assertEqual({f'{i.type}:{i.item_id}':i.item_count for i in params['item_info']},{'8:301':5})
        call=CapturedAPI(type('Client',(),{})()).build(name,**params)
        self.assertIsInstance(call.request,pb.AlchemyRequest)
    def test_every_alchemy_atom_enters_real_pack_after_its_last_wallet_login(self):
        result=run_crafting(self.service,self.params(recipe_type='alchemy',recipe=101,character=22,count=2))
        self.assertEqual(result['completed'],2)
        sequence=self.service.sequence
        for at,name in enumerate(sequence):
            if name=='Alchemy':self.assertEqual(sequence[at-7:at],['LoginUser','ServerNowTime','ItemInfo','EquipInfo','CharInfo','PackInfo','PackInGameInfo'])
        journal=json.loads((Path(self.temp.name)/JOURNAL).read_text('utf-8'))
        self.assertTrue(all(a['pack_context']['pack_id']==3009 and a['result']['pack_after']['pack_id']==3009 for a in journal['actions']))
        self.assertEqual(len(self.service.sent),2)
    def test_missing_unowned_retry_unknown_pack_or_battle_prevents_any_alchemy(self):
        for field,value in [('pack_id',0),('pack_id',999999),('pack_owned',False),('pack_retry',True),('active_battle',True),('pack_position',{})]:
            with self.subTest(field=field,value=value):
                self.setUp();setattr(self.service,field,value)
                with self.assertRaises(ValueError):run_crafting(self.service,self.params(recipe_type='alchemy',recipe=101,character=22))
                self.assertFalse(self.service.sent)
    def test_a_later_login_invalidates_the_pack_entry_before_any_alchemy_send(self):
        read=self.service.read
        def reset(name,**params):
            response=read(name,**params)
            if name=='PackInGameInfo':self.service.refresh('unexpected_login')
            return response
        self.service.read=reset
        with self.assertRaisesRegex(ValueError,'后续登录失效'):run_crafting(self.service,self.params(recipe_type='alchemy',recipe=101,character=22))
        self.assertFalse(self.service.sent)
    def test_changed_pack_position_after_alchemy_preserves_the_lock(self):
        self.service.wrong='pack'
        with self.assertRaises(WorkflowFailure):run_crafting(self.service,self.params(recipe_type='alchemy',recipe=101,character=22))
        self.assertTrue(self.service.pending);self.assertEqual(len(self.service.sent),1)
    def current_pack_rejection(self):
        p=self.params(recipe_type='alchemy',recipe=101,character=22);self.service.reject=True
        with self.assertRaises(WorkflowFailure):run_crafting(self.service,p)
        source=Path(self.temp.name)
        self.service.capture=False;self.service.api.client.directory=str(source/'recovery');self.service.api.client.rows=[]
        self.service.reject=False
        return dict(evidence=str(source),parameters=p,account='a',data_version='v')
    def test_new_entered_pack_rejection_has_original_source_proof_without_resend(self):
        case=self.current_pack_rejection();source=Path(case['evidence'])
        original={p.name:p.read_bytes()for p in source.iterdir()if p.is_file()}
        result=reconcile_crafting(self.service,case)
        self.assertEqual(result['status'],'rejected_no_effect');self.assertEqual(len(self.service.sent),1)
        self.assertTrue(all((source/n).read_bytes()==value for n,value in original.items()))
        proof=json.loads((Path(self.service.api.client.directory)/RECOVERY).read_text('utf-8'))
        self.assertEqual(proof['pack_context']['pack_id'],3009);self.assertEqual(proof['pack_after']['pack_id'],3009)
    def test_new_pack_rejection_refuses_context_or_typed_pack_request_tampering(self):
        for change in ('journal_pack','journal_position','journal_state','journal_source','missing_context','pack_request','late_login'):
            with self.subTest(change=change):
                self.setUp();case=self.current_pack_rejection();source=Path(case['evidence'])
                journal=json.loads((source/JOURNAL).read_text('utf-8'));record=journal['actions'][0]
                rows=json.loads((source/'ledger.private.json').read_text('utf-8'))
                if change=='journal_pack':record['pack_context']['pack_id']+=1
                elif change=='journal_position':record['pack_context']['position']['MapId']+=1
                elif change=='journal_state':record['pack_context']['pack_state']='00'
                elif change=='journal_source':record['pack_context']['sources']['LoginUser']['index']+=1
                elif change=='missing_context':del record['pack_context']
                elif change=='late_login':rows.insert(len(rows)-1,deepcopy(next(r for r in reversed(rows)if r['path']=='/LoginUser')))
                else:
                    row=next(r for r in reversed(rows)if r['path']=='/PackInGameInfo');path=source/(row['prefix']+'.request.private.pb')
                    request=pb.PackInGameInfoRequest.FromString(path.read_bytes());request.pack_id+=1;path.write_bytes(request.SerializeToString())
                (source/JOURNAL).write_text(json.dumps(journal),'utf-8');(source/'ledger.private.json').write_text(json.dumps(rows),'utf-8')
                with self.assertRaises((WorkflowFailure,ValueError)):reconcile_crafting(self.service,case)
                self.assertEqual(len(self.service.sent),1)
    def test_recursive_material_is_made_before_equipment(self):
        row=next(r for r in self.tables.rows('EquipmentMakingTable').values()if 214 in r.materialItemId)
        self.service.materials['8:214']=0;p=self.params(recipe=row.id,auto_alchemy=True)
        plan=self.compile(p);self.assertTrue(plan['available']);self.assertEqual(plan['steps'][-1]['route'],'EquipMaking')
        self.assertTrue(any(s['route']=='AlchemyBatch'for s in plan['steps']))
        result=run_crafting(self.service,p);self.assertEqual(len(self.service.gears),1);self.assertGreater(result['completed'],1)
    def test_explicit_batch_supplements_only_selected_materials_with_one_request(self):
        self.service.materials['8:214']=600;self.service.materials['8:224']=182
        before=dict(self.service.materials);catalyst=self.service.catalyst
        result=run_crafting(self.service,self.params(recipe_type='alchemy_batch',recipe=305,character=22,count=3))
        self.assertEqual(result['completed'],1);self.assertFalse(self.service.gears)
        name,params=self.service.sent[0];self.assertEqual(name,'AlchemyBatch');self.assertEqual(params['alchemy_count'],3)
        self.assertEqual({f'{i.type}:{i.item_id}':i.item_count for i in params['item_info']},{'8:214':30})
        before['8:214']-=30;before['8:224']+=3
        self.assertEqual(before,self.service.materials);self.assertEqual(catalyst-self.service.catalyst,18)
        self.assertEqual(result['spent'],{'12:0':18,'8:214':30})
    def test_batch_mixes_existing_intermediate_and_root_once_with_recursive_fee(self):
        self.service.materials['8:511']=390;self.service.materials['8:521']=486
        before=dict(self.service.materials);catalyst=self.service.catalyst
        p=self.params(recipe_type='alchemy_batch',recipe=306,character=22,count=46)
        plan=self.compile(p);self.assertEqual(len(plan['steps']),1)
        self.assertEqual(plan['steps'][0]['chain'],[{'recipe':306,'count':46},{'recipe':104,'count':70}])
        self.assertEqual(plan['cost'],{'12:0':416,'8:511':390,'8:501':350})
        result=run_crafting(self.service,p);name,params=self.service.sent[0]
        self.assertEqual(name,'AlchemyBatch');self.assertEqual(params['alchemy_count'],46)
        self.assertEqual({f'{i.type}:{i.item_id}':i.item_count for i in params['item_info']},{'8:511':390,'8:501':350})
        before['8:511']=0;before['8:501']-=350;before['8:521']+=46
        self.assertEqual(self.service.materials,before);self.assertEqual(catalyst-self.service.catalyst,416)
        self.assertEqual(result['new_equipment'],[]);self.assertEqual(len(self.service.sent),1)
    def test_auto_missing_equipment_material_generates_real_batch_deficit(self):
        self.service.materials['8:421']=343
        p=self.params(recipe=202,count=69,auto_alchemy=True)
        batches=[s for s in self.compile(p)['steps']if s['route']=='AlchemyBatch']
        self.assertEqual(len(batches),1)
        self.assertEqual((batches[0]['kind'],batches[0]['recipe'],batches[0]['count']),('alchemy_batch',303,2))
        self.assertEqual(batches[0]['cost'],{'12:0':12,'8:411':20})
        run_crafting(self.service,p)
        actual=[(n,q)for n,q in self.service.sent if n=='AlchemyBatch']
        self.assertEqual(len(actual),1);self.assertEqual(actual[0][1]['alchemy_count'],2)
        self.assertEqual(sum(n=='EquipMaking'for n,_ in self.service.sent),69)
    def test_batch_raw_shortage_and_full_recursive_budget_block_all_sends(self):
        self.service.materials['8:511']=0;self.service.materials['8:501']=3
        p=self.params(recipe_type='alchemy_batch',recipe=306,character=22)
        plan=self.compile(p)
        self.assertFalse(plan['available']);self.assertEqual(plan['shortages'],{'8:501':47})
        self.assertEqual(plan['cost'],{'12:0':26,'8:501':50})
        with self.assertRaises(ValueError):run_crafting(self.service,p)
        self.assertFalse(self.service.sent)
        self.service.materials['8:501']=100000
        p=self.params(recipe_type='alchemy_batch',recipe=306,character=22,material_budget={'12:0':6,'8:501':50})
        self.assertEqual(self.compile(p)['budget_shortages'],{'12:0':20})
        with self.assertRaises(ValueError):run_crafting(self.service,p)
        self.assertFalse(self.service.sent)
    def test_explicit_batch_does_not_adapt_conversion_recipes_or_invalid_count(self):
        with self.assertRaisesRegex(ValueError,'装备材料配方'):
            self.compile(self.params(recipe_type='alchemy_batch',recipe=1001,character=22))
        with self.assertRaises(ValueError):self.params(recipe_type='alchemy_batch',count=101)
        self.assertFalse(self.service.sent)
    def test_unknown_batch_recovers_final_output_without_resend_or_intermediates(self):
        self.service.materials['8:511']=390
        p=self.params(recipe_type='alchemy_batch',recipe=306,character=22,count=46);self.service.unknown=True
        with self.assertRaises(WorkflowFailure):run_crafting(self.service,p)
        self.assertEqual(len(self.service.sent),1)
        result=reconcile_crafting(self.service,dict(evidence=self.temp.name,parameters=p,account='a',data_version='v'))
        self.assertTrue(result['resolved']);self.assertEqual(len(self.service.sent),1)
        self.assertEqual(self.service.sent[0][0],'AlchemyBatch')
    def test_missing_material_returns_specific_shortage_and_run_sends_nothing(self):
        self.service.materials.clear();p=self.params();plan=self.compile(p)
        self.assertFalse(plan['available']);self.assertTrue(plan['shortages'])
        with self.assertRaises(ValueError):run_crafting(self.service,p)
        self.assertFalse(self.service.sent)
    def test_budget_deficit_detected_before_any_send(self):
        p=self.params(material_budget={});self.assertTrue(self.compile(p)['budget_shortages'])
        with self.assertRaises(ValueError):run_crafting(self.service,p)
        self.assertFalse(self.service.sent)
    def test_zero_catalyst_balance_detected_before_any_send(self):
        self.service.catalyst=0;p=self.params();plan=self.compile(p)
        self.assertGreater(plan['shortages']['12:0'],0)
        with self.assertRaises(ValueError):run_crafting(self.service,p)
        self.assertFalse(self.service.sent)
    def test_full_equipment_capacity_blocks_entire_plan(self):
        self.service.capacity=1
        with self.assertRaisesRegex(ValueError,'容量'):run_crafting(self.service,self.params(count=2))
        self.assertFalse(self.service.sent)
    def test_missing_required_talent_or_dead_worker_blocks(self):
        self.service.chars[0].hp=0
        with self.assertRaises(ValueError):self.compile(self.params())
        self.assertFalse(self.service.sent)
    def test_positive_expiry_still_blocks_temporary_worker(self):
        self.service.chars[0].expiry_time=1000
        with self.assertRaises(ValueError):self.compile(self.params())
        self.assertFalse(self.service.sent)
    def test_changed_inventory_after_preview_blocks(self):
        p=self.params();self.service.materials['8:201']-=1
        with self.assertRaises(ValueError):run_crafting(self.service,p)
        self.assertFalse(self.service.sent)
    def test_unknown_equipment_send_recovers_by_new_inventory_without_resend(self):
        p=self.params();self.service.unknown=True
        with self.assertRaises(WorkflowFailure):run_crafting(self.service,p)
        result=reconcile_crafting(self.service,dict(evidence=self.temp.name,parameters=p,account='a',data_version='v'))
        self.assertTrue(result['resolved']);self.assertEqual(len(self.service.sent),1)
    def test_unknown_alchemy_send_recovers_by_exact_output_without_resend(self):
        p=self.params(recipe_type='alchemy',recipe=101,character=22);self.service.unknown=True
        with self.assertRaises(WorkflowFailure):run_crafting(self.service,p)
        result=reconcile_crafting(self.service,dict(evidence=self.temp.name,parameters=p,account='a',data_version='v'))
        self.assertTrue(result['resolved']);self.assertEqual(len(self.service.sent),1)
    def test_wrong_wallet_or_unrelated_item_keeps_lock(self):
        for wrong in ['catalyst','unrelated_item','equipment']:
            with self.subTest(wrong=wrong):
                self.setUp();p=self.params();self.service.wrong=wrong
                with self.assertRaises(WorkflowFailure):run_crafting(self.service,p)
                self.assertTrue(self.service.pending);self.assertEqual(len(self.service.sent),1)
    def test_missing_recovery_identity_rejected_without_server_reads(self):
        p=self.params();self.service.unknown=True
        with self.assertRaises(WorkflowFailure):run_crafting(self.service,p)
        self.service.read=lambda _:(_ for _ in ()).throw(AssertionError('identity before read'))
        with self.assertRaises(ValueError):reconcile_crafting(self.service,dict(evidence=self.temp.name,parameters=p))
    def test_protected_resources_not_counted_as_spendable(self):
        p=self.params();read=self.service.read
        def protected(name):
            result=read(name)
            if name=='ItemInfo':
                for item in result.item_info:item.keep_flag=1
            return result
        self.service.read=protected;p=self.params()
        with self.assertRaises(ValueError):run_crafting(self.service,p)
        self.assertFalse(self.service.sent)
    def test_options_only_offers_live_compatible_workers_and_current_recipe_costs(self):
        result=crafting_options(self.service);self.assertEqual(len(result['characters']),2)
        first=next(r for r in result['recipes']if r['type']=='equipment'and r['id']==1)
        self.assertEqual(first['catalyst'],3);self.assertEqual(len(result['expected']),64)
        self.assertEqual(result['recipe_types'],['equipment','alchemy','alchemy_batch'])
        self.assertTrue(any(r['type']=='alchemy_batch'and r['id']==305 for r in result['recipes']))
        self.assertFalse(any(r['type']=='alchemy_batch'and r['id']==1001 for r in result['recipes']))
    def test_batch_keeps_protected_and_expired_intermediate_out_of_payment(self):
        read=self.service.read
        self.service.materials['8:511']=390
        def protected(name):
            result=read(name)
            if name=='ItemInfo':
                for item in result.item_info:
                    if item.item_id==511:item.keep_flag=1
            return result
        self.service.read=protected
        p=self.params(recipe_type='alchemy_batch',recipe=306,character=22)
        plan=self.compile(p)
        self.assertEqual(plan['cost'],{'12:0':26,'8:501':50})
        self.assertNotIn('8:511',plan['cost'])
        def expired(name):
            result=read(name)
            if name=='ItemInfo':
                for item in result.item_info:
                    if item.item_id==511:item.expiry_time=1000
            return result
        self.service.read=expired
        p=self.params(recipe_type='alchemy_batch',recipe=306,character=22)
        self.assertEqual(self.compile(p)['cost'],{'12:0':26,'8:501':50})
    def test_recursive_cycle_is_rejected(self):
        row=next(r for r in self.tables.rows('EquipmentMakingTable').values()if 214 in r.materialItemId)
        self.service.materials['8:214']=0;p=self.params(recipe=row.id,auto_alchemy=True)
        source=self.tables;child=deepcopy(source.rows('AlchemyTable')[103]);del child.materialItemId[:];child.materialItemId.append(214)
        class Tables:
            def rows(self,name):return source.rows(name)|{103:child}if name=='AlchemyTable'else source.rows(name)
        with self.assertRaisesRegex(ValueError,'循环'):compile_crafting(self.service.read('EquipInfo'),self.service.read('CharInfo'),self.service.read('ItemInfo'),Tables(),p,1000)
    def test_explicit_old_batch_rejection_recovers_zero_effect_without_touching_original(self):
        case,_,_,_=self.rejected_source(legacy=True)
        directory=Path(case['evidence']);original={n:(directory/n).read_bytes()for n in (JOURNAL,'ledger.private.json')}
        result=reconcile_crafting(self.service,case)
        self.assertTrue(result['resolved']);self.assertEqual(result['status'],'rejected_no_effect')
        self.assertEqual(result['error_type'],10);self.assertFalse(self.service.sent)
        self.assertTrue((directory/RECOVERY).is_file())
        self.assertTrue(all((directory/n).read_bytes()==v for n,v in original.items()))
    def test_explicit_atomic_alchemy_rejection_can_be_reconciled_without_resending(self):
        case,_,_,_=self.rejected_source('Alchemy')
        self.assertEqual(reconcile_crafting(self.service,case)['status'],'rejected_no_effect')
        self.assertFalse(self.service.sent)
    def test_explicit_root_batch_rejection_proves_exact_count_and_chain_without_resend(self):
        case,_,_,_=self.rejected_source(batch=True)
        original={n:(Path(case['evidence'])/n).read_bytes()for n in (JOURNAL,'ledger.private.json')}
        result=reconcile_crafting(self.service,case)
        self.assertEqual(result['status'],'rejected_no_effect');self.assertFalse(self.service.sent)
        self.assertTrue(all((Path(case['evidence'])/n).read_bytes()==v for n,v in original.items()))
    def test_rejected_root_batch_refuses_changed_count_chain_or_layer_payment(self):
        for change in ('count','chain','cost','request_count','request_material'):
            with self.subTest(change=change):
                case,rows,request,journal=self.rejected_source(batch=True);directory=Path(case['evidence'])
                if change=='count':journal['actions'][0]['count']-=1
                elif change=='chain':journal['actions'][0]['chain'][-1]['count']-=1
                elif change=='cost':journal['actions'][0]['cost']['12:0']-=1
                elif change=='request_count':request.alchemy_count-=1
                else:request.item_info[0].item_count-=1
                (directory/JOURNAL).write_text(json.dumps(journal),'utf-8')
                (directory/'105-AlchemyBatch.request.private.pb').write_bytes(request.SerializeToString())
                with self.assertRaises(WorkflowFailure):reconcile_crafting(self.service,case)
                self.assertFalse(self.service.sent)
    def test_rejected_craft_requires_exact_typed_request_and_original_plan(self):
        for change in ('seq','worker','recipe','count','material_count','material_stack','plan','journal_request','full_before'):
            with self.subTest(change=change):
                case,rows,request,journal=self.rejected_source()
                if change=='seq':request.seq+=1
                elif change=='worker':request.inven_index+=1
                elif change=='recipe':request.alchemy_id+=1
                elif change=='count':request.alchemy_count+=1
                elif change=='material_count':request.item_info[0].item_count+=1
                elif change=='material_stack':request.item_info[0].item_unique_id+=1
                elif change=='plan':journal['plan']['steps'][0]['recipe']+=1
                elif change=='journal_request':journal['actions'][0]['request_hex']=''
                elif change=='full_before':journal['actions'][0]['full_before']['items']='changed'
                directory=Path(case['evidence'])
                (directory/'105-AlchemyBatch.request.private.pb').write_bytes(request.SerializeToString())
                if change=='journal_request':journal['actions'][0]['request_hex']='00'
                (directory/JOURNAL).write_text(json.dumps(journal),'utf-8')
                with self.assertRaises((WorkflowFailure,ValueError)):reconcile_crafting(self.service,case)
                self.assertFalse(self.service.sent)
    def test_rejected_craft_requires_unique_http200_rejection_without_receipt(self):
        for change in ('http','timeout','duplicate','transport_path','normal_file','empty_receipt','prior_write','later_write'):
            with self.subTest(change=change):
                case,rows,_,journal=self.rejected_source();directory=Path(case['evidence'])
                if change=='http':rows[-1]['transport']['http_status']=500
                elif change=='timeout':rows[-1]['status']='sent'
                elif change=='duplicate':rows.append(deepcopy(rows[-1]))
                elif change=='transport_path':rows[-1]['transport']['path']='/EquipMaking'
                elif change=='normal_file':(directory/'105-AlchemyBatch.response.private.pb').write_bytes(b'')
                elif change=='empty_receipt':
                    journal['actions'][0]['response']='';(directory/JOURNAL).write_text(json.dumps(journal),'utf-8')
                elif change=='prior_write':rows.insert(0,dict(path='/EquipUpgrade'))
                else:rows.append(dict(path='/EquipUpgrade'))
                self.save_rejected_ledger(case,rows)
                with self.assertRaises((WorkflowFailure,ValueError)):reconcile_crafting(self.service,case)
                self.assertFalse(self.service.sent)
    def test_rejected_craft_preserves_lock_for_any_inventory_or_wallet_change(self):
        for change in ('gold','catalyst','worker_hp','unrelated_character','item','new_item','old_equipment','new_equipment','candidate'):
            with self.subTest(change=change):
                case,_,_,_=self.rejected_source()
                if change=='gold':self.service.gold-=1
                elif change=='catalyst':self.service.catalyst-=1
                elif change=='worker_hp':self.service.chars[1].hp-=1
                elif change=='unrelated_character':self.service.chars[0].use_costume+=1
                elif change=='item':self.service.materials['8:301']-=1
                elif change=='new_item':self.service.materials['8:999999']=1
                elif change=='old_equipment':self.service.gears[0].lock_flag=1
                elif change=='new_equipment':self.service.gears.append(pb.EquipDBInfo(inven_index=401,base_info=pb.EquipBaseInfo(id=10010)))
                else:
                    read=self.service.read
                    def with_pending(name):
                        result=read(name)
                        if name=='EquipInfo':result.equip_option_re_roll_info.CopyFrom(result.equip_info[0])
                        return result
                    self.service.read=with_pending
                with self.assertRaises(WorkflowFailure):reconcile_crafting(self.service,case)
                self.assertFalse(self.service.sent)
    def test_rejected_craft_needs_complete_typed_before_snapshots(self):
        for change in ('missing_items','failed_items','equipment_seq','journal_before','cost'):
            with self.subTest(change=change):
                case,rows,_,journal=self.rejected_source();directory=Path(case['evidence'])
                if change=='missing_items':rows=[r for r in rows if r['path']!='/ItemInfo']
                elif change=='failed_items':next(r for r in rows if r['path']=='/ItemInfo')['decoded']=False
                elif change=='equipment_seq':rows[0]['transport']['request_seq']+=1
                elif change=='journal_before':journal['actions'][0]['before']['items']['8:301']-=1
                elif change=='cost':journal['actions'][0]['cost']['12:0']+=1
                self.save_rejected_ledger(case,rows);(directory/JOURNAL).write_text(json.dumps(journal),'utf-8')
                with self.assertRaises((WorkflowFailure,ValueError)):reconcile_crafting(self.service,case)
                self.assertFalse(self.service.sent)
    def test_rejected_craft_refuses_wrong_account_version_or_parameters_before_reads(self):
        for field,value in [('account','b'),('data_version','other'),('parameters',{})]:
            with self.subTest(field=field):
                case,_,_,_=self.rejected_source();case[field]=value
                self.service.read=lambda _:(_ for _ in ()).throw(AssertionError('identity before any reads'))
                with self.assertRaises(ValueError):reconcile_crafting(self.service,case)
                self.assertFalse(self.service.sent)


if __name__=='__main__':unittest.main()
