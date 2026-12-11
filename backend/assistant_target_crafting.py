"""Craft approved UR recipes until the requested retained inventory is reached."""
from collections import Counter
from copy import deepcopy
import re

import protos_pb2 as pb
from asset_plan_common import checked, new_journal, save, send
from assistant_crafting_plan import (ANCIENT_CRYSTAL, MAX_TARGET_CRAFT_BATCH, UR_TARGET_RECIPES, _asset_state,
    _craft_resources, _usable_stock, crafting_fingerprint, crafting_workers, recipe_cost, send_craft_step,
    stock_crafting_plan, ur_recipe_pool)
from assistant_economy import _clear_candidate
from assistant_equipment import STOP_REASONS
from assistant_healing import healing_plan, send_healing
from assistant_target_finish import finish_crafted
from equipment_cleanup import cleanup_receipt, salvage_forecast
from equipment_rules import dismantle_reason, equipment_fingerprint
from game_workflows import WorkflowFailure

JOURNAL='target-crafting.private.json'


def normalize_target_crafting(params,integer):
    if (not isinstance(params,dict) or not {'expected','goals'}<=params.keys()<={'expected','goals','batch_size','finish_gear'} or
        not isinstance(params['expected'],str) or not re.fullmatch('[0-9a-f]{64}',params['expected'])):
        raise ValueError('请先同步打造库存。')
    finish=params.get('finish_gear',False)
    if type(finish) is not bool:raise ValueError('请选择是否自动强化和精炼。')
    values=params['goals']
    if not isinstance(values,list) or not 1<=len(values)<=len(UR_TARGET_RECIPES):
        raise ValueError('请填写至少一个装备目标。')
    goals=[]
    for row in values:
        if not isinstance(row,dict) or set(row)!={'recipe','target','character'}:
            raise ValueError('目标打造配方不完整。')
        ident=integer(row['recipe'],1,2**31-1)
        if ident not in UR_TARGET_RECIPES or any(g['recipe']==ident for g in goals):
            raise ValueError('打造目标包含未知或重复配方。')
        goals.append(dict(recipe=ident,target=integer(row['target'],1,2**31-1),character=integer(row['character'])))
    return dict(expected=params['expected'],goals=goals,
                batch_size=integer(params.get('batch_size',1),1,MAX_TARGET_CRAFT_BATCH),finish_gear=finish)


def _verify_recycle(service,record,response):
    selected=record['equipment']
    forecasts={ident:gear['forecast'] for ident,gear in selected.items()}
    reward_keys={key for forecast in forecasts.values() for key in forecast['rewards']}
    state=_craft_resources(service,reward_keys,'target_crafting_recycle_postcheck')
    info=service.read('EquipInfo')
    _clear_candidate(info)
    characters=service.read('CharInfo')
    expected=deepcopy(record['before'])
    current={str(gear.inven_index):gear for gear in info.equip_info}
    returned={str(gear.inven_index):gear for gear in response.equip_info}
    checked(len(returned)==len(response.equip_info) and returned.keys()<=selected.keys(),
            'Target crafting recycle receipt contains only selected gear')
    removed=selected.keys()-current.keys()
    left=selected.keys()&current.keys()
    checked(not left or response.result_type in STOP_REASONS,'Target crafting recycle stop reason')
    for ident in removed:
        del expected['equipment'][ident]
    for ident in left:
        gear=current[ident]
        original=selected[ident]
        checked(gear.base_info.id==original['design'] and
                original['level']<=gear.base_info.level<=record['target_level'] and
                not dismantle_reason(gear) and not gear.mark,'Target crafting partial upgrade left the original gear')
        checked(ident not in returned or returned[ident].base_info==gear.base_info,'Target crafting partial upgrade receipt')
        expected['equipment'][ident]=equipment_fingerprint(gear)
    try:
        rewards,gold=cleanup_receipt(response,removed,forecasts,record['target_level'])
    except ValueError as exc:
        raise WorkflowFailure('核对打造装备的满级分解回执',reconciliation_required=True) from exc
    expected['wallet']['4:0']-=gold
    for name,count in rewards.items():
        expected['items'][name]=expected['items'].get(name,0)+count
    checked(_asset_state(info,characters,state['items'],state['balances'])==expected,
            'Target crafting exact full-level recycle inventory, rewards and gold')
    record['cost']={'4:0':gold}
    reason=STOP_REASONS[response.result_type]+f'，保留剩余 {len(left)} 件装备并停止。' if left else ''
    if not reason and gold>sum(forecast['gold'] for forecast in forecasts.values()):
        reason='回收实扣金币高于预计，已停止后续打造。'
    return dict(state=expected,recycled=len(removed),rewards=dict(rewards),reason=reason)


def recycle_crafted(service,journal,expected,forecasts,target_level):
    if expected['wallet']['4:0']<sum(forecast['gold'] for forecast in forecasts.values()):
        return dict(state=expected,recycled=0,rewards={},
                    reason=f'金币不足以把本批 {len(forecasts)} 件低星装备强化到满级，已保留并停止。')
    info=service.read('EquipInfo')
    _clear_candidate(info)
    current={gear.inven_index:gear for gear in info.equip_info}
    selected={}
    for ident,forecast in forecasts.items():
        gear=current.get(ident)
        if (gear is None or equipment_fingerprint(gear)!=expected['equipment'][str(ident)] or
            dismantle_reason(gear) or gear.mark):
            raise ValueError('新装备状态已经变化，已停止后续打造。')
        selected[str(ident)]=dict(design=gear.base_info.id,level=gear.base_info.level,forecast=forecast)
    record=dict(route='EquipUpgradeToBreakAuto',equipment=selected,target_level=target_level,before=expected)
    return send(service,journal,JOURNAL,record,
                dict(equip_inven_index=list(forecasts),upgrade_target_level=target_level),_verify_recycle)


def _plan_batch(service,step,state,equipment,characters,stock,count):
    cost={key:n*count for key,n in step['cost'].items()}
    if all(stock.get(key,0)>=n for key,n in cost.items()):
        healing=healing_plan(service,characters,state,[step['character']],reserve=cost.get('12:0',0))
        return [dict(step,count=count,cost=cost,equipment_count=count)],healing
    workers=sorted((w for w in crafting_workers(service,characters,include_injured=True) if w['class_type']==8),
                   key=lambda w:(w['needs_healing'],-w['level'],int(w['index'])))
    wallet=dict(gold=state['balances']['4:0'],catalyst=state['balances']['12:0'],equip_slot=state['equip_slot'])
    for alchemist in [int(w['index']) for w in workers] or [0]:
        params=dict(recipe_type='equipment',recipe=step['recipe'],character=step['character'],count=count,
                    alchemy_character=alchemist,auto_alchemy=True)
        try:
            plan=stock_crafting_plan(equipment,characters,state['items'],service.tables,params,state['now'],wallet,
                                     batch_equipment=True,allow_injured=True)
            if plan['shortages']:
                names=[service.catalog.item(*map(int,key.split(':')))['display_name'] for key in plan['shortages']]
                raise ValueError('不足以继续打造的材料：'+'、'.join(names)+'。')
            if plan['cost'].get(ANCIENT_CRYSTAL)!=cost[ANCIENT_CRYSTAL]:
                raise ValueError('自动补料配方需要额外消耗远古水晶。')
            healing=healing_plan(service,characters,state,[action['character'] for action in plan['steps']],
                                 reserve=plan['cost'].get('12:0',0))
        except ValueError as exc:error=exc
        else:return plan['steps'],healing
    raise error


def _largest_funded_batch(limit,plan_for_count):
    try:return plan_for_count(limit)
    except ValueError:
        if limit==1:raise
    best=plan_for_count(1)
    low,high=2,limit-1
    while low<=high:
        count=(low+high)//2
        try:plan=plan_for_count(count)
        except ValueError:high=count-1
        else:best=plan;low=count+1
    return best


def run_target_crafting(service,params):
    state=_craft_resources(service,{'4:0','12:0'},'target_crafting_precheck')
    equipment=service.read('EquipInfo')
    characters=service.read('CharInfo')
    _clear_candidate(equipment)
    if crafting_fingerprint(equipment,characters,state['items'])!=params['expected']:
        raise ValueError('打造库存或天赋已变化，请同步后重新预览。')
    crystal_budget=_usable_stock(state['items'],state['now']).get(ANCIENT_CRYSTAL,0)
    targets=[]
    for goal in params['goals']:
        ident=goal['recipe']
        row,variants,qualified,_=ur_recipe_pool(service.tables,ident)
        cost=recipe_cost(service.tables,'equipment',row,characters,goal['character'],allow_injured=True)
        held=sum(e.base_info.id in qualified for e in equipment.equip_info)
        forecasts={}
        for gear_id in set(variants)-qualified:
            design=variants[gear_id]
            forecasts[gear_id]=salvage_forecast(service.tables,design,0,design.maxLevel)
        step=dict(route='EquipMaking',kind='equipment',recipe=ident,character=goal['character'],
                  count=1,cost=cost,output={},allowed_equipment=sorted(variants),equipment_count=1)
        summary=dict(recipe=ident,goal=goal['target'],held=held,crafted=0,dismantled=0,upgraded=0,refined=0)
        targets.append((step,forecasts,qualified,summary))

    expected=_asset_state(equipment,characters,state['items'],state['balances'])
    journal=new_journal(service,'target_crafting',params,JOURNAL)
    rows=[summary for _,_,_,summary in targets]
    journal['targets']=rows
    crafted=craft_batches=recycled=alchemy_batches=revived=0
    batch_size=params.get('batch_size',1)
    rewards=Counter()
    reason=''
    for index,(step,forecasts,qualified,summary) in enumerate(targets):
        while summary['held']<summary['goal']:
            if service.stopped():reason='已停止，保留剩余材料。';break
            remaining=crystal_budget-journal['spent'].get(ANCIENT_CRYSTAL,0)
            if remaining<step['cost'][ANCIENT_CRYSTAL]:
                reason='远古水晶不足下一次打造。';break
            state=_craft_resources(service,step['cost'],'target_crafting_step')
            equipment=service.read('EquipInfo')
            characters=service.read('CharInfo')
            checked(_asset_state(equipment,characters,state['items'],state['balances'])==expected,
                    'Target crafting inventory changed between actions')
            free=(state['equip_slot'] or 0)-len(equipment.equip_info)
            if free<=0:
                reason='装备仓库已满。';break
            limit=min(batch_size,remaining//step['cost'][ANCIENT_CRYSTAL],free)
            stock=_usable_stock(state['items'],state['now'])|{k:state['balances'][k] for k in ('4:0','12:0')}
            try:
                steps,healing=_largest_funded_batch(limit,lambda count:_plan_batch(service,step,state,equipment,characters,stock,count))
            except ValueError as exc:reason=str(exc);break
            if healing:
                service.progress(index,len(targets),'为制作或炼金角色补血','running')
                characters,state,healed=send_healing(service,characters,state,healing)
                journal['spent']['12:0']=journal['spent'].get('12:0',0)+healed['catalyst']
                revived+=len(healed['revived'])
                expected=_asset_state(equipment,characters,state['items'],state['balances'])
                equipment=service.read('EquipInfo')
                checked(_asset_state(equipment,characters,state['items'],state['balances'])==expected,
                        'Target crafting assets unchanged after healing')
            for action_index,action in enumerate(steps):
                if service.stopped():reason='已停止，保留剩余材料。';break
                if action_index:
                    state=_craft_resources(service,action['cost'],'target_crafting_step')
                    equipment=service.read('EquipInfo')
                    characters=service.read('CharInfo')
                    checked(_asset_state(equipment,characters,state['items'],state['balances'])==expected,
                            'Target crafting inventory changed between actions')
                alchemy=action['route']=='AlchemyBatch'
                if not alchemy and len(equipment.equip_info)+action['count']>(state['equip_slot'] or 0):
                    reason='装备仓库空间变化，已停止打造。';break
                message='自动炼金补料' if alchemy else f'目标打造 {summary["held"]}/{summary["goal"]} · 本批 {action["count"]} 件'
                service.progress(index,len(targets),message,'running')
                expected=send_craft_step(service,journal,JOURNAL,action,expected,state,equipment,characters)['state']
                if alchemy:alchemy_batches+=1
            if reason:break
            receipt=pb.EquipMakingResponse.FromString(bytes.fromhex(journal['actions'][-1]['response']))
            craft_batches+=1
            crafted+=len(receipt.equip_info)
            summary['crafted']+=len(receipt.equip_info)
            kept=[]
            recycling={}
            for gear in receipt.equip_info:
                if gear.base_info.id in qualified:
                    kept.append(gear)
                else:
                    forecast=forecasts[gear.base_info.id]
                    recycling.setdefault(forecast['level'],{})[gear.inven_index]=forecast
            summary['held']+=len(kept)
            for target_level,group in recycling.items():
                service.progress(index,len(targets),f'满级分解本批 {len(group)} 件低星装备','running')
                result=recycle_crafted(service,journal,expected,group,target_level)
                expected=result['state']
                rewards.update(result['rewards'])
                recycled+=result['recycled']
                summary['dismantled']+=result['recycled']
                if result['reason']:reason=result['reason'];break
            if reason:break
            if params.get('finish_gear'):
                for position,gear in enumerate(kept,1):
                    service.progress(index,len(targets),f'强化并精炼新装备 {position}/{len(kept)} 至 18 分','running')
                    expected,leveled,scored,reason=finish_crafted(service,journal,JOURNAL,expected,gear)
                    summary['upgraded']+=int(leveled)
                    summary['refined']+=int(scored)
                    if reason:break
            if reason:break
        if reason:break
    journal['status']='stopped' if reason else 'completed'
    save(service,journal,JOURNAL)
    reached=sum(r['held']>=r['goal'] for r in rows)
    spent=journal['spent'].get(ANCIENT_CRYSTAL,0)
    gold=journal['spent'].get('4:0',0)
    finished=(f'，升满级 {sum(row["upgraded"] for row in rows)} 件，达到 18 分 {sum(row["refined"] for row in rows)} 件'
              if params.get('finish_gear') else '')
    validation=(f'库存达标 {reached}/{len(rows)} 项，打造 {crafted} 件（{craft_batches} 批），自动炼金 {alchemy_batches} 批，'
                f'满级分解 {recycled} 件{finished}，消耗远古水晶 {spent} 个、金币 {gold:,}。'+
                (f'已为 {revived} 名角色补血。' if revived else '')+reason)
    return service.verified('target_crafting',dict(targets=rows,spent=journal['spent'],craft_batches=craft_batches,
                            alchemy_batches=alchemy_batches,
                            recycle_rewards=dict(rewards),validation=validation),
                            ['qualified_inventory_target','bounded_crystal_stock','only_new_gear_recycled_at_max_level','single_send'])
