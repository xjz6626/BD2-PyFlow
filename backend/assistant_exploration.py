"""Current-board exploration through authored maps and real objective events.

Every network mutation is single-send, journaled before sending, and checked
against current server state. A source scene object / full dialogue / real
battle is required before reporting its event. QuestClear never uses quickplay.
"""
import base64
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import re

import protos_pb2 as pb
from asset_plan_common import identity,save,checked
from exploration_rules import World,UnsupportedExploration,ready,point,quest_pack_id
from game_workflows import WorkflowFailure
from mission_rules import mission_index
from routine_design import SceneCatalog

JOURNAL='exploration-action.private.json'
READS=frozenset(('MissionInfo','TodayQuestInfo','PackInfo','ServerNowTime','PackPreviewInfo','DeckInfo',
    'FieldObjectInfo','FieldTrapInfo','PackInGameInfo','MonsterInfo','HuntingGroundInfo','WaypointInfo','FieldDeckInfo','ChargeCostInfo','LoginUser','BattleVerifyState'))
BATTLE_READS=READS|frozenset(('BattleVerifyState','CharInfo','CostumeInfo','EquipInfo','CharAwakeInfo','DeckCostumeSettingInfo','SupporterBattleInfo'))
BATTLE_WRITES=frozenset(('BattleEnter','BattleStart','BattleEnd','BattleExit'))
OPERATIONS=frozenset(('daily_explore','exploration_quest'))


def _enc(value):return base64.b64encode(value.SerializeToString(deterministic=True)).decode('ascii')
def _dec(value,name):return getattr(pb,name).FromString(base64.b64decode(value,validate=True))


def _pending(service,info):
    index=mission_index(service.tables);result=[]
    for m in info.mission_info:
        row=index.get((m.group_type,m.group_id,m.id))
        if (m.group_type in(0,1)and row is not None and row.conditionType==1 and row.conditionSubType==0
            and not row.unlockPackId and not row.unlockQuestId and not m.is_complete and m.value<row.conditionValue):
            result.append(dict(group_type=m.group_type,group_id=m.group_id,id=m.id,value=m.value,target=row.conditionValue))
    return result


def _period(info):return [info.daily_mission_reset_time,info.weekly_mission_reset_time]


def _mission(service,journal):
    info=service.read('MissionInfo')
    checked(_period(info)==journal['period'],'Exploration same daily weekly period')
    return info


def _current(quests,ident):
    found=[q for q in quests.quest_info if q.id==ident]
    if len(found)>1:raise ValueError('当前服务器返回重复探索阶段。')
    return found[0]if found else None


def _position(value):
    try:result=json.loads(value)
    except(ValueError,TypeError)as exc:raise UnsupportedExploration('当前卡带缺少可恢复的真实地图位置。')from exc
    if not isinstance(result,dict)or type(result.get('MapId'))is not int:raise UnsupportedExploration('当前地图位置结构发生变化。')
    point(result.get('PlayerPosition'));return result


def _near(a,b):
    a=point(a);b=point(b)
    return all(abs(a[k]-b[k])<.002 for k in('x','y','z'))


def _board_before(a,b):
    """TodayEndTime is remaining seconds (06007C79), not an epoch id."""
    if not 0<b.today_end_time<=a.today_end_time:return False
    a=deepcopy(a);b=deepcopy(b);a.ClearField('today_end_time');b.ClearField('today_end_time')
    return a==b


def _normalize_hunting_authorization(value):
    required={'stage_id','allowed_monster_ids','max_battles','free_rice_cap'}
    if(not isinstance(value,dict)or not required<=set(value)<=required|{'stacked_rice_cap'}
        or any(type(value.get(k))is not int for k in('stage_id','max_battles','free_rice_cap'))
        or value['stage_id']<=0 or value['free_rice_cap']<0):
        raise ValueError('猎场有限授权的难度、场次或免费米饭上限无效。')
    if type(value.get('stacked_rice_cap',0))is not int or not 0<=value.get('stacked_rice_cap',0)<=100000:
        raise ValueError('持久米饭预算必须是明确的非负整数。')
    allowed=value['allowed_monster_ids']
    if(not isinstance(allowed,list)or not allowed or any(type(i)is not int or i<=0 for i in allowed)
        or allowed!=sorted(set(allowed))or not 1<=value['max_battles']<=len(allowed)):
        raise ValueError('猎场有限授权必须明确不重复的怪物和有限场次。')
    return deepcopy(value)


def normalize_quest(params,integer):
    if not isinstance(params,dict)or set(params)not in({'quest_id','pack_id','expected'},{'quest_id','pack_id','expected','hunting_limit'}):
        raise ValueError('请明确选择本次公告板的一条探索任务。')
    if not isinstance(params['expected'],str)or not re.fullmatch('[0-9a-f]{64}',params['expected']):
        raise ValueError('探索快照无效，请先同步当前公告板。')
    result=dict(quest_id=integer(params['quest_id']),pack_id=integer(params['pack_id']),expected=params['expected'])
    if 'hunting_limit'in params:result['hunting_limit']=_normalize_hunting_authorization(params['hunting_limit'])
    return result


def _chain(table,root):
    result=[];row=table.get(root)
    for _ in range(32):
        if row is None or row.type!=2 or row.id in result or result and row.packId!=table[root].packId:
            raise UnsupportedExploration('探索根任务的完整阶段链缺失、循环或跨越卡带。')
        result.append(row.id)
        if not row.nextQuestId:return result
        row=table.get(row.nextQuestId)
    raise UnsupportedExploration('探索阶段链超过当前客户端的合理范围。')


def _root(table,quest_id):
    current=quest_id;seen=set()
    for _ in range(32):
        if current in seen:raise UnsupportedExploration('探索阶段反向链出现循环。')
        seen.add(current);parents=[r.id for r in table.values()if r.type==2 and r.nextQuestId==current]
        if not parents:return current
        if len(parents)!=1:raise UnsupportedExploration('探索阶段存在多个根任务，无法明确选择。')
        current=parents[0]
    raise UnsupportedExploration('探索根任务超过合理范围。')


def _fingerprint(service,quests,pack,missions,root):
    board=deepcopy(quests);board.ClearField('today_end_time')
    value=dict(**identity(service),board=_enc(board),pack=_enc(pack),period=_period(missions),quest_id=root)
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':')).encode()).hexdigest()


def _selection(service,root,pack_id,quests,packs,missions,*,scenes=None,worlds=None):
    table=service.tables.rows('TodayQuestTable');chain=_chain(table,root);row=table[root]
    if _root(table,root)!=root or row.packId!=pack_id:raise ValueError('所选探索根任务或卡带不一致。')
    if quests.today_end_time<=0:raise ValueError('当前探索公告板已经结束，请重新同步。')
    active=[q for q in quests.quest_info if q.id in table and table[q.id].type==2]
    if len(active)>1 or active and active[0].id not in chain:raise ValueError('已有其他探索进行中，请先明确继续该任务。')
    quest=active[0]if active else None
    if quest is not None:quest_pack_id(quest,table.get(quest.id),pack_id)
    if quest is None and(root not in quests.today_quest_id or root in quests.clear_quest_ids):
        raise ValueError('所选根任务不是当前可接或正在进行的探索。')
    matches=[p for p in packs.pack_info if p.id==pack_id]
    if len(matches)!=1 or matches[0].is_retry:raise ValueError('所选探索卡带未持有或正在重玩。')
    worlds={}if worlds is None else worlds
    if pack_id not in worlds:worlds[pack_id]=World(service.tables,pack_id,scenes=scenes or SceneCatalog(service.tables))
    current=quest or pb.QuestDBInfo(id=root,pack_id=pack_id)
    _source_stage(worlds[pack_id],current,table[current.id])
    return dict(root_quest_id=root,pack_id=pack_id,chain=chain,current_quest_id=current.id,
        expected=_fingerprint(service,quests,matches[0],missions,root),pack=matches[0],quest=quest)


def quest_options(service,quests,packs,missions):
    """Only actual offered/accepted roots; the changing seconds are not identity."""
    table=service.tables.rows('TodayQuestTable');roots=[];worlds={};scenes=SceneCatalog(service.tables)
    for ident in list(quests.today_quest_id)+[q.id for q in quests.quest_info]:
        if ident not in table or table[ident].type!=2:continue
        try:root=_root(table,ident)
        except UnsupportedExploration:continue
        if root not in roots:roots.append(root)
    result=[]
    for root in roots:
        row=table[root];name=service.catalog.text('QuestTextTable',row.questNameQuestTextId)[0]or f'探索 #{root}'
        item=dict(quest_id=root,pack_id=row.packId,name=name,
            pack_name=service.catalog.lookup('pack',row.packId)['display_name'],available=False,expected='',stage_count=0,battle_count=0)
        try:
            choice=_selection(service,root,row.packId,quests,packs,missions,scenes=scenes,worlds=worlds)
            remaining=choice['chain'][choice['chain'].index(choice['current_quest_id']):]
            item.update(available=True,expected=choice['expected'],current_quest_id=choice['current_quest_id'],
                accepted=choice['quest']is not None,stage_count=len(remaining),battle_count=sum(table[q].conditionType==1 for q in remaining),
                reason='仅执行这一条根任务的剩余阶段，链尾即停；不以日周常是否达标为限制。')
            hunting=[worlds[row.packId].hunting_stages(table[q])for q in remaining if table[q].conditionType==1]
            if any(hunting):
                default=next(iter(service.tables.rows('GameDefaultTable').values()))
                maximum=sum(max((len(g.monsterId)*default.useNormalHuntingAp+default.useBossHuntingAp
                    for g in stages.values()),default=0)for stages in hunting)
                item.update(max_free_rice_cost=maximum,free_rice_only=True)
                item['reason']+=' 猎场按服务器当前难度和剩余怪物推进，最多消耗 '+str(maximum)+' 免费米饭；不足预算即停，不使用堆叠米饭。'
        except(ValueError,UnsupportedExploration)as exc:item['reason']=str(exc)
        result.append(item)
    return dict(quests=result,original_login_pack_id=getattr(service.api.client,'current_pack_id',0),
        note='手动选择一条真实探索链；包含源场景交互与真实遭遇战。会在任务卡带内移动和切换地图，完成后保留任务结束位置；不自动清空其他任务。')


def _remaining(service,journal,quests,missions):
    manual=journal.get('manual')
    if manual:
        chain=manual['chain']
        if chain[-1]in quests.clear_quest_ids:return 0
        active=[q.id for q in quests.quest_info if q.id in chain]
        return len(chain)-chain.index(active[0])if len(active)==1 else len(chain)
    return max((r['target']-r['value']for r in _pending(service,missions)),default=0)


def _manual_binding(service,journal,case,rows):
    if journal.get('operation')!='exploration_quest':return
    from assistant_daily import _protobuf,_certain
    manual=journal.get('manual')or{};params=journal.get('parameters')
    if params!=case.get('parameters')or not isinstance(params,dict):raise ValueError('原手动探索参数已变化。')
    if 'hunting_limit'in params:_normalize_hunting_authorization(params['hunting_limit'])
    chain=_chain(service.tables.rows('TodayQuestTable'),params['quest_id'])
    if(manual.get('chain')!=chain or manual.get('root_quest_id')!=params['quest_id']or manual.get('pack_id')!=params['pack_id']):
        raise ValueError('原手动探索固定根链不一致。')
    board=_dec(manual['before_quests'],'TodayQuestInfoResponse');pack=_dec(manual['before_pack'],'PackDBInfo')
    missions=_dec(journal['mission_before'],'MissionInfoResponse')
    if(pack.id!=params['pack_id']or _fingerprint(service,board,pack,missions,params['quest_id'])!=params['expected']):
        raise ValueError('原手动探索公告板／持有状态快照不一致。')
    before=rows[journal['ledger_start']:]
    for name,predicate in(('TodayQuestInfo',lambda r:r==board),('PackInfo',lambda r:pack in r.pack_info)):
        if not any(r.get('path')=='/'+name and _certain(r)and predicate(_protobuf(Path(case['evidence']),r))for r in before):
            raise ValueError('原手动探索缺少真实公告板或卡带持有前查。')
    continuation=journal.get('continuation')
    if continuation:
        from assistant_daily import _digest
        original=Path(continuation.get('evidence','')).resolve();current=Path(case['evidence']).resolve()
        if original==current:raise ValueError('手动探索续跑不能覆盖原证据目录。')
        raw=(original/JOURNAL).read_bytes();ledger=(original/'ledger.private.json').read_bytes();source=json.loads(raw)
        if(hashlib.sha256(raw).hexdigest()!=continuation.get('journal_sha256')or
            hashlib.sha256(ledger).hexdigest()!=continuation.get('ledger_sha256')or
            source.get('operation')!='exploration_quest'or source.get('period')!=journal['period']or
            source.get('parameters',{}).get('hunting_limit')!=params.get('hunting_limit')or
            any(source.get(k)!=journal.get(k)for k in('account','data_version'))or
            any(source.get('manual',{}).get(k)!=manual.get(k)for k in('root_quest_id','pack_id','chain'))):
            raise ValueError('原手动探索续跑的固定链或原始证据已经变化。')
        proof=continuation.get('check_proof')or{};start,end=proof.get('start'),proof.get('end')
        if(type(start)is not int or type(end)is not int or not 0<=start<=end<=journal['ledger_start']or
            proof.get('ledger_hash')!=_digest(rows[start:end])or
            any(not _certain(r)or r.get('path','').lstrip('/')not in BATTLE_READS|BATTLE_WRITES for r in rows[start:end])):
            raise ValueError('原手动探索续跑缺少成功核对的原始账本。')
        source_rows=json.loads(ledger)
        for record in source.get('actions',[])+([source['current']]if source.get('current')else[]):
            _record_bound(record,original,source_rows);_source_proof(service,source,record,original,source_rows)


def _send(service,journal,name,params,context):
    from assistant_routine_tasks import _boundary
    _boundary(service)
    rows=getattr(service.api.client,'rows',None)
    if not isinstance(rows,list):raise ValueError('探索缺少原请求账本。')
    request=getattr(pb,name+'Request')(**params)
    record=dict(route=name,parameters=params,context=context,ledger_start=len(rows),action_start=journal['ledger_start'],
        request_sha256=hashlib.sha256(request.SerializeToString(deterministic=True)).hexdigest(),status='sending')
    journal['current']=record;save(service,journal,JOURNAL)
    receipt=service.mutation(name,**params)
    record.update(status='received',response=_enc(receipt));save(service,journal,JOURNAL)
    result=_verify(service,journal,record)
    record.update(status='verified',result=result);journal['actions'].append(record);journal['current']=None
    save(service,journal,JOURNAL)
    service.verified('exploration_atomic',{},['source_authored_event','single_send','same_period','current_objective_postcheck'])
    return result


def _verify(service,journal,record):
    route=record['route'];params=record['parameters'];context=record['context']
    response=_dec(record['response'],route+'Response')
    if route=='SaveUserPosition':
        actual=service.read('PackInGameInfo',pack_id=params['pack_id']);a=_position(actual.position);b=_position(params['pack_position'])
        checked(a['MapId']==b['MapId']and _near(a['PlayerPosition'],b['PlayerPosition']),
            'Exploration authored map position saved')
        result=dict(map_id=a['MapId'],position=a['PlayerPosition'],pack_position=a)
    elif route=='FieldObjectPositionUpdate':
        actual=service.read('FieldObjectInfo',pack_id=params['pack_id']);target=pb.FieldObjectPositionDBInfo(**params['position'])
        matches=[r for r in actual.field_action_object_info if r.id==params['object_id']]
        checked(len(matches)==1 and matches[0].position==target,'Exploration carried object actual drop')
        result=dict(dropped=params['object_id'],map_id=target.map_id)
    else:
        quests=service.read('TodayQuestInfo');checked(quests.today_end_time>0,'Exploration current board remains active')
        quest=_current(quests,params['quest_id']);row=service.tables.rows('TodayQuestTable').get(params['quest_id'])
        checked(row is not None and row.type==2 and row.packId==params['pack_id'],'Exploration current typed quest identity')
        if route=='QuestAccept':
            checked(response.HasField('quest_info')and response.quest_info.id==params['quest_id']and quest is not None
                and quest_pack_id(response.quest_info,row,params['pack_id'])==quest_pack_id(quest,row,params['pack_id'])
                and quest.quest_level==0 and quest.quest_opt==0,'Exploration board quest accepted')
            result=dict(accepted=quest.id)
        elif route=='QuestUpdate':
            previous=_dec(context['quest'],'QuestDBInfo');command=context['interaction']
            checked(response.update_quest_id==previous.id and quest is not None
                and quest_pack_id(quest,row,params['pack_id'])==quest_pack_id(previous,row,params['pack_id']),
                'Exploration real event update receipt')
            if command['kind']=='dialogue':
                checked(quest.value>=1,'Exploration full authored dialogue completed')
            elif command['kind']=='battle':
                checked(quest.value>=context['expected_value'],'Exploration actual defeated target count')
            else:
                checked(command['quest_value']in quest.object_id and set(previous.object_id)<=set(quest.object_id),
                    'Exploration authored object recorded once')
            result=dict(quest_id=quest.id,value=quest.value,object_ids=list(quest.object_id))
        elif route=='QuestClear':
            previous=_dec(context['quest'],'QuestDBInfo')
            checked(ready(previous,row)and not params['is_quick_play']and response.clear_quest_id==previous.id,
                'Exploration earned ordinary clear receipt')
            advanced=bool(row.nextQuestId and _current(quests,row.nextQuestId)is not None and quest is None)
            checked(previous.id in quests.clear_quest_ids or advanced,'Exploration cleared or next accepted stage')
            result=dict(cleared=previous.id,next_quest_id=row.nextQuestId)
        else:raise ValueError('未知探索单发类型。')
    _mission(service,journal)
    return result


def _load(service,pack_id):
    service.read('PackPreviewInfo',pack_id=pack_id);service.read('DeckInfo')
    objects=service.read('FieldObjectInfo',pack_id=pack_id);service.read('FieldTrapInfo',pack_id=pack_id)
    info=service.read('PackInGameInfo',pack_id=pack_id)
    checked(not info.has_active_battle,'Exploration no unrelated active battle')
    pack=service.tables.rows('PackTable').get(pack_id)
    if pack is None:raise UnsupportedExploration('探索卡带配置缺失。')
    monsters=service.read('MonsterInfo',group_id=list(pack.fieldMonsterGroupId))
    quests=service.read('TodayQuestInfo');service.read('WaypointInfo',pack_id=pack_id);service.read('FieldDeckInfo')
    return dict(info=info,objects=objects,monsters=monsters,quests=quests,position=_position(info.position))


def _move(service,journal,world,state,pack,map_id,position,*,event,colleagues=None):
    path=world.path(state['position']['MapId'],map_id,pack,state['info'])
    for gate in path:
        updated=deepcopy(state['position']);updated['MapId']=gate['map_id'];updated['PlayerPosition']=gate['position']
        for key in updated:
            if 'colleague'in key.lower()and isinstance(updated[key],list):updated[key]=gate['colleagues']
        context=dict(kind='gate',gate=gate,pack_info=_enc(pack),pack_state=_enc(state['info']),position_before=state['position'])
        result=_send(service,journal,'SaveUserPosition',dict(pack_id=world.pack_id,pack_position=json.dumps(updated,separators=(',',':'))),context)
        state['position']=result['pack_position'];state['info']=service.read('PackInGameInfo',pack_id=world.pack_id)
    updated=deepcopy(state['position']);updated['MapId']=map_id;updated['PlayerPosition']=point(position)
    context=dict(kind='walk_to_object',interaction=event,pack_info=_enc(pack),pack_state=_enc(state['info']),position_before=state['position'])
    result=_send(service,journal,'SaveUserPosition',dict(pack_id=world.pack_id,pack_position=json.dumps(updated,separators=(',',':'))),context)
    state['position']=result['pack_position']


def _source_stage(world,quest,row):
    """Validate the full remaining interaction before accepting a board task."""
    seen=set();current=row
    for _ in range(32):
        if current.id in seen:raise UnsupportedExploration('探索阶段链出现循环。')
        seen.add(current.id)
        world.interactions(quest if quest.id==current.id else pb.QuestDBInfo(id=current.id,pack_id=current.packId),current)
        if not current.nextQuestId:return
        current=world.tables.rows('TodayQuestTable').get(current.nextQuestId)
        if current is None or current.packId!=world.pack_id:raise UnsupportedExploration('探索阶段链缺少当前卡带定义。')
    raise UnsupportedExploration('探索阶段链超过当前客户端的合理范围。')


def _minimum_remaining_rice(world,quest,row):
    """Preflight a shared zero cap before accepting or clearing an early stage."""
    seen=set();current=row;default=next(iter(world.tables.rows('GameDefaultTable').values()))
    while current is not None and current.id not in seen:
        seen.add(current.id)
        if(world.hunting_stages(current)and not(quest.id==current.id and ready(quest,current))):
            return min(default.useNormalHuntingAp,default.useBossHuntingAp)
        current=world.tables.rows('TodayQuestTable').get(current.nextQuestId)if current.nextQuestId else None
    return 0


def _daily_step(service):
    cp=getattr(service,'daily_checkpoint',None)
    if not isinstance(cp,dict):return None
    current=[s for s in cp.get('steps',[])if s.get('name')=='daily_explore'and s.get('status')=='running']
    return current[0]if len(current)==1 else None


def _rice_balance(costs):
    rows=[r.cost_item_info.item_count for r in costs.cost_time_info if r.cost_item_info.type==21]
    if len(rows)!=1 or rows[0]<0:raise UnsupportedExploration('当前免费米饭数量未得到唯一服务器确认。')
    return rows[0]


def _rice_permission(service,cost):
    cp=getattr(service,'daily_checkpoint',None)
    if not isinstance(cp,dict):return
    step=_daily_step(service);budget=cp.get('budget',{})
    if(step is None or budget.get('exploration_rice_included')is not True
        or any(type(budget.get(k))is not int or budget[k]<0 for k in('free_rice_limit','free_rice_spent'))
        or cost>budget['free_rice_limit']-budget['free_rice_spent']):
        raise UnsupportedExploration('探索猎场所需免费米饭超过本次日常剩余预算；保留任务，未使用堆叠米饭或追加预算。')


def _rice_total(service,journal):
    step=_daily_step(service)
    if step is not None:return step.get('exploration_rice_spent',0)
    return sum(b['hunting_settlement'].get('free_spent',b['hunting_settlement']['spent'])for b in _rice_history(journal))


def _stacked_rice_total(journal):
    return sum(b['hunting_settlement'].get('stacked_spent',0)for b in _rice_history(journal))


def _rice_history(journal):
    """Report cumulative settled costs once across the immutable resume chain."""
    current=journal;seen=set();settled={}
    for _ in range(32):
        values=list(current.get('battles',[]))+([current['battle']]if current.get('battle')else[])
        for value in values:
            if value.get('source',{}).get('kind')!='hunting'or value.get('hunting_settlement')is None:continue
            key=str(Path(value['evidence']).resolve())
            if key in settled and any(settled[key].get(k)!=value.get(k)for k in('encounter','source','hunting_settlement')):
                raise ValueError('探索累计米饭的同一原局结算发生变化。')
            settled[key]=value
        continuation=current.get('continuation')
        if not continuation:return list(settled.values())
        root=Path(continuation['evidence']).resolve()
        if str(root)in seen:raise ValueError('探索累计米饭续跑出现循环。')
        seen.add(str(root));raw=(root/JOURNAL).read_bytes();ledger=(root/'ledger.private.json').read_bytes();prior=json.loads(raw)
        if(hashlib.sha256(raw).hexdigest()!=continuation.get('journal_sha256')or hashlib.sha256(ledger).hexdigest()!=continuation.get('ledger_sha256')
            or prior.get('parameters',{}).get('hunting_limit')!=journal.get('parameters',{}).get('hunting_limit')
            or prior.get('operation')!=journal.get('operation')or prior.get('period')!=journal.get('period')
            or any(prior.get(k)!=journal.get(k)for k in('account','data_version'))):
            raise ValueError('探索累计米饭的原始续跑证据发生变化。')
        current=prior
    raise ValueError('探索累计米饭续跑链过长。')


def _stacked_rice_cap(service,journal):
    cap=((journal.get('parameters')or{}).get('hunting_limit')or{}).get('stacked_rice_cap',0)
    if cap and(journal.get('operation')!='exploration_quest'or isinstance(getattr(service,'daily_checkpoint',None),dict)):
        raise ValueError('持久米饭仅允许明确手动探索授权，不能扩入日常检查点。')
    return cap


def _wallet_observation(service,phase):
    """A fresh raw LoginUser receipt, never a promoted cached wallet."""
    from assistant_daily import _digest,_protobuf,_certain
    from shop_reward_audit import USER_WALLET_FIELDS
    from game_workflows import arena_idle
    refresh=getattr(service.api.client,'managed_refresh_wallet',None)
    if not callable(refresh):raise UnsupportedExploration('持久米饭消费需要当前完整钱包入口，尚未开启战斗。')
    root=Path(service.api.client.directory).resolve();start=len(service.api.client.rows)
    idle=service.read('BattleVerifyState')
    if not arena_idle(idle):raise ValueError('仍有其他进行中的原战斗，未登录刷新持久米饭钱包。')
    user=refresh(phase);rows=service.api.client.rows;end=len(rows)
    if not isinstance(user,pb.UserDBInfo)or end!=start+2 or rows[start+1].get('path')!='/LoginUser'or not _certain(rows[start+1]):
        raise ValueError('持久米饭缺少本次唯一成功的完整钱包回执。')
    response=_protobuf(root,rows[start+1])
    if(not response.HasField('user_info')or response.user_info!=user
        or user.owner_index<=0 or str(user.owner_index)!=str(service.api.client.owner_index)):
        raise ValueError('持久米饭钱包账号或原始回执不一致。')
    result=dict(evidence=str(root),start=start,end=end,ledger_hash=_digest(rows[start:end]),owner_index=str(user.owner_index),
        response_sha256=hashlib.sha256(response.SerializeToString(deterministic=True)).hexdigest(),
        wallet={str(kind):int(getattr(user,field))for kind,field in USER_WALLET_FIELDS.items()})
    _wallet_bound(result)
    return result


def _wallet_bound(value):
    from assistant_daily import _digest,_protobuf,_certain
    from shop_reward_audit import USER_WALLET_FIELDS
    from game_workflows import arena_idle
    root=Path(value['evidence']).resolve();rows=json.loads((root/'ledger.private.json').read_text('utf8'))
    start,end=value.get('start'),value.get('end')
    if(type(start)is not int or type(end)is not int or not 0<=start<end<=len(rows)or end!=start+2
        or value.get('ledger_hash')!=_digest(rows[start:end])or rows[start].get('path')!='/BattleVerifyState'
        or rows[start+1].get('path')!='/LoginUser'or not all(_certain(r)for r in rows[start:end])):
        raise ValueError('持久米饭钱包原始账本已经变化。')
    request=_protobuf(root,rows[start],request=True);request.ClearField('seq')
    if request!=pb.BattleVerifyStateRequest()or not arena_idle(_protobuf(root,rows[start])):
        raise ValueError('持久米饭钱包刷新之前没有明确的全局空闲原回执。')
    response=_protobuf(root,rows[start+1]);user=response.user_info
    wallet={str(kind):int(getattr(user,field))for kind,field in USER_WALLET_FIELDS.items()}
    if(not response.HasField('user_info')or user.owner_index<=0 or str(user.owner_index)!=value.get('owner_index')
        or wallet!=value.get('wallet')or any(n<0 for n in wallet.values())
        or value.get('response_sha256')!=hashlib.sha256(response.SerializeToString(deterministic=True)).hexdigest()):
        raise ValueError('持久米饭完整钱包与原始响应不一致。')
    return wallet


def _restore_rice_pack(service,pack_id,state=None):
    """Login refresh resets context: reselect the owned pack only while idle."""
    packs=service.read('PackInfo');owned=[p for p in packs.pack_info if p.id==pack_id and not p.is_retry]
    info=service.read('PackInGameInfo',pack_id=pack_id)
    if len(owned)!=1 or info.has_active_battle:raise ValueError('持久米饭刷新后卡带持有或空闲状态不一致。')
    if state is not None:
        if _position(info.position)!=state['position']:raise ValueError('持久米饭刷新后真实地图位置发生变化。')
        state['info']=info


def _rice_observation(service,journal,plan,pack_id,state,phase):
    from assistant_permanent_combat import initialize_field_charge_costs,field_charge_state
    initialized=initialize_field_charge_costs(service)
    wallet=None
    if _stacked_rice_cap(service,journal):
        wallet=_wallet_observation(service,phase);_restore_rice_pack(service,pack_id,state)
    costs=service.read('ChargeCostInfo',element_type=[21]);free=_rice_balance(costs);cost=plan['free_rice_cost']
    initialized_state=field_charge_state(initialized)
    if 21 in initialized_state and initialized_state[21][0]!=free:raise ValueError('完整恢复时钟与免费米饭基线发生变化，未开始消费。')
    if wallet and wallet['wallet']['21']!=free:raise ValueError('钱包与恢复时钟的免费米饭不一致，未开始消费。')
    if wallet and any(wallet['wallet'][str(kind)]!=count for kind,(count,_)in initialized_state.items()if str(kind)in wallet['wallet']):
        raise ValueError('完整恢复时钟与当前钱包不一致，未开始消费。')
    payment=dict(free=min(cost,free),stacked=max(0,cost-free),total=cost)
    if payment['stacked']and(not wallet or wallet['wallet']['23']<payment['stacked']):
        raise UnsupportedExploration('当前免费米饭或本次明确授权的持久米饭不足，未开启战斗。')
    return costs,wallet,payment,initialized


def _hunting_limit(world,row,ground,now):
    encounter,obj,plan=world.hunting_encounter(row,ground,now)
    state=ground.hunting_ground_info
    live=[r.monster_id for r in state.monster_info if r.active_flag and r.respawn_time<=now
        and not(r.life_end_time>0 and r.life_end_time<=now)]
    allowed=sorted(set(live+([plan['boss_id']]if plan['boss_id']else[])))
    return dict(stage_id=plan['stage_id'],allowed_monster_ids=allowed,max_battles=len(allowed),
        hunting=_enc(ground),now=now)


def _hunting_authorization(service,journal,encounter,plan,limit,*,before_index=None,payment=None):
    """Keep a caller's finite cap across fresh state and every original resume."""
    authorization=(journal.get('parameters')or{}).get('hunting_limit')
    if authorization is None:return
    _normalize_hunting_authorization(authorization)
    stacked_cap=_stacked_rice_cap(service,journal)
    payment=payment if payment is not None else dict(free=plan['free_rice_cost'],stacked=0,total=plan['free_rice_cost'])
    if(set(payment)!={'free','stacked','total'}or any(type(n)is not int or n<0 for n in payment.values())
        or payment['free']+payment['stacked']!=payment['total']or payment['total']!=plan['free_rice_cost']):
        raise ValueError('猎场本次免费／持久米饭支付计划无效。')
    from assistant_permanent_recovery import field_terminal_proof
    history=[];seen=set();current=journal
    for _ in range(32):
        history.append(current);continuation=current.get('continuation')
        if not continuation:break
        root=Path(continuation.get('evidence','')).resolve()
        if str(root)in seen:raise ValueError('猎场有限授权的原证据续跑出现循环。')
        seen.add(str(root));raw=(root/JOURNAL).read_bytes();ledger=(root/'ledger.private.json').read_bytes();prior=json.loads(raw)
        if(hashlib.sha256(raw).hexdigest()!=continuation.get('journal_sha256')
            or hashlib.sha256(ledger).hexdigest()!=continuation.get('ledger_sha256')
            or prior.get('parameters',{}).get('hunting_limit')!=authorization
            or prior.get('operation')!=journal.get('operation')or prior.get('period')!=journal.get('period')
            or any(prior.get(k)!=journal.get(k)for k in('account','data_version'))
            or any(prior.get('manual',{}).get(k)!=journal.get('manual',{}).get(k)for k in('root_quest_id','pack_id','chain'))):
            raise ValueError('猎场有限授权的原始参数、身份或续跑证据已经变化。')
        current=prior
    else:raise ValueError('猎场有限授权的续跑链超过合理范围。')
    settled={}
    for previous in reversed(history):
        values=list(previous.get('battles',[]))
        active=previous.get('battle')
        if active and active.get('hunting_settlement')is not None:values.append(active)
        for value in values:
            if value.get('source',{}).get('kind')!='hunting':continue
            if previous is journal and before_index is not None and value['index']>=before_index:continue
            key=str(Path(value['evidence']).resolve())
            if key in settled:
                if any(settled[key].get(k)!=value.get(k)for k in('encounter','source','hunting_settlement')):
                    raise ValueError('猎场有限授权的同一原局结算发生变化。')
                continue
            _hunting_settlement(service,value,field_terminal_proof(Path(key)),observe=False)
            settled[key]=value
    used=list(settled.values());ids=[v['encounter']['monster_id']for v in used]
    free_spent=sum(v['hunting_settlement'].get('free_spent',v['hunting_settlement']['spent'])for v in used)
    stacked_spent=sum(v['hunting_settlement'].get('stacked_spent',0)for v in used)
    if(plan['stage_id']!=authorization['stage_id']or limit['stage_id']!=authorization['stage_id']
        or not set(limit['allowed_monster_ids'])<=set(authorization['allowed_monster_ids'])
        or encounter['monster_id']not in authorization['allowed_monster_ids']or encounter['monster_id']in ids
        or len(ids)!=len(set(ids))or len(used)>=authorization['max_battles']
        or free_spent+payment['free']>authorization['free_rice_cap']or stacked_spent+payment['stacked']>stacked_cap):
        raise UnsupportedExploration('当前猎场超出本次明确授权的怪物、场次或免费／持久米饭上限；保留原进度，未扩大授权。')


def _record_rice(service,state,spent):
    """Idempotent at the exact settled child; never infer spend from attempts."""
    step=_daily_step(service)
    if step is None:return
    from assistant_daily import _save
    cp=service.daily_checkpoint;budget=cp['budget'];key=str(Path(state['evidence']).resolve())
    records=step.setdefault('exploration_rice_battles',{})
    if key in records:
        if records[key]!=spent:raise ValueError('原探索战斗的已核实米饭扣费发生变化。')
        return
    _rice_permission(service,spent)
    records[key]=spent;step['exploration_rice_spent']=sum(records.values())
    budget['free_rice_spent']=sum(s.get('rice_spent',0)for s in cp['steps']if s.get('name')=='daily_hunt')+sum(
        s.get('exploration_rice_spent',0)for s in cp['steps']if s.get('name')=='daily_explore')
    _save(cp)


def _hunting_wallet_delta(state,proof,after):
    """Exact original End awards and free-first payment across all currencies."""
    from shop_reward_audit import USER_WALLET_FIELDS
    before=_wallet_bound(state['source']['rice_wallet']);current=_wallet_bound(after)
    if state['source']['rice_wallet']['owner_index']!=after['owner_index']:
        raise ValueError('猎场前后钱包账号发生变化。')
    child=Path(state['evidence']);raw=(child/'combat-received-end.private.pb').read_bytes()
    ended=pb.BattleEndResponse.FromString(raw)
    if ended.battle_result!=proof['battle_result']:raise ValueError('猎场钱包结算与原战斗结果不一致。')
    gains={str(k):0 for k in USER_WALLET_FIELDS}
    for field,bundle in ended.ListFields():
        if field.message_type is None or field.message_type.full_name!=pb.RewardDBInfoBundle.DESCRIPTOR.full_name:continue
        # Actual containers only; view/original lists do not grant more awards.
        for reward in bundle.item_info:
            key=str(reward.type)
            if key in gains:
                if reward.item_id!=0 or reward.item_count<0:raise ValueError('猎场原回执钱包奖励格式无效。')
                gains[key]+=reward.item_count
        for reward in bundle.repaid_currency:
            key=str(reward.reward_type)
            if key in gains:
                if reward.reward_id!=0 or reward.reward_count<0:raise ValueError('猎场原回执返还货币格式无效。')
                gains[key]+=reward.reward_count
    free=before['21']+gains['21']-current['21'];stacked=before['23']+gains['23']-current['23'];spent=free+stacked
    cost=state['source']['hunting_plan']['free_rice_cost']
    expected=(cost,)if proof['battle_result']==1 else(0,cost)
    if(spent not in expected or min(free,stacked)<0 or free!=min(spent,before['21'])or stacked!=max(0,spent-before['21'])
        or any(current[k]!=n+gains[k]-(free if k=='21'else stacked if k=='23'else 0)for k,n in before.items())):
        raise ValueError('猎场实际钱包扣费、免费优先顺序或其他货币与原始奖励不一致。')
    return dict(spent=spent,free_spent=free,stacked_spent=stacked,
        ended_response_sha256=hashlib.sha256(raw).hexdigest(),wallet_gains=gains)


def _stacked_hunting_settlement(service,state,proof,*,observe=True):
    from assistant_daily import _digest,_certain,_protobuf
    from exploration_battle_recovery import _receipts
    root_journal=json.loads((Path(state['root_evidence'])/JOURNAL).read_text('utf8'))
    cap=_stacked_rice_cap(service,root_journal)
    if not cap:raise ValueError('原猎场钱包支付没有明确持久米饭授权。')
    _receipts(state['evidence'],attempts=root_journal.get('battle_recoveries',[]))
    saved=state.get('hunting_settlement');pack=state['encounter']['pack_id']
    if saved is None:
        if not observe:raise ValueError('原猎场尚无独立完整钱包后查。')
        start=len(service.api.client.rows);after=service.read('HuntingGroundInfo',pack_id=pack)
        wallet=_wallet_observation(service,'exploration_hunting_postcheck');_restore_rice_pack(service,pack)
        costs=service.read('ChargeCostInfo',element_type=[21]);delta=_hunting_wallet_delta(state,proof,wallet)
        saved=dict(evidence=str(Path(service.api.client.directory).resolve()),start=start,end=len(service.api.client.rows),
            ledger_hash=_digest(service.api.client.rows[start:]),hunting=_enc(after),costs=_enc(costs),rice_wallet=wallet,**delta)
    root=Path(saved['evidence']).resolve();rows=json.loads((root/'ledger.private.json').read_text('utf8'))
    start,end=saved.get('start'),saved.get('end');wallet=saved['rice_wallet']
    if(type(start)is not int or type(end)is not int or not 0<=start<end<=len(rows)
        or saved.get('ledger_hash')!=_digest(rows[start:end])or Path(wallet['evidence']).resolve()!=root
        or not start<=wallet['start']<wallet['end']<=end):raise ValueError('原持久米饭后查范围或原始钱包账本已经变化。')
    records=rows[start:end];after=_dec(saved['hunting'],'HuntingGroundInfoResponse');costs=_dec(saved['costs'],'ChargeCostInfoResponse')
    delta=_hunting_wallet_delta(state,proof,wallet);before=_dec(state['source']['hunting'],'HuntingGroundInfoResponse')
    if(not all(_certain(r)and r.get('path','').lstrip('/')in READS for r in records)
        or not any(r.get('path')=='/HuntingGroundInfo'and _protobuf(root,r)==after and _protobuf(root,r,request=True).pack_id==pack for r in records)
        or not any(r.get('path')=='/ChargeCostInfo'and _protobuf(root,r)==costs and list(_protobuf(root,r,request=True).element_type)==[21]for r in records)
        or _rice_balance(costs)!=wallet['wallet']['21']or not after.HasField('hunting_ground_info')or after.hunting_ground_info.pack_id!=pack
        or any(saved.get(k)!=v for k,v in delta.items())or delta['stacked_spent']>state['source']['rice_payment']['stacked']
        or delta['free_spent']>state['source']['rice_payment']['free']):
        raise ValueError('原猎场免费／持久米饭实际扣费与完整钱包或原始回执不一致。')
    state['hunting_settlement']=saved
    if observe:_record_rice(service,state,delta['free_spent'])
    return dict(before=before.hunting_ground_info,after=after.hunting_ground_info,**delta)


def _hunting_settlement(service,state,proof,*,observe=True):
    """Bind the real post-hunt state and actual free-wallet delta to raw reads."""
    if state.get('source',{}).get('kind')!='hunting':return None
    if state['source'].get('rice_wallet')is not None:return _stacked_hunting_settlement(service,state,proof,observe=observe)
    from assistant_daily import _digest,_certain,_protobuf
    saved=state.get('hunting_settlement')
    if saved is None:
        if not observe:raise ValueError('原猎场尚无独立扣费及怪物后查。')
        rows=service.api.client.rows;start=len(rows)
        after=service.read('HuntingGroundInfo',pack_id=state['encounter']['pack_id'])
        costs=service.read('ChargeCostInfo',element_type=[21])
        spent=_rice_balance(_dec(state['source']['costs'],'ChargeCostInfoResponse'))-_rice_balance(costs)
        saved=dict(evidence=str(Path(service.api.client.directory).resolve()),start=start,end=len(rows),
            ledger_hash=_digest(rows[start:]),hunting=_enc(after),costs=_enc(costs),spent=spent)
    root=Path(saved['evidence']).resolve();rows=json.loads((root/'ledger.private.json').read_text('utf8'))
    start,end=saved.get('start'),saved.get('end')
    if(type(start)is not int or type(end)is not int or not 0<=start<end<=len(rows)
        or saved.get('ledger_hash')!=_digest(rows[start:end])):raise ValueError('原猎场后查账本已经变化。')
    records=rows[start:end];after=_dec(saved['hunting'],'HuntingGroundInfoResponse');costs=_dec(saved['costs'],'ChargeCostInfoResponse')
    pack=state['encounter']['pack_id'];before=_dec(state['source']['hunting'],'HuntingGroundInfoResponse')
    cost=state['source']['hunting_plan']['free_rice_cost'];spent=saved['spent']
    if(not all(_certain(r)for r in records)
        or not any(r.get('path')=='/HuntingGroundInfo'and _protobuf(root,r)==after and _protobuf(root,r,request=True).pack_id==pack for r in records)
        or not any(r.get('path')=='/ChargeCostInfo'and _protobuf(root,r)==costs and list(_protobuf(root,r,request=True).element_type)==[21]for r in records)
        or spent!=_rice_balance(_dec(state['source']['costs'],'ChargeCostInfoResponse'))-_rice_balance(costs)
        or type(spent)is not int or spent not in((cost,)if proof['battle_result']==1 else(0,cost))
        or not after.HasField('hunting_ground_info')or after.hunting_ground_info.pack_id!=pack):
        raise ValueError('原猎场的免费米饭扣费或服务器后查与真实结算不一致。')
    state['hunting_settlement']=saved
    if observe:_record_rice(service,state,spent)
    return dict(before=before.hunting_ground_info,after=after.hunting_ground_info,spent=spent)


def _battle_state(service,journal,value,*,path=None):
    journal['battle']=deepcopy(value);save(service,journal,JOURNAL,path)
    step=_daily_step(service)
    if step is not None:
        from assistant_daily import _save
        step['exploration_battle']=deepcopy(value);_save(service.daily_checkpoint)


def _play_battle(service,journal,quests,quest,row,encounter,source):
    from arena_batch import arena_match_scope
    from assistant_permanent_combat import run_quest_battle
    from assistant_daily import _digest
    root=Path(service.api.client.directory).resolve();path=root/JOURNAL
    index=len(journal.setdefault('battles',[]))+1;start=len(service.api.client.rows)
    if (root/('exploration-battle-'+str(index).zfill(4))).exists():raise ValueError('原探索子战斗目录已存在，必须先核对原局。')
    source_proof=dict(start=journal['ledger_start'],end=start,ledger_hash=_digest(service.api.client.rows[journal['ledger_start']:start]))
    with arena_match_scope(service.api,index,prefix='exploration-battle')as directory:
        state=dict(index=index,evidence=str(directory),encounter=encounter,before_quests=_enc(quests),quest=_enc(quest),
            root_evidence=str(root),root_ledger_start=start,status='running',period=journal['period'],source=source,
            source_proof=source_proof)
        _battle_state(service,journal,state,path=path)
        value=run_quest_battle(service,quests,row,encounter=encounter,
            **(dict(charge_baseline=_dec(source['charge_initialized'],'ChargeCostInfoResponse'))if source.get('charge_initialized')is not None else{}))
        state.update(status='finished',proof=dict(evidence=str(directory),start=0,end=len(service.api.client.rows),ledger_hash=_digest(service.api.client.rows)))
        _battle_state(service,journal,state,path=path)
    return state,value


def _battle_binding(service,state,*,terminal=True):
    """Bind a child field battle to its own real board, map and encounter."""
    from assistant_daily import _protobuf,_certain,_digest
    from assistant_permanent_recovery import field_terminal_proof
    root=Path(state.get('root_evidence','')).resolve();child=Path(state.get('evidence','')).resolve()
    index=state.get('index')
    if(type(index)is not int or index<1 or child.parent!=root
        or child.name!='exploration-battle-'+str(index).zfill(4)):raise ValueError('原探索子战斗目录与场次不一致。')
    source=json.loads((root/JOURNAL).read_text('utf8'));identity(service,source,source)
    if source.get('schema')!=1 or source.get('operation')not in OPERATIONS or source.get('period')!=state.get('period'):
        raise ValueError('原探索子战斗周期或任务身份不一致。')
    fields=('index','evidence','encounter','before_quests','quest','root_evidence','root_ledger_start','period','source','source_proof')
    candidates=[source.get('battle')]+source.get('battles',[])
    if not any(isinstance(v,dict)and all(v.get(k)==state.get(k)for k in fields)for v in candidates):
        raise ValueError('原探索子战斗不属于原始动作检查点。')
    rows=json.loads((root/'ledger.private.json').read_text('utf8'));proof=state.get('source_proof')or{}
    _manual_binding(service,source,dict(evidence=str(root),parameters=source.get('parameters')),rows)
    begin,end=proof.get('start'),proof.get('end')
    if(type(begin)is not int or type(end)is not int or begin!=source.get('ledger_start')or end!=state.get('root_ledger_start')
        or not 0<=begin<=end<=len(rows)or proof.get('ledger_hash')!=_digest(rows[begin:end])):
        raise ValueError('原探索遭遇前查账本已经变化。')
    before=_dec(state['before_quests'],'TodayQuestInfoResponse');quest=_dec(state['quest'],'QuestDBInfo')
    row=service.tables.rows('TodayQuestTable').get(quest.id)
    if row is None or row.type!=2 or row.conditionType!=1 or not any(q==quest for q in before.quest_info):
        raise ValueError('原探索战斗不是当时已接的击杀阶段。')
    quest_pack_id(quest,row)
    def original(name,predicate):
        return any(r.get('path')=='/'+name and _certain(r)and predicate(_protobuf(root,r),_protobuf(root,r,request=True))for r in rows[begin:end])
    if not original('TodayQuestInfo',lambda r,q:r==before):raise ValueError('原探索战斗目标缺少成功前查。')
    now=state['source']['now'];position=state['source']['position']
    world=World(service.tables,row.packId,scenes=getattr(service,'_exploration_scenes',None))
    if state['source'].get('kind')=='hunting':
        ground=_dec(state['source']['hunting'],'HuntingGroundInfoResponse')
        actual,obj,hunting_plan=world.hunting_encounter(row,ground,now)
        costs=_dec(state['source']['costs'],'ChargeCostInfoResponse')
        limit=state['source']['hunting_limit'];initial=_dec(limit['hunting'],'HuntingGroundInfoResponse')
        earlier=[v['encounter']['monster_id']for v in source.get('battles',[])if v.get('index',index)>=1 and v.get('index',index)<index
            and v.get('source',{}).get('kind')=='hunting'and _dec(v['quest'],'QuestDBInfo').id==row.id
            and Path(v.get('root_evidence','')).resolve()==root]
        rice_payment=dict(free=hunting_plan['free_rice_cost'],stacked=0,total=hunting_plan['free_rice_cost'])
        rice_valid=_rice_balance(costs)>=hunting_plan['free_rice_cost']
        wallet=state['source'].get('rice_wallet')
        if wallet is not None:
            _stacked_rice_cap(service,source);balances=_wallet_bound(wallet);cost=hunting_plan['free_rice_cost']
            rice_payment=dict(free=min(cost,balances['21']),stacked=max(0,cost-balances['21']),total=cost)
            rice_valid=(Path(wallet['evidence']).resolve()==root and begin<=wallet['start']<wallet['end']<=end
                and balances['21']==_rice_balance(costs)and balances['23']>=rice_payment['stacked']
                and state['source'].get('rice_payment')==rice_payment
                and ((source.get('parameters')or{}).get('hunting_limit')or{}).get('stacked_rice_cap',0)>0)
        clock_valid=True;initialized=state['source'].get('charge_initialized')
        if initialized is not None:
            from assistant_permanent_combat import FIELD_CHARGE_TYPES,field_charge_state
            clock=_dec(initialized,'ChargeCostInfoResponse');clock_state=field_charge_state(clock)
            exact_costs=[i for i in range(begin,end)if rows[i].get('path')=='/ChargeCostInfo'and _certain(rows[i])
                and _protobuf(root,rows[i])==costs and list(_protobuf(root,rows[i],request=True).element_type)==[21]]
            clock_at=wallet['start']-1 if wallet is not None else(max(exact_costs)-1 if exact_costs else -1)
            clock_valid=((21 not in clock_state or clock_state[21][0]==_rice_balance(costs))
                and(wallet is None or all(balances[str(kind)]==count for kind,(count,_)in clock_state.items()if str(kind)in balances))
                and begin<=clock_at<end and rows[clock_at].get('path')=='/ChargeCostInfo'and _certain(rows[clock_at])
                and _protobuf(root,rows[clock_at])==clock
                and _protobuf(root,rows[clock_at],request=True)==pb.ChargeCostInfoRequest(
                    seq=_protobuf(root,rows[clock_at],request=True).seq,element_type=FIELD_CHARGE_TYPES))
        observation=(hunting_plan==state['source'].get('hunting_plan')
            and limit==(source.get('hunting_limits')or{}).get(str(row.id))
            and limit==_hunting_limit(world,row,initial,limit['now'])
            and hunting_plan['stage_id']==limit['stage_id']and actual['monster_id']in limit['allowed_monster_ids']
            and actual['monster_id']not in earlier and len(earlier)<limit['max_battles']and len(set(earlier))==len(earlier)
            and original('HuntingGroundInfo',lambda r,q:r==initial and q.pack_id==row.packId)
            and original('ServerNowTime',lambda r,q:r.server_time==limit['now'])
            and rice_valid and clock_valid
            and original('HuntingGroundInfo',lambda r,q:r==ground and q.pack_id==row.packId)
            and original('ChargeCostInfo',lambda r,q:r==costs and list(q.element_type)==[21]))
        _hunting_authorization(service,source,actual,hunting_plan,limit,before_index=index,payment=rice_payment)
    else:
        monsters=_dec(state['source']['monsters'],'MonsterInfoResponse')
        actual,obj=world.encounter(row,monsters,now)
        observation=original('MonsterInfo',lambda r,q:r==monsters and list(q.group_id)==list(service.tables.rows('PackTable')[row.packId].fieldMonsterGroupId))
    if(actual!=state['encounter']or position['MapId']!=row.mapId or not _near(position['PlayerPosition'],obj['position'])
        or not observation
        or not original('ServerNowTime',lambda r,q:r.server_time==now)
        or not original('PackInGameInfo',lambda r,q:q.pack_id==row.packId and _position(r.position)==position)):
        raise ValueError('原探索战斗不是当时存活的真实地图怪物。')
    for action in source.get('actions',[]):
        if action.get('ledger_start',end)>=end:continue
        _record_bound(action,root,rows);_source_proof(service,source,action,root,rows)
    expected={'mode':4,'stage_index':0,**state['encounter']}
    saved_path=child/'permanent-field-context.private.json'
    if not saved_path.is_file():
        if not terminal:return dict(field_plan=expected,not_started=True)
        raise ValueError('原探索子战斗尚无可核验的普通战斗输入。')
    saved=json.loads(saved_path.read_text('utf8'))
    field_before=_dec(saved['before']['pb'],'TodayQuestInfoResponse')
    child_rows=json.loads((child/'ledger.private.json').read_text('utf8'))
    first_send=next((i for i,r in enumerate(child_rows)if r.get('path','').lstrip('/')in BATTLE_WRITES),len(child_rows))
    if state['source'].get('charge_initialized')is not None:
        from assistant_permanent_combat import FIELD_CHARGE_TYPES,field_charge_state
        clock=_dec(state['source']['charge_initialized'],'ChargeCostInfoResponse')
        clock_saved=saved.get('charge_initialized')or{};baseline_saved=saved.get('charge_baseline')or{}
        if(clock_saved.get('type')!=pb.ChargeCostInfoResponse.DESCRIPTOR.full_name
            or baseline_saved.get('type')!=pb.ChargeCostInfoResponse.DESCRIPTOR.full_name
            or _dec(baseline_saved.get('pb',''),'ChargeCostInfoResponse')!=clock
            or field_charge_state(_dec(clock_saved.get('pb',''),'ChargeCostInfoResponse'))!=field_charge_state(clock)
            or not any(r.get('path')=='/ChargeCostInfo'and _certain(r)
                and _protobuf(child,r)==_dec(clock_saved['pb'],'ChargeCostInfoResponse')
                and _protobuf(child,r,request=True)==pb.ChargeCostInfoRequest(seq=_protobuf(child,r,request=True).seq,element_type=FIELD_CHARGE_TYPES)
                for r in child_rows[:first_send])):
            raise ValueError('原探索入场前完整恢复时钟或冻结支付基线不一致。')
    if(saved.get('plan')!=expected or any(saved.get('context',{}).get(k)!=source[k]for k in('account','data_version'))
        or saved['before'].get('type')!=pb.TodayQuestInfoResponse.DESCRIPTOR.full_name
        or not _board_before(before,field_before)
        or not any(r.get('path')=='/TodayQuestInfo'and _certain(r)and _protobuf(child,r)==field_before for r in child_rows[:first_send])):
        raise ValueError('原探索普通战斗输入、模式或前查不一致。')
    if not terminal:return dict(field_plan=expected)
    result=field_terminal_proof(child)
    if result.get('field_plan')!=expected:raise ValueError('原探索结算战斗模式或怪物不一致。')
    if state.get('hunting_settlement')is not None:_hunting_settlement(service,state,result,observe=False)
    return result


def _battle_expected(service,state,row):
    proof=_battle_binding(service,state)
    original=_dec(state['quest'],'QuestDBInfo')
    if(original.id!=row.id or quest_pack_id(original,row)!=row.packId or row.conditionType!=1
        or state['encounter'].get('pack_id')!=row.packId):raise ValueError('原探索战斗的目标阶段不一致。')
    defeated=proof.get('defeated_chars')
    if not isinstance(defeated,list)or any(type(i)is not int or i<=0 for i in defeated):raise ValueError('原探索战斗缺少核验过的真实死亡角色列表。')
    count=sum(i in row.magicValue for i in defeated)
    return original.value+min(count,max(0,row.conditionCount-original.value)),proof


def _report_battle(service,journal,state,quests,row):
    current=_current(quests,row.id)
    expected,proof=_battle_expected(service,state,row)
    hunting=_hunting_settlement(service,state,proof)
    if hunting is not None:_battle_state(service,journal,state)
    original=_dec(state['quest'],'QuestDBInfo')
    before=_dec(state['before_quests'],'TodayQuestInfoResponse')
    if not 0<quests.today_end_time<=before.today_end_time:raise ValueError('原探索战斗公告板已结束或重新计时，未重新上报。')
    if current is None and original.id in quests.clear_quest_ids:
        journal.setdefault('battles',[]).append(deepcopy(state));_battle_state(service,journal,None)
        return True
    if current is None:raise ValueError('原探索战斗对应的已接阶段已经变化。')
    quest_pack_id(current,row)
    if current.value<original.value:raise ValueError('原探索战斗后进度回退，未重新上报。')
    if expected<=original.value:
        journal.setdefault('battles',[]).append(deepcopy(state));_battle_state(service,journal,None)
        if hunting is not None and state['source']['hunting_plan']['prerequisite']:
            selected=state['encounter']['monster_id'];before=hunting['before'];after=hunting['after']
            if(proof['battle_result']==1 and before.current_id==after.current_id
                and not any(r.monster_id==selected and r.active_flag for r in after.monster_info)):
                return True
        return False
    if current.value<expected:
        command=dict(kind='battle',quest_value=expected,battle=state,source_method='06000AB8/06007C64')
        _send(service,journal,'QuestUpdate',dict(quest_id=row.id,pack_id=row.packId,quest_value=[expected]),
            dict(quest=_enc(current),quests=_enc(quests),interaction=command,expected_value=expected))
    journal.setdefault('battles',[]).append(deepcopy(state));_battle_state(service,journal,None)
    return True


def _run_exploration(service,manual=None,*,previous_battle=None,continuation=None):
    ident=identity(service);rows=getattr(service.api.client,'rows',None)
    if not isinstance(rows,list):raise ValueError('探索缺少原请求账本。')
    if(manual and((manual.get('hunting_limit')or{}).get('stacked_rice_cap',0))
        and isinstance(getattr(service,'daily_checkpoint',None),dict)):
        raise ValueError('持久米饭仅允许手动有限探索，日常检查点不能获得持久米饭授权。')
    start=len(rows);missions=service.read('MissionInfo');pending=_pending(service,missions)
    if not pending and manual is None:return dict(skipped=True,incomplete=False,reason='当前每周探索任务已达标或不存在。',rewards_deferred=True)
    quests=service.read('TodayQuestInfo');packs=service.read('PackInfo');scenes=SceneCatalog(service.tables)
    worlds={};choice=None
    if manual is not None:
        choice=_selection(service,manual['quest_id'],manual['pack_id'],quests,packs,missions,scenes=scenes,worlds=worlds)
        if manual['expected']!=choice['expected']:raise ValueError('探索公告板、已接进度或卡带持有状态已变化，请同步后重新选择。')
    journal=dict(schema=1,operation='exploration_quest'if manual is not None else'daily_explore',**ident,period=_period(missions),ledger_start=start,
        mission_before=_enc(missions),actions=[],current=None,status='running',notes=[])
    if choice:
        journal.update(parameters=deepcopy(manual),manual=dict(root_quest_id=choice['root_quest_id'],pack_id=choice['pack_id'],
            chain=choice['chain'],before_quests=_enc(quests),before_pack=_enc(choice['pack']),
            original_login_pack_id=getattr(service.api.client,'current_pack_id',0)))
        if continuation:journal['continuation']=deepcopy(continuation)
    save(service,journal,JOURNAL);table=service.tables.rows('TodayQuestTable');states={};finished=[]
    callback=getattr(service.api.client,'exploration_quest_started',None)
    if manual is not None and callable(callback):callback(deepcopy(manual))
    previous=previous_battle or(_daily_step(service)or{}).get('exploration_battle')
    if previous:
        if previous.get('status')not in('finished','reconciled'):raise ValueError('探索有尚未完成的原战斗，必须先继续或核对原局。')
        original=_dec(previous['quest'],'QuestDBInfo');row=table.get(original.id)
        if row is None or previous.get('period')!=journal['period']:raise ValueError('原探索战斗的任务或周期已经变化。')
        _battle_state(service,journal,previous)
        if not _report_battle(service,journal,previous,quests,row):return dict(incomplete=True,partial=True,rewards_deferred=True,actual_free_rice=_rice_total(service,journal),actual_stacked_rice=_stacked_rice_total(journal),reason='原战斗没有击败探索目标；已保留剩余阶段。')
        quests=service.read('TodayQuestInfo')
    for _ in range(192):
        if service.stopped():return dict(partial=True,incomplete=True,completed=finished,rewards_deferred=True,reason='已在核对的探索动作之间停止。')
        if quests.today_end_time<=0:break
        if not _remaining(service,journal,quests,_mission(service,journal)):break
        active=[q for q in quests.quest_info if q.id in table and table[q.id].type==2]
        if choice and(len(active)>1 or active and active[0].id not in choice['chain']):
            raise ValueError('手动探索固定链之外出现其他已接任务，已停止后续动作。')
        quest=active[0]if active else None
        if quest is None:
            selected=None
            for qid in quests.today_quest_id:
                if choice and qid!=choice['root_quest_id']:continue
                row=table.get(qid)
                if row is None or row.type!=2 or qid in quests.clear_quest_ids:continue
                pack=next((p for p in packs.pack_info if p.id==row.packId and not p.is_retry),None)
                if pack is None:continue
                try:
                    world=worlds.setdefault(row.packId,World(service.tables,row.packId,scenes=scenes))
                    proposed=pb.QuestDBInfo(id=row.id,pack_id=row.packId)
                    _source_stage(world,proposed,row)
                    minimum=_minimum_remaining_rice(world,proposed,row)
                    if minimum:_rice_permission(service,minimum)
                except UnsupportedExploration as exc:
                    journal['notes'].append(dict(quest_id=qid,reason=str(exc)));continue
                selected=(row,pack,world);break
            if selected is None:break
            row,pack,world=selected;state=_load(service,row.packId);states[row.packId]=state
            if choice:
                journal['manual']['target_position_before']=deepcopy(state['position']);save(service,journal,JOURNAL)
            fresh=state['quests']
            if row.id not in fresh.today_quest_id or _current(fresh,row.id)is not None:raise ValueError('探索公告板状态已经变化，请重新查询。')
            if choice and not _board_before(quests,fresh):raise ValueError('所选探索公告板在载入地图时变化，未接取任务。')
            _send(service,journal,'QuestAccept',dict(quest_id=row.id,pack_id=row.packId,quest_level=0,quest_opt=0,is_retry=False,is_battle_skip=False),
                dict(quests=_enc(fresh),pack_info=_enc(pack)))
            quests=service.read('TodayQuestInfo');continue
        row=table[quest.id];pack=next((p for p in packs.pack_info if p.id==row.packId and not p.is_retry),None)
        if pack is None:raise ValueError('当前已接探索的卡带状态不一致。')
        quest_pack_id(quest,row,pack.id)
        world=worlds.setdefault(row.packId,World(service.tables,row.packId,scenes=scenes))
        minimum=_minimum_remaining_rice(world,quest,row)
        if minimum:_rice_permission(service,minimum)
        state=states.get(row.packId)
        if state is None:
            state=_load(service,row.packId);states[row.packId]=state
            if choice:
                journal['manual']['target_position_before']=deepcopy(state['position']);save(service,journal,JOURNAL)
            if choice and not _board_before(quests,state['quests']):raise ValueError('所选已接探索在载入地图时变化，未推进任务。')
        quest=_current(state['quests'],row.id)if _current(state['quests'],row.id)is not None else quest
        if ready(quest,row):
            _send(service,journal,'QuestClear',dict(quest_id=quest.id,pack_id=quest_pack_id(quest,row),quest_opt=quest.quest_opt,is_quick_play=False),
                dict(quest=_enc(quest),quests=_enc(quests)))
            finished.append(dict(quest_id=quest.id,next_quest_id=row.nextQuestId))
            quests=service.read('TodayQuestInfo');state['quests']=quests;state['info']=service.read('PackInGameInfo',pack_id=row.packId);continue
        try:commands=world.interactions(quest,row)
        except UnsupportedExploration as exc:journal['notes'].append(dict(quest_id=quest.id,reason=str(exc)));break
        for command in commands:
            if service.stopped():return dict(partial=True,incomplete=True,completed=finished,rewards_deferred=True,reason='已停止后续探索交互。')
            if command['kind']=='battle':
                hunting=bool(world.hunting_stages(row))
                if hunting:
                    ground=service.read('HuntingGroundInfo',pack_id=row.packId);now=service.read('ServerNowTime').server_time
                    excluded=[b['encounter']['monster_id']for b in journal.get('battles',[])if b.get('source',{}).get('kind')=='hunting'
                        and _dec(b['quest'],'QuestDBInfo').id==row.id]
                    encounter,obj,hunting_plan=world.hunting_encounter(row,ground,now,excluded=excluded)
                    limits=journal.setdefault('hunting_limits',{})
                    if str(row.id)not in limits:
                        limits[str(row.id)]=_hunting_limit(world,row,ground,now);save(service,journal,JOURNAL)
                    limit=limits[str(row.id)]
                    local_completed=sum(b.get('source',{}).get('kind')=='hunting'and _dec(b['quest'],'QuestDBInfo').id==row.id
                        and Path(b.get('root_evidence','')).resolve()==Path(service.api.client.directory).resolve()for b in journal.get('battles',[]))
                    if(hunting_plan['stage_id']!=limit['stage_id']or encounter['monster_id']not in limit['allowed_monster_ids']
                        or local_completed>=limit['max_battles']):
                        raise UnsupportedExploration('当前猎场超出首次确认的有限怪物或难度，未刷新、扩大战斗次数或切换任务。')
                    _rice_permission(service,hunting_plan['free_rice_cost'])
                    costs,rice_wallet,rice_payment,charge_initialized=_rice_observation(service,journal,hunting_plan,row.packId,state,'exploration_hunting_before_move')
                    _hunting_authorization(service,journal,encounter,hunting_plan,limit,payment=rice_payment)
                else:
                    state['monsters']=service.read('MonsterInfo',group_id=list(service.tables.rows('PackTable')[row.packId].fieldMonsterGroupId))
                    now=service.read('ServerNowTime').server_time
                    encounter,obj=world.encounter(row,state['monsters'],now)
                _move(service,journal,world,state,pack,row.mapId,obj['position'],event=dict(kind='encounter',object=obj,encounter=encounter))
                if hunting:
                    costs,rice_wallet,rice_payment,charge_initialized=_rice_observation(service,journal,hunting_plan,row.packId,state,'exploration_hunting_before_battle')
                    fresh=service.read('HuntingGroundInfo',pack_id=row.packId);now=service.read('ServerNowTime').server_time
                    current,current_obj,current_plan=world.hunting_encounter(row,fresh,now,excluded=excluded)
                    if current!=encounter or current_obj!=obj or current_plan!=hunting_plan:
                        raise UnsupportedExploration('移动后猎场难度或真实遭遇已变化，未开启另一场战斗。')
                    _rice_permission(service,hunting_plan['free_rice_cost'])
                    _hunting_authorization(service,journal,encounter,hunting_plan,limit,payment=rice_payment)
                    source=dict(kind='hunting',hunting=_enc(fresh),hunting_plan=hunting_plan,hunting_limit=deepcopy(limit),costs=_enc(costs),now=now,
                        charge_initialized=_enc(charge_initialized))
                    if rice_wallet is not None:source.update(rice_wallet=rice_wallet,rice_payment=rice_payment)
                else:source=dict(monsters=_enc(state['monsters']),now=now)
                source['position']=deepcopy(state['position'])
                quests=service.read('TodayQuestInfo');quest=_current(quests,row.id)
                if quest is None or ready(quest,row):raise ValueError('探索战斗前已接目标发生变化，未开启新战斗。')
                battle,value=_play_battle(service,journal,quests,quest,row,encounter,source)
                quests=service.read('TodayQuestInfo')
                if not _report_battle(service,journal,battle,quests,row):
                    journal['notes'].append(dict(quest_id=row.id,reason='原引擎真实战斗没有击败探索目标，已保留剩余阶段。'))
                    journal['status']='incomplete';save(service,journal,JOURNAL)
                    return dict(incomplete=True,partial=True,completed=finished,battle=value,rewards_deferred=True,actual_free_rice=_rice_total(service,journal),actual_stacked_rice=_stacked_rice_total(journal),reason=journal['notes'][-1]['reason'])
                quests=service.read('TodayQuestInfo');state['quests']=quests;break
            carry=None
            if command['kind']=='carry':
                state['objects']=service.read('FieldObjectInfo',pack_id=row.packId)
                carry=world.carry(row.mapId,pack,state['info'],state['objects'])[0]
                _move(service,journal,world,state,pack,row.mapId,carry['position'],event=dict(kind='pickup',object=carry))
                command=dict(command,carry=carry,picked_up=True)
            _move(service,journal,world,state,pack,row.mapId,command['object']['position'],event=command)
            quests=service.read('TodayQuestInfo');quest=_current(quests,row.id)
            if quest is None or ready(quest,row):raise ValueError('探索交互前阶段已经变化，请核对当前状态。')
            _send(service,journal,'QuestUpdate',dict(quest_id=quest.id,pack_id=quest_pack_id(quest,row),quest_value=[command['quest_value']]),
                dict(quest=_enc(quest),quests=_enc(quests),interaction=command,position=state['position']))
            if carry:
                position=command['object']['position']
                _send(service,journal,'FieldObjectPositionUpdate',dict(pack_id=row.packId,group_id=carry['group_id'],object_id=carry['id'],
                    position=dict(map_id=row.mapId,**position)),dict(interaction=command,position=state['position']))
            quests=service.read('TodayQuestInfo');quest=_current(quests,row.id);state['quests']=quests
            if quest is None or ready(quest,row):break
    after=_mission(service,journal)
    if choice:quests=service.read('TodayQuestInfo')
    remaining=_remaining(service,journal,quests,after)
    journal['status']='incomplete'if remaining else'completed';save(service,journal,JOURNAL)
    skipped=not journal['actions']and not journal.get('battles')and not _rice_total(service,journal)
    navigation=None
    if choice:
        state=states.get(choice['pack_id'])or{}
        navigation=dict(original_login_pack_id=journal['manual']['original_login_pack_id'],target_pack_id=choice['pack_id'],
            target_position_before=journal['manual'].get('target_position_before'),target_position_after=state.get('position'),
            restored=False,note='探索推进了任务卡带的位置；未猜测传送或自动切回原卡带。')
    return dict(incomplete=bool(remaining),partial=bool(remaining)and not skipped,remaining=remaining,completed=finished,notes=journal['notes'],skipped=skipped,actual_free_rice=_rice_total(service,journal),actual_stacked_rice=_stacked_rice_total(journal),
        rewards_deferred=True,root_quest_id=choice['root_quest_id']if choice else None,navigation=navigation,
        reason=('所选探索链已经完整结算，已在链尾停止。'if choice else'已按真实公告板、地图和交互推进探索；奖励留在日常末尾领取。')if not remaining else'当前探索还有未达标阶段，已保留真实进度及原因。')


def run_exploration(service,manual=None,*,previous_battle=None,continuation=None):
    try:return _run_exploration(service,manual,previous_battle=previous_battle,continuation=continuation)
    except UnsupportedExploration as exc:
        path=Path(service.api.client.directory)/JOURNAL
        if not path.is_file()or getattr(service,'pending',False):raise
        journal=json.loads(path.read_text('utf8'))
        if journal.get('current')or journal.get('battle'):raise
        journal['status']='incomplete';journal['notes'].append(dict(reason=str(exc)));save(service,journal,JOURNAL)
        skipped=not journal['actions']and not journal.get('battles')and not _rice_total(service,journal)
        return dict(incomplete=True,partial=not skipped,notes=journal['notes'],rewards_deferred=True,reason=str(exc),actual_free_rice=_rice_total(service,journal),actual_stacked_rice=_stacked_rice_total(journal),
            skipped=skipped,completed=[a['result']for a in journal['actions']if a['route']=='QuestClear'])


def _source_proof(service,journal,record,directory,rows):
    """Independently reconstruct the source event from raw prequery evidence."""
    from assistant_daily import _protobuf,_certain
    start=record['ledger_start'];begin=record.get('action_start')
    if type(begin)is not int or not 0<=begin<=start:raise ValueError('原探索缺少实际动作前查范围。')
    prior=rows[begin:start];context=record['context'];params=record['parameters'];route=record['route']
    if journal.get('operation')=='exploration_quest':
        manual=journal.get('manual')or{}
        if params.get('pack_id')!=manual.get('pack_id')or 'quest_id'in params and params['quest_id']not in manual.get('chain',[]):
            raise ValueError('原手动探索动作超出明确选择的固定任务链。')
    def original(name,predicate):
        return any(r.get('path')=='/'+name and _certain(r)and predicate(_protobuf(directory,r),_protobuf(directory,r,request=True))for r in prior)
    before=_dec(journal['mission_before'],'MissionInfoResponse')
    if not original('MissionInfo',lambda r,q:r==before)or _period(before)!=journal['period']:
        raise ValueError('原探索任务周期缺少实际服务器前查。')
    if 'quests'in context:
        quests=_dec(context['quests'],'TodayQuestInfoResponse')
        if not original('TodayQuestInfo',lambda r,q:r==quests):raise ValueError('原探索目标前查缺少实际服务器回执。')
        if quests.today_end_time<=0:raise ValueError('原探索公告板已经过期。')
    if 'quest'in context:
        quest=_dec(context['quest'],'QuestDBInfo')
        if not any(q==quest for q in quests.quest_info):raise ValueError('原探索不是当时已接的阶段。')
        row=service.tables.rows('TodayQuestTable').get(quest.id)
        quest_pack_id(quest,row,params['pack_id'])
    if not hasattr(service,'_exploration_scenes'):service._exploration_scenes=SceneCatalog(service.tables)
    world=World(service.tables,params['pack_id'],scenes=service._exploration_scenes)
    if route=='QuestAccept':
        if(params['quest_id']not in quests.today_quest_id or _current(quests,params['quest_id'])is not None
            or params['quest_level']or params['quest_opt']or params['is_retry']or params['is_battle_skip']):
            raise ValueError('原探索接取不是当时公告板可接的普通任务。')
        row=service.tables.rows('TodayQuestTable').get(params['quest_id'])
        if row is None or row.type!=2 or row.packId!=params['pack_id']:raise ValueError('原公告板任务配置不一致。')
        pack=_dec(context['pack_info'],'PackDBInfo')
        if pack.id!=row.packId or pack.is_retry or not original('PackInfo',lambda r,q:pack in r.pack_info):raise ValueError('原接取的卡带资格缺少当前服务器依据。')
    elif route=='QuestUpdate':
        command=context['interaction']
        if command.get('kind')=='battle':
            expected,proof=_battle_expected(service,command['battle'],row)
            if command['battle'].get('source',{}).get('kind')=='hunting':
                _hunting_settlement(service,command['battle'],proof,observe=False)
            previous=_dec(command['battle']['quest'],'QuestDBInfo')
            if(command.get('source_method')!='06000AB8/06007C64'or command.get('quest_value')!=expected
                or context.get('expected_value')!=expected or list(params['quest_value'])!=[expected]
                or params['quest_id']!=quest.id or params['pack_id']!=quest_pack_id(quest,row)
                or not previous.value<=quest.value<expected):raise ValueError('原击杀上报不是原局真实死亡数推导的绝对进度。')
            return
        commands=world.interactions(quest,row)
        base={k:v for k,v in command.items()if k not in('carry','picked_up')}
        if(base not in commands or list(params['quest_value'])!=[command['quest_value']]or params['quest_id']!=quest.id
            or params['pack_id']!=quest_pack_id(quest,row)):raise ValueError('原探索事件不是当前源场景的实际对象／完整对白。')
        position=context['position'];expected=command['object']['position']
        if position['MapId']!=row.mapId or not _near(position['PlayerPosition'],expected):raise ValueError('原探索尚未移动到实际对象。')
        if not original('PackInGameInfo',lambda r,q:q.pack_id==quest_pack_id(quest,row)and _position(r.position)==position):
            raise ValueError('原探索点击位置没有成功保存的服务器后查。')
        if command['kind']=='carry':
            carry=command.get('carry')or{}
            pick=[a for a in journal['actions']if a.get('route')=='SaveUserPosition'and a.get('ledger_start',start)>=begin
                and a.get('ledger_start',start)<start and a.get('context',{}).get('interaction',{}).get('kind')=='pickup'
                and a['context']['interaction'].get('object')==carry]
            if not command.get('picked_up')or not pick:raise ValueError('原搬物没有实际拾取和移动记录。')
            pickup=pick[-1];pack=_dec(pickup['context']['pack_info'],'PackDBInfo');state=_dec(pickup['context']['pack_state'],'PackInGameInfoResponse')
            if not original('FieldObjectInfo',lambda r,q:q.pack_id==quest_pack_id(quest,row)and carry in world.carry(row.mapId,pack,state,r)):
                raise ValueError('原搬运物不是当时地图可拾取的有效对象。')
    elif route=='QuestClear':
        if not ready(quest,row)or params['quest_opt']!=quest.quest_opt or params['is_quick_play']:
            raise ValueError('原探索普通结算并未真正达标。')
    elif route=='SaveUserPosition':
        prior_position=context['position_before'];new=_position(params['pack_position'])
        pack=_dec(context['pack_info'],'PackDBInfo');state=_dec(context['pack_state'],'PackInGameInfoResponse')
        if not original('PackInfo',lambda r,q:pack in r.pack_info)or not original('PackInGameInfo',lambda r,q:q.pack_id==params['pack_id']and r==state):
            raise ValueError('原地图移动缺少同卡带的服务器状态。')
        if not original('PackInGameInfo',lambda r,q:q.pack_id==params['pack_id']and _position(r.position)==prior_position):
            raise ValueError('原地图移动起点缺少成功前查。')
        if context['kind']=='gate':
            path=world.path(prior_position['MapId'],new['MapId'],pack,state)
            if len(path)!=1 or path[0]!=context['gate']or point(new['PlayerPosition'])!=path[0]['position']:
                raise ValueError('原地图切换不是源场景实际传送门及落点。')
        elif context['kind']=='walk_to_object':
            event=context['interaction'];obj=event['object'];source=world.scenes.object(world.pack_id,new['MapId'],obj['kind'],obj['id'])
            if any(obj.get(k)!=v for k,v in source.items())or point(new['PlayerPosition'])!=point(obj['position']):
                # A legitimately moved carry object uses its current server
                # position in preference to its original scene position.
                saved_action=event.get('kind')=='pickup'and original('FieldObjectInfo',lambda r,q:q.pack_id==world.pack_id and any(
                    a.id==obj['id']and a.position.map_id==new['MapId']and point(new['PlayerPosition'])==dict(x=a.position.x,y=a.position.y,z=a.position.z)
                    for a in r.field_action_object_info))
                if not saved_action:raise ValueError('原移动目标不是实际场景对象或其真实保存位置。')
        else:raise ValueError('原移动缺少源传送门或目标对象。')
    elif route=='FieldObjectPositionUpdate':
        command=context['interaction'];carry=command.get('carry')or{};target=command.get('object')or{}
        if(not command.get('picked_up')or params['object_id']!=carry.get('id')or params['group_id']!=carry.get('group_id')
            or params['position']!=dict(map_id=context['position']['MapId'],**target['position'])):
            raise ValueError('原搬运物放下的物件、分组或实际落点不一致。')
        matches=[a for a in journal['actions']if a.get('route')=='QuestUpdate'and a.get('ledger_start',start)<start
            and a.get('context',{}).get('interaction')==command]
        if not matches:raise ValueError('原放下物件之前没有真实搬运任务触发。')
    else:raise ValueError('原探索单发类型未知。')


def _record_bound(record,directory,rows):
    from assistant_daily import _protobuf,_certain
    index=record.get('ledger_start')
    if type(index)is not int or not 0<=index<len(rows):raise ValueError('原探索动作的账本索引无效。')
    row=rows[index]
    if row.get('path')!='/'+record['route']or not _certain(row)or 'response'not in record:raise ValueError('原探索动作缺少成功单发回执。')
    request=_protobuf(directory,row,request=True);request.ClearField('seq')
    if(request!=getattr(pb,record['route']+'Request')(**record['parameters'])
        or hashlib.sha256(request.SerializeToString(deterministic=True)).hexdigest()!=record['request_sha256']
        or _enc(_protobuf(directory,row))!=record['response']):raise ValueError('原探索请求或响应与检查点不一致。')


def reconcile_exploration(service,case):
    """Verify the latest persisted ordinary objective send without resending it."""
    from assistant_routine_tasks import routine_case
    from assistant_recovery import read_rows
    from assistant_daily import _protobuf,_certain
    canonical,selected,boundary=routine_case(case);path=Path(canonical['evidence'])/JOURNAL
    journal=json.loads(path.read_text('utf8'));identity(service,journal,canonical)
    if journal.get('schema')!=1 or journal.get('operation')not in OPERATIONS or journal['operation']!=canonical['name']:raise ValueError('原探索检查点无效。')
    if journal.get('battle')and not journal.get('current'):raise ValueError('探索有尚未核对的原战斗，请使用探索原局的核对或继续入口。')
    record=journal.get('current')or next(iter(reversed(journal.get('actions',[]))),None)
    rows=read_rows(canonical);_manual_binding(service,journal,canonical,rows)
    if record is None:return dict(resolved=True,not_started=True,incomplete=True,remaining=None,mutation_requests_sent=0,name=journal['operation'])
    start=record.get('ledger_start')
    if type(start)is not int or not 0<=start<len(rows)or boundary is not None and start!=boundary:raise ValueError('原探索单发与日常边界不一致。')
    subset=rows[start:];writes=[r for r in subset if r.get('path','').lstrip('/')not in READS]
    if len(writes)!=1 or writes[0].get('path')!='/'+record['route']or not _certain(writes[0])or 'response'not in record:
        raise ValueError('原探索不是唯一已成功的单发，不能自动重发或解锁。')
    _record_bound(record,path.parent,rows)
    for prior in journal.get('actions',[]):
        if prior.get('ledger_start',start)>=start:continue
        _record_bound(prior,path.parent,rows);_source_proof(service,journal,prior,path.parent,rows)
    _source_proof(service,journal,record,path.parent,rows)
    result=_verify(service,journal,record);after=_mission(service,journal)
    quests=service.read('TodayQuestInfo')if journal.get('manual')else None
    remaining=_remaining(service,journal,quests,after)
    value=dict(resolved=True,name=journal['operation'],incomplete=bool(remaining),remaining=remaining,mutation_requests_sent=0,result=result,
        validation='已只读核对原探索单发、源交互和当前进度；未重发地图、任务或搬物变更。')
    return service.verified('exploration_recovery',value,['original_single_success_receipt','source_event_reconstructed',
        'current_objective_verified','same_daily_weekly_period','no_mutation_resend'])


def resume_quest(service,case,*,battle_checked=False):
    """Explicit mutation action: validate the old send, then finish its one chain."""
    from assistant_recovery import read_rows
    if case.get('name')!='exploration_quest':raise ValueError('当前记录不是手动探索原任务。')
    original=Path(case['evidence']);journal=json.loads((original/JOURNAL).read_text('utf8'))
    identity(service,journal,case);_manual_binding(service,journal,case,read_rows(case))
    rows=service.api.client.rows;check_start=0 if battle_checked else len(rows);previous=journal.get('battle')
    if previous:
        if not battle_checked:
            from exploration_battle_recovery import reconcile_exploration_battle
            reconcile_exploration_battle(service,case)
        previous=dict(previous,status='reconciled')
    else:reconcile_exploration(service,case)
    from assistant_daily import _digest
    continuation=dict(evidence=str(original.resolve()),journal_sha256=hashlib.sha256((original/JOURNAL).read_bytes()).hexdigest(),
        ledger_sha256=hashlib.sha256((original/'ledger.private.json').read_bytes()).hexdigest(),
        check_proof=dict(start=check_start,end=len(rows),ledger_hash=_digest(rows[check_start:])),battle=bool(previous))
    missions=service.read('MissionInfo');quests=service.read('TodayQuestInfo');packs=service.read('PackInfo')
    if _period(missions)!=journal['period']:raise ValueError('原探索日周周期已变化，未继续任务。')
    if not _remaining(service,journal,quests,missions):
        return dict(resolved=True,incomplete=False,remaining=0,skipped=True,reason='原手动探索固定链已经完成，未发送变更。')
    before=_dec(journal['manual']['before_quests'],'TodayQuestInfoResponse')
    if not 0<quests.today_end_time<=before.today_end_time:raise ValueError('原探索公告板已结束或重新计时，未继续任务。')
    params=journal['parameters'];choice=_selection(service,params['quest_id'],params['pack_id'],quests,packs,missions)
    current=dict(quest_id=params['quest_id'],pack_id=params['pack_id'],expected=choice['expected'])
    if 'hunting_limit'in params:current['hunting_limit']=deepcopy(params['hunting_limit'])
    value=run_exploration(service,current,previous_battle=previous,continuation=continuation)
    return dict(value,resumed=True,original_evidence=str(original))


def resolve_exploration_step(checkpoint,*,evidence,outcome,result):
    """Replay original receipts/source events and new raw read-only responses."""
    from types import SimpleNamespace as NS
    from game_catalog import NameCatalog
    from assistant_daily import DailyPlanError,_step_proof,_digest,_now,_save,summarize_daily,_protobuf,_certain
    if outcome!='completed'or not isinstance(result,dict)or result.get('resolved')is not True or result.get('mutation_requests_sent')!=0:
        raise DailyPlanError('探索恢复必须只读核对成功，不能直接跳过或重发。')
    pending=[s for s in checkpoint['steps']if s['status']in('running','uncertain')]
    if len(pending)!=1 or pending[0]['name']!='daily_explore':raise DailyPlanError('没有唯一的探索中断步骤。')
    step=pending[0];source=Path(checkpoint['_checkpoint_path']);original=source.parent.resolve();recovery=Path(evidence).resolve()
    before=source.read_bytes()
    if original==recovery:raise DailyPlanError('探索恢复必须使用独立的当前证据目录。')
    rows=json.loads((original/'ledger.private.json').read_text('utf8'));recovered=json.loads((recovery/'ledger.private.json').read_text('utf8'))
    if any(r.get('path','').lstrip('/')not in READS or not _certain(r)for r in recovered):raise DailyPlanError('探索核对包含变更或未成功的查询。')
    start=(step.get('proof')or{}).get('start',step.get('ledger_start'));end=(step.get('proof')or{}).get('end',len(rows))
    if type(start)is not int or type(end)is not int or not 0<=start<=end<=len(rows):raise DailyPlanError('探索原步骤的账本范围无效。')
    if step.get('proof'):_step_proof(step)
    cursor=0
    def read(name,**params):
        nonlocal cursor
        if cursor>=len(recovered)or recovered[cursor].get('path')!='/'+name:raise ValueError('缺少同序探索当前后查。')
        row=recovered[cursor];request=_protobuf(recovery,row,request=True);request.ClearField('seq')
        if request!=getattr(pb,name+'Request')(**params):raise ValueError('探索核对当前参数不一致。')
        cursor+=1;return _protobuf(recovery,row)
    service=NS(tables=NameCatalog().tables,read=read,verified=lambda n,v,c=None:v,
        api=NS(client=NS(state_context={k:checkpoint[k]for k in('account','data_version')})))
    case=dict(name='daily_run',evidence=str(original),**{k:checkpoint[k]for k in('account','data_version')})
    try:verified=reconcile_exploration(service,case)
    except Exception as exc:raise DailyPlanError('原探索回执、源交互及当前状态未通过独立核对。')from exc
    if cursor!=len(recovered)or any(result.get(k)!=verified.get(k)for k in('resolved','name','not_started','incomplete','remaining')):
        raise DailyPlanError('探索恢复结果与原始 protobuf 不一致。')
    checks=dict(original_step_proof_integrity=True,original_single_send_bound=True,authored_event_reconstructed=True,
        same_account_and_data_version=True,current_objective_postconditions_verified=True,no_mutation_resend=True)
    proof=dict(evidence=str(original),start=start,end=end,ledger_hash=_digest(rows[start:end]))
    newproof=dict(evidence=str(recovery),start=0,end=len(recovered),ledger_hash=_digest(recovered))
    resolution=dict(operation='exploration',outcome='completed',checks=checks,proof=newproof,resolved_at=_now(),
        original_state={k:deepcopy(step.get(k))for k in('status','result','result_hash','proof','mutation_count')})
    claim=dict(source=str(source),evidence=str(recovery),outcome='completed',original_checkpoint_hash=hashlib.sha256(before).hexdigest())
    claim_path=original/'daily-resolution-daily_explore.private.json'
    try:
        with claim_path.open('x',encoding='utf8')as handle:json.dump(claim,handle,ensure_ascii=False,indent=2);handle.flush();os.fsync(handle.fileno())
    except FileExistsError:
        if json.loads(claim_path.read_text('utf8'))!=claim:raise DailyPlanError('该探索步骤已有其他恢复记录。')
    if source.read_bytes()!=before:raise DailyPlanError('日常检查点已变化，未覆盖当前记录。')
    incomplete=bool(verified.get('not_started')or verified.get('incomplete'))
    step.update(status='partial'if incomplete else'completed',proof=proof,resolution=resolution,operation_start=end,
        mutation_count=sum(r.get('path','').lstrip('/')not in READS for r in rows[start:end]),finished_at=_now(),
        reason='原探索动作已经核对，可继续未达标的剩余阶段。',result=dict(recovery=result,checks=checks,incomplete=incomplete))
    step['result_hash']=_digest(step['result']);checkpoint.setdefault('resolutions',[]).append(resolution)
    checkpoint.update(status='paused',reason='原探索已经只读核对，可继续原日常计划。');_save(checkpoint)
    return dict(operation='exploration',outcome='completed',step='daily_explore',incomplete=incomplete,
        remaining=verified.get('remaining'),checks=checks,summary=summarize_daily(checkpoint),checkpoint=str(source))


def exploration_battle_case(case):
    from exploration_battle_recovery import exploration_battle_case as apply
    return apply(case)


def reconcile_exploration_battle(service,case):
    from exploration_battle_recovery import reconcile_exploration_battle as apply
    return apply(service,case)


def resume_exploration_battle(service,case):
    from exploration_battle_recovery import resume_exploration_battle as apply
    return apply(service,case)


def resolve_exploration_battle_step(checkpoint,*,evidence,outcome,result):
    from exploration_battle_recovery import resolve_exploration_battle_step as apply
    return apply(checkpoint,evidence=evidence,outcome=outcome,result=result)
