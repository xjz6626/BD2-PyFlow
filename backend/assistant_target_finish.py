"""Finish only equipment whose creation was verified by the crafting workflow."""
from copy import deepcopy

import protos_pb2 as pb
from asset_plan_common import checked, costs, send
from assistant_crafting_plan import _asset_state, _craft_resources, _usable_stock
from assistant_economy import _clear_candidate
from assistant_smelting import inventory_snapshot
from equipment_rules import equipment_fingerprint
from smelting_rules import smelt_quote, verify_smelt

TARGET_SCORE=18
UPGRADE_ATTEMPTS=500
SMELT_BATCH_LIMIT=100


def _snapshot(service,phase):
    state=_craft_resources(service,{'4:0','12:0'},phase)
    equipment=service.read('EquipInfo')
    characters=service.read('CharInfo')
    _clear_candidate(equipment)
    return state,equipment,characters,_asset_state(equipment,characters,state['items'],state['balances'])


def _verify_upgrade(service,record,response):
    original=pb.EquipDBInfo.FromString(bytes.fromhex(record['original']))
    gear=response.equip_info
    first=original.base_info.level
    level=gear.base_info.level
    attempt_count=response.try_count
    checked(response.HasField('equip_info') and not response.char_info.inven_index and
            0<=level-first<=attempt_count<=record['attempts'] and level<=record['target_level'] and
            response.result_type in range(8), 'Target crafting valid full-upgrade receipt')
    if response.result_type in (pb.UPGRADE_STOP_TARGET_LEVEL,pb.UPGRADE_STOP_MAX_LEVEL):
        checked(level==record['target_level'],'Target crafting reported upgrade level reached')
    restored=deepcopy(gear)
    restored.base_info.level=first
    for field in ('rank','sub_option'):
        restored.base_info.ClearField(field)
        getattr(restored.base_info,field).extend(getattr(original.base_info,field))
    checked(equipment_fingerprint(restored)==equipment_fingerprint(original) and
            all(not rank or i<len(gear.base_info.rank) and rank==gear.base_info.rank[i]
                for i,rank in enumerate(original.base_info.rank)) and
            all(not option.id or i<len(gear.base_info.sub_option) and option==gear.base_info.sub_option[i]
                for i,option in enumerate(original.base_info.sub_option)) and
            (level>first or equipment_fingerprint(original)==equipment_fingerprint(gear)),
            'Target crafting upgrade preserves existing equipment properties')
    gold=response.upgrade_used_gold
    checked(0<=gold<=record['gold_limit'] and bool(gold)==bool(attempt_count) and
            all(item.type==4 and not item.item_id and item.item_count>0 for item in response.consume_item_info) and
            (not response.consume_item_info or sum(item.item_count for item in response.consume_item_info)==gold),
            'Target crafting upgrade gold receipt')
    _,_,_,actual=_snapshot(service,'target_crafting_upgrade_postcheck')
    expected=deepcopy(record['before'])
    expected['wallet']['4:0']-=gold
    expected['equipment'][str(original.inven_index)]=equipment_fingerprint(gear)
    checked(actual==expected,'Target crafting upgrade exact inventory and wallet')
    record['cost']={'4:0':gold} if gold else {}
    return dict(state=actual,level=level,attempts=attempt_count,result_type=response.result_type)


def _verify_smelting(service,record,response):
    state,equipment,characters,actual=_snapshot(service,'target_crafting_smelting_postcheck')
    after=inventory_snapshot(state['user'],state['items'],equipment,characters,service.read('CostumeInfo'))
    result=verify_smelt(record,response,after,service.tables)
    record['cost']=result['spent']
    return dict(result,state=actual)


def finish_crafted(service,journal,filename,expected,created):
    ident=created.inven_index
    design=service.tables.rows('EquipmentTable')[created.base_info.id]
    growth=service.tables.rows('EquipmentGrowthTable')
    prices=[]
    for level in range(design.maxLevel):
        cost=costs(growth[design.growthGroupId,level],'upgradeItem')
        if set(cost)!={'4:0'} or cost['4:0']<=0:raise ValueError('该装备的满级强化费用暂不可核对。')
        prices.append(cost['4:0'])
    attempts=0
    upgraded=False
    while not service.stopped():
        state,equipment,characters,actual=_snapshot(service,'target_crafting_finish_precheck')
        checked(actual==expected,'Target crafting assets unchanged before finishing')
        gear=next(e for e in equipment.equip_info if e.inven_index==ident)
        # Retained gear may be auto-locked at creation. Its protection flags
        # are checked by the inventory fingerprint and preserved by both actions.
        if gear.use_char:raise ValueError('新装备已穿戴，已停止自动强化与精炼。')
        original=gear.SerializeToString().hex()
        level=gear.base_info.level
        gold=state['balances']['4:0']
        if level<design.maxLevel:
            if attempts>=UPGRADE_ATTEMPTS:
                return expected,upgraded,False,'已达到单件强化次数上限，保留装备并停止。'
            if gold<prices[level]:
                return expected,upgraded,False,'金币不足以继续强化达标装备，保留装备并停止。'
            target=design.maxLevel if gold>=max(prices[level:]) else level+1
            unit_limit=max(prices[level:target])
            count=min(100,UPGRADE_ATTEMPTS-attempts,gold//unit_limit)
            record=dict(route='EquipSequenceUpgrade',original=original,before=expected,attempts=count,
                        target_level=target,gold_limit=count*unit_limit)
            result=send(service,journal,filename,record,dict(inven_index=ident,upgrade_count=count,
                        upgrade_target_level=target),_verify_upgrade)
            expected=result['state']
            upgraded=result['level']==design.maxLevel
            if not upgraded and (not result['attempts'] or result['result_type'] in
                                 (pb.UPGRADE_STOP_NOT_ENOUGH,pb.UPGRADE_STOP_GOLD_LIMIT)):
                return expected,upgraded,False,'强化已由游戏停止，保留装备并停止。'
            attempts+=result['attempts']
            continue
        upgraded=True
        quote=smelt_quote(gear,service.tables)
        if quote['score']>=TARGET_SCORE:return expected,True,True,''
        stock=_usable_stock(state['items'],state['now'])|{'4:0':gold}
        limits={key:stock.get(key,0)//unit for key,unit in quote['unit_cost'].items()}
        count=min(SMELT_BATCH_LIMIT,*limits.values())
        if not count:
            return expected,True,False,f'金币或精炼粉末不足，本件保留在 {quote["score"]} 分并停止。'
        params=dict(equipment=ident,expected=quote['expected'],attempts=count,target_score=TARGET_SCORE,
                    gold_budget=gold,material_budget={key:stock[key] for key in limits if key!='4:0'})
        before=inventory_snapshot(state['user'],state['items'],equipment,characters,service.read('CostumeInfo'))
        record=dict(route='EquipSequenceSmelting',parameters=params,original=original,before=before,quote=quote)
        result=send(service,journal,filename,record,dict(inven_index=ident,smelting_count=count,
                    target_score=TARGET_SCORE),_verify_smelting)
        expected=result['state']
        if result['target_reached']:return expected,True,True,''
        if not result['attempts'] or result['result_type'] in (
                pb.UPGRADE_STOP_NOT_ENOUGH,pb.UPGRADE_STOP_GOLD_LIMIT,pb.UPGRADE_STOP_MAX_LEVEL):
            return expected,True,False,f'游戏停止精炼，本件保留在 {result["score_after"]} 分并停止。'
    return expected,upgraded,False,'已停止，保留本批剩余装备。'
