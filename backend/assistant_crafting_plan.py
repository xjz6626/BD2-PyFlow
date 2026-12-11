"""Fixed recipe plans with recursive material alchemy and exact asset checks.

Sources: EquipmentMakingUI 0600CEBF/CECD/CED2/CEEC, AlchemyUI 0600CD73/CD69,
EquipMaking 0600704A/07036, ordinary Alchemy 06006FE2/FE3,
root-material AlchemyBatch 06006FEF/FF0,
talent experience clamp 06004013/014. Catalyst is implicit wallet type 12,
not part of the material ItemInfo submitted in these two requests.
"""
from collections import Counter
from copy import deepcopy
import hashlib
import json
import math
import re

import protos_pb2 as pb
from asset_plan_common import (budgets,costs,funded,resources,payment,total,
    new_journal,load_journal,save,send,checked)
from equipment_cleanup import salvage_forecast
from equipment_rules import equipment_fingerprint

JOURNAL='crafting-plan.private.json'
RECOVERY='crafting-plan-recovery.private.json'
MAX_STEPS=1000
MAX_TARGET_CRAFT_BATCH=100
ANCIENT_CRYSTAL='8:603'
UR_TARGET_RECIPES={
    325:'通用',
    301:'物理', 308:'物理', 313:'物理', 319:'物理', 315:'物理', 321:'物理',
    304:'魔法', 311:'魔法', 316:'魔法', 322:'魔法', 318:'魔法', 324:'魔法',
}


def _login_marker(service):
    rows=getattr(service.api.client,'rows',None)
    if not isinstance(rows,list):return None
    return next(((i,r.get('prefix'),(r.get('transport')or{}).get('request_seq'))
        for i,r in reversed(list(enumerate(rows)))if r.get('path')=='/LoginUser'),None)


def _craft_resources(service,keys,phase):
    """Retain the very same login that supplied the authoritative wallet.

    A login resets the server's implicit current-pack context. Do not call
    resources with wallet keys again between this login and an alchemy send.
    """
    refresh=getattr(service.api.client,'managed_refresh_wallet',None)
    if not callable(refresh):raise ValueError('缺少真实金币与当前卡带核对入口。')
    user=refresh(phase)
    if not isinstance(user,pb.UserDBInfo):raise ValueError('缺少本次登录的真实钱包与卡带状态。')
    owner=getattr(service.api.client,'owner_index',None)
    if owner is not None and str(user.owner_index)!=str(owner):raise ValueError('制作登录账号发生变化。')
    login_marker=_login_marker(service)
    state=resources(service,set(keys)-{'4:0','12:0'},phase)
    state['balances'].update({'4:0':int(user.gold),'12:0':int(user.catalyst)})
    state.update(equip_slot=int(user.equip_slot),user=user,login_marker=login_marker)
    return state


def _pack_value(service,user,packs,info):
    pack_id=user.last_play_pack_id
    if pack_id<=0 or pack_id not in service.tables.rows('PackTable'):
        raise ValueError('本次登录没有有效的当前游戏卡带；请在游戏进入已解锁卡带后重新同步。')
    owned=[p for p in packs.pack_info if p.id==pack_id]
    if len(owned)!=1 or owned[0].is_retry:
        raise ValueError('当前游戏卡带的唯一持有状态未确认，未发送炼金。')
    if info.has_active_battle:raise ValueError('当前卡带有未完成战斗，请先处理原战斗后再炼金。')
    try:position=json.loads(info.position)
    except (ValueError,TypeError)as exc:raise ValueError('当前游戏卡带的地图位置未确认。')from exc
    if not isinstance(position,dict)or type(position.get('MapId'))is not int or position['MapId']<=0:
        raise ValueError('当前游戏卡带没有有效地图位置。')
    return dict(schema=1,pack_id=pack_id,owner_index=str(user.owner_index),
        pack_info=owned[0].SerializeToString(deterministic=True).hex(),
        pack_state=info.SerializeToString(deterministic=True).hex(),position=position)


def _pack_context(service,user,login_marker=None):
    # PackInfo -> PackInGameInfo is the real successful field-talent chain.
    # last_play_pack_id alone is merely a hint, never proof of an entered pack.
    if user.last_play_pack_id<=0:raise ValueError('本次登录没有当前游戏卡带，未发送炼金。')
    if _login_marker(service)!=login_marker:raise ValueError('炼金卡带前置被后续登录失效，请重新同步。')
    packs=service.read('PackInfo')
    owned=[p for p in packs.pack_info if p.id==user.last_play_pack_id]
    if (user.last_play_pack_id not in service.tables.rows('PackTable') or
            len(owned)!=1 or owned[0].is_retry):
        raise ValueError('当前游戏卡带的唯一持有状态未确认，未发送炼金。')
    info=service.read('PackInGameInfo',pack_id=user.last_play_pack_id)
    if _login_marker(service)!=login_marker:raise ValueError('炼金卡带前置被后续登录失效，未发送炼金。')
    context=_pack_value(service,user,packs,info)
    rows=getattr(service.api.client,'rows',None)
    if isinstance(rows,list):
        context['sources']={name:dict(index=i,prefix=row.get('prefix'),request_seq=(row.get('transport')or{}).get('request_seq'))
            for i,row in enumerate(rows) for name in ('LoginUser','PackInfo','PackInGameInfo')if row.get('path')=='/'+name}
    return context


def _verify_pack_context(service,record,state):
    original=record.get('pack_context')
    if original is None:return None # Historical journals never entered a pack.
    checked(record['route']in ('Alchemy','AlchemyBatch'),'Alchemy pack context route')
    try:current=_pack_context(service,state['user'],state.get('login_marker'))
    except ValueError:
        checked(False,'Alchemy postcheck current pack context remains valid')
    # Talent timers/reputation can naturally advance while crafting. Preserve
    # the entire typed snapshots as evidence, and compare stable pack identity,
    # ownership, position and absence of active combat rather than their timers.
    checked(all(current[k]==original.get(k)for k in ('schema','pack_id','owner_index','pack_info','position')),
        'Alchemy unchanged current pack ownership and position')
    return current


def normalize_crafting(value,integer):
    fields={'expected','recipe_type','recipe','character','alchemy_character','count','auto_alchemy','gold_budget','material_budget'}
    if not isinstance(value,dict)or set(value)!=fields:raise ValueError('制作计划参数不完整。')
    if not isinstance(value['expected'],str)or not re.fullmatch('[0-9a-f]{64}',value['expected']):raise ValueError('请先同步制作库存。')
    if value['recipe_type']not in ('equipment','alchemy','alchemy_batch')or type(value['auto_alchemy'])is not bool:raise ValueError('制作类型或自动炼金选项无效。')
    return dict(expected=value['expected'],recipe_type=value['recipe_type'],recipe=integer(value['recipe'],1,2**31-1),
        character=integer(value['character'],1,2**63-1),alchemy_character=integer(value['alchemy_character'],0,2**63-1),
        count=integer(value['count'],1,100),auto_alchemy=value['auto_alchemy'],gold_budget=integer(value['gold_budget'],0,2**53-1),
        material_budget=budgets(value['material_budget'],integer))


def item_totals(items):
    result={}
    for item in items.item_info:
        key=f'{item.type}:{item.item_id}';result[key]=result.get(key,0)+item.item_count
    return {k:n for k,n in result.items()if n}


def char_view(characters):
    return {str(c.inven_index):dict(id=c.id,level=c.level,exp=c.exp,hp=c.hp,talent_level=c.talent_level,
        talent_exp=c.talent_exp,expiry_time=c.expiry_time,connected=c.connect_potential_costume)for c in characters.char_info}


def equip_view(equipment):return {str(e.inven_index):equipment_fingerprint(e)for e in equipment.equip_info}


def crafting_fingerprint(equipment,characters,items):
    data=dict(equipment=equip_view(equipment),characters=char_view(characters),items=sorted((str(i.item_unique_id),i.type,i.item_id,i.item_count,i.keep_flag,i.expiry_time)for i in items.item_info))
    return hashlib.sha256(json.dumps(data,sort_keys=True,separators=(',',':')).encode()).hexdigest()


def recipe(tables,kind,ident):
    row=tables.rows('EquipmentMakingTable'if kind=='equipment'else'AlchemyTable').get(ident)
    if row is None:raise ValueError('配方不在当前客户端设计表中。')
    return row


def _worker(characters,tables,ident,kind,required,*,allow_injured=False):
    char=next((c for c in characters.char_info if c.inven_index==ident),None)
    row=tables.rows('CharTable').get(char.id)if char else None
    talent=tables.rows('TalentTable').get(row.talentId)if row else None
    if (char is None or row is None or row.type or row.usePackTemporary or char.expiry_time>0 or
        char.hp<0 or char.hp==0 and not allow_injured):raise ValueError('制作需选择当前真实持有、存活的常驻角色。')
    if talent is None or talent.classType!=(9 if kind=='equipment'else 8)or char.talent_level<required:raise ValueError('所选角色天赋类型或等级不满足该配方。')
    skill=tables.rows('TalentSkillTable').get((talent.talentSkillGroupId,required))
    if skill is None or skill.catalystValue<0:raise ValueError('缺少该配方所需阶级的天赋费用配置。')
    return char,talent,skill


def recipe_cost(tables,kind,row,characters,ident,*,allow_injured=False):
    char,talent,skill=_worker(characters,tables,ident,kind,row.talentLevel,allow_injured=allow_injured)
    if kind!='equipment'and row.packId:raise ValueError('该炼金配方新增了卡带解锁前置，需重新核对客户端条件后适配。')
    cost=costs(row,'materialItem')
    # Source uses the RECIPE'S required talent level. Conversion resources
    # consume catalyst per output unit; ordinary equipment materials per craft.
    catalyst=skill.catalystValue*(row.resultItemCount if kind=='alchemy'and row.alchemyCategory!=1 else 1)
    if catalyst:cost['12:0']=cost.get('12:0',0)+catalyst
    return cost


def _usable_stock(items,now):
    result={}
    for item in items.item_info:
        if item.keep_flag or item.item_count<=0 or 0<item.expiry_time<=now:continue
        key=f'{item.type}:{item.item_id}';result[key]=result.get(key,0)+item.item_count
    return result


def _alchemy_producers(tables):
    result={}
    for row in tables.rows('AlchemyTable').values():
        if row.alchemyCategory==1 and row.resultItemCount>0:
            result.setdefault(f'{row.resultItemType}:{row.resultItemId}',[]).append(row)
    return result


def _batch_definition(tables,row,characters,ident,count,stock,producers=None,*,allow_injured=False):
    """Client 0600CED2/CEEC: keep owned intermediates, expand only deficits.

    ItemInfo contains actual owned material stacks from every used layer. The
    server performs all conversions in one request and returns only the chosen
    recipe's output; virtual intermediate outputs never enter the inventory.
    """
    producers=producers or _alchemy_producers(tables)
    remaining=dict(stock);cost={};shortages={};chain=[]
    def expand(current,amount,path):
        key=f'{current.resultItemType}:{current.resultItemId}'
        if key in path:raise ValueError('炼金依赖包含循环；未执行计划。')
        if len(chain)>=MAX_STEPS or not 0<amount<=2**31-1:raise ValueError('自动补材料的展开数量超出当前客户端请求范围。')
        if (current.alchemyCategory!=1 or current.resultItemType!=8 or current.resultItemCount!=1 or
                len(current.materialItemId)!=1 or list(current.materialItemType)!=[8]):
            raise ValueError('自动补材料只支持当前客户端单材料、单产出的装备材料配方。')
        unit=recipe_cost(tables,'alchemy',current,characters,ident,allow_injured=allow_injured)
        chain.append(dict(recipe=current.id,count=amount))
        if unit.get('12:0'):cost['12:0']=cost.get('12:0',0)+unit['12:0']*amount
        for material,n in unit.items():
            if material=='12:0':continue
            needed=n*amount
            if not 0<needed<=2**31-1:raise ValueError('自动补材料的单项材料数量超出客户端范围。')
            available=min(remaining.get(material,0),needed)
            if available:cost[material]=cost.get(material,0)+available
            remaining[material]=remaining.get(material,0)-available
            missing=needed-available
            if not missing:continue
            candidates=producers.get(material,[])
            if len(candidates)>1:raise ValueError('中间材料有多种炼金配方，请先手动选择制作该材料。')
            if candidates:expand(candidates[0],missing,path|{key})
            else:
                cost[material]=cost.get(material,0)+missing
                shortages[material]=shortages.get(material,0)+missing
    expand(row,count,set())
    output={f'{row.resultItemType}:{row.resultItemId}':count}
    for key,n in output.items():remaining[key]=remaining.get(key,0)+n
    return dict(cost=cost,output=output,shortages=shortages,stock=remaining,chain=chain)


def equipment_outputs(tables,row):
    if row.resultItemType==10:return {row.resultItemId},row.resultItemCount
    if row.resultItemType!=9:raise ValueError('当前装备配方产出类型需要重新适配。')
    def expand(ident,path):
        if ident in path:raise ValueError('装备随机产出配置包含循环。')
        box=tables.rows('RandomBoxTable').get(ident);group=tables.rows('RewardGroupTable').get(box.rewardGroupId)if box else None
        if group is None or group.dropCount!=1 or not len(group.itemType)==len(group.itemId)==len(group.itemCount)==len(group.ratio):raise ValueError('装备随机产出配置不完整。')
        allowed=set()
        for kind,item,count,ratio in zip(group.itemType,group.itemId,group.itemCount,group.ratio):
            if ratio<=0:continue
            if count not in (0,1):raise ValueError('装备随机产出的数量规则需要重新适配。')
            if kind==10 and item in tables.rows('EquipmentTable'):allowed.add(item)
            elif kind==9:allowed.update(expand(item,path|{ident}))
            else:raise ValueError('装备随机产出包含未知类别。')
        if not allowed:raise ValueError('装备随机产出池为空。')
        return allowed
    return expand(row.resultItemId,set()),row.resultItemCount


def stock_crafting_plan(equipment,characters,items,tables,params,now,wallet=None,*,batch_equipment=False,allow_injured=False):
    """Plan recipes against available stock, including their alchemy dependencies."""
    root=recipe(tables,params['recipe_type'],params['recipe'])
    stock=_usable_stock(items,now);shortages={};steps=[];spent={}
    if wallet is not None:stock.update({'4:0':int(wallet['gold']),'12:0':int(wallet['catalyst'])})
    # Conversions use alternative raw resources and may contain cycles. Only
    # deterministic category-1 material chains are selected automatically.
    producers=_alchemy_producers(tables)
    def add_batch(row,char_id,count):
        if len(steps)>=MAX_STEPS:raise ValueError('完整计划超过1000次原子制作，请减少目标次数。')
        if count>100:raise ValueError('单次自动补材料超过100个目标，请减少制作数量。')
        batch=_batch_definition(tables,row,characters,char_id,count,stock,producers,allow_injured=allow_injured)
        stock.clear();stock.update(batch['stock'])
        for key,n in batch['shortages'].items():shortages[key]=shortages.get(key,0)+n
        catalyst=batch['cost'].get('12:0',0)
        missing=max(0,catalyst-stock.get('12:0',0))
        if missing and wallet is not None:shortages['12:0']=shortages.get('12:0',0)+missing
        stock['12:0']=max(0,stock.get('12:0',0)-catalyst)
        step=dict(route='AlchemyBatch',kind='alchemy_batch',recipe=row.id,character=char_id,count=count,
            cost=batch['cost'],output=batch['output'],chain=batch['chain'],allowed_equipment=[],equipment_count=0)
        steps.append(step)
        for key,n in step['cost'].items():spent[key]=spent.get(key,0)+n
    def produce(kind,row,char_id,quantity=1):
        if len(steps)>=MAX_STEPS:raise ValueError('完整计划超过1000次原子制作，请减少目标次数。')
        cost={key:n*quantity for key,n in recipe_cost(tables,kind,row,characters,char_id,allow_injured=allow_injured).items()}
        for key,amount in cost.items():
            missing=max(0,amount-stock.get(key,0))
            if missing and key not in ('4:0','12:0')and params['auto_alchemy']:
                candidates=producers.get(key,[])
                if len(candidates)>1:raise ValueError('中间材料有多种炼金配方，请先手动选择制作该材料。')
                if candidates:
                    alchemy_char=params['character']if params['recipe_type']=='alchemy'else params['alchemy_character']
                    if not alchemy_char:raise ValueError('自动补料需要一名可用的炼金角色。')
                    child=candidates[0]
                    batches=math.ceil(missing/child.resultItemCount)
                    while batch_equipment and batches>100:
                        add_batch(child,alchemy_char,100)
                        batches-=100
                    add_batch(child,alchemy_char,batches)
            missing=max(0,amount-stock.get(key,0))
            # Wallet values are optional in a read-only cost preview.
            if missing and not (wallet is None and key in ('4:0','12:0')):shortages[key]=shortages.get(key,0)+missing
            stock[key]=max(0,stock.get(key,0)-amount)
        if kind=='equipment':
            allowed,count=equipment_outputs(tables,row);output={};allowed=sorted(allowed)
        else:
            if row.resultItemType not in (5,8,14,19)or row.resultItemCount<=0:raise ValueError('当前炼金产出类型／数量需要重新适配。')
            allowed=[];count=0;output={f'{row.resultItemType}:{row.resultItemId}':row.resultItemCount}
            for key,n in output.items():stock[key]=stock.get(key,0)+n
        # 0600CD77 -> 06006FE2 submits an explicit ordinary recipe via Alchemy.
        # The separate add_batch path mirrors 06006FEF for missing materials.
        steps.append(dict(route='EquipMaking'if kind=='equipment'else'Alchemy',kind=kind,recipe=row.id,character=char_id,
            count=quantity,cost=cost,output=output,allowed_equipment=allowed,equipment_count=count*quantity))
        for key,n in cost.items():spent[key]=spent.get(key,0)+n
    if params['recipe_type']=='alchemy_batch':add_batch(root,params['character'],params['count'])
    elif batch_equipment and params['recipe_type']=='equipment':
        produce('equipment',root,params['character'],params['count'])
    else:
        for _ in range(params['count']):produce(params['recipe_type'],root,params['character'])
    new_equipment=sum(s['equipment_count']for s in steps)
    if wallet is not None and new_equipment and len(equipment.equip_info)+new_equipment>wallet['equip_slot']:raise ValueError('当前装备仓库容量不足完整制作计划，请先整理仓库。')
    return dict(steps=steps,cost=spent,shortages=shortages,added_equipment=new_equipment)


def compile_crafting(equipment,characters,items,tables,params,now,wallet=None,*,allow_injured=False):
    if crafting_fingerprint(equipment,characters,items)!=params['expected']:raise ValueError('制作库存或天赋状态已变化，请重新同步并预览。')
    plan=stock_crafting_plan(equipment,characters,items,tables,params,now,wallet,allow_injured=allow_injured)
    budget_shortages={}
    for key,amount in plan['cost'].items():
        limit=params['gold_budget'] if key=='4:0' else params['material_budget'].get(key,0)
        if amount>limit:budget_shortages[key]=amount-limit
    return dict(plan,available=not plan['shortages'] and not budget_shortages,budget_shortages=budget_shortages,
                note='普通炼金与自动补材料分别使用客户端对应接口；补材料合并已有中间材料与根材料，一次产出目标。催化剂含每层实际制作费用。')


def _asset_state(equipment,characters,items,balances):
    return dict(equipment=equip_view(equipment),characters=char_view(characters),items=item_totals(items),wallet={k:n for k,n in balances.items()if k in ('4:0','12:0')})


def _complete_assets(equipment,characters,items):
    """All protobuf fields, including assets unrelated to the requested craft."""
    from assistant_refinement import _inventory_fingerprint
    checked(not equipment.HasField('equip_option_re_roll_info') or not equipment.equip_option_re_roll_info.inven_index,
            'Crafting rejected no pending equipment candidate')
    ids=[c.inven_index for c in characters.char_info]
    checked(all(i>0 for i in ids)and len(ids)==len(set(ids)),'Crafting complete character identities')
    def digest(values):
        encoded=sorted(value.SerializeToString(deterministic=True).hex()for value in values)
        return hashlib.sha256(json.dumps(encoded,separators=(',',':')).encode()).hexdigest()
    return dict(equipment=_inventory_fingerprint(equipment),characters=digest(characters.char_info),items=digest(items.item_info))


def _rejected_source(service,journal,path,record,rows):
    """Prove one explicit rejection belongs to the original frozen craft atom."""
    from assistant_refinement import _source_read, _evidence_file
    reads={'/LoginUser','/ServerNowTime','/ItemInfo','/EquipInfo','/CharInfo','/PackInfo','/PackInGameInfo'}
    checked(journal.get('operation')=='crafting_plan'and record.get('route')in ('EquipMaking','Alchemy','AlchemyBatch')and
            record.get('status')=='sending'and 'response'not in record and
            all(isinstance(row,dict)for row in rows),'Crafting original rejected action identity')
    from assistant_healing import verified_healing_indices
    healed=verified_healing_indices(path.parent,rows)
    writes=[(i,row)for i,row in enumerate(rows)if row.get('path')not in reads and i not in healed]
    checked(len(writes)==len(journal['actions'])and writes and
            [row.get('path')for _,row in writes]==['/'+a.get('route','')for a in journal['actions']],
            'Crafting complete original atomic send chain')
    index,row=writes[-1];transport=row.get('transport',{})
    rejected=[r for _,r in writes if isinstance(r.get('transport'),dict)and
              type(r['transport'].get('error_type'))is int and r['transport']['error_type']>0]
    checked(len(rejected)==1 and rejected[0]is row and row.get('status')=='returned'and row.get('decoded')is False and
            transport.get('path')==row['path']and transport.get('http_status')==200 and
            type(transport.get('request_seq'))is int and transport['request_seq']>0,
            'Crafting unique original explicit business rejection')
    for _,earlier in writes[:-1]:
        t=earlier.get('transport',{})
        checked(earlier.get('status')=='returned'and earlier.get('decoded')is True and
                isinstance(t,dict)and t.get('http_status')==200 and type(t.get('error_type'))is int and t['error_type']==0,
                'Crafting earlier atom receipt confirmed')
    route=record['route'];prefix=row.get('prefix');directory=path.parent
    checked(not _evidence_file(directory,prefix,route,'.response.private.pb').exists(),
            'Crafting rejection has no successful response file')
    raw=_evidence_file(directory,prefix,route,'.request.private.pb').read_bytes()
    request=getattr(pb,route+'Request').FromString(raw)
    checked(request.seq==transport['request_seq']and request.inven_index==record.get('character'),
            'Crafting original typed sequence and worker')
    count=request.making_count if route=='EquipMaking'else request.alchemy_count
    ident=request.making_id if route=='EquipMaking'else request.alchemy_id
    batch=route=='AlchemyBatch'and record.get('kind')=='alchemy_batch'
    checked(count==(record.get('count')if batch else 1)and 1<=count<=100 and ident==record.get('recipe')and
            record.get('kind')==('equipment'if route=='EquipMaking'else'alchemy_batch'if batch else'alchemy'),
            'Crafting original typed atomic recipe and count')
    baselines={}
    previous=writes[-2][0]if len(writes)>1 else -1
    for name in ('EquipInfo','CharInfo','ItemInfo','ServerNowTime'):
        at,baseline=_source_read(directory,rows,index,name)
        checked(at>previous,'Crafting per-atom original asset baseline')
        baselines[name]=baseline
    equipment,characters,items=(baselines[k]for k in ('EquipInfo','CharInfo','ItemInfo'))
    now=baselines['ServerNowTime'].server_time
    before=record.get('before',{});wallet=before.get('wallet',{})
    checked(now>0 and set(wallet)=={'4:0','12:0'}and all(type(n)is int and n>=0 for n in wallet.values())and
            _asset_state(equipment,characters,items,wallet)==before,'Crafting original frozen full asset state')
    definition=recipe(service.tables,record['kind'],record['recipe'])
    if batch:
        modeled=_batch_definition(service.tables,definition,characters,record['character'],count,_usable_stock(items,now))
        checked(not modeled['shortages']and modeled['chain']==record.get('chain'),
                'Crafting original client root material expansion')
        cost=modeled['cost'];output=modeled['output'];allowed,equipment_count=set(),0
    elif record['kind']=='equipment':
        cost=recipe_cost(service.tables,record['kind'],definition,characters,record['character'])
        allowed,equipment_count=equipment_outputs(service.tables,definition);output={}
    else:
        cost=recipe_cost(service.tables,record['kind'],definition,characters,record['character'])
        allowed,equipment_count=set(),0;output={f'{definition.resultItemType}:{definition.resultItemId}':definition.resultItemCount}
    checked(cost==record.get('cost')and output==record.get('output')and
            sorted(allowed)==record.get('allowed_equipment')and equipment_count==record.get('equipment_count'),
            'Crafting original configured payment and output')
    planned=journal.get('plan',{}).get('steps',[])
    checked(len(planned)>=len(journal['actions'])and
            all(record.get(k)==planned[len(journal['actions'])-1].get(k)for k in
                ('route','kind','recipe','character','cost','output','allowed_equipment','equipment_count','count','chain')),
            'Crafting rejected atom belongs to original dependency plan')
    selection=[v for v in payment(dict(items=items,now=now,balances=wallet),cost)if v.type!=12]
    params=dict(inven_index=record['character'],item_info=selection)
    params.update(dict(making_id=ident,making_count=1)if route=='EquipMaking'else dict(alchemy_id=ident,alchemy_count=count))
    expected=getattr(pb,route+'Request')(**params)
    request.ClearField('seq')
    checked(request==expected and(not record.get('request_hex')or record['request_hex']==expected.SerializeToString(deterministic=True).hex()),
            'Crafting original exact typed material stacks')
    full=_complete_assets(equipment,characters,items)
    checked(not record.get('full_before')or full==record['full_before'],'Crafting journal complete original inventories')
    pack_context=_source_pack_context(service,path.parent,rows,index,record,previous)
    return dict(schema=1,status='rejected_no_effect',http_status=200,error_type=transport['error_type'],
        request_prefix=prefix,request_seq=transport['request_seq'],request_sha256=hashlib.sha256(raw).hexdigest(),
        before=before,full_before=full,pack_context=pack_context,counts=dict(equipment=len(equipment.equip_info),characters=len(characters.char_info),items=len(items.item_info)))


def _source_pack_context(service,directory,rows,index,record,previous=-1):
    """Bind a new pack context to typed original reads after the last login."""
    from assistant_refinement import _source_read,_evidence_file
    context=record.get('pack_context')
    entered=any(r.get('path')in ('/PackInfo','/PackInGameInfo')for r in rows[previous+1:index])
    if context is None:
        checked(not entered,'Alchemy entered pack context retained in original atom')
        return None
    checked(record.get('route')in ('Alchemy','AlchemyBatch')and isinstance(context,dict),'Alchemy original pack context kind')
    logins=[(i,r)for i,r in enumerate(rows[:index])if r.get('path')=='/LoginUser']
    checked(bool(logins),'Alchemy original current login evidence')
    login_at,login=logins[-1];transport=login.get('transport')or{};prefix=login.get('prefix','')
    checked(login_at>previous and login.get('status')=='returned'and login.get('decoded')is True and
        transport.get('path')=='/LoginUser'and transport.get('http_status')==200 and transport.get('error_type')==0 and
        isinstance(prefix,str)and re.fullmatch(r'wallet-refresh-[0-9]{4}/login',prefix)is not None,
        'Alchemy original last successful wallet login')
    destination=(directory/(prefix+'.response.private.pb')).resolve()
    checked(destination.parent.parent==directory.resolve(),'Alchemy original login evidence boundary')
    user=pb.LoginUserResponse.FromString(destination.read_bytes()).user_info
    checked(record.get('before',{}).get('wallet')=={'4:0':user.gold,'12:0':user.catalyst},
        'Alchemy frozen wallet matches original same-login user')
    pack_at,packs=_source_read(directory,rows,index,'PackInfo')
    info_at,info=_source_read(directory,rows,index,'PackInGameInfo')
    checked(login_at<pack_at<info_at<index,'Alchemy pack entered after last login before one send')
    request=pb.PackInGameInfoRequest.FromString(_evidence_file(directory,rows[info_at]['prefix'],'PackInGameInfo','.request.private.pb').read_bytes())
    checked(request.pack_id==user.last_play_pack_id==context.get('pack_id'),'Alchemy original exact requested current pack')
    rebuilt=_pack_value(service,user,packs,info)
    checked(all(context.get(k)==v for k,v in rebuilt.items()),'Alchemy original typed pack context matches journal')
    sources={name:dict(index=at,prefix=rows[at].get('prefix'),request_seq=(rows[at].get('transport')or{}).get('request_seq'))
        for name,at in (('LoginUser',login_at),('PackInfo',pack_at),('PackInGameInfo',info_at))}
    checked(context.get('sources',sources)==sources,'Alchemy original exact source ledger references')
    for name in ('ServerNowTime','ItemInfo','EquipInfo','CharInfo'):
        at,_=_source_read(directory,rows,index,name)
        checked(login_at<at<pack_at,'Alchemy original assets read after last login before entering pack')
    return context


def _reconcile_rejected(service,journal,path,record,rows):
    proof=_rejected_source(service,journal,path,record,rows)
    observed=_craft_resources(service,{'4:0','12:0'},'crafting_rejected_postcheck')
    equipment=service.read('EquipInfo');characters=service.read('CharInfo')
    checked(_asset_state(equipment,characters,observed['items'],observed['balances'])==proof['before']and
            _complete_assets(equipment,characters,observed['items'])==proof['full_before'],
            'Crafting rejected exact zero change of all assets and wallet')
    pack_after=_verify_pack_context(service,record,observed)
    proof.update(account=journal['account'],data_version=journal['data_version'],source_evidence=str(path.parent),
                 full_after=_complete_assets(equipment,characters,observed['items']),wallet_after=observed['balances'],pack_after=pack_after)
    # Keep every original action and raw receipt untouched. A separate proof
    # completes this failed operation; it never continues the remaining plan.
    save(service,proof,RECOVERY)
    return service.verified('crafting_plan_recovery',dict(resolved=True,status='rejected_no_effect',mutation_requests_sent=0,
        error_type=proof['error_type'],remaining_not_resumed=True,
        validation=f"服务器明确拒绝原制作请求（业务码 {proof['error_type']}）；完整装备、角色、道具库存和金币／催化剂均与原发送前一致，已结束原操作，没有重发或继续剩余制作。"),
        ['unique_original_rejected_typed_atom','complete_equipment_character_item_state_unchanged',
         'zero_gold_and_catalyst_cost','original_evidence_preserved','no_mutation_resend'])


def _verify(service,record,response=None):
    observed=_craft_resources(service,record['cost'].keys()|record['output'].keys()|{'4:0','12:0'},'crafting_postcheck')
    equipment=service.read('EquipInfo');characters=service.read('CharInfo');actual=_asset_state(equipment,characters,observed['items'],observed['balances'])
    expected=deepcopy(record['before']);worker=expected['characters'][str(record['character'])]
    current=actual['characters'].get(str(record['character']))
    checked(current is not None,'Crafting selected worker still owned')
    if response is not None:
        checked(0<=response.add_talent_exp<=record['exp_limit'],'Crafting talent receipt bounds')
        worker['talent_exp']+=max(0,min(response.add_talent_exp,record['exp_cap']-worker['talent_exp']))
    else:
        delta=current['talent_exp']-worker['talent_exp']
        checked(0<=delta<=max(0,min(record['exp_limit'],record['exp_cap']-worker['talent_exp'])),'Crafting recovered talent exp bounds')
        worker['talent_exp']=current['talent_exp']
    for key,n in record['cost'].items():
        target=expected['wallet']if key in ('4:0','12:0')else expected['items'];target[key]=target.get(key,0)-n
    for key,n in record['output'].items():expected['items'][key]=expected['items'].get(key,0)+n
    expected['items']={k:n for k,n in expected['items'].items()if n}
    before_gears=expected['equipment'];added=set(actual['equipment'])-set(before_gears)
    checked(set(before_gears).issubset(actual['equipment'])and all(actual['equipment'][k]==v for k,v in before_gears.items()),'Crafting preserves every existing equipment')
    checked(len(added)==record['equipment_count'],'Crafting exact new equipment count')
    new_gears={str(e.inven_index):e for e in equipment.equip_info if str(e.inven_index)in added}
    checked(all(e.base_info.id in record['allowed_equipment']and e.base_info.level==0 and not e.use_char for e in new_gears.values()),'Crafting equipment from current recipe pool')
    if response is not None and record['route']=='EquipMaking':
        receipts={str(e.inven_index):equipment_fingerprint(e)for e in response.equip_info}
        checked(len(receipts)==len(response.equip_info)and receipts=={k:actual['equipment'][k]for k in added},'Crafting exact equipment receipt')
    if response is not None and record['route'] in ('Alchemy','AlchemyBatch'):
        checked(item_totals(pb.ItemInfoResponse(item_info=response.item_info))==record['output'],'Alchemy exact raw output receipt')
    expected['equipment'].update({k:actual['equipment'][k]for k in added})
    checked(actual==expected,'Crafting exact item wallet worker and equipment states')
    pack_after=_verify_pack_context(service,record,observed)
    return dict(state=actual,new_equipment=sorted(added),output=record['output'],character=str(record['character']),pack_after=pack_after)


def run_crafting(service,params):
    from assistant_healing import healing_plan, send_healing
    # Fetch both wallet values authoritatively, then reacquire all assets.
    fresh=_craft_resources(service,{'4:0','12:0'},'crafting_full_precheck');equipment=service.read('EquipInfo');characters=service.read('CharInfo')
    wallet=dict(gold=fresh['balances']['4:0'],catalyst=fresh['balances']['12:0'],equip_slot=fresh['equip_slot'])
    plan=compile_crafting(equipment,characters,fresh['items'],service.tables,params,fresh['now'],wallet,allow_injured=True)
    if not plan['available']:raise ValueError('完整制作计划存在库存或预算缺口：'+json.dumps(dict(stock=plan['shortages'],budget=plan['budget_shortages']),ensure_ascii=False))
    journal=new_journal(service,'crafting_plan',params,JOURNAL);journal['plan']=plan
    reserve=plan['cost'].get('12:0',0)
    healing=healing_plan(service,characters,fresh,[step['character'] for step in plan['steps']],reserve=reserve,
                         limit=params['material_budget'].get('12:0',0)-reserve)
    if healing:
        characters,fresh,healed=send_healing(service,characters,fresh,healing)
        journal['spent']['12:0']=healed['catalyst']
    expected=_asset_state(equipment,characters,fresh['items'],fresh['balances'])
    created=[]
    for index,step in enumerate(plan['steps']):
        if service.stopped():
            journal['status']='stopped';save(service,journal,JOURNAL)
            return dict(stopped=True,completed=index,total=len(plan['steps']),spent=journal['spent'],new_equipment=created)
        state=_craft_resources(service,step['cost'].keys()|step['output'].keys()|{'4:0','12:0'},'crafting_precheck');equipment=service.read('EquipInfo');characters=service.read('CharInfo')
        checked(_asset_state(equipment,characters,state['items'],state['balances'])==expected,'Crafting next atom unchanged full asset state')
        if not funded(step['cost'],params,journal['spent']):raise ValueError('下一步制作超过本次硬预算。')
        if step['equipment_count']and (state['equip_slot']is None or len(equipment.equip_info)+step['equipment_count']>state['equip_slot']):raise ValueError('当前装备仓库已满，未发送下一次制作。')
        service.progress(index,len(plan['steps']),'装备制作'if step['kind']=='equipment'else'自动补材料'if step['kind']=='alchemy_batch'else'普通炼金','running')
        result=send_craft_step(service,journal,JOURNAL,step,expected,state,equipment,characters)
        expected=result['state'];created.extend(result['new_equipment'])
    journal['status']='completed';save(service,journal,JOURNAL)
    return service.verified('crafting_plan',dict(completed=len(plan['steps']),spent=journal['spent'],new_equipment=created,plan=plan),['fixed_recipe_dependency_plan','implicit_catalyst_wallet','exact_inventory','single_send_atoms'])


def send_craft_step(service,journal,filename,step,expected,state,equipment,characters):
    row=recipe(service.tables,step['kind'],step['recipe'])
    char,talent,_=_worker(characters,service.tables,step['character'],step['kind'],row.talentLevel)
    selection=[i for i in payment(state,step['cost']) if i.type!=12]
    record=deepcopy(step)
    record['before']=deepcopy(expected)
    record['exp_cap']=sum(g.needExp for g in service.tables.rows('TalentGrowthTable').values()
                          if g.groupId==talent.growthGroupId and g.id<=char.talent_level)
    record['exp_limit']=max((g.getExp for g in service.tables.rows('TalentSkillTable').values()
                             if g.groupId==talent.talentSkillGroupId),default=0)*sum(
                                 c['count'] for c in step.get('chain',[{'count':step['count']}]))
    request=dict(inven_index=step['character'],item_info=selection)
    if step['kind']=='equipment':
        request.update(making_id=step['recipe'],making_count=step['count'])
    else:
        request.update(alchemy_id=step['recipe'],alchemy_count=step.get('count',1))
    record['request_hex']=getattr(pb,step['route']+'Request')(**request).SerializeToString(deterministic=True).hex()
    record['full_before']=_complete_assets(equipment,characters,state['items'])
    if step['route'] in ('Alchemy','AlchemyBatch'):
        record['pack_context']=_pack_context(service,state['user'],state.get('login_marker'))
    return send(service,journal,filename,record,request,_verify)


def reconcile_crafting(service,case):
    journal,path=load_journal(service,case,JOURNAL)
    if not journal['actions']:return dict(resolved=True,mutation_requests_sent=0)
    record=journal['actions'][-1];cls=getattr(pb,record['route']+'Response')
    ledger=path.parent/'ledger.private.json'
    if 'response' not in record and ledger.is_file():
        rows=json.loads(ledger.read_text('utf-8'))
        if isinstance(rows,list) and any(isinstance(r,dict) and r.get('path')=='/'+record['route'] and
                isinstance(r.get('transport'),dict) and type(r['transport'].get('error_type'))is int and
                r['transport']['error_type']>0 for r in rows):
            return _reconcile_rejected(service,journal,path,record,rows)
    if record.get('pack_context')is not None:
        checked(ledger.is_file(),'Alchemy original pack context ledger exists')
        rows=json.loads(ledger.read_text('utf-8'))
        checked(isinstance(rows,list)and all(isinstance(r,dict)for r in rows),'Alchemy original pack ledger rows')
        writes=[i for i,r in enumerate(rows)if r.get('path')=='/'+record['route']]
        checked(bool(writes),'Alchemy original atomic send in ledger')
        _source_pack_context(service,path.parent,rows,writes[-1],record,writes[-2]if len(writes)>1 else -1)
    response=cls.FromString(bytes.fromhex(record['response']))if 'response'in record else None
    result=_verify(service,record,response);record['status']='verified';record['result']=result;save(service,journal,JOURNAL,path)
    return dict(resolved=True,result=result,mutation_requests_sent=0,validation='已核对原制作动作，没有重发；剩余目标请重新预览。')


def ur_recipe_pool(tables,ident):
    row=recipe(tables,'equipment',ident)
    pool,count=equipment_outputs(tables,row)
    designs=tables.rows('EquipmentTable')
    variants={i:designs[i] for i in pool}
    slots={d.slotType for d in variants.values()}
    if (count!=1 or len(slots)!=1 or any(d.grade!=4 or d.privateUniqueCharId or d.isMonsterHunt or
        not 0<=d.qualityType<=3 for d in variants.values()) or not costs(row,'materialItem').get(ANCIENT_CRYSTAL)):
        raise ValueError('UR 目标配方的产出或用料已变化。')
    minimum=3
    qualified={i for i,d in variants.items() if d.qualityType>=minimum}
    if not qualified:raise ValueError('UR 配方缺少达标产出。')
    return row,variants,qualified,minimum


def ancient_crystal_options(service,equipment,stock,available):
    owned=Counter(gear.base_info.id for gear in equipment.equip_info)
    recipes=[]
    material_names={ANCIENT_CRYSTAL:service.catalog.item(8,603)['display_name']}
    for ident,school in UR_TARGET_RECIPES.items():
        try:
            row,variants,qualified,minimum=ur_recipe_pool(service.tables,ident)
            usable=available.get(ident)
            cost=usable['cost'] if usable is not None else costs(row,'materialItem')
            recycle_gold=max((salvage_forecast(service.tables,d,0,d.maxLevel)['gold']
                              for i,d in variants.items() if i not in qualified),default=0)
        except (KeyError,ValueError):
            continue
        for key in cost:
            material_names[key]=service.catalog.item(*map(int,key.split(':')))['display_name']
        recipes.append(dict(id=ident,name=service.catalog.lookup('equipment_recipe',ident)['display_name'],
            school=school,min_stars=minimum,level=row.talentLevel,cost=cost,recycle_gold=recycle_gold,
            worker=usable['worker'] if usable is not None else None,owned=sum(owned[i] for i in qualified)))
    return dict(crystal=ANCIENT_CRYSTAL,recipes=recipes,materials=material_names,batch_limit=MAX_TARGET_CRAFT_BATCH,
                stock={k:stock.get(k,0) for k in material_names if k not in ('12:0','4:0')})


def crafting_workers(service,characters,*,include_injured=False):
    tables=service.tables
    workers=[]
    for char in characters.char_info:
        row=tables.rows('CharTable').get(char.id);talent=tables.rows('TalentTable').get(row.talentId)if row else None
        if (talent is None or talent.classType not in (8,9) or row.type or row.usePackTemporary or char.expiry_time>0 or
            char.hp<0 or char.hp==0 and not include_injured):continue
        workers.append(dict(index=str(char.inven_index),name=service.catalog.lookup('character',char.id)['display_name'],
                            class_type=talent.classType,level=char.talent_level,needs_healing=char.hp==0))
    return workers


def crafting_options(service,equipment=None,characters=None,items=None):
    equipment=equipment or service.read('EquipInfo');characters=characters or service.read('CharInfo');items=items or service.read('ItemInfo');tables=service.tables
    workers=sorted(crafting_workers(service,characters,include_injured=True),key=lambda worker:worker['needs_healing']);recipes=[];names={}
    now=service.read('ServerNowTime').server_time
    if now<=0:raise ValueError('制作目录所需服务器时间未确认。')
    stock=_usable_stock(items,now)
    for kind,table in [('equipment','EquipmentMakingTable'),('alchemy','AlchemyTable'),('alchemy_batch','AlchemyTable')]:
        for row in tables.rows(table).values():
            if kind=='alchemy_batch'and row.alchemyCategory!=1:continue
            candidates=[w for w in workers if w['class_type']==(9 if kind=='equipment'else 8)and w['level']>=row.talentLevel]
            if not candidates:continue
            batch=(_batch_definition(tables,row,characters,int(candidates[0]['index']),1,stock,allow_injured=True)
                   if kind=='alchemy_batch'else None)
            cost=batch['cost']if batch is not None else recipe_cost(tables,kind,row,characters,int(candidates[0]['index']),allow_injured=True)
            for key in cost:
                typ,ident=map(int,key.split(':'));names[key]=service.catalog.item(typ,ident)['display_name']
            recipes.append(dict(type=kind,id=row.id,name=service.catalog.lookup('equipment_recipe'if kind=='equipment'else'alchemy',row.id)['display_name'],
                level=row.talentLevel,cost=cost,catalyst=cost.get('12:0',0),
                note='装备结果由服务器从当前配方产出池随机决定。'if kind=='equipment'else'显式自动补材料：保留已有中间材料，仅展开不足部分；一次返回目标材料。'if kind=='alchemy_batch'else'材料转换按每个产出单位支付催化剂。'if row.alchemyCategory!=1 else''))
            if kind=='equipment':
                recipes[-1]['worker']=candidates[0]
    return dict(expected=crafting_fingerprint(equipment,characters,items),characters=workers,recipes=recipes,material_names=names,server_time=now,
        ancient_crystal=ancient_crystal_options(service,equipment,stock,{r['id']:r for r in recipes if r['type']=='equipment'}),
        recipe_types=['equipment','alchemy','alchemy_batch'],
        note='普通炼金与自动补材料是明确分开的模式。补材料按客户端AlchemyBatch合并各层材料与催化剂；固定计划逐次核对，拒绝后不会更换接口重试。')
