"""Owned-inventory five-slot loadouts with exact batch ownership verification."""
from copy import deepcopy
import hashlib
import json
import re

from asset_plan_common import new_journal,load_journal,save,send,checked
from equipment_rules import equipment_fingerprint
import protos_pb2 as pb

JOURNAL='loadout-plan.private.json'
SLOTS=['武器','盔甲','头盔','饰品','手套']


def normalize_loadout(value,integer):
    if not isinstance(value,dict)or set(value)!={'expected','allow_transfer','loadouts'}:raise ValueError('库存配装参数不完整。')
    if not isinstance(value['expected'],str)or not re.fullmatch('[0-9a-f]{64}',value['expected']):raise ValueError('请同步库存后重新选择配装。')
    if type(value['allow_transfer'])is not bool:raise ValueError('转移穿戴装备选项无效。')
    if not isinstance(value['loadouts'],list)or not 1<=len(value['loadouts'])<=20:raise ValueError('一次选择1–20个角色配装。')
    result=[];chars=set();gears=set()
    for row in value['loadouts']:
        if not isinstance(row,dict)or set(row)!={'character','equipment'}or not isinstance(row['equipment'],list)or len(row['equipment'])!=5:raise ValueError('每个角色需按五个槽位提供装备，0表示卸下。')
        char=integer(row['character'],1,2**63-1);equipment=[integer(n,0,2**63-1)for n in row['equipment']]
        nonzero=[n for n in equipment if n]
        if char in chars or len(nonzero)!=len(set(nonzero))or gears.intersection(nonzero):raise ValueError('角色或装备不可在固定配装方案中重复。')
        chars.add(char);gears.update(nonzero);result.append(dict(character=char,equipment=equipment))
    return dict(expected=value['expected'],allow_transfer=value['allow_transfer'],loadouts=result)


def inventory_view(equipment):
    return {str(e.inven_index):equipment_fingerprint(e)for e in equipment.equip_info}


def loadout_fingerprint(equipment,characters):
    value=dict(equipment=inventory_view(equipment),characters=sorted((str(c.inven_index),c.id,c.expiry_time)for c in characters.char_info))
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':')).encode()).hexdigest()


def compile_loadout(equipment,characters,tables,params):
    if equipment.HasField('equip_option_re_roll_info')and equipment.equip_option_re_roll_info.inven_index:raise ValueError('请先处理待确认属性精炼候选，再应用配装方案。')
    if loadout_fingerprint(equipment,characters)!=params['expected']:raise ValueError('角色或装备库存已变化，请重新同步并预览。')
    chars={c.inven_index:c for c in characters.char_info};gears={e.inven_index:e for e in equipment.equip_info}
    selected={r['character']:r['equipment']for r in params['loadouts']};affected=set(selected)
    for char_id,ids in selected.items():
        char=chars.get(char_id);row=tables.rows('CharTable').get(char.id)if char else None
        if char is None or row is None or char.expiry_time>0 or row.type or row.usePackTemporary:raise ValueError('配装角色必须为当前真实持有的常驻角色。')
        for slot,ident in enumerate(ids):
            if not ident:continue
            gear=gears.get(ident);definition=tables.rows('EquipmentTable').get(gear.base_info.id)if gear else None
            if gear is None or definition is None or definition.slotType!=slot:raise ValueError('装备不在库存或与指定槽位不符。')
            if definition.privateUniqueCharId and definition.privateUniqueCharId!=row.uniqueCharId:raise ValueError('专属装备只能给对应角色穿戴。')
            if gear.use_char and gear.use_char!=char_id:
                if not params['allow_transfer']:raise ValueError('所选装备正由其他角色穿戴；请显式允许转移后重新预览。')
                if gear.use_char not in chars:raise ValueError('装备原穿戴角色不在当前角色库存中。')
                affected.add(gear.use_char)
    moved={n for ids in selected.values()for n in ids if n}
    for source in affected-set(selected):
        ids=[0]*5
        for gear in equipment.equip_info:
            if gear.use_char==source and gear.inven_index not in moved:
                definition=tables.rows('EquipmentTable').get(gear.base_info.id)
                if definition is None or not 0<=definition.slotType<5 or ids[definition.slotType]:raise ValueError('原角色穿戴槽位无法准确核对，未发送配装。')
                ids[definition.slotType]=gear.inven_index
        selected[source]=ids
    expected=deepcopy(equipment)
    for gear in expected.equip_info:
        if gear.use_char in affected:gear.use_char=0
        for char_id,ids in selected.items():
            if gear.inven_index in ids:gear.use_char=char_id
    request=[dict(char_inven_index=c,equip_inven_index=ids)for c,ids in sorted(selected.items())]
    return dict(request=request,before=inventory_view(equipment),after=inventory_view(expected),
        changes=[dict(character=str(c),equipment=[str(n)for n in ids],transferred_source=c not in {r['character']for r in params['loadouts']})for c,ids in sorted(selected.items())])


def _verify(service,record,response=None):
    equipment=service.read('EquipInfo')
    checked(inventory_view(equipment)==record['after'],'Inventory loadout exact ownership and untouched equipment')
    return dict(changes=record['changes'],validation='五槽穿戴归属及所有未选装备已核对。')


def run_loadout(service,params):
    plan=compile_loadout(service.read('EquipInfo'),service.read('CharInfo'),service.tables,params)
    if plan['before']==plan['after']:return dict(skipped=True,reason='当前库存穿戴已符合配装方案。')
    journal=new_journal(service,'inventory_loadout',params,JOURNAL)
    record=dict(route='EquipBatchUse',cost={},before=plan['before'],after=plan['after'],changes=plan['changes'])
    result=send(service,journal,JOURNAL,record,dict(equip_batch_info=plan['request']),_verify)
    journal['status']='completed';save(service,journal,JOURNAL)
    return service.verified('inventory_loadout',result,['five_slots','exclusive_owner','explicit_transfer','exact_full_inventory','single_send'])


def reconcile_loadout(service,case):
    journal,path=load_journal(service,case,JOURNAL)
    if not journal['actions']:return dict(resolved=True,mutation_requests_sent=0)
    record=journal['actions'][-1];result=_verify(service,record)
    record['status']='verified';save(service,journal,JOURNAL,path)
    return dict(resolved=True,result=result,mutation_requests_sent=0,validation='已核对原配装结果，没有重发。')


def loadout_options(service,equipment=None,characters=None):
    equipment=equipment or service.read('EquipInfo');characters=characters or service.read('CharInfo');tables=service.tables
    char_rows=[];gear_rows=[]
    for char in characters.char_info:
        row=tables.rows('CharTable').get(char.id)
        if row is None or row.type or row.usePackTemporary or char.expiry_time>0:continue
        ids=['0']*5
        for gear in equipment.equip_info:
            definition=tables.rows('EquipmentTable').get(gear.base_info.id)
            if gear.use_char==char.inven_index and definition and 0<=definition.slotType<5:ids[definition.slotType]=str(gear.inven_index)
        char_rows.append(dict(index=str(char.inven_index),name=service.catalog.lookup('character',char.id)['display_name'],unique=row.uniqueCharId,equipment=ids))
    for gear in equipment.equip_info:
        row=tables.rows('EquipmentTable').get(gear.base_info.id)
        if row is None:continue
        gear_rows.append(dict(index=str(gear.inven_index),name=service.catalog.lookup('equipment',row.id)['display_name'],
            slot=row.slotType,exclusive=row.privateUniqueCharId,owner=str(gear.use_char),level=gear.base_info.level,grade=row.grade,expected=equipment_fingerprint(gear)))
    return dict(expected=loadout_fingerprint(equipment,characters),characters=char_rows,equipment=gear_rows,slots=SLOTS,
        note='方案固定为每个角色的五个槽位；0表示卸下。转移已有穿戴需显式启用；同时更新来源角色的剩余装备。')
