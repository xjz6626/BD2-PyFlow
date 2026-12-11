"""Fully fund deterministic Fiend gear upgrades before spending any material."""
from collections import Counter
import hashlib
import json
import re

from asset_plan_common import costs, resources, payment, new_journal, save, checked
from assistant_crafting_plan import _usable_stock
from assistant_economy import _clear_candidate, apply_equipment_action
from equipment_cleanup import preset_equipment
from equipment_rules import dismantle_reason, equipment_fingerprint

JOURNAL='monster-equipment.private.json'


def normalize_monster_equipment(params):
    if (not isinstance(params,dict) or set(params)!={'expected'} or not isinstance(params['expected'],str) or
        not re.fullmatch('[0-9a-f]{64}',params['expected'])):
        raise ValueError('请先同步魔兽装备并确认完整处理名单。')
    return dict(expected=params['expected'])


def monster_presets(service,presets=None):
    if presets is None:presets=preset_equipment(service)
    other=service.read('MonsterHuntPresetInfo')
    return presets|{i.equip_inven_index for p in other.preset_info for d in p.deck_info for i in d.equip_info}


def upgrade_steps(gear,tables,row):
    if not 0<=gear.base_info.level<=row.maxLevel<=9:
        raise ValueError('魔兽装备强化等级无效。')
    growth=tables.rows('EquipmentGrowthTable')
    steps=[]
    for level in range(gear.base_info.level,row.maxLevel):
        step=growth[row.growthGroupId,level]
        price=costs(step,'upgradeItem')
        if step.upgradeSuccessRatio!=1 or not price or any(not k.startswith('8:') for k in price):
            raise ValueError('无法核对魔兽装备的确定性强化材料。')
        steps.append(price)
    return steps


def monster_plan(info,items,now,tables,presets):
    _clear_candidate(info)
    if now<=0:raise ValueError('无法确认强化材料有效期。')
    stock=_usable_stock(items,now)
    designs=tables.rows('EquipmentTable')
    growth=tables.rows('EquipmentGrowthTable')
    owned=[(gear,designs[gear.base_info.id]) for gear in info.equip_info
           if gear.base_info.id in designs and designs[gear.base_info.id].isMonsterHunt]
    owned.sort(key=lambda pair:(-pair[1].grade,-pair[0].base_info.level,pair[0].inven_index))
    result=[]
    for gear,row in owned:
        line=dict(id=str(gear.inven_index),design=row.id,level=gear.base_info.level,max_level=row.maxLevel,
                  expected=equipment_fingerprint(gear))
        try:
            steps=upgrade_steps(gear,tables,row)
            needed=Counter()
            for step in steps:needed.update(step)
            line['cost']=dict(needed)
            if not steps:
                line.update(action='keep',reason='已满级')
            elif all(stock.get(k,0)>=n for k,n in needed.items()):
                for key,n in needed.items():stock[key]-=n
                line['action']='upgrade'
            elif dismantle_reason(gear) or gear.mark or gear.inven_index in presets:
                line.update(action='keep',reason='材料不足，保留受保护或预设装备')
            else:
                reward=costs(growth[row.growthGroupId,gear.base_info.level],'breakResultItem')
                if not reward:raise ValueError('缺少分解回收配置。')
                line.update(action='break',rewards=reward)
        except (ValueError,KeyError):
            line.update(action='keep',reason='缺少可核对的强化或分解配置')
        result.append(line)
    selected=[x for x in result if x['action']!='keep']
    expected=hashlib.sha256(json.dumps(selected,sort_keys=True).encode()).hexdigest()
    return dict(rows=result,expected=expected)


def monster_panel(service,info,items,now,presets=None):
    result=monster_plan(info,items,now,service.tables,monster_presets(service,presets))
    for row in result['rows']:
        row['name']=service.catalog.lookup('equipment',row['design'])['display_name']
    keys={key for row in result['rows'] for key in (row.get('cost',{})|row.get('rewards',{}))}
    result['materials']={k:service.catalog.item(*map(int,k.split(':')))['display_name'] for k in keys}
    return result


def run_monster_equipment(service,params):
    presets=monster_presets(service)
    info=service.read('EquipInfo')
    items=service.read('ItemInfo')
    plan=monster_plan(info,items,service.read('ServerNowTime').server_time,service.tables,presets)
    if plan['expected']!=params['expected']:raise ValueError('魔兽装备或材料已经变化，请同步后重新预览。')
    selected=[x for x in plan['rows'] if x['action']!='keep']
    if not selected:raise ValueError('当前没有可处理的魔兽装备。')
    journal=new_journal(service,'monster_equipment',params,JOURNAL)
    journal['plan']=selected
    upgraded=removed=0
    reason=''
    for index,line in enumerate(selected):
        if service.stopped():reason='已停止。';break
        # Check team presets again immediately before any destructive branch.
        if line['action']=='break':presets=monster_presets(service)
        info=service.read('EquipInfo');_clear_candidate(info)
        gear=next((g for g in info.equip_info if str(g.inven_index)==line['id']),None)
        if gear is None or equipment_fingerprint(gear)!=line['expected']:
            reason='装备状态已变化，保留后续装备。';break
        service.progress(index,len(selected),'处理魔兽装备','running')
        needed=line['cost']
        if line['action']=='break':
            if gear.inven_index in presets or dismantle_reason(gear) or gear.mark:
                reason='装备保护或预设状态变化，保留后续装备。';break
            state=resources(service,needed.keys()|line['rewards'].keys(),'monster_break_precheck')
            stock=_usable_stock(state['items'],state['now'])
            if all(stock.get(k,0)>=n for k,n in needed.items()):
                reason='材料已经足够，保留后续装备，请重新预览。';break
            info=service.read('EquipInfo');_clear_candidate(info)
            gear=next((g for g in info.equip_info if str(g.inven_index)==line['id']),None)
            if gear is None or equipment_fingerprint(gear)!=line['expected']:
                reason='装备状态已变化，保留后续装备。';break
            apply_equipment_action(service,journal,JOURNAL,info,gear,state,{},line['rewards'])
            removed+=1
            continue
        state=resources(service,needed,'monster_upgrade_precheck')
        payment(state,needed)
        row=service.tables.rows('EquipmentTable')[gear.base_info.id]
        expected=line['expected']
        for level,step in enumerate(upgrade_steps(gear,service.tables,row),line['level']+1):
            if service.stopped():reason='已停止。';break
            state=resources(service,step,'monster_upgrade_step')
            info=service.read('EquipInfo');_clear_candidate(info)
            gear=next((g for g in info.equip_info if str(g.inven_index)==line['id']),None)
            if gear is None or equipment_fingerprint(gear)!=expected:
                reason='装备状态已变化，保留后续装备。';break
            result=apply_equipment_action(service,journal,JOURNAL,info,gear,state,step,{},level)
            expected=result['expected']
        if reason:break
        upgraded+=1
    journal['status']='stopped' if reason else 'completed'
    save(service,journal,JOURNAL)
    return service.verified('monster_equipment',dict(upgraded=upgraded,dismantled=removed,spent=journal['spent'],
        validation=f'魔兽装备升满 {upgraded} 件，分解 {removed} 件。'+reason),['fixed_reviewed_actions','full_material_precheck','no_retry'])
