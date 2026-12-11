"""Budgeted individual upgrades and deterministic salvage, preserving full mode."""
from copy import deepcopy
import math
import re

import protos_pb2 as pb
from asset_plan_common import (budgets,costs,funded,resources,payment,check_payment,
    new_journal,load_journal,save,send,checked)
from equipment_rules import equipment_fingerprint,dismantle_reason

JOURNAL='equipment-economy.private.json'


def normalize_economy(value,integer):
    required={'ids','expected','include_exclusive','gold_budget','material_budget','max_level','max_attempts'}
    if not isinstance(value,dict) or set(value)!=required:raise ValueError('经济分解参数不完整。')
    if not isinstance(value['ids'],list) or not 1<=len(value['ids'])<=1000:raise ValueError('经济分解每次选择1–1000件装备。')
    ids=[integer(v) for v in value['ids']]
    expected=value['expected']
    if len(set(ids))!=len(ids) or not isinstance(expected,dict) or set(expected)!={str(i)for i in ids} or any(not isinstance(v,str) or not re.fullmatch('[0-9a-f]{64}',v) for v in expected.values()):raise ValueError('经济分解装备快照无效。')
    if type(value['include_exclusive'])is not bool:raise ValueError('请选择是否包含专武。')
    return dict(ids=ids,expected=dict(expected),include_exclusive=value['include_exclusive'],
        gold_budget=integer(value['gold_budget'],0,2**53-1),material_budget=budgets(value['material_budget'],integer),
        max_level=integer(value['max_level'],0,9),max_attempts=integer(value['max_attempts'],0,10000))


def _gear(info,ident):
    return next((g for g in info.equip_info if g.inven_index==ident),None)


def _clear_candidate(info):
    if info.HasField('equip_option_re_roll_info') and info.equip_option_re_roll_info.inven_index:raise ValueError('请先处理待确认属性精炼候选。')


def _growth(gear,tables):
    row=tables.rows('EquipmentTable').get(gear.base_info.id)
    growth=tables.rows('EquipmentGrowthTable').get((row.growthGroupId,gear.base_info.level)) if row else None
    if growth is None:raise ValueError('所选装备缺少当前强化费用／分解奖励配置。')
    return row,growth


def plan_economy(info,tables,value):
    _clear_candidate(info)
    estimated={};rows=[]
    for ident in value['ids']:
        gear=_gear(info,ident)
        if gear is None or equipment_fingerprint(gear)!=value['expected'][str(ident)]:raise ValueError('所选装备状态已变化，请同步并重选。')
        row,growth=_growth(gear,tables)
        if dismantle_reason(gear):raise ValueError('经济分解不处理穿戴、锁定或保护装备。')
        if row.privateUniqueCharId and not value['include_exclusive']:raise ValueError('本次经济分解未允许专武。')
        target=gear.base_info.level;forecast={}
        for level in range(gear.base_info.level,min(row.maxLevel,value['max_level'])):
            growth=tables.rows('EquipmentGrowthTable').get((row.growthGroupId,level))
            if growth is None or not 0<growth.upgradeSuccessRatio<=1:break
            extra={k:math.ceil(n/growth.upgradeSuccessRatio) for k,n in costs(growth,'upgradeItem').items()}
            proposed={k:forecast.get(k,0)+extra.get(k,0) for k in set(forecast)|set(extra)}
            if not funded(proposed,value,estimated):break
            forecast=proposed;target=level+1
        for key,n in forecast.items():estimated[key]=estimated.get(key,0)+n
        reward=tables.rows('EquipmentGrowthTable')[(row.growthGroupId,target)]
        rows.append(dict(equipment=str(ident),from_level=gear.base_info.level,target_level=target,
            expected_cost=forecast,rewards=costs(reward,'breakResultItem')))
    return dict(rows=rows,expected_cost=estimated,warning='规划成本按成功率计算期望；实际逐次支付受硬预算和尝试次数限制，耗尽时按当前等级分解。')


def _verify(service,record,response=None):
    post=service.read('EquipInfo');_clear_candidate(post)
    before={int(k):v for k,v in record['inventory'].items()};actual={e.inven_index:equipment_fingerprint(e) for e in post.equip_info}
    ident=record['equipment'];gear=_gear(post,ident)
    if record['route']=='EquipBreak':
        checked(set(actual)==set(before)-{ident} and all(actual[i]==before[i] for i in actual),'Economic salvage exact removal')
        check_payment(service,record,record['rewards'])
        return dict(equipment=str(ident),dismantled=True,level=record['level'])
    checked(gear is not None and set(actual)==set(before) and all(actual[i]==before[i]for i in actual if i!=ident),'Economic upgrade preserves inventory')
    original=pb.EquipDBInfo.FromString(bytes.fromhex(record['original']))
    checked(gear.base_info.id==original.base_info.id and gear.base_info.level in (original.base_info.level,original.base_info.level+1),'Economic upgrade valid level')
    checked((gear.use_char,gear.keep_flag,gear.lock_flag,gear.mark)==(original.use_char,original.keep_flag,original.lock_flag,original.mark),'Economic upgrade ownership')
    checked(gear.base_info.main_option==original.base_info.main_option and gear.base_info.private_option==original.base_info.private_option,'Economic upgrade main options preserved')
    if gear.base_info.level==original.base_info.level:
        checked(gear.base_info==original.base_info,'Economic failed upgrade preserves base')
    else:
        old_options=original.base_info.sub_option
        new_options=gear.base_info.sub_option
        same_slots=len(new_options)==len(old_options)
        # Fiend gear can omit unopened sub-option slots in its stored snapshot.
        fiend_unlock=('target_level' in record and gear.base_info.level>=3 and
                      len(old_options)<len(new_options)<=3)
        checked(len(gear.base_info.rank)==len(original.base_info.rank) and
            all(not old or old==new for old,new in zip(original.base_info.rank,gear.base_info.rank)) and
            (same_slots or fiend_unlock) and
            all(not old.id or old==new for old,new in zip(old_options,new_options)),
            'Economic upgrade preserves existing ranks and sub options')
    # New rank/sub slots can legitimately unlock on +3/+6/+9. The complete
    # server receipt, when available, must match the persisted equipment.
    if response is not None:
        checked(response.HasField('equip_info') and response.equip_info.base_info==gear.base_info,'Economic upgrade receipt')
        checked((response.result_type==0)==(gear.base_info.level==original.base_info.level+1),'Economic upgrade success result')
    if 'target_level' in record:
        checked(gear.base_info.level==record['target_level'],'Deterministic equipment upgrade reached next level')
    check_payment(service,record)
    return dict(equipment=str(ident),level=gear.base_info.level,dismantled=False,expected=equipment_fingerprint(gear))


def apply_equipment_action(service,journal,filename,info,gear,state,cost,rewards,target_level=None):
    upgrade=target_level is not None
    ident=gear.inven_index
    record=dict(route='EquipUpgrade' if upgrade else 'EquipBreak',equipment=ident,level=gear.base_info.level,
        original=gear.SerializeToString().hex(),inventory={str(e.inven_index):equipment_fingerprint(e) for e in info.equip_info},
        cost=cost,rewards=rewards,balances=state['balances'])
    if upgrade:record['target_level']=target_level
    args=dict(inven_index=ident,item_info=payment(state,cost)) if upgrade else dict(inven_index=[ident])
    return send(service,journal,filename,record,args,_verify)


def run_economy(service,value):
    info=service.read('EquipInfo');plan=plan_economy(info,service.tables,value)
    journal=new_journal(service,'equipment_economy',value,JOURNAL);journal['plan']=plan
    attempts=removed=0
    for planned in plan['rows']:
        ident=int(planned['equipment'])
        expected=value['expected'][str(ident)]
        while True:
            if service.stopped():
                journal['status']='stopped';save(service,journal,JOURNAL)
                return dict(stopped=True,dismantled=removed,attempts=attempts,spent=journal['spent'])
            info=service.read('EquipInfo');_clear_candidate(info);gear=_gear(info,ident)
            if gear is None:raise ValueError('后续所选装备不在库存，停止处理。')
            if equipment_fingerprint(gear)!=expected:raise ValueError('后续所选装备状态变化，停止处理。')
            row,growth=_growth(gear,service.tables)
            if dismantle_reason(gear):raise ValueError('后续所选装备已穿戴、锁定或保护，停止处理。')
            upgrade=gear.base_info.level<planned['target_level'] and attempts<value['max_attempts']
            cost=costs(growth,'upgradeItem') if upgrade else {}
            if upgrade and not funded(cost,value,journal['spent']):upgrade=False;cost={}
            rewards={} if upgrade else costs(growth,'breakResultItem')
            state=resources(service,set(cost)|set(rewards),'economic_precheck')
            # Actual resources can be lower than the user's hard budget. In
            # that case do not retry an impossible upgrade; salvage at the
            # current level, as already authorized in this fixed plan.
            if upgrade:
                try:selection=payment(state,cost)
                except ValueError:
                    upgrade=False;cost={};rewards=costs(growth,'breakResultItem')
                    state=resources(service,rewards,'economic_salvage_after_insufficient_resources')
            # Wallet refresh can invalidate equipment. Freeze again afterward.
            refreshed=service.read('EquipInfo');_clear_candidate(refreshed)
            checked(_gear(refreshed,ident)is not None and equipment_fingerprint(_gear(refreshed,ident))==equipment_fingerprint(gear),'Economic equipment after wallet refresh')
            selection=payment(state,cost)
            record=dict(route='EquipUpgrade' if upgrade else 'EquipBreak',equipment=ident,level=gear.base_info.level,
                original=gear.SerializeToString().hex(),inventory={str(e.inven_index):equipment_fingerprint(e)for e in refreshed.equip_info},
                cost=cost,rewards=rewards,balances=state['balances'])
            request=dict(inven_index=ident,item_info=selection) if upgrade else dict(inven_index=[ident])
            result=send(service,journal,JOURNAL,record,request,_verify)
            if upgrade:attempts+=1;expected=result['expected']
            else:removed+=1;break
            service.progress(removed,len(value['ids']),f'经济分解 强化尝试 {attempts}/{value["max_attempts"]}','running')
    journal['status']='completed';save(service,journal,JOURNAL)
    return service.verified('equipment_economy',dict(dismantled=removed,attempts=attempts,spent=journal['spent'],plan=plan),['bounded_actual_cost','all_selected_equipment_dismantled'])


def reconcile_economy(service,case):
    journal,path=load_journal(service,case,JOURNAL)
    if not journal['actions']:return dict(resolved=True,mutation_requests_sent=0,completed=0)
    record=journal['actions'][-1]
    cls=getattr(pb,record['route']+'Response')
    response=cls.FromString(bytes.fromhex(record['response']))if 'response'in record else None
    result=_verify(service,record,response)
    record['status']='verified';record['result']=result;save(service,journal,JOURNAL,path)
    return dict(resolved=True,result=result,mutation_requests_sent=0,validation='已核对最后一次强化／分解；不会重发或自动处理剩余装备。')
