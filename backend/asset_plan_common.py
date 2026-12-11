"""Shared exact-budget asset plans; durable atomic sends and read-only recovery."""
from copy import deepcopy
import json
import os
from pathlib import Path
import re

import protos_pb2 as pb
from durable_file import replace_file
from game_workflows import WorkflowFailure


def identity(service, journal=None, case=None):
    context=getattr(service.api.client,'state_context',{})
    if (not isinstance(context,dict) or any(not context.get(k) for k in ('account','data_version')) or
            journal is not None and any(journal.get(k)!=context[k] or (case or {}).get(k)!=context[k] for k in ('account','data_version'))):
        raise ValueError('原资产操作的账号或数据版本未确认，保留原记录。')
    return {k:context[k] for k in ('account','data_version')}


def save(service,journal,filename,path=None):
    root=getattr(service.api.client,'directory',None)
    if path is None and not isinstance(root,(str,Path)):raise ValueError('缺少持久证据目录，未发送资产变更。')
    destination=Path(path) if path is not None else Path(root)/filename
    destination.parent.mkdir(parents=True,exist_ok=True)
    temporary=destination.with_suffix('.tmp')
    with temporary.open('w',encoding='utf8') as handle:
        json.dump(journal,handle,ensure_ascii=False,indent=2);handle.flush();os.fsync(handle.fileno())
    replace_file(temporary,destination)


def new_journal(service,operation,params,filename):
    result=dict(schema=1,operation=operation,**identity(service),parameters=deepcopy(params),actions=[],spent={},status='precheck')
    save(service,result,filename)
    return result


def load_journal(service,case,filename):
    path=Path(case.get('evidence',''))/filename
    if not path.is_file():raise ValueError('缺少原资产操作检查点，保留原记录。')
    journal=json.loads(path.read_text('utf8'));identity(service,journal,case)
    if journal.get('schema')!=1 or journal.get('parameters')!=case.get('parameters') or not isinstance(journal.get('actions'),list):
        raise ValueError('原资产操作参数或检查点不完整，保留原记录。')
    return journal,path


def checked(value,phase):
    if not value:raise WorkflowFailure(phase,reconciliation_required=True)


def costs(row,prefix,multiplier=1):
    kinds,ids,amounts=(list(getattr(row,prefix+s)) for s in ('Type','Id','Count'))
    if not len(kinds)==len(ids)==len(amounts):raise ValueError('设计费用数组不完整。')
    result={}
    for kind,ident,amount in zip(kinds,ids,amounts):
        if amount<0 or amount and (kind not in (4,5,8,12,14,19) or ident<0 or kind in (4,12)and ident!=0):raise ValueError('当前费用类型无法准确支付。')
        if amount:
            key=f'{kind}:{ident}';result[key]=result.get(key,0)+amount*multiplier
    return result


def budgets(value,integer):
    if not isinstance(value,dict) or len(value)>100:raise ValueError('材料预算无效。')
    result={}
    for key,amount in value.items():
        if not isinstance(key,str) or not re.fullmatch(r'(5|8|12|14|19):[0-9]+',key)or key.startswith('12:')and key!='12:0':raise ValueError('材料预算类型无效。')
        result[key]=integer(amount,0,2**53-1)
    return result


def funded(cost,params,spent):
    return all(n+spent.get(k,0)<=(params['gold_budget'] if k=='4:0' else params['material_budget'].get(k,0)) for k,n in cost.items())


def total(items,key):
    kind,ident=map(int,key.split(':'))
    return sum(i.item_count for i in items.item_info if (i.type,i.item_id)==(kind,ident))


def resources(service,keys,phase):
    keys=set(keys)
    wallet=None
    if keys.intersection(('4:0','12:0')):
        refresh=getattr(service.api.client,'managed_refresh_wallet',None)
        if not callable(refresh):raise ValueError('缺少真实金币核对入口。')
        wallet=refresh(phase)
    now=service.read('ServerNowTime').server_time
    if now<=0:raise ValueError('服务器时间未确认。')
    items=service.read('ItemInfo')
    return dict(items=items,now=now,balances={k:int(getattr(wallet,'gold'if k=='4:0'else'catalyst'))if k in ('4:0','12:0')else total(items,k) for k in keys},
        equip_slot=int(wallet.equip_slot)if wallet is not None else None)


def payment(state,cost):
    result=[]
    for key,amount in cost.items():
        kind,ident=map(int,key.split(':'))
        if kind in (4,12):
            if state['balances'].get(key,0)<amount:raise ValueError('当前金币不足。'if kind==4 else'当前催化剂不足。')
            result.append(pb.ItemDBInfo(type=kind,item_id=ident,item_count=amount));continue
        left=amount
        for stack in sorted(state['items'].item_info,key=lambda i:(i.expiry_time if i.expiry_time>0 else 2**63-1,i.item_unique_id)):
            if (stack.type,stack.item_id)!=(kind,ident) or stack.keep_flag or stack.item_count<=0 or 0<stack.expiry_time<=state['now']:continue
            count=min(left,stack.item_count)
            result.append(pb.ItemDBInfo(type=kind,item_id=ident,item_unique_id=stack.item_unique_id,item_count=count));left-=count
            if not left:break
        if left:raise ValueError('未保护、未过期的所选材料不足。')
    return result


def check_payment(service,record,rewards=None):
    rewards=rewards or {}
    state=resources(service,record['balances'],'asset_plan_postcheck')
    checked(all(state['balances'][k]==n-record.get('cost',{}).get(k,0)+rewards.get(k,0) for k,n in record['balances'].items()),'Asset plan exact payment and rewards')
    return state


def send(service,journal,filename,record,params,verify):
    record.update(status='sending');journal['actions'].append(record);save(service,journal,filename)
    response=service.mutation(record['route'],**params)
    record.update(status='received',response=response.SerializeToString().hex());save(service,journal,filename)
    result=verify(service,record,response)
    record.update(status='verified',result=result)
    for key,amount in record.get('cost',{}).items():journal['spent'][key]=journal['spent'].get(key,0)+amount
    save(service,journal,filename)
    service.verified(record['route'],{},['exact_asset_postconditions','exact_payment','single_send'])
    return result
