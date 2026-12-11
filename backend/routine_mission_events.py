"""Current event/pass local mission actions, never historical mission rows.

Client 06007A0A/0B reports 37 and 312 after an actual menu/room load.
EventMission schedule/day gates are 0600711A/7125; actual updates accept
EventMission or EventPass schedules (060079EF), without a purchase gate.
"""
import base64
from datetime import datetime,timedelta,timezone

import protos_pb2 as pb
from game_workflows import WorkflowFailure, observe_after
from mission_rules import mission_index

BASE_READS = frozenset(('EventMissionInfo', 'EventScheduleInfo', 'PassInfo', 'ServerNowTime'))
READS = BASE_READS | {'QuestMaxClearInfo'}
TYPES = {name: getattr(pb, name+'Response') for name in READS}
MAX_ACTIONS = 10


def _encode(message):
    return base64.b64encode(message.SerializeToString(deterministic=True)).decode('ascii')


def _decode(value, name):
    return TYPES[name].FromString(base64.b64decode(value, validate=True))


def supported(service):
    return getattr(service, 'catalog', None) is not None


def capture(service):
    result={name: service.read(name) for name in
            ('ServerNowTime', 'EventScheduleInfo', 'PassInfo', 'EventMissionInfo')}
    indexed=mission_index(service.tables)
    if any(row is not None and row.conditionType in(37,312) and row.unlockPackId and row.unlockQuestId
           for m in result['EventMissionInfo'].event_mission_info
           for row in(indexed.get((2,m.group_id,m.id)),)):
        result['QuestMaxClearInfo']=service.read('QuestMaxClearInfo')
    return result


def _key(mission):
    return mission.event_id, mission.group_id, mission.id


def event_scope_gate(event_id,group_id,scope,tables,login_context=None):
    """Original 79EF accepts EventMission OR EventPass, without a purchase gate."""
    context=login_context or{}
    now=scope['ServerNowTime'].server_time
    if now <= 0:
        return False, '缺少服务器当前时间。'
    group=tables.rows('EventMissionGroupTable').get(event_id)
    if group is None or list(group.missionGroupId).count(group_id)!=1:
        return False,'活动任务组尚无完整或唯一配置。'
    schedules=[s for s in scope['EventScheduleInfo'].event_schedule_info
               if s.event_type in(4,5)and s.event_id==event_id]
    active=[s for s in schedules if s.is_active and s.start_date<=now<s.end_date]
    if not active:
        return False,'活动任务／通行证没有当前有效日程。'
    if len({s.event_type for s in active})!=len(active):
        return False,'同类活动存在多个有效日程，暂不扩大匹配范围。'
    if group.eventMissionType==3:
        # Original 711A/7125 uses the EventMission schedule for daily tabs.
        daily=[s for s in active if s.event_type==4]
        if len(daily)!=1:
            return False,'缺少当前活动任务日程，无法核验按日解锁。'
        day=(now-daily[0].start_date)//86400000
        index=list(group.missionGroupId).index(group_id)
        if index>day:return False,f'第 {index+1} 天开放；当前第 {day+1} 天。'
    related=[p for p in tables.rows('PassTable').values()if p.expEventMissionGroupId==event_id]
    newbie=[p for p in related if p.newbiePassStep]
    if newbie and not any(p.newbiePassStep==context.get('newbie_pass_step')for p in newbie):
        return False,'当前新手通行证阶段未开放此任务。'
    # UsePass selects UI/calendar/red-dot categories (032EE/07A28/1A8BD).
    # The original 7A0B -> 79EF update path has no PassInfo ownership check;
    # missing/free pass rows must not become a locally invented paywall.
    return True, ''


def _gate(service, mission, row, scope):
    valid,reason=event_scope_gate(mission.event_id,mission.group_id,scope,service.tables,
        getattr(service.api.client,'login_context',{}))
    if not valid:return valid,reason
    # The original source passes subtype 0 for both real menu/visit events.
    # Every nonzero positive subtype fails its exact/more-than comparison.
    if row.conditionSubType:
        return False, '此任务要求特定子条件，本地动作不扩大匹配范围。'
    # Source 7C7D: either zero is ungated; otherwise compare the actual
    # QuestMaxClearDBInfo for that pack, never PackInfo.is_pack_complete.
    if row.unlockPackId and row.unlockQuestId:
        progress=scope.get('QuestMaxClearInfo')
        matches=[r for r in progress.max_clear_info if r.pack_id==row.unlockPackId]if progress is not None else[]
        if len(matches)!=1 or matches[0].max_clear_id<row.unlockQuestId:
            return False,'当前剧情最高完成进度未达到此任务的解锁条件。'
    try:changes=service.tables.rows('ChangeMissionTable')
    except KeyError:changes={}
    rows=[r for r in changes.values()if(r.groupId,r.id)==(row.groupId,row.id)]
    if len(rows)>1:return False,'当前任务替换日程配置不唯一。'
    if rows:
        # Source 3A7C parses date-only text against the +9h client clock.
        today=datetime.fromtimestamp(scope['ServerNowTime'].server_time/1000,timezone.utc)+timedelta(hours=9)
        try:
            first=datetime.strptime(rows[0].startDate,'%Y-%m-%d').replace(tzinfo=timezone.utc)
            last=datetime.strptime(rows[0].endDate,'%Y-%m-%d').replace(tzinfo=timezone.utc)
        except ValueError:return False,'任务替换日程日期尚未适配。'
        if not first<=today<last:return False,'此任务不在客户端当前替换日程内。'
    return True,''


def records(service, scope, condition, *, pending=False):
    indexed = mission_index(service.tables)
    result = []
    seen = set()
    for mission in scope['EventMissionInfo'].event_mission_info:
        key = _key(mission)
        if key in seen:
            raise WorkflowFailure('Duplicate current event mission key')
        seen.add(key)
        row = indexed.get((2, mission.group_id, mission.id))
        if row is None or row.conditionType != condition or row.conditionValue <= 0:
            continue
        valid, reason = _gate(service, mission, row, scope)
        if not pending or valid and not mission.is_complete and mission.value < row.conditionValue:
            result.append((mission, row, valid, reason))
    return result


def summary(service, scope, condition):
    return [dict(event_id=str(m.event_id), group_type=2, group_id=m.group_id, id=m.id,
                 value=m.value, target=r.conditionValue, remaining=max(0,r.conditionValue-m.value),
                 status='claimed' if m.is_complete else 'locked' if not valid else
                        'claimable' if m.value >= r.conditionValue else 'pending', reason=reason)
            for m,r,valid,reason in records(service, scope, condition)]


def _fingerprint(service, scope, mission):
    group = service.tables.rows('EventMissionGroupTable')[mission.event_id]
    now = scope['ServerNowTime'].server_time
    schedules = [(s.id,s.event_type,s.event_id,s.event_sub_id,s.start_date,s.end_date,s.is_active)
                 for s in scope['EventScheduleInfo'].event_schedule_info
                 if s.event_type in(4,5) and s.event_id == mission.event_id]
    active = [s for s in schedules if s[-1] and s[4] <= now < s[5]]
    daily=[s for s in active if s[1]==4]
    day = (now-daily[0][4])//86400000 if group.eventMissionType == 3 and len(daily)==1 else None
    return sorted(schedules), day


def _same_scope(service, before, after, condition):
    after_by = {_key(m): (m,r,valid) for m,r,valid,_ in records(service, after, condition)}
    for mission,row,_,_ in records(service, before, condition, pending=True):
        current = after_by.get(_key(mission))
        if current is None or not current[2] or _fingerprint(service,before,mission) != _fingerprint(service,after,current[0]):
            raise WorkflowFailure('Event local action schedule or unlock changed',
                                  reconciliation_required=bool(getattr(service,'pending',False)))
        if current[0].value < mission.value:
            raise WorkflowFailure('Event local action progress regressed',
                                  reconciliation_required=bool(getattr(service,'pending',False)))


def _report(service, condition, before, daily_before, room):
    from assistant_routine_tasks import _mutation, _same_cycle
    current = capture(service)
    _same_scope(service,before,current,condition)
    prior = {_key(m):m for m,_,_,_ in records(service,before,condition,pending=True)}
    desired = []
    for mission,_,_,_ in records(service,current,condition,pending=True):
        old = prior.get(_key(mission))
        if old is not None and old.value == mission.value:
            desired.append(dict(group_id=mission.group_id,id=mission.id,value=mission.value+1,event_id=mission.event_id))
    if not desired:
        return current, []
    daily = service.read('MissionInfo')
    _same_cycle(service,daily_before,daily,'Event local action')
    context = dict(condition=condition,before=_encode(daily),
        event_schema=2,event_action_scope={name:_encode(message)for name,message in before.items()},
        event_scope={name:_encode(message) for name,message in current.items()},
        login_context={k:v for k,v in getattr(service.api.client,'login_context',{}).items()
                       if k=='newbie_pass_step' and type(v) is int},
        room=_encode(room) if room is not None else None)
    _mutation(service,'MissionUpdate',update_info=desired,_context=context)
    post = observe_after('Event local action',lambda:capture(service))
    _same_scope(service,current,post,condition)
    by_key = {_key(m):m for m in post['EventMissionInfo'].event_mission_info}
    if any((u['event_id'],u['group_id'],u['id']) not in by_key or
           by_key[u['event_id'],u['group_id'],u['id']].value < u['value'] for u in desired):
        raise WorkflowFailure('Event local action absolute progress postcheck',reconciliation_required=True)
    service.verified('routine_event_local',{},['real_menu_or_room_loaded',
        'current_event_and_pass_gate','same_event_schedule_and_unlock_day','event_absolute_target_observed'])
    return post,desired


def run(service, condition, daily_before):
    """Perform actual loads for eligible event tasks even if weekly is ready."""
    if condition not in (37,312) or not supported(service):
        return dict(events=[],items=[],incomplete=False,partial=False)
    from assistant_routine_tasks import _recommended, _load_room, _stopped
    scope = capture(service)
    events = []
    seen = set()
    stopped = False
    for _ in range(MAX_ACTIONS):
        if not records(service,scope,condition,pending=True):
            break
        if _stopped(service):
            stopped = True; break
        room = None
        if condition == 37:
            service.read('MiniGameHubInfo')
        else:
            for owner in _recommended(service,seen):
                seen.add(owner)
                room = _load_room(service,owner)
                if room is not None:
                    break
            if room is None:
                break
        scope,updates = _report(service,condition,scope,daily_before,room)
        events.append(dict(action='event_arcade_menu' if condition==37 else 'event_room_visit',
                           updates=updates, **({'target_owner_index':str(room.owner_index)} if room is not None else {})))
    items = summary(service,scope,condition)
    return dict(events=events,items=items,incomplete=any(i['status'] in ('pending','locked') for i in items),partial=stopped)


def reconcile(service, journal, request, original, preceding):
    """Validate the original local event action with read-only current evidence."""
    from assistant_recovery import RecoveryCondition
    condition = journal['context']['condition']
    if journal['operation'] != 'MissionUpdate' or condition not in (37,312) or not request.update_info:
        raise RecoveryCondition('原活动本地动作类型不匹配。')
    before = {name:_decode(value,name) for name,value in journal['context']['event_scope'].items()}
    if not BASE_READS<=set(before)<=READS:
        raise RecoveryCondition('原活动任务前查不完整。')
    def certain(row):
        transport=row.get('transport',{})
        return row.get('status')=='returned' and row.get('decoded') is True and transport.get('http_status')==200 and transport.get('error_type')==0
    for name,message in before.items():
        if not any(row.get('path')=='/'+name and certain(row) and original(row)==message for row in preceding):
            raise RecoveryCondition('原活动前查缺少对应服务器回执。')
    action=before
    if journal['context'].get('event_schema')==2:
        action={name:_decode(value,name)for name,value in journal['context']['event_action_scope'].items()}
        if not BASE_READS<=set(action)<=READS:
            raise RecoveryCondition('原活动动作前的日程资格查询不完整。')
        _same_scope(service,action,before,condition)
    proof_name = 'MiniGameHubInfo' if condition==37 else 'MyRoomUserInfo'
    proofs=[]
    for index,row in enumerate(preceding):
        if row.get('path')!='/'+proof_name or not certain(row):continue
        if journal['context'].get('event_schema')==2 and not all(
            any(r.get('path')=='/'+name and certain(r)and original(r)==message for r in preceding[:index])
            for name,message in action.items()):continue
        if journal['context'].get('event_schema')==2 and not all(
            any(r.get('path')=='/'+name and certain(r)and original(r)==message for r in preceding[index+1:])
            for name,message in before.items()):continue
        proofs.append(row)
    if not proofs:
        raise RecoveryCondition('缺少原菜单或他人小屋加载证据。')
    if condition==312:
        room=pb.MyRoomUserInfo.FromString(base64.b64decode(journal['context']['room'],validate=True))
        if (room.owner_index == int(journal['owner_index']) or room.primary_my_room_id<=0 or not any(
                original(row).room_info==room and original(row,request=True).target_owner_index==room.owner_index for row in proofs)):
            raise RecoveryCondition('原活动拜访小屋目标未确认。')
    after=capture(service)
    _same_scope(service,before,after,condition)
    pending={_key(m):m for m,_,_,_ in records(service,before,condition,pending=True)}
    by_key={_key(m):m for m in after['EventMissionInfo'].event_mission_info}
    sent=set()
    for update in request.update_info:
        key=update.event_id,update.group_id,update.id
        if key in sent or key not in pending or update.value!=pending[key].value+1 or key not in by_key or by_key[key].value<update.value:
            raise RecoveryCondition('原活动上报绝对值、唯一任务键或后查未核对一致。')
        sent.add(key)
    items=summary(service,after,condition)
    remaining=max((i['remaining'] for i in items if i['status'] in ('pending','locked')),default=0)
    checks=['original_single_success_receipt','real_menu_or_room_loaded','same_event_schedule_and_unlock_day',
            'current_event_and_pass_gate','event_absolute_target_observed','no_mutation_resend']
    return service.verified('routine_event_recovery',dict(resolved=True,incomplete=bool(remaining),remaining=remaining,
        items=items,mutation_requests_sent=0,checks=checks,validation='已只读核对原活动本地动作和当前任务进度。'),checks)
