"""Current-table character/costume development plans with fixed hard budgets.

Sources: CharLevelUpgrade 0600B570/576/579, TalentUpgradeUI 0600AD7F/80,
SelectedCharAwakeImprintNodeInfo 0600B501/50B/50C/50D, eligibility 0601930E,
CostumePotential 0600AA07.
"""
from copy import deepcopy
import hashlib
import json
import math
from pathlib import Path
import re

import protos_pb2 as pb
from asset_plan_common import (budgets,costs,funded,payment,resources,check_payment,
    new_journal,load_journal,save,send,checked)

JOURNAL='growth-plan.private.json'
REJECTED_PROOF='growth-rejected-recovery.private.json'
ACTION_FIELDS={
    'level':{'character','target'},'class':{'character'},'talent':{'character','target'},
    'imprint':{'character','levels'},'awaken':{'character'},
    'costume':{'costume','target'},'burst':{'costume','target'},
    'nodes':{'character','costume','ids'},'connect':{'character','costume'},
    'node_lock':{'costume','node','locked'}}


def normalize_growth(value,integer):
    if not isinstance(value,dict) or set(value)!={'actions','expected','gold_budget','material_budget'}:raise ValueError('养成计划参数不完整。')
    if not isinstance(value['expected'],str) or not re.fullmatch('[0-9a-f]{64}',value['expected']):raise ValueError('请先同步角色养成状态。')
    if not isinstance(value['actions'],list) or not 1<=len(value['actions'])<=100:raise ValueError('每次养成计划选择1–100项目标。')
    actions=[]
    for action in value['actions']:
        if not isinstance(action,dict) or action.get('kind')not in ACTION_FIELDS or set(action)!=ACTION_FIELDS[action['kind']]|{'kind'}:raise ValueError('养成目标字段无效。')
        result={'kind':action['kind']}
        for key,v in action.items():
            if key=='kind':continue
            if key=='locked':
                if type(v)is not bool:raise ValueError('潜能锁定标志无效。')
                result[key]=v
            elif key=='levels':
                if not isinstance(v,list)or len(v)!=3:raise ValueError('刻印目标需对应三个槽位。')
                result[key]=[integer(n,0,100)for n in v]
            elif key=='ids':
                if not isinstance(v,list)or not 1<=len(v)<=100:raise ValueError('潜能节点选择无效。')
                result[key]=[integer(n,1,2**31-1)for n in v]
                if len(set(result[key]))!=len(v):raise ValueError('潜能节点不可重复。')
            else:result[key]=integer(v,0 if key=='target' else 1,100 if key=='target' else 2**63-1)
        actions.append(result)
    return dict(actions=actions,expected=value['expected'],gold_budget=integer(value['gold_budget'],0,2**53-1),material_budget=budgets(value['material_budget'],integer))


def read_growth(service):
    return {name:service.read(name)for name in ('CharInfo','CostumeInfo','CharAwakeInfo')}


def view(state,tables):
    chars={str(c.inven_index):dict(id=c.id,level=c.level,exp=c.exp,talent_level=c.talent_level,talent_exp=c.talent_exp,
        connected=c.connect_potential_costume)for c in state['CharInfo'].char_info}
    costumes={str(c.inven_index):dict(id=c.id,level=c.level,burst=c.burst_level,nodes=sorted(c.potential_id),locks=sorted(c.potential_lock_id))for c in state['CostumeInfo'].costume_info}
    awake={str(c.unique_char_id):dict(levels=[c.imprint_slot_1_level,c.imprint_slot_2_level,c.imprint_slot_3_level],awake=c.is_awake)for c in state['CharAwakeInfo'].char_awake_info}
    for c in state['CharInfo'].char_info:
        row=tables.rows('CharTable').get(c.id)
        if row and row.uniqueCharId in tables.rows('CharAwakeTable'):awake.setdefault(str(row.uniqueCharId),dict(levels=[0,0,0],awake=False))
    return dict(characters=chars,costumes=costumes,awakening=awake)


def growth_fingerprint(state,tables):
    return hashlib.sha256(json.dumps(view(state,tables),sort_keys=True,separators=(',',':')).encode()).hexdigest()


def _merge(left,right):
    for k,v in right.items():left[k]=left.get(k,0)+v


def _imprint_eligible(character,row,tables):
    # 0601930E: Growthgrade == Grade AND CharGrowthTable.MaxLevel <= Level.
    # Reaching an intermediate cap (20/40/...) does not unlock imprinting.
    growth=tables.rows('CharGrowthTable').get(row.charGrowthId)
    return bool(growth and row.growthgrade==row.grade and character['level']>=growth.maxLevel)


def _char(sim,ident,tables,original):
    c=sim['characters'].get(str(ident))
    record=next((c for c in original['CharInfo'].char_info if c.inven_index==ident),None)
    row=tables.rows('CharTable').get(c['id'])if c else None
    if not c or row is None or record.expiry_time>0 or row.type or row.usePackTemporary:raise ValueError('请选择常驻、真实持有的可养成角色。')
    return c,row


def _costume(sim,ident,tables):
    c=sim['costumes'].get(str(ident));row=tables.rows('CostumeTable').get(c['id'])if c else None
    if c is None or row is None:raise ValueError('所选服装不在当前库存或设计表。')
    return c,row


def _xp(tables,items,need,now,remaining_budget):
    allowed={r.id:r.magicValue for r in tables.rows('ResourceTable').values()if r.type==1 and r.magicValue>0}
    stock={}
    for item in items.item_info:
        if item.type==8 and item.item_id in allowed and not item.keep_flag and item.item_count>0 and (item.expiry_time<=0 or item.expiry_time>now):stock[item.item_id]=stock.get(item.item_id,0)+item.item_count
    for ident in stock:stock[ident]=min(stock[ident],remaining_budget.get(f'8:{ident}',0))
    chosen={};left=need
    for ident,xp in sorted(allowed.items(),key=lambda pair:-pair[1]):
        take=min(stock.get(ident,0),left//xp)
        if take:chosen[ident]=take;left-=take*xp
    if left:
        candidates=[(xp,ident)for ident,xp in allowed.items()if stock.get(ident,0)>chosen.get(ident,0)]
        if candidates:
            xp,ident=min(candidates);chosen[ident]=chosen.get(ident,0)+1;left-=xp
    if left>0:raise ValueError('所选史莱姆库存或材料预算不足以达到角色目标等级。')
    return {f'8:{ident}':count for ident,count in chosen.items()},sum(allowed[i]*n for i,n in chosen.items())


def compile_growth(state,tables,params,items,now):
    """Pure preflight/simulation; no guessed costs, no mutation calls."""
    sim=view(state,tables);steps=[];spent={};stock=deepcopy(items)
    def append(route,request,cost,after,label,server_exp=None):
        if not funded(cost,params,spent):raise ValueError('完整养成计划超出所设金币或材料预算。')
        before=deepcopy(sim)
        after()
        steps.append(dict(route=route,request=request,cost=cost,before=before,after=deepcopy(sim),label=label,server_exp=server_exp))
        _merge(spent,cost)
        # Simulation only; payment will select actual fresh stacks at execution.
        for key,n in cost.items():
            if key=='4:0':continue
            kind,ident=map(int,key.split(':'));left=n
            for stack in stock.item_info:
                if (stack.type,stack.item_id)==(kind,ident)and not stack.keep_flag and (stack.expiry_time<=0 or stack.expiry_time>now):
                    take=min(left,stack.item_count);stack.item_count-=take;left-=take
            if left:raise ValueError('当前未保护、未过期的材料不足完整养成计划。')
    for action in params['actions']:
        kind=action['kind']
        if 'character'in action:c,row=_char(sim,action['character'],tables,state)
        if 'costume'in action:costume,cr=_costume(sim,action['costume'],tables)
        if kind in ('level','class'):
            target=action.get('target',c['level'])
            if target<c['level']or not 1<=target<=100:raise ValueError('目标等级不能低于当前等级。')
            first=True
            while c['level']<target or kind=='class'and first:
                first=False;row=tables.get('CharTable',c['id']);growth=tables.get('CharGrowthTable',row.charGrowthId)
                if c['level']==growth.maxLevel:
                    if not row.nextCharId:raise ValueError('目标超过该角色当前客户端支持的最高等级。')
                    cost=costs(growth,'classupItem');next_id=row.nextCharId
                    append('CharClassUp',dict(inven_index=action['character']),cost,lambda:c.update(id=next_id), '角色突破')
                    if kind=='class':break
                    continue
                if kind=='class':raise ValueError('角色必须先达到当前等级上限再突破。')
                end=min(target,growth.maxLevel)
                need=sum(tables.get('CharLevelTable',(growth.charLevelGroupId,level)).levelupExp for level in range(c['level'],end))-c['exp']
                if need<=0:raise ValueError('角色经验配置无法核对。')
                remaining={k:max(0,n-spent.get(k,0))for k,n in params['material_budget'].items()}
                cost,add_xp=_xp(tables,stock,need,now,remaining)
                new_exp=c['exp']+add_xp;new_level=c['level']
                while new_level<growth.maxLevel:
                    required=tables.get('CharLevelTable',(growth.charLevelGroupId,new_level)).levelupExp
                    if new_exp<required:break
                    new_exp-=required;new_level+=1
                append('CharLevelUp',dict(inven_index=action['character']),cost,lambda:c.update(level=new_level,exp=0 if new_level==growth.maxLevel else new_exp),'角色升级',str(action['character']))
        elif kind=='talent':
            talent=tables.get('TalentTable',row.talentId)
            if not c['talent_level']<=action['target']<=talent.maxLevel:raise ValueError('天赋目标等级不在当前范围。')
            while c['talent_level']<action['target']:
                growth=tables.get('TalentGrowthTable',(talent.growthGroupId,c['talent_level']))
                threshold=sum(g.needExp for g in tables.rows('TalentGrowthTable').values()if g.groupId==talent.growthGroupId and g.id<=c['talent_level'])
                if c['talent_exp']<threshold:raise ValueError('天赋经验尚未达到下一阶；不会用支付材料替代经验条件。')
                append('TalentSkillUpgrade',dict(inven_index=action['character']),costs(growth,'growthItem'),lambda:c.update(talent_level=c['talent_level']+1),'天赋升级')
        elif kind in ('costume','burst'):
            field='level'if kind=='costume'else'burst'
            maximum=cr.maxLevel if kind=='costume'else max((r.id for r in tables.rows('CostumeBurstTable').values()if r.groupId==cr.id),default=0)
            if not costume[field]<=action['target']<=maximum:raise ValueError('服装目标强化／升华等级不在当前范围。')
            while costume[field]<action['target']:
                if kind=='costume':
                    growth=tables.get('CostumeGrowthTable',(cr.growthGroupId,costume[field]+1));cost=costs(growth,'growthItem')
                    route='CostumeUpgrade';request=dict(inven_index=action['costume'])
                else:
                    growth=tables.get('CostumeBurstTable',(cr.id,costume[field]+1));cost=costs(growth,'item')
                    route='CostumeBurst';request=dict(costume_id=cr.id)
                append(route,request,cost,lambda:costume.update({field:costume[field]+1}),'服装强化'if kind=='costume'else'服装升华')
        elif kind in ('imprint','awaken'):
            ar=tables.rows('CharAwakeTable').get(row.uniqueCharId)
            if ar is None or ar.active!=1:raise ValueError('当前角色尚未开放刻印／觉醒。')
            awake=sim['awakening'][str(row.uniqueCharId)]
            if not _imprint_eligible(c,row,tables):raise ValueError('角色必须完成全部突破并达到最终等级上限，才能刻印／觉醒。')
            if kind=='imprint':
                targets=action['levels'];cost={};request=[]
                if awake['awake']and targets!=awake['levels']:raise ValueError('已觉醒角色不可更改刻印等级。')
                for slot,target in enumerate(targets):
                    imprint=tables.get('CharImprintTable',getattr(ar,f'imprintSlot{slot+1}'))
                    if not awake['levels'][slot]<=target<=len(imprint.growthId):raise ValueError('刻印目标等级不在当前槽位范围。')
                    for level in range(awake['levels'][slot],target):_merge(cost,costs(tables.get('CharAwakeGrowthTable',imprint.growthId[level]),'growthItem'))
                    if target>awake['levels'][slot]:request.append(dict(slot=slot+1,target_level=target))
                if request:append('CharImprintLevelUp',dict(char_inven_index=action['character'],level_up_info=request),cost,lambda:awake.update(levels=list(targets)),'角色刻印')
            elif not awake['awake']:
                if any(awake['levels'][slot]!=len(tables.get('CharImprintTable',getattr(ar,f'imprintSlot{slot+1}')).growthId)for slot in range(3)):raise ValueError('三个刻印槽必须全部满级才能觉醒。')
                # 0600B50C submits the FIRST growth row as payment; other rows
                # contribute awakened stats and are not additional charges.
                if not ar.growthId:raise ValueError('觉醒费用配置为空。')
                cost=costs(tables.get('CharAwakeGrowthTable',ar.growthId[0]),'growthItem')
                append('CharAwakeActive',dict(char_inven_index=action['character']),cost,lambda:awake.update(awake=True),'角色觉醒')
        elif kind in ('nodes','connect'):
            if cr.useUniqueCharId!=row.uniqueCharId:raise ValueError('所选服装不属于目标角色。')
            if kind=='connect':
                if c['connected']!=cr.id:append('CostumePotentialConnect',dict(costume_potential_connect_info=[dict(inven_index=action['character'],costume_id=cr.id)]),{},lambda:c.update(connected=cr.id),'连接服装潜能')
            else:
                active=set(costume['nodes']);cost={};selected=[];pending=list(action['ids'])
                while pending:
                    found=False
                    for ident in list(pending):
                        node=tables.rows('CostumeNodeTable').get((cr.id,ident))
                        if node is None:raise ValueError('潜能节点不属于当前服装。')
                        if ident in active:pending.remove(ident);found=True;continue
                        if node.conditionGrade>row.growthgrade:raise ValueError('角色突破阶级不足以开启所选潜能。')
                        if set(node.conditionNodeId)-active:continue
                        selected.append(ident);active.add(ident);pending.remove(ident);found=True;_merge(cost,costs(node,'activeItem'))
                    if not found:raise ValueError('潜能前置节点未满足，或目标包含循环前置。')
                if selected:append('CostumeNodeActivation',dict(char_inven_index=action['character'],costume_inven_index=action['costume'],id=selected),cost,lambda:costume.update(nodes=sorted(active)),'激活服装潜能')
        elif kind=='node_lock':
            node=tables.rows('CostumeNodeTable').get((cr.id,action['node']))
            if node is None or action['node']not in costume['nodes']or node.nodeType in (1,2):raise ValueError('只能切换已激活技能潜能的锁定。')
            locks=set(costume['locks']);(locks.add if action['locked']else locks.discard)(action['node'])
            if sorted(locks)!=costume['locks']:append('CostumeSkillPotentialLock',dict(costume_inven_index=action['costume'],id=action['node'],is_lock=int(action['locked'])),{},lambda:costume.update(locks=sorted(locks)),'切换技能潜能')
    return dict(steps=steps,cost=spent,final=sim)


def _verify(service,record,response=None):
    state=read_growth(service);actual=view(state,service.tables);expected=deepcopy(record['after'])
    if record.get('server_exp') and response is not None and response.HasField('char_info'):
        char=response.char_info;key=record['server_exp']
        checked(str(char.inven_index)==key and char.level==expected['characters'][key]['level']and char.id==expected['characters'][key]['id'],'Growth level receipt target')
        expected['characters'][key]['exp']=char.exp
    checked(actual==expected,'Growth plan exact selected and unselected states')
    if response is not None and 'char_info'in response.DESCRIPTOR.fields_by_name and not response.DESCRIPTOR.fields_by_name['char_info'].is_repeated and response.HasField('char_info'):
        receipt=response.char_info;observed=next((c for c in state['CharInfo'].char_info if c.inven_index==receipt.inven_index),None)
        checked(observed is not None and (observed.id,observed.level,observed.exp,observed.talent_level)==(receipt.id,receipt.level,receipt.exp,receipt.talent_level),'Growth receipt matches current character')
    if response is not None and record['route']=='CostumeBurst':
        changed=[k for k in actual['costumes']if actual['costumes'][k]!=record['before']['costumes'][k]]
        checked(len(changed)==1 and response.level==actual['costumes'][changed[0]]['burst'],'Costume burst exact receipt')
    check_payment(service,record)
    return dict(label=record['label'],state=actual)


def run_growth(service,params):
    initial=read_growth(service)
    if growth_fingerprint(initial,service.tables)!=params['expected']:raise ValueError('角色／服装养成状态已变化，请重新同步并预览。')
    now=service.read('ServerNowTime').server_time
    if now<=0:raise ValueError('服务器时间未确认。')
    plan=compile_growth(initial,service.tables,params,service.read('ItemInfo'),now)
    if not plan['steps']:return dict(skipped=True,reason='所有所选养成目标已经满足。')
    payment(resources(service,plan['cost'],'growth_full_precheck'),plan['cost'])
    journal=new_journal(service,'growth_plan',params,JOURNAL)
    for index,step in enumerate(plan['steps']):
        if service.stopped():
            journal['status']='stopped';save(service,journal,JOURNAL)
            return dict(stopped=True,completed=index,total=len(plan['steps']),spent=journal['spent'])
        cost=step['cost']
        if not funded(cost,params,journal['spent']):raise ValueError('剩余养成预算不足下一步，停止操作。')
        state=resources(service,cost,'growth_precheck');fresh=read_growth(service)
        if view(fresh,service.tables)!=step['before']:raise ValueError('后续养成状态发生变化，停止操作；请重新预览剩余目标。')
        request=deepcopy(step['request']);selection=payment(state,cost)
        field={'CharLevelUp':'holy_water_info','CharClassUp':'item_material_info','CostumeBurst':'use_item_info'}.get(step['route'],'item_info')
        if cost:request[field]=selection
        record={k:deepcopy(v)for k,v in step.items()if k!='request'};record['balances']=state['balances']
        record['request_hex']=getattr(pb,step['route']+'Request')(**request).SerializeToString(deterministic=True).hex()
        record['full_before']=_complete_growth(fresh,state['items'])
        service.progress(index,len(plan['steps']),step['label'],'running')
        send(service,journal,JOURNAL,record,request,_verify)
    journal['status']='completed';save(service,journal,JOURNAL)
    return service.verified('growth_plan',dict(completed=len(plan['steps']),spent=journal['spent'],validation='所选养成目标已逐项核对完成。'),['all_targets_verified','fixed_gold_and_material_budgets'])


def _complete_growth(state,items):
    """All original asset fields, including unrelated held characters/costumes."""
    collections={name:list(state[name].__getattribute__(field))for name,field in
        (('CharInfo','char_info'),('CostumeInfo','costume_info'),('CharAwakeInfo','char_awake_info'))}
    collections['ItemInfo']=list(items.item_info)
    return {name:hashlib.sha256(json.dumps(sorted(v.SerializeToString(deterministic=True).hex()for v in values),
        separators=(',',':')).encode()).hexdigest()for name,values in collections.items()}


def _rejected_growth_source(service,journal,path,record,rows):
    """Bind the historical imprint request, including its old slot defect.

    This is evidence validation only: an ineligible historical request must
    remain recoverable after adding stricter preflight. It never authorizes it.
    """
    from assistant_refinement import _source_read,_evidence_file
    directory=path.parent
    reads={'/LoginUser','/ServerNowTime','/ItemInfo','/CharInfo','/CostumeInfo','/CharAwakeInfo'}
    checked(journal.get('operation')=='growth_plan'and record.get('route')=='CharImprintLevelUp'and
        record.get('status')=='sending'and 'response'not in record and isinstance(rows,list)and
        all(isinstance(r,dict)for r in rows),'Growth original rejected imprint identity')
    # Historical journals did not freeze the full plan or typed request. Limit
    # that fallback to one unambiguous imprint target and exactly one send.
    actions=journal.get('parameters',{}).get('actions',[])
    writes=[(i,r)for i,r in enumerate(rows)if r.get('path')not in reads]
    checked(len(journal['actions'])==len(actions)==len(writes)==1 and actions[0].get('kind')=='imprint'and
        writes[0][1].get('path')=='/CharImprintLevelUp','Growth unique original rejected atom')
    index,entry=writes[0];t=entry.get('transport',{})
    checked(isinstance(t,dict)and entry.get('status')=='returned'and entry.get('decoded')is False and
        t.get('path')==entry['path']and t.get('http_status')==200 and type(t.get('error_type'))is int and
        t['error_type']!=0 and type(t.get('request_seq'))is int and t['request_seq']>0,
        'Growth explicit nonzero business rejection')
    prefix=entry.get('prefix')
    checked(not _evidence_file(directory,prefix,'CharImprintLevelUp','.response.private.pb').exists(),
        'Growth rejection has no successful response')
    raw=_evidence_file(directory,prefix,'CharImprintLevelUp','.request.private.pb').read_bytes()
    request=pb.CharImprintLevelUpRequest.FromString(raw)
    checked(request.seq==t['request_seq'],'Growth original rejected sequence')
    baselines={name:_source_read(directory,rows,index,name)[1]for name in
        ('CharInfo','CostumeInfo','CharAwakeInfo','ItemInfo','ServerNowTime')}
    state={name:baselines[name]for name in ('CharInfo','CostumeInfo','CharAwakeInfo')}
    before=view(state,service.tables);action=actions[0]
    checked(before==record.get('before')and growth_fingerprint(state,service.tables)==journal['parameters'].get('expected'),
        'Growth original full simulated state')
    character,row=_char(before,action.get('character'),service.tables,state)
    awake=before['awakening'].get(str(row.uniqueCharId));ar=service.tables.get('CharAwakeTable',row.uniqueCharId)
    targets=action.get('levels');cost={};slots=[]
    checked(isinstance(targets,list)and len(targets)==3 and awake is not None and not awake['awake'],
        'Growth original three-slot imprint target')
    for slot,target in enumerate(targets):
        imprint=service.tables.get('CharImprintTable',getattr(ar,f'imprintSlot{slot+1}'))
        checked(type(target)is int and awake['levels'][slot]<=target<=len(imprint.growthId),
            'Growth original imprint level bounds')
        for level in range(awake['levels'][slot],target):
            _merge(cost,costs(service.tables.get('CharAwakeGrowthTable',imprint.growthId[level]),'growthItem'))
        if target>awake['levels'][slot]:slots.append((slot,target))
    expected_after=deepcopy(before);expected_after['awakening'][str(row.uniqueCharId)]['levels']=list(targets)
    checked(bool(slots)and cost==record.get('cost')and expected_after==record.get('after')and
        request.char_inven_index==action.get('character'),'Growth original target and configured total fee')
    clock=baselines['ServerNowTime'].server_time;balances=record.get('balances')
    checked(clock>0 and isinstance(balances,dict)and set(balances)==set(cost)and
        all(type(n)is int and n>=cost[k]for k,n in balances.items()),'Growth original frozen balances')
    # Bind the wallet to the actual successful managed login immediately before
    # the atom. Its relative prefix is deliberately different from normal reads.
    wallets=[(i,r)for i,r in enumerate(rows[:index])if r.get('path')=='/LoginUser']
    checked(bool(wallets),'Growth original authoritative wallet baseline')
    wallet_index,wallet_entry=wallets[-1];wt=wallet_entry.get('transport',{})
    wallet_prefix=wallet_entry.get('prefix','')
    checked(re.fullmatch(r'wallet-refresh-[0-9]{4}/login',wallet_prefix)is not None and
        wallet_entry.get('status')=='returned'and wallet_entry.get('decoded')is True and
        isinstance(wt,dict)and wt.get('http_status')==200 and type(wt.get('error_type'))is int and wt['error_type']==0,
        'Growth trusted original wallet refresh')
    wallet_path=(directory/(wallet_prefix+'.response.private.pb')).resolve()
    checked(wallet_path.is_relative_to(directory.resolve()),'Growth wallet evidence boundary')
    login=pb.LoginUserResponse.FromString(wallet_path.read_bytes())
    checked(login.HasField('user_info')and all(r.get('path')in reads for r in rows[wallet_index+1:index])and
        all(r.get('path')in reads for r in rows[index+1:]),'Growth unchanged original send interval')
    wallet={'4:0':int(login.user_info.gold),'12:0':int(login.user_info.catalyst)}
    original_resources=dict(items=baselines['ItemInfo'],now=clock,balances=wallet)
    from asset_plan_common import total
    checked(all(n==(wallet[k]if k in wallet else total(baselines['ItemInfo'],k))for k,n in balances.items()),
        'Growth original item and wallet balances')
    selection=payment(original_resources,cost)
    expected=pb.CharImprintLevelUpRequest(char_inven_index=action['character'],
        level_up_info=[dict(slot=slot+1,target_level=target)for slot,target in slots],item_info=selection)
    actual=pb.CharImprintLevelUpRequest();actual.CopyFrom(request);actual.ClearField('seq')
    historical=False
    if not record.get('request_hex')and actual!=expected:
        historical=True
        expected=pb.CharImprintLevelUpRequest(char_inven_index=action['character'],
            level_up_info=[dict(slot=slot,target_level=target)for slot,target in slots],item_info=selection)
    checked(actual==expected and(not record.get('request_hex')or
        record['request_hex']==actual.SerializeToString(deterministic=True).hex()),'Growth exact original typed payment and slot mapping')
    full=_complete_growth(state,baselines['ItemInfo'])
    checked(not record.get('full_before')or record['full_before']==full,'Growth frozen complete asset baseline')
    return dict(schema=1,status='rejected_no_effect',http_status=200,error_type=t['error_type'],
        request_prefix=prefix,request_seq=request.seq,request_sha256=hashlib.sha256(raw).hexdigest(),
        historical_zero_based_slot_request=historical,full_before=full,wallet_before=wallet,
        source_evidence=str(directory),cost=cost)


def _reconcile_rejected_growth(service,journal,path,record,rows):
    proof=_rejected_growth_source(service,journal,path,record,rows)
    observed=resources(service,{'4:0','12:0'},'growth_rejected_postcheck');state=read_growth(service)
    full=_complete_growth(state,observed['items'])
    checked(full==proof['full_before']and observed['balances']==proof['wallet_before'],
        'Growth rejected zero change of complete character costume awakening item state and wallet')
    proof.update(account=journal['account'],data_version=journal['data_version'],
        full_after=full,wallet_after=observed['balances'])
    # Preserve the original rejected journal/ledger byte for byte. Only the new
    # read-only recovery directory receives the separate completion proof.
    checked(Path(service.api.client.directory).resolve()!=path.parent.resolve(),
        'Growth rejected recovery uses independent evidence directory')
    save(service,proof,REJECTED_PROOF)
    return service.verified('growth_plan_recovery',dict(resolved=True,status='rejected_no_effect',
        error_type=proof['error_type'],mutation_requests_sent=0,remaining_not_resumed=True,
        validation=f"服务器明确拒绝原刻印请求（业务码 {proof['error_type']}）；完整角色、服装、刻印、道具库存及金币／催化剂均未改变。原操作已结束，没有重发或继续养成。"),
        ['unique_original_nonzero_rejected_typed_atom','complete_growth_item_state_unchanged',
         'zero_gold_and_catalyst_cost','original_evidence_preserved','no_mutation_resend'])


def reconcile_growth(service,case):
    journal,path=load_journal(service,case,JOURNAL)
    if not journal['actions']:return dict(resolved=True,completed=0,mutation_requests_sent=0)
    record=journal['actions'][-1];cls=getattr(pb,record['route']+'Response')
    ledger=path.parent/'ledger.private.json'
    if record.get('status')=='sending'and 'response'not in record and ledger.is_file():
        rows=json.loads(ledger.read_text('utf-8'))
        if any(isinstance(r,dict)and r.get('path')=='/'+record['route']and
               isinstance(r.get('transport'),dict)and type(r['transport'].get('error_type'))is int and
               r['transport']['error_type']!=0 for r in rows):
            return _reconcile_rejected_growth(service,journal,path,record,rows)
    response=cls.FromString(bytes.fromhex(record['response']))if 'response'in record else None
    result=_verify(service,record,response);record['status']='verified';save(service,journal,JOURNAL,path)
    return dict(resolved=True,result=result,mutation_requests_sent=0,validation='已核对原养成动作，没有重发；剩余目标请重新预览。')


def growth_options(service,state=None):
    state=state or read_growth(service);tables=service.tables;current=view(state,tables)
    characters=[]
    for ch in state['CharInfo'].char_info:
        row=tables.rows('CharTable').get(ch.id)
        if row is None or row.type or row.usePackTemporary or ch.expiry_time>0:continue
        growth=tables.rows('CharGrowthTable').get(row.charGrowthId);talent=tables.rows('TalentTable').get(row.talentId)
        awake=tables.rows('CharAwakeTable').get(row.uniqueCharId)
        imprint_eligible=bool(awake and awake.active and _imprint_eligible(current['characters'][str(ch.inven_index)],row,tables))
        characters.append(dict(index=str(ch.inven_index),id=ch.id,name=service.catalog.lookup('character',ch.id)['display_name'],
            level=ch.level,max_level=growth.maxLevel if growth else ch.level,can_class=bool(row.nextCharId),
            talent_level=ch.talent_level,talent_max=talent.maxLevel if talent else ch.talent_level,
            unique=row.uniqueCharId,awakening=current['awakening'].get(str(row.uniqueCharId)),
            can_imprint=imprint_eligible,imprint_reason=''if imprint_eligible else '需要完成全部突破并达到最终等级上限。',
            imprint_max=[len(tables.get('CharImprintTable',getattr(awake,f'imprintSlot{i}')).growthId)for i in (1,2,3)]if awake and awake.active else [],
            connected=ch.connect_potential_costume))
    costumes=[]
    for costume in state['CostumeInfo'].costume_info:
        row=tables.rows('CostumeTable').get(costume.id)
        if row is None:continue
        costumes.append(dict(index=str(costume.inven_index),id=costume.id,name=service.catalog.lookup('costume',costume.id)['display_name'],
            unique=row.useUniqueCharId,level=costume.level,max_level=row.maxLevel,burst=costume.burst_level,
            burst_max=max((r.id for r in tables.rows('CostumeBurstTable').values()if r.groupId==costume.id),default=0),
            nodes=[dict(id=n.id,active=n.id in costume.potential_id,locked=n.id in costume.potential_lock_id,kind=n.nodeType,
                previous=list(n.conditionNodeId),grade=n.conditionGrade,cost=costs(n,'activeItem'))for n in tables.rows('CostumeNodeTable').values()if n.groupId==costume.id]))
    return dict(expected=growth_fingerprint(state,tables),characters=characters,costumes=costumes,
        actions=list(ACTION_FIELDS),note='以当前角色突破、天赋经验、刻印前置和真实材料为准。金币与每种材料预算均为硬上限。')
