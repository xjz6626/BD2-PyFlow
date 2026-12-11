"""Current-map investigation, reward absorption and monster gathering.

Source 06012B85/12BC0/12BC2 selects real, active scene objects; 06005E5E
charges once for absorption/gathering, not once per object. Research objects
use 06004D40 and FieldObjectResearch, never an invented QuestUpdate. Every
write has an immutable original request/receipt and independent postchecks.
"""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import re

import protos_pb2 as pb
from asset_plan_common import identity, save, checked, load_journal
from exploration_rules import World, point
from routine_design import PackDesign, SceneCatalog
from shop_reward_audit import potential_types, snapshot, verify as verify_inventory

JOURNAL = 'field-talents.private.json'
KINDS = {4:'吸收', 6:'调查', 20:'召集'}
READS = frozenset(('CharInfo','CostumeInfo','EquipInfo','ItemInfo','PackInfo',
    'PackInGameInfo','FieldObjectInfo','MonsterInfo','ServerNowTime','LoginUser',
    'MyRoomUserInfo','FishingItemInfo'))
# Like TalentSkillManager's research data, this is session-local detection,
# never a claimed server-persisted buff. Every lease comes from a verified use.
_RESEARCH_LEASES = {}


class ResearchExpired(ValueError):
    pass


def normalize_field_talent(value, integer):
    fields = {'character','pack_id','map_id','object_ids','catalyst_budget','expected','reserve_catalyst'}
    if not isinstance(value,dict) or set(value)-fields or not fields-{'reserve_catalyst'} <= set(value):
        raise ValueError('地图天赋参数不完整。')
    result = _common(value, integer)
    ids=value['object_ids']
    if not isinstance(ids,list) or len(ids)>500:
        raise ValueError('地图天赋对象必须为不超过 500 个的固定名单。')
    ids=[integer(i,1,2**31-1) for i in ids]
    if len(ids)!=len(set(ids)):raise ValueError('地图天赋对象不能重复。')
    result.update(character=integer(value['character']),object_ids=sorted(ids),
        catalyst_budget=integer(value['catalyst_budget'],0),
        reserve_catalyst=integer(value.get('reserve_catalyst',0),0))
    return result


def normalize_field_research(value,integer):
    if not isinstance(value,dict) or set(value)!={'pack_id','map_id','object_id','expected'}:
        raise ValueError('地图调查点参数不完整。')
    return dict(_common(value,integer),object_id=integer(value['object_id'],1,2**31-1))


def normalize_field_research_talent(value,integer):
    required={'character','pack_id','map_id','object_id','catalyst_budget','expected','reserve_catalyst'}
    if not isinstance(value,dict) or set(value)-required or not required-{'reserve_catalyst'}<=set(value):
        raise ValueError('组合调查必须明确选择角色、固定调查点和催化剂预算。')
    return dict(_common(value,integer),character=integer(value['character']),
        object_id=integer(value['object_id'],1,2**31-1),catalyst_budget=integer(value['catalyst_budget'],0),
        reserve_catalyst=integer(value.get('reserve_catalyst',0),0))


def _common(value,integer):
    if not isinstance(value.get('expected'),str) or not re.fullmatch('[0-9a-f]{64}',value['expected']):
        raise ValueError('缺少当前地图快照，请同步生活页后重新选择。')
    return dict(pack_id=integer(value['pack_id'],1,2**31-1),map_id=integer(value['map_id'],1,2**31-1),expected=value['expected'])


def _hex(value):return value.SerializeToString(deterministic=True).hex()
def _pb(value,name):return getattr(pb,name).FromString(bytes.fromhex(value))
def _map(rows,key):
    result={}
    for row in rows:
        ident=str(getattr(row,key))
        if ident in result:raise ValueError('地图状态返回重复对象，不能可靠执行。')
        result[ident]=_hex(row)
    return result


def _position(info):
    try:value=json.loads(info.position)
    except (ValueError,TypeError) as exc:raise ValueError('当前卡带没有有效地图位置。') from exc
    if not isinstance(value,dict) or type(value.get('MapId')) is not int:raise ValueError('当前卡带地图位置格式发生变化。')
    point(value.get('PlayerPosition'))
    return value


def _read_state(service,pack_id):
    row=service.tables.rows('PackTable').get(pack_id)
    if row is None:raise ValueError('当前设计表没有所选卡带。')
    state={name:service.read(name,**params) for name,params in (
        ('CharInfo',{}),('PackInfo',{}),('PackInGameInfo',dict(pack_id=pack_id)),
        ('FieldObjectInfo',dict(pack_id=pack_id)))}
    state['MonsterInfo']=_read_monsters(service,row)
    state['ServerNowTime']=service.read('ServerNowTime')
    state['now']=state['ServerNowTime'].server_time
    if state['now']<=0:raise ValueError('服务器时间未确认。')
    state['position']=_position(state['PackInGameInfo'])
    return state


def _read_monsters(service,pack):
    groups=list(pack.fieldMonsterGroupId)
    # An empty design group list means this pack has no field monster scope.
    # MonsterInfo([]) is not a valid server query; do not send it as a wildcard.
    return service.read('MonsterInfo',group_id=groups) if groups else pb.MonsterInfoResponse()


def _world(service,pack_id):
    return World(service.tables,pack_id,scenes=getattr(service,'field_scenes',None))


def _skill(service,char):
    row=service.tables.rows('CharTable').get(char.id)
    talent=service.tables.rows('TalentTable').get(row.talentId) if row is not None else None
    skill=service.tables.rows('TalentSkillTable').get((talent.talentSkillGroupId,char.talent_level)) if talent is not None else None
    if talent is None or skill is None or skill.classType!=talent.classType or skill.classType not in KINDS:
        raise ValueError('当前角色没有已适配的调查／吸收／召集天赋。')
    if skill.catalystValue<0:raise ValueError('天赋催化剂费用无效。')
    return talent,skill


def _research_key(service,pack_id,map_id):
    context=getattr(service.api.client,'state_context',{})or{}
    if not all(context.get(key)for key in ('account','data_version')):return None
    return context['account'],context['data_version'],pack_id,map_id


def _active_research(service,info,now,pack_id=None,map_id=None):
    groups={r.groupId for r in service.tables.rows('TalentSkillTable').values() if r.classType==6}
    if any(r.group_id in groups and r.end_time>now for r in info.talent_skill_info):return True
    key=_research_key(service,pack_id,map_id);lease=_RESEARCH_LEASES.get(key)
    return bool(lease and lease['group_id']in groups and lease['activated_at']<=now<lease['end_time'])


def _quest_visible(row,pack,info,world):
    values=list(row.questRange)
    if not values or values==[0]:return True
    # 06004838 keeps positive QuestRange IDs in a HashSet; 06004876 uses
    # exact Contains. Monster RangeType is a prefab effect, not a quest range.
    return any(q.id in values for q in info.quest_info)


def _reward_types(service,group_id):
    group=service.tables.rows('RewardGroupTable').get(group_id)
    if group is None or not group.itemType or not len(group.itemType)==len(group.itemId)==len(group.itemCount):
        raise ValueError('宝箱缺少完整的当前奖励配置，请先更新适配。')
    if any(kind<=0 for kind in group.itemType) or any(count<0 for count in group.itemCount):
        raise ValueError('宝箱奖励类型或数量无效，请先更新适配。')
    kinds=set(group.itemType)
    for kind,ident in zip(group.itemType,group.itemId):
        if kind==9:kinds.update(potential_types(service.tables,ident))
    return sorted(kinds)


def candidates(service,state,pack_id,map_id):
    """Intersect authored objects with current server availability, never IDs alone."""
    world=_world(service,pack_id);design=world.design;info=state['PackInGameInfo'];now=state['now']
    packs=[p for p in state['PackInfo'].pack_info if p.id==pack_id]
    if len(packs)!=1:raise ValueError('缺少唯一的当前卡带解锁状态。')
    pack=packs[0]
    if state['position']['MapId']!=map_id:raise ValueError('地图已切换，请同步后重新选择。')
    if info.has_active_battle:raise ValueError('当前卡带仍有未完成战斗，请先处理原战斗。')
    obtained={r.id for r in state['FieldObjectInfo'].field_reward_obtain_info}
    rewards=[];manual=[];blocked=[];groups=design.rows('FieldRewardObjectGroupTable');definitions=design.rows('FieldRewardObjectTable')
    for obj in world.scenes.objects(pack_id,map_id,'reward'):
        row=definitions.get(obj['id']);group=groups.get(row.fieldObjectGroupId) if row is not None else None
        if (row is None or group is None or group.type not in (1,2,3) or row.mapId!=map_id or row.id in obtained
                or not obj['authored_active'] or group.questId and not world.clear(group.questId,pack,info)):continue
        try:world.scenes.object(pack_id,map_id,'reward',row.id)
        except ValueError:
            blocked.append(dict(kind='reward',id=row.id,reason='该对象在地图中有多个实例，当前状态无法唯一确定。'));continue
        value=dict(obj,type=group.type,field_object_group_id=group.id,reward_group_id=group.rewardGroupId)
        if group.type==2:
            # 06007286 sends UniqueBox through FieldObjectReward, not the
            # absorption/list-reward path. Buff/monster boxes need their own
            # state adapters and must not be treated as plain inventory awards.
            reason='此宝箱包含尚未接入的增益或怪物交互。' if group.buffId or any(group.buffIdList) or group.monsterId else ''
            kinds=[]
            if not reason:
                try:kinds=_reward_types(service,group.rewardGroupId)
                except ValueError as exc:reason=str(exc)
            value.update(available=not reason,reason=reason,reward_types=kinds)
            manual.append(value)
        else:rewards.append(value)
    monsters=[];definitions=design.rows('FieldMonsterTable');records={r.monster_id:r for r in state['MonsterInfo'].monster_info}
    if len(records)!=len(state['MonsterInfo'].monster_info):raise ValueError('服务器返回重复地图怪物。')
    for obj in world.scenes.objects(pack_id,map_id,'monster'):
        row=definitions.get(obj['id']);record=records.get(obj['id'])
        if (row is None or row.type!=2 or record is None or not record.active_flag
                or record.respawn_time>=now or record.life_end_time>0 and record.life_end_time<=now
                or not _quest_visible(row,pack,info,world)):continue
        try:world.scenes.object(pack_id,map_id,'monster',row.id)
        except ValueError:
            blocked.append(dict(kind='monster',id=row.id,reason='该怪物在地图中有多个实例，当前状态无法唯一确定。'));continue
        monsters.append(dict(obj,type=row.type))
    research=[];definitions=design.rows('FieldResearchObjectTable')
    for obj in world.scenes.objects(pack_id,map_id,'research'):
        row=definitions.get(obj['id'])
        if row is None or not obj['authored_active'] or row.id in info.research_object_id:continue
        if not _quest_visible(row,pack,info,world):continue
        # Quest-owned objects use the exploration event executor, not the
        # ordinary persistent FieldObjectResearch reward route.
        if any(qrow.conditionType==18 and row.id in qrow.magicValue for q in info.quest_info
                for qrow in [service.tables.rows('QuestTable'+str(pack_id)).get(q.id)] if qrow is not None):continue
        if not(row.rewardType>0 or row.collectionId>0):continue
        try:world.scenes.object(pack_id,map_id,'research',row.id)
        except ValueError:
            blocked.append(dict(kind='research',id=row.id,reason='该调查点在地图中有多个实例，当前状态无法唯一确定。'));continue
        reason='请先开启调查短时侦测效果；该效果不作为服务器持久增益回传。' if row.type==1 and not _active_research(service,info,now,pack_id,map_id) else ''
        research.append(dict(obj,type=row.type,reward_type=row.rewardType,reward_id=row.rewardId,reward_count=row.rewardCount,
            collection_id=row.collectionId,available=not reason,reason=reason))
    return dict(reward=sorted(rewards,key=lambda o:o['id']),monster=sorted(monsters,key=lambda o:o['id']),
        research=sorted(research,key=lambda o:o['id']),manual_rewards=sorted(manual,key=lambda o:o['id']),blocked_objects=blocked)


def fingerprint(state,pack_id,map_id):
    info=state['PackInGameInfo']
    values=dict(pack_id=pack_id,map_id=map_id,characters=_map(state['CharInfo'].char_info,'inven_index'),
        packs=_map(state['PackInfo'].pack_info,'id'),talents=_map(info.talent_skill_info,'group_id'),
        quests=_map(info.quest_info,'id'),cleared=sorted(info.clear_quest_ids),research=sorted(info.research_object_id),
        objects=_hex(state['FieldObjectInfo']),monsters=_map(state['MonsterInfo'].monster_info,'monster_id'),active_battle=info.has_active_battle)
    return hashlib.sha256(json.dumps(values,sort_keys=True,separators=(',',':')).encode()).hexdigest()


def plan(service,value,*,state=None,research=False,reward=False,allow_injured=False):
    state=_read_state(service,value['pack_id']) if state is None else state
    options=candidates(service,state,value['pack_id'],value['map_id'])
    if fingerprint(state,value['pack_id'],value['map_id'])!=value['expected']:raise ValueError('角色、天赋或地图对象已变化，请同步后重新选择。')
    result=dict(pack_id=value['pack_id'],map_id=value['map_id'],cost=0)
    if research or reward:
        obj=next((o for o in options['manual_rewards' if reward else 'research'] if o['id']==value['object_id']),None)
        if obj is None or not obj['available']:raise ValueError(obj['reason'] if obj else '所选地图对象已领取、未解锁或不是已适配的奖励。')
        result.update(object=obj);return result,state
    char=next((c for c in state['CharInfo'].char_info if c.inven_index==value['character']),None)
    if char is None:raise ValueError('所选天赋角色不在当前库存。')
    talent,skill=_skill(service,char);now=state['now'];info=state['PackInGameInfo']
    if char.hp<0 or char.hp==0 and not allow_injured or char.expiry_time>0 and char.expiry_time<=now:
        raise ValueError('天赋角色已倒下或已到期。')
    if value['pack_id'] in talent.banPackId:raise ValueError('当前卡带禁止使用所选天赋。')
    records=[r for r in info.talent_skill_info if r.group_id==skill.groupId]
    if len(records)>1:raise ValueError('服务器返回重复天赋状态。')
    old=records[0] if records else pb.TalentSkillDBInfo(group_id=skill.groupId)
    if old.cool_time>now:raise ValueError('所选天赋尚在冷却中。')
    if old.end_time>now:raise ValueError('所选天赋持续效果仍在生效，无需重复支付。')
    if skill.classType==6:
        if value['object_ids']:raise ValueError('开启调查天赋时不传地图对象。')
        if _active_research(service,info,now,value['pack_id'],value['map_id']):raise ValueError('已有调查短时侦测效果正在生效，无需重复支付。')
    else:
        if not skill.valueList or int(skill.valueList[0])<=old.use_count:raise ValueError('本周期天赋次数已经用完。')
        allowed={o['id'] for o in options['reward' if skill.classType==4 else 'monster']}
        if not value['object_ids'] or not set(value['object_ids'])<=allowed:raise ValueError('所选对象不是当前地图仍可使用天赋的真实目标。')
    cost=int(skill.catalystValue)
    if cost>value['catalyst_budget']:raise ValueError('本次天赋费用超出催化剂预算。')
    result.update(character=char.inven_index,class_type=skill.classType,group_id=skill.groupId,old_talent=_hex(old),
        cost=cost,objects=list(value['object_ids']),skill_level=char.talent_level)
    return result,state


def _wallet(service,phase,pack_id):
    refresh=getattr(service.api.client,'managed_refresh_wallet',None)
    if not callable(refresh):raise ValueError('当前会话缺少真实催化剂和当前卡带刷新入口。')
    user=refresh(phase)
    if not isinstance(user,pb.UserDBInfo) or user.last_play_pack_id!=pack_id:
        raise ValueError('当前游戏卡带已变化，请同步生活页后重选。')
    return user


def _state_context(state):
    return {k:_hex(state[k]) for k in ('PackInGameInfo','FieldObjectInfo','MonsterInfo')}


def _observed_time(rows,directory,route,message,limit=None):
    """Bind a server clock to this exact original response, never wall time."""
    if not isinstance(rows,list) or not isinstance(directory,(str,Path)):return None
    for row in reversed(rows if limit is None else rows[:limit]):
        transport=row.get('transport')or{};prefix=row.get('prefix','')
        now=transport.get('server_now_time')
        if (row.get('path')!='/'+route or row.get('status')!='returned' or row.get('decoded')is not True
                or transport.get('http_status')!=200 or transport.get('error_type')!=0
                or type(now)is not int or now<=0 or not prefix or Path(prefix).name!=prefix):continue
        try:observed=getattr(pb,route+'Response').FromString((Path(directory)/(prefix+'.response.private.pb')).read_bytes())
        except (OSError,ValueError):continue
        if observed==message:return now
    return None


def _verify_reputation(before,receipt,after,*,before_time=None,receipt_time=None,after_time=None):
    # Original 08048 -> 020F8 replaces only response groups. 020F9 uses
    # ElapsedSeconds as an elapsed-time counter, not immutable reputation.
    expected=_map(before.reputation_info,'group_id');updates=_map(receipt.reputation_info,'group_id')
    expected.update(updates);actual=_map(after.reputation_info,'group_id')
    checked(set(actual)==set(expected),'Field talent exact reputation groups')
    for key,value in expected.items():
        old=_pb(value,'ReputationDBInfo');current=_pb(actual[key],'ReputationDBInfo')
        elapsed,current_elapsed=old.elapsed_seconds,current.elapsed_seconds
        old.ClearField('elapsed_seconds');current.ClearField('elapsed_seconds')
        # Equality retains every unknown protobuf field. Only this named
        # counter may advance, and only within its bound server interval.
        checked(old==current,'Field talent exact reputation state')
        if elapsed==current_elapsed:continue
        anchor=receipt_time if key in updates else before_time
        checked(type(anchor)is int and type(after_time)is int and 0<anchor<=after_time
            and elapsed>=0 and 0<=current_elapsed-elapsed<=(after_time-anchor+999)//1000,
            'Field talent reputation elapsed server-time interval')


def _transient_research(row):
    remaining=deepcopy(row);remaining.ClearField('group_id');remaining.ClearField('end_time')
    return row.group_id>0 and row.end_time>0 and not remaining.SerializeToString()


def _verify_talent_states(before,receipt,after,current,server_time,after_time):
    expected=_map(before.talent_skill_info,'group_id');actual=_map(after.talent_skill_info,'group_id')
    key=str(current['group_id']);expected[key]=_hex(receipt.talent_skill_info)
    research=None
    if current['class_type']==6:
        checked(receipt.is_success,'Field investigation successful activation receipt')
        # 08048 -> 5E5E -> 5E7F installs the receipt EndTime in the local
        # research manager. This short detection lease need not be listed in
        # PackInGameInfo (the actual original post-query omitted group 614).
        persisted=key in actual
        if not persisted:
            checked(key not in _map(before.talent_skill_info,'group_id') and _transient_research(receipt.talent_skill_info),
                'Field investigation pure transient receipt without hidden bookkeeping')
            expected.pop(key)
        research=dict(source='original_successful_TalentSkillUse_receipt',
            receipt_activated=receipt.is_success and receipt.talent_skill_info.end_time>server_time,
            end_time=str(receipt.talent_skill_info.end_time),persistent_state_queryable=persisted,
            independently_observed_in_pack=persisted,
            expired_at_postcheck=after_time>=receipt.talent_skill_info.end_time if type(after_time)is int else None)
    checked(actual==expected,'Field exact selected and unrelated talent states')
    return research


def _combo_activation(record,context):
    receipt=_pb(record['response'],'TalentSkillUseResponse')
    known=deepcopy(receipt);known.DiscardUnknownFields()
    checked(known==receipt,'Field combined investigation no unknown wire fields')
    checked(receipt.is_success and receipt.HasField('talent_skill_info')
        and receipt.talent_skill_info.group_id==context['plan']['group_id']
        and _transient_research(receipt.talent_skill_info),'Field combined investigation exact transient activation')
    remaining=deepcopy(receipt)
    for field in ('seq','talent_skill_info','add_talent_exp','is_success','item_info','reward_char_info',
                  'costume_info','equip_info','reputation_info'):
        if field in remaining.DESCRIPTOR.fields_by_name:remaining.ClearField(field)
    checked(not remaining.SerializeToString() and receipt.add_talent_exp>=0,
        'Field combined investigation no unknown activation effects')
    return receipt


def _send(service,journal,route,params,context,*,defer=False,activation=None):
    from assistant_routine_tasks import _boundary
    _boundary(service)
    if route=='FieldObjectResearch' and context['plan']['object']['type']==1:
        now=service.read('ServerNowTime').server_time
        info=_pb(context['PackInGameInfo'],'PackInGameInfoResponse')
        if activation is not None:
            receipt=_combo_activation(activation,context)
            client=service.api.client
            activated_at=_observed_time(getattr(client,'rows',None),getattr(client,'directory',None),'TalentSkillUse',receipt)
            checked(type(activated_at)is int and activated_at<=now,'Field combined research clock before original activation')
            valid=receipt.talent_skill_info.end_time>now
        else:valid=_active_research(service,info,now,journal['parameters']['pack_id'],journal['parameters']['map_id'])
        if now<=0 or not valid:
            raise ResearchExpired('调查短时侦测效果已结束，未发送特殊调查点交互；不会自动再次支付。')
        if activation is not None:context=dict(context,interaction_server_time=now)
    rows=getattr(service.api.client,'rows',None)
    if not isinstance(rows,list):raise ValueError('缺少地图天赋原请求账本。')
    record=dict(route=route,parameters=deepcopy(params),context=context,ledger_start=len(rows),
        request_sha256=hashlib.sha256(getattr(pb,route+'Request')(**params).SerializeToString(deterministic=True)).hexdigest(),status='sending')
    journal['actions'].append(record);save(service,journal,JOURNAL)
    response=service.mutation(route,**params)
    checked(isinstance(response,getattr(pb,route+'Response')),'Field talent typed response')
    record.update(status='received',response=_hex(response));save(service,journal,JOURNAL)
    if defer:return record
    result=_verify(service,journal,record)
    record.update(status='verified',result=result);save(service,journal,JOURNAL)
    service.verified('field_talent_atomic',{},['original_single_send','exact_current_map_state','exact_inventory_and_catalyst'])
    return result


def _verify(service,journal,record,*,original_rows=None,original_directory=None,combined_research=None):
    params=journal['parameters'];route=record['route'];context=record['context'];receipt=_pb(record['response'],route+'Response')
    info=service.read('PackInGameInfo',pack_id=params['pack_id'])
    client=service.api.client
    after_time=_observed_time(getattr(client,'rows',None),getattr(client,'directory',None),'PackInGameInfo',info)
    checked(_position(info)['MapId']==params['map_id'] and not info.has_active_battle,'Field talent same current map')
    if route=='SaveUserPosition':
        actual=point(_position(info)['PlayerPosition']);target=point(json.loads(record['parameters']['pack_position'])['PlayerPosition'])
        checked(all(abs(actual[k]-target[k])<.002 for k in actual),'Field research authored position saved')
        return dict(map_id=params['map_id'],position=actual)
    before=_pb(context['PackInGameInfo'],'PackInGameInfoResponse')
    objects=service.read('FieldObjectInfo',pack_id=params['pack_id'])
    pack=service.tables.rows('PackTable')[params['pack_id']]
    monsters=_read_monsters(service,pack)
    expected_monsters=_map(_pb(context['MonsterInfo'],'MonsterInfoResponse').monster_info,'monster_id')
    old_objects=_pb(context['FieldObjectInfo'],'FieldObjectInfoResponse')
    expected_talents=_map(before.talent_skill_info,'group_id');research=None
    bundle=pb.RewardDBInfoBundle()
    inventory_before=deepcopy(context['inventory']);expected_research=set(before.research_object_id)
    if route=='TalentSkillUse':
        current=context['plan'];group=current['group_id'];old=_pb(current['old_talent'],'TalentSkillDBInfo')
        checked(receipt.HasField('talent_skill_info') and receipt.talent_skill_info.group_id==group,'Field talent matching group receipt')
        expected_talents[str(group)]=_hex(receipt.talent_skill_info)
        if current['class_type'] in (4,20):
            checked(receipt.talent_skill_info.use_count==old.use_count+1,'Field talent one use for complete selection')
        else:
            checked(receipt.talent_skill_info.end_time>context['server_time'],'Field investigation duration activated')
        checked(receipt.add_talent_exp>=0 and not receipt.dispatch_info and not receipt.HasField('talent_npc_info'),
            'Field talent supported side effects')
        key=str(params['character']);old_char=_pb(inventory_before['char_info'][key],'CharDBInfo')
        old_char.talent_exp+=receipt.add_talent_exp;inventory_before['char_info'][key]=_hex(old_char)
        bundle.item_info.extend(receipt.item_info);bundle.char_info.extend(receipt.reward_char_info)
        bundle.costume_info.extend(receipt.costume_info);bundle.equip_info.extend(receipt.equip_info)
        selected=set(current['objects'])
        if current['class_type']==4:
            old_ids={r.id for r in old_objects.field_reward_obtain_info};new_ids={r.id for r in objects.field_reward_obtain_info}
            checked(new_ids==old_ids|selected and all(r in objects.field_reward_obtain_info for r in old_objects.field_reward_obtain_info),
                'Field absorption exact selected reward objects')
            checked(not receipt.monster_info,'Field absorption no unexpected monster update')
        elif current['class_type']==20:
            checked({r.monster_id for r in receipt.monster_info}==selected and len(receipt.monster_info)==len(selected),
                'Field gathering exact selected monsters')
            for row in receipt.monster_info:expected_monsters[str(row.monster_id)]=_hex(row)
        if current['class_type']!=4:checked(objects==old_objects,'Field non-absorption preserves reward objects')
        rows=original_rows if original_rows is not None else getattr(client,'rows',None)
        directory=original_directory if original_directory is not None else getattr(client,'directory',None)
        before_time=_observed_time(rows,directory,'PackInGameInfo',before,record.get('ledger_start'))
        receipt_time=_observed_time(rows,directory,route,receipt)
        _verify_reputation(before,receipt,info,before_time=before_time,receipt_time=receipt_time,after_time=after_time)
        result=dict(class_type=current['class_type'],character=str(params['character']),objects=current['objects'],
            catalyst_cost=current['cost'],add_talent_exp=receipt.add_talent_exp,is_success=receipt.is_success)
        research=_verify_talent_states(before,receipt,info,current,context['server_time'],after_time)
        if research is not None:result['investigation_effect']=research
        if combined_research is not None:
            target=combined_research['parameters']
            checked(target==dict(pack_id=params['pack_id'],object_id=params['object_id']),
                'Field combined investigation exact explicitly selected target')
            ended=_pb(combined_research['response'],'FieldObjectResearchResponse')
            known=deepcopy(ended);known.DiscardUnknownFields()
            checked(known==ended,'Field combined research no unknown wire fields')
            unsupported=deepcopy(ended);unsupported.ClearField('seq');unsupported.ClearField('reward_item')
            checked(not unsupported.SerializeToString(),'Field combined research no unknown response effects')
            used_at=combined_research['context'].get('interaction_server_time')
            checked(type(used_at)is int and context['server_time']<=used_at<receipt.talent_skill_info.end_time,
                'Field combined research original activation deadline')
            expected_research.add(params['object_id']);bundle.item_info.extend(ended.reward_item)
            result['researched']=params['object_id']
    elif route=='FieldObjectResearch':
        bundle.item_info.extend(receipt.reward_item);expected_research.add(params['object_id'])
        checked(objects==old_objects,'Field research preserves unrelated field objects')
        result=dict(researched=params['object_id'],catalyst_cost=0)
    elif route=='FieldObjectReward':
        # Coin boxes return an identity-less MonsterDBInfo with only
        # active_flag=True. Presence alone is not a monster update. Reject
        # every other field, including unknown wire fields; the actual
        # monster inventory is independently checked below.
        monster=deepcopy(receipt.monster_info);monster.ClearField('active_flag')
        checked(not receipt.field_buff_info and not monster.SerializeToString(),'Field unique box no unexpected field effects')
        checked(all(str(c.inven_index) in inventory_before['char_info'] and _hex(c)==inventory_before['char_info'][str(c.inven_index)]
                    for c in receipt.char_info),'Field unique box preserves unrelated character state')
        bundle.CopyFrom(receipt.reward_info_bundle)
        selected={params['object_id']};old_ids={r.id for r in old_objects.field_reward_obtain_info}
        checked({r.id for r in objects.field_reward_obtain_info}==old_ids|selected
                and all(r in objects.field_reward_obtain_info for r in old_objects.field_reward_obtain_info),
                'Field unique box exact selected object obtained')
        result=dict(obtained=params['object_id'],catalyst_cost=0)
    else:raise ValueError('未知地图天赋操作。')
    if route!='TalentSkillUse':
        checked(_map(info.talent_skill_info,'group_id')==expected_talents,'Field exact selected and unrelated talent states')
    checked(set(info.research_object_id)==expected_research,'Field exact researched objects')
    checked(_map(monsters.monster_info,'monster_id')==expected_monsters,'Field exact monster state')
    checked(objects.field_action_object_info==old_objects.field_action_object_info,'Field preserve movable object positions')
    user=_wallet(service,'field_talent_postcheck',params['pack_id'])
    inventory_after=snapshot(service,lambda _:user,inventory_before['kinds'],'field_talent_inventory_postcheck')
    audit=verify_inventory(inventory_before,inventory_after,bundle,'12:0',context['plan']['cost'])
    checked(user.catalyst>=params.get('reserve_catalyst',0),'Field catalyst reserve preserved')
    result.update(inventory=audit,resolved=True)
    if (research and research['receipt_activated'] and type(after_time)is int
            and after_time<receipt.talent_skill_info.end_time and _transient_research(receipt.talent_skill_info)):
        key=_research_key(service,params['pack_id'],params['map_id'])
        if key is not None:_RESEARCH_LEASES[key]=dict(group_id=receipt.talent_skill_info.group_id,
            activated_at=context['server_time'],end_time=receipt.talent_skill_info.end_time)
    return result


def _heal_field_actor(service,value,current,state,user):
    from assistant_healing import heal_if_needed
    chars,fresh,_=heal_if_needed(service,state['CharInfo'],[value['character']],
                                reserve=current['cost']+value.get('reserve_catalyst',0),
                                limit=value['catalyst_budget']-current['cost'])
    if fresh is None:return value,state,user
    observed=_read_state(service,value['pack_id'])
    if (observed['position']!=state['position'] or observed['FieldObjectInfo']!=state['FieldObjectInfo'] or
        observed['MonsterInfo']!=state['MonsterInfo'] or observed['CharInfo']!=chars):
        raise ValueError('补血后角色或地图对象状态已变化，请重新同步。')
    rebound=dict(value,expected=fingerprint(observed,value['pack_id'],value['map_id']))
    return rebound,observed,fresh['user']


def run_field_talent(service,value,*,research=False,reward=False):
    parameters=value
    user=_wallet(service,'field_talent_precheck',value['pack_id'])
    current,state=plan(service,value,research=research,reward=reward,allow_injured=True)
    if not (research or reward):
        value,state,user=_heal_field_actor(service,value,current,state,user)
        current,state=plan(service,value,state=state)
    if user.catalyst-current['cost']<value.get('reserve_catalyst',0):raise ValueError('催化剂不足或会侵占保留数量。')
    kinds=current['object']['reward_types'] if reward else {current['object']['reward_type']} if research else set()
    inventory=snapshot(service,lambda _:user,kinds,'field_talent_inventory_precheck')
    if inventory['char_info']!=_map(state['CharInfo'].char_info,'inven_index'):raise ValueError('角色库存已变化，请重新同步。')
    journal=dict(schema=1,operation='field_reward' if reward else 'field_research' if research else 'field_talent',**identity(service),
        parameters=deepcopy(parameters),actions=[],status='running')
    save(service,journal,JOURNAL)
    if research or reward:
        position=deepcopy(state['position']);position['PlayerPosition']=point(current['object']['position'])
        if any(abs(position['PlayerPosition'][k]-state['position']['PlayerPosition'][k])>=.002 for k in ('x','y','z')):
            _send(service,journal,'SaveUserPosition',dict(pack_id=value['pack_id'],pack_position=json.dumps(position,separators=(',',':'))),{})
            if callable(getattr(service,'stopped',None)) and service.stopped():
                journal['status']='paused';save(service,journal,JOURNAL)
                return dict(partial=True,resolved=True,reason='已保存前往真实地图对象的位置，交互尚未发送。')
            current,state=plan(service,value,research=research,reward=reward)
        if reward:
            route='FieldObjectReward';params=dict(pack_id=value['pack_id'],field_object_group_id=current['object']['field_object_group_id'],field_object_id=value['object_id'])
        else:route='FieldObjectResearch';params=dict(pack_id=value['pack_id'],object_id=value['object_id'])
    else:
        route='TalentSkillUse';params=dict(inven_index=value['character'],object_id=value['object_ids'],food_index=0)
    context=dict(_state_context(state),inventory=inventory,plan=current,server_time=state['now'])
    result=_send(service,journal,route,params,context)
    journal['status']='completed';save(service,journal,JOURNAL)
    return result


def run_field_research(service,value):return run_field_talent(service,value,research=True)


def run_field_reward(service,value):return run_field_talent(service,value,reward=True)


def _combo_plan(service,value,state=None,*,allow_injured=False):
    talent=dict(value,object_ids=[]);talent.pop('object_id')
    current,state=plan(service,talent,state=state,allow_injured=allow_injured)
    if current['class_type']!=6:raise ValueError('组合调查只能选择调查天赋角色。')
    obj=next((row for row in candidates(service,state,value['pack_id'],value['map_id'])['research']
        if row['id']==value['object_id']),None)
    if obj is None or obj['type']!=1:raise ValueError('所选对象不是当前地图未领取的真实特殊调查点。')
    current['object']=obj
    return current,state


def _verify_combo(service,journal,*,original_rows=None,original_directory=None):
    actions=journal['actions'];routes=[row['route']for row in actions]
    if routes and routes[0]=='SaveUserPosition':routes=routes[1:]
    checked(routes in (['TalentSkillUse'],['TalentSkillUse','FieldObjectResearch']),
        'Field combined investigation single activation and optional single target')
    activation=next(row for row in actions if row['route']=='TalentSkillUse')
    receipt=_combo_activation(activation,activation['context'])
    rows=original_rows if original_rows is not None else service.api.client.rows
    directory=original_directory if original_directory is not None else service.api.client.directory
    activated_at=_observed_time(rows,directory,'TalentSkillUse',receipt)
    checked(type(activated_at)is int and activated_at<receipt.talent_skill_info.end_time,
        'Field combined activation original server deadline')
    target=actions[-1]if actions[-1]['route']=='FieldObjectResearch'else None
    if target is not None:
        used_at=target['context'].get('interaction_server_time')
        between=rows[activation['ledger_start']+1:target['ledger_start']]
        checked(len(between)==1 and between[0].get('path')=='/ServerNowTime',
            'Field combined research no intervening refresh or mutation')
        prefix=between[0].get('prefix','')
        checked(bool(prefix)and Path(prefix).name==prefix,'Field combined original clock prefix')
        clock=pb.ServerNowTimeResponse.FromString((Path(directory)/(prefix+'.response.private.pb')).read_bytes())
        stamp=_observed_time(rows,directory,'ServerNowTime',clock,target['ledger_start'])
        checked(type(stamp)is int and type(used_at)is int and clock.server_time==used_at
            and activated_at<=used_at<receipt.talent_skill_info.end_time,
            'Field combined research deadline bound to original immediate server-time query')
    result=_verify(service,journal,activation,original_rows=original_rows,original_directory=original_directory,
        combined_research=target)
    result.update(partial=target is None,incomplete=target is None,
        completed_goals=['activation','selected_research']if target else['activation'],
        goals_incomplete=[]if target else['selected_research'],mutation_requests_sent=0 if original_rows is not None else len(actions),
        validation='固定点位已完成；激活与交互各单发一次。'if target else'原激活已核对，固定点交互未发送；不会自动再次激活或补发交互。')
    for record in actions:
        record.update(status='verified',result=result)
    journal['status']='partial'if target is None else'completed'
    return result


def run_field_research_talent(service,value):
    parameters=value
    user=_wallet(service,'field_research_talent_precheck',value['pack_id'])
    current,state=_combo_plan(service,value,allow_injured=True)
    value,state,user=_heal_field_actor(service,value,current,state,user)
    current,state=_combo_plan(service,value,state=state)
    if user.catalyst-current['cost']<value['reserve_catalyst']:raise ValueError('催化剂不足或会侵占保留数量。')
    obj=current['object'];kinds={obj['reward_type']}
    if obj['collection_id']:kinds.add(17)
    if obj['reward_type']==9:kinds.update(potential_types(service.tables,obj['reward_id']))
    inventory=snapshot(service,lambda _:user,kinds,'field_research_talent_inventory_precheck')
    if inventory['char_info']!=_map(state['CharInfo'].char_info,'inven_index'):raise ValueError('角色库存已变化，请重新同步。')
    journal=dict(schema=1,operation='field_research_talent',**identity(service),parameters=deepcopy(parameters),actions=[],status='running')
    save(service,journal,JOURNAL)
    position=deepcopy(state['position']);position['PlayerPosition']=point(obj['position'])
    if any(abs(position['PlayerPosition'][key]-state['position']['PlayerPosition'][key])>=.002 for key in ('x','y','z')):
        _send(service,journal,'SaveUserPosition',dict(pack_id=value['pack_id'],pack_position=json.dumps(position,separators=(',',':'))),{})
    # All expensive reads and positioning finish before the short detection.
    current,state=_combo_plan(service,value)
    if inventory['char_info']!=_map(state['CharInfo'].char_info,'inven_index'):raise ValueError('角色库存已变化，未激活调查。')
    if callable(getattr(service,'stopped',None))and service.stopped():
        journal['status']='paused';save(service,journal,JOURNAL)
        return dict(resolved=True,partial=True,incomplete=True,completed_goals=['position'],goals_incomplete=['activation','selected_research'])
    context=dict(_state_context(state),inventory=inventory,plan=current,server_time=state['now'])
    activation=_send(service,journal,'TalentSkillUse',dict(inven_index=value['character'],object_id=[],food_index=0),context,defer=True)
    _combo_activation(activation,context)
    if not(callable(getattr(service,'stopped',None))and service.stopped()):
        try:_send(service,journal,'FieldObjectResearch',dict(pack_id=value['pack_id'],object_id=value['object_id']),context,
            defer=True,activation=activation)
        except ResearchExpired:
            pass  # Only this known unsent expiry can become a verified partial.
    result=_verify_combo(service,journal);save(service,journal,JOURNAL)
    return service.verified('field_research_talent',result,['single_activation','fixed_target','original_deadline','exact_combined_inventory'])


def reconcile_field_talent(service,case):
    from assistant_recovery import read_rows
    journal,path=load_journal(service,case,JOURNAL)
    if journal.get('operation')!=case.get('name') or journal['operation'] not in ('field_talent','field_research','field_reward','field_research_talent'):
        raise ValueError('原记录不是对应的地图天赋操作。')
    rows=read_rows(case)
    starts=[r.get('ledger_start') for r in journal['actions']]
    from assistant_healing import verified_healing_indices
    healed=verified_healing_indices(path.parent,rows)
    writes=[i for i,r in enumerate(rows) if r.get('path','').lstrip('/') not in READS and i not in healed]
    if starts!=writes:raise ValueError('原地图天赋发送链有缺项或额外变更，保留锁。')
    for record in journal['actions']:
        start=record.get('ledger_start')
        if type(start)is not int or not 0<=start<len(rows) or record.get('status') not in ('received','verified'):
            raise ValueError('原地图天赋没有明确单发回执，保留锁且不重发。')
        row=rows[start];prefix=row.get('prefix','');transport=row.get('transport',{})
        if (row.get('path')!='/'+record['route'] or row.get('status')!='returned' or row.get('decoded')is not True
                or transport.get('http_status')!=200 or transport.get('error_type')!=0 or not prefix or Path(prefix).name!=prefix):
            raise ValueError('原地图天赋回执未确认。')
        request=getattr(pb,record['route']+'Request').FromString((path.parent/(prefix+'.request.private.pb')).read_bytes());request.ClearField('seq')
        if (request!=getattr(pb,record['route']+'Request')(**record['parameters'])
                or hashlib.sha256(request.SerializeToString(deterministic=True)).hexdigest()!=record['request_sha256']
                or (path.parent/(prefix+'.response.private.pb')).read_bytes()!=bytes.fromhex(record['response'])):
            raise ValueError('原地图天赋请求或回执与持久记录不符。')
    if not journal['actions']:return dict(resolved=True,not_started=True,mutation_requests_sent=0)
    last=journal['actions'][-1];start=last['ledger_start']
    if any(r.get('path','').lstrip('/')not in READS for r in rows[start+1:]):raise ValueError('原地图天赋单发边界混入了其他变更。')
    if journal['operation']=='field_research_talent'and any(row['route']=='TalentSkillUse'for row in journal['actions']):
        result=_verify_combo(service,journal,original_rows=rows,original_directory=path.parent)
        save(service,journal,JOURNAL,path)
        return service.verified('field_talent_recovery',dict(resolved=True,mutation_requests_sent=0,
            original_evidence=str(path.parent),original_operation=journal['operation'],
            incomplete=result['incomplete'],partial=result['partial'],result=result),
            ['original_single_send_chain','exact_combined_inventory','no_activation_or_interaction_resend'])
    result=_verify(service,journal,last,original_rows=rows,original_directory=path.parent)
    last.update(status='verified',result=result);journal['status']='reconciled';save(service,journal,JOURNAL,path)
    return service.verified('field_talent_recovery',dict(resolved=True,mutation_requests_sent=0,
        original_evidence=str(path.parent),original_operation=journal['operation'],
        incomplete=last['route']=='SaveUserPosition',partial=last['route']=='SaveUserPosition',result=result),['original_receipt_bound','exact_current_state','no_mutation_resend'])


def field_talent_options(service,state=None):
    pack_id=getattr(service.api.client,'current_pack_id',0)
    if not isinstance(pack_id,int) or pack_id<=0:
        return dict(available=False,reason='当前会话没有真实登录卡带线索，请先刷新账号。',characters=[],research=[])
    try:
        from assistant_healing import healing_status
        # Missing pack-local data disables this capability before any extra
        # queries; fishing and room data on the life page must remain usable.
        _world(service,pack_id)
        state=_read_state(service,pack_id) if state is None else state
        map_id=state['position']['MapId'];available=candidates(service,state,pack_id,map_id)
        expected=fingerprint(state,pack_id,map_id);chars=[]
        for char in state['CharInfo'].char_info:
            try:talent,skill=_skill(service,char)
            except ValueError:continue
            targets=available['reward' if skill.classType==4 else 'monster'] if skill.classType!=6 else []
            value=dict(character=char.inven_index,pack_id=pack_id,map_id=map_id,object_ids=[o['id']for o in targets],
                catalyst_budget=int(skill.catalystValue),reserve_catalyst=0,expected=expected)
            reason=''
            try:plan(service,value,state=state,allow_injured=True)
            except ValueError as exc:reason=str(exc)
            status=healing_status(service,state['CharInfo'],char.inven_index,pack_id)
            reason=reason or status.get('healing_reason','')
            chars.append(dict(index=str(char.inven_index),id=char.id,name=service.catalog.lookup('character',char.id)['display_name'],
                class_type=skill.classType,label=KINDS[skill.classType],level=char.talent_level,cost=int(skill.catalystValue),
                duration_seconds=float(skill.valueList[1])if skill.classType==6 and len(skill.valueList)>1 else None,
                available=not reason,reason=reason,objects=targets,**status))
        for obj in available['research']:obj['combo_available']=obj['type']==1
        lease=_RESEARCH_LEASES.get(_research_key(service,pack_id,map_id))
        effect=dict(source='verified_original_receipt',end_time=str(lease['end_time']),
            remaining_seconds=max(0,(lease['end_time']-state['now']+999)//1000),expired=state['now']>=lease['end_time'])if lease else None
        return dict(available=True,pack_id=pack_id,map_id=map_id,expected=expected,characters=chars,research=available['research'],manual_rewards=available['manual_rewards'],
            research_effect=effect,server_time=str(state['now']),
            wallet_refresh_available=bool(getattr(service.api.client,'managed_refresh_wallet_available',False) or callable(getattr(service.api.client,'managed_refresh_wallet',None))),blocked_objects=available['blocked_objects'],
            reason='仅当前卡带和地图；执行前刷新真实催化剂与当前卡带，按固定名单单次使用。')
    except (ValueError,KeyError) as exc:
        return dict(available=False,pack_id=pack_id,reason=str(exc),characters=[],research=[])
