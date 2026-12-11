"""Source-backed, bounded actions for current daily/weekly mission gaps.

MissionUpdate is deliberately private to the two actions that the installed
client reports locally: opening the arcade menu and loading another room.
No general mission progress setter, fabricated score, or quick-story shortcut
is exposed. Reward collection remains in the existing final reward phase.
"""
import base64
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path

import protos_pb2 as pb

from game_workflows import WorkflowFailure, observe_after
from mission_rules import mission_index


ACTIONS = {
    'daily_room_visit': (312, '拜访其他玩家小屋'),
    'daily_room_like': (36, '为其他玩家小屋增加人气'),
    'daily_arcade_menu': (37, '浏览街机菜单'),
    'daily_explore': (1, '完成当前公告板每周探索'),
}
MAX_ROOM_ACTIONS = 10
MAX_RECOMMEND_READS = 4
MAX_EXPLORE_SETTLEMENTS = 32
JOURNAL_NAME = 'routine-action.private.json'
READS = frozenset(('MissionInfo', 'MiniGameHubInfo', 'MyRoomSearchRecommend',
                  'MyRoomUserInfo', 'ServerNowTime', 'TodayQuestInfo',
                  'EventMissionInfo', 'EventScheduleInfo', 'PassInfo', 'QuestMaxClearInfo'))


def _encode(message):
    return base64.b64encode(message.SerializeToString(deterministic=True)).decode('ascii')


def _decode(value, message_type):
    return message_type.FromString(base64.b64decode(value, validate=True))


def _key(mission):
    return mission.group_type, mission.group_id, mission.id


def _cycle(info):
    return info.daily_mission_reset_time, info.weekly_mission_reset_time


def _same_cycle(service, before, after, phase):
    if _cycle(before) != _cycle(after):
        raise WorkflowFailure(phase + ' period changed',
                              reconciliation_required=bool(getattr(service, 'pending', False)))


def _missions(service, info, condition, *, pending=False):
    indexed = mission_index(service.tables)
    result = []
    for mission in info.mission_info:
        row = indexed.get(_key(mission))
        if (mission.group_type not in (0, 1) or row is None
                or row.conditionType != condition or row.conditionSubType != 0
                or row.conditionValue <= 0):
            continue
        # These three current source-client tasks have no unlock prerequisite.
        # Future gated tasks must gain a real unlock adapter before reporting.
        unlocked = not row.unlockPackId and not row.unlockQuestId
        if pending and (not unlocked or mission.is_complete or mission.value >= row.conditionValue):
            continue
        result.append((mission, row, unlocked))
    return result


def _summary(service, info, condition):
    return [dict(group_type=m.group_type, group_id=m.group_id, id=m.id,
                 value=m.value, target=r.conditionValue,
                 remaining=max(0, r.conditionValue-m.value),
                 status='claimed' if m.is_complete else 'locked' if not unlocked else
                        'claimable' if m.value >= r.conditionValue else 'pending')
            for m, r, unlocked in _missions(service, info, condition)]


def panel(service, info=None):
    """Read-only account-specific coverage; no historical design-row todos."""
    info = service.read('MissionInfo') if info is None else info
    tasks = []
    for name, (condition, label) in ACTIONS.items():
        items = _summary(service, info, condition)
        remaining = max((i['remaining'] for i in items if i['status']=='pending'), default=0)
        partial = name == 'daily_explore' and not _exploration_catalog(service)
        tasks.append(dict(id=name, label=label, condition_type=condition,
            value=max((i['value'] for i in items), default=0),
            target=max((i['target'] for i in items), default=0), remaining=remaining,
            status='pending' if remaining else 'claimable' if any(i['status']=='claimable' for i in items)
                   else 'locked' if any(i['status']=='locked' for i in items)
                   else 'claimed' if items else 'unavailable',
            automatic=not partial, support='partial' if partial else 'automatic',
            reason='当前只读设计目录不含源场景；仅结算服务端已达标的已接探索。' if partial else
                   '按当前公告板执行对白、采集、搬物、调查和原引擎真实战斗；未知源对象保留未完成原因。' if name=='daily_explore' else
                   '仅使用本次服务器推荐的目标；同一小屋每月只能增加一次人气。' if condition==36 else
                   '实际加载小屋成功后按客户端相同规则上报一次拜访。' if condition==312 else
                   '实际读取街机菜单后按客户端相同规则上报一次浏览；不冒充玩小游戏。',
            missions=items))
    from routine_mission_events import capture, summary, supported
    if supported(service):
        event_scope = capture(service)
        for task in tasks:
            if task['condition_type'] in (37,312):
                event_items = summary(service,event_scope,task['condition_type'])
                task['missions'].extend(event_items)
                task['remaining'] = max(task['remaining'],max((i['remaining'] for i in event_items
                                       if i['status']=='pending'),default=0))
                if any(i['status']=='pending' for i in event_items):
                    task['status'] = 'pending'
                task['event_scope_checked'] = True
    arcade=_summary(service,info,343)
    remaining=max((r['remaining']for r in arcade if r['status']=='pending'),default=0)
    tasks.append(dict(id='daily_arcade',label='按任务需要玩温泉连连看街机',condition_type=343,
        value=max((r['value']for r in arcade),default=0),target=max((r['target']for r in arcade),default=0),
        remaining=remaining,status='pending'if remaining else'claimable'if any(r['status']=='claimable'for r in arcade)
        else'locked'if any(r['status']=='locked'for r in arcade)else'claimed'if arcade else'unavailable',
        automatic=True,support='automatic',missions=arcade,
        reason='按当前街机日程选择温泉连连看普通第一关，使用原客户端棋盘逐对操作及真实耗时结算；以服务器任务进度为准。'))
    return dict(tasks=tasks,manual_conditions=[],rewards_deferred=True)


def _boundary(service):
    """A composite step's uncertain operation starts at its latest atomic send."""
    checkpoint = getattr(service, 'daily_checkpoint', None)
    client = getattr(getattr(service, 'api', None), 'client', None)
    rows = getattr(client, 'rows', None)
    if not isinstance(checkpoint, dict) or not isinstance(rows, list):
        return
    active = [n for n in checkpoint.get('steps', ()) if n.get('status')=='running']
    if len(active) != 1:
        return
    active[0]['operation_start'] = len(rows)
    from assistant_daily import _save
    _save(checkpoint)


def _mutation(service, name, *, _context=None, **params):
    _boundary(service)
    client = getattr(getattr(service, 'api', None), 'client', None)
    directory = getattr(client, 'directory', None)
    if isinstance(directory, (str, Path)):
        context = getattr(client, 'state_context', {})
        request = getattr(pb, name+'Request')(**params)
        rows = getattr(client, 'rows', None)
        journal = dict(schema=1, operation=name, request=params,
            request_sha256=hashlib.sha256(request.SerializeToString(deterministic=True)).hexdigest(),
            ledger_start=len(rows) if isinstance(rows, list) else None,
            action_start=getattr(service, '_routine_action_start', None),
            account=context.get('account'), data_version=context.get('data_version'),
            owner_index=str(getattr(client, 'owner_index', '')),
            context=_context)
        path = Path(directory)/JOURNAL_NAME
        temporary = path.with_suffix('.tmp')
        temporary.write_text(json.dumps(journal, ensure_ascii=False, indent=2), encoding='utf-8')
        from durable_file import replace_file
        replace_file(temporary, path)
    return service.mutation(name, **params)


def _stopped(service):
    stop = getattr(service, 'stopped', None)
    return callable(stop) and stop()


def _result(service, name, before, after, events, reason='', *, stopped=False):
    condition = ACTIONS[name][0]
    items = _summary(service, after, condition)
    unresolved = [i for i in items if i['status'] in ('pending', 'locked')]
    known = bool(items)
    return dict(status='partial' if unresolved else 'completed' if known and events else 'skipped',
                skipped=not events, incomplete=bool(unresolved), partial=stopped, changed=bool(events),
                reason=reason or ('当前任务已达标，奖励留在日常末尾领取。' if known and not unresolved else
                                  '本次服务器没有返回需要推进的对应日周任务。'),
                items=items, events=events, rewards_deferred=True,
                checks=['same_daily_weekly_period', 'fresh_server_mission_progress'])


def _report_local_action(service, condition, before, room=None):
    """One proven local action adds exactly one to its current eligible tasks."""
    if condition not in (37, 312):
        raise ValueError('此动作不允许本地任务上报。')
    current = service.read('MissionInfo')
    _same_cycle(service, before, current, 'Local mission action')
    prior = {_key(m):m for m, _, _ in _missions(service, before, condition, pending=True)}
    updates = []
    desired = {}
    for mission, row, _ in _missions(service, current, condition, pending=True):
        previous = prior.get(_key(mission))
        if previous is None:
            continue
        if mission.value < previous.value:
            raise WorkflowFailure('Local mission progress regressed')
        # The server may already have counted the action. Never add twice.
        if mission.value > previous.value:
            continue
        value = mission.value + 1
        updates.append(dict(group_id=mission.group_id, id=mission.id, value=value, event_id=0))
        desired[_key(mission)] = value
    if not updates:
        return current, []
    _mutation(service, 'MissionUpdate', update_info=updates,
              _context=dict(condition=condition, before=_encode(current),
                            room=_encode(room) if room is not None else None))
    post = observe_after('Local mission action', lambda:service.read('MissionInfo'))
    _same_cycle(service, before, post, 'Local mission action')
    by_key = {_key(m):m for m in post.mission_info}
    if any(k not in by_key or by_key[k].value < value for k, value in desired.items()):
        raise WorkflowFailure('Local mission absolute progress postcheck', reconciliation_required=True)
    service.verified('routine_local_mission', {},
                     ['real_menu_or_room_loaded', 'same_daily_weekly_period',
                      'server_progress_reached_exact_action_absolute_target'])
    return post, updates


def _recommended(service, seen):
    own = int(getattr(service.api.client, 'owner_index', 0) or 0)
    if own <= 0:
        raise ValueError('当前账号标识未确认，请先刷新登录状态。')
    result = []
    # Both lists are real current server recommendations; no captured IDs.
    for kind in (1, 0):
        info = service.read('MyRoomSearchRecommend', type=kind)
        for room in info.room_info:
            owner = room.owner_index
            if owner > 0 and owner != own and owner not in seen and owner not in result:
                result.append(owner)
    return result


def _load_room(service, owner):
    info = service.read('MyRoomUserInfo', target_owner_index=owner, all=True)
    room = info.room_info
    if room.owner_index != owner or room.primary_my_room_id <= 0:
        return None
    return room


def _visit(service, before):
    current = before
    events = []
    seen = set()
    for _ in range(MAX_RECOMMEND_READS // 2):
        for owner in _recommended(service, seen):
            seen.add(owner)
            if _stopped(service):
                return _result(service, 'daily_room_visit', before, current, events, '用户停止，保留当前进度。', stopped=True)
            if not _missions(service, current, 312, pending=True):
                return _result(service, 'daily_room_visit', before, current, events)
            if len(events) >= MAX_ROOM_ACTIONS:
                return _result(service, 'daily_room_visit', before, current, events, '已到本次拜访次数上限。')
            room = _load_room(service, owner)
            if room is None:
                continue
            current, updates = _report_local_action(service, 312, current, room)
            events.append(dict(action='room_visit', target_owner_index=str(owner), updates=updates))
    return _result(service, 'daily_room_visit', before, current, events,
                   '本次推荐列表没有更多可确认加载的他人小屋。')


def month_start_ms(now):
    """Installed IsBeforeCurrentMonthStart boundary, expressed in UTC millis."""
    if type(now) is not int or now <= 0:
        raise ValueError('缺少服务器当前时间。')
    return int(datetime.fromtimestamp(now/1000, timezone.utc).replace(
        day=1, hour=0, minute=0, second=0, microsecond=0).timestamp()*1000)


def _like(service, before):
    current = before
    events = []
    seen = set()
    for _ in range(MAX_RECOMMEND_READS // 2):
        for owner in _recommended(service, seen):
            seen.add(owner)
            if _stopped(service):
                return _result(service, 'daily_room_like', before, current, events, '用户停止，保留已确认增加的人气。', stopped=True)
            if not _missions(service, current, 36, pending=True):
                return _result(service, 'daily_room_like', before, current, events)
            if len(events) >= MAX_ROOM_ACTIONS:
                return _result(service, 'daily_room_like', before, current, events, '已到本次人气操作上限。')
            room = _load_room(service, owner)
            if room is None:
                continue
            now = service.read('ServerNowTime').server_time
            start = month_start_ms(now)
            if room.my_room_like_date >= start:
                continue
            # Refresh task state immediately before the mutation as another
            # client may have completed it while recommendations were loading.
            fresh = service.read('MissionInfo')
            _same_cycle(service, current, fresh, 'Room like')
            current = fresh
            if not _missions(service, current, 36, pending=True):
                return _result(service, 'daily_room_like', before, current, events)
            response = _mutation(service, 'MyRoomLike', target_owner_index=owner,
                _context=dict(condition=36, before=_encode(current), room=_encode(room), now=now))
            post_room = observe_after('Room like', lambda:_load_room(service, owner))
            post = observe_after('Room like', lambda:service.read('MissionInfo'))
            _same_cycle(service, before, post, 'Room like')
            if (not start <= response.date <= now+60000 or post_room.my_room_like_date != response.date
                    or response.total_count < room.my_room_like_count+1
                    or post_room.my_room_like_count < response.total_count):
                raise WorkflowFailure('Room like receipt postcheck', reconciliation_required=True)
            previous = {_key(m):m.value for m, _, _ in _missions(service, current, 36, pending=True)}
            after = {_key(m):m.value for m in post.mission_info}
            if any(after.get(k, -1) < value+1 for k, value in previous.items()):
                raise WorkflowFailure('Room like mission postcheck', reconciliation_required=True)
            service.verified('daily_room_like', {},
                ['current_recommended_other_owner', 'not_liked_this_month',
                 'like_date_and_total_confirmed', 'mission_progress_increased'])
            events.append(dict(action='room_like', target_owner_index=str(owner),
                               date=str(response.date), total_count=response.total_count))
            current = post
    return _result(service, 'daily_room_like', before, current, events,
                   '本次推荐目标已在本月增加过人气，或没有更多可访问的小屋；待下次推荐或手动完成。')


def _explore(service, before):
    """Settle only a genuinely fulfilled, server-returned accepted quest stage."""
    current = before
    events = []
    table = service.tables.rows('TodayQuestTable')
    quests = service.read('TodayQuestInfo')
    stopped = False
    for _ in range(MAX_EXPLORE_SETTLEMENTS):
        if _stopped(service):
            stopped = True
            break
        selected = next(((q, table.get(q.id)) for q in quests.quest_info
                         if table.get(q.id) is not None and table[q.id].type == 2
                         and table[q.id].conditionCount > 0 and q.value >= table[q.id].conditionCount
                         and q.pack_id > 0 and q.pack_id == table[q.id].packId
                         and q.id not in quests.clear_quest_ids), None)
        if selected is None or quests.today_end_time <= 0:
            break
        quest, row = selected
        receipt = _mutation(service, 'QuestClear', quest_id=quest.id, pack_id=quest.pack_id,
                            _context=dict(condition=1, before=_encode(current), quest=_encode(quest),
                                          quests=_encode(quests)),
                            quest_opt=quest.quest_opt, is_quick_play=False)
        post = observe_after('Weekly exploration settlement', lambda:service.read('TodayQuestInfo'))
        mission_post = observe_after('Weekly exploration settlement', lambda:service.read('MissionInfo'))
        _same_cycle(service, before, mission_post, 'Weekly exploration settlement')
        cleared = quest.id in post.clear_quest_ids
        advanced = (row.nextQuestId > 0 and not any(q.id==quest.id for q in post.quest_info)
                    and any(q.id==row.nextQuestId and q.pack_id==quest.pack_id for q in post.quest_info))
        if receipt.clear_quest_id != quest.id or not (cleared or advanced):
            raise WorkflowFailure('Weekly exploration stage postcheck', reconciliation_required=True)
        service.verified('daily_explore_settlement', {},
            ['accepted_stage_server_value_met_design_target', 'normal_clear_without_quickplay',
             'clear_receipt_and_followup_stage_confirmed'])
        events.append(dict(action='exploration_settlement', quest_id=quest.id,
                           pack_id=quest.pack_id, next_quest_id=row.nextQuestId))
        current, quests = mission_post, post
        if not _missions(service, current, 1, pending=True):
            break
    return _result(service, 'daily_explore', before, current, events,
        '只结算真实已达标阶段；剩余探索需要在游戏内完成对话、地图收集或战斗，未伪造进度。'
        if _missions(service, current, 1, pending=True) else '', stopped=stopped)


def _run_daily(service, name, values=None):
    if name not in ACTIONS or values not in (None, {}):
        raise ValueError('未知日周常缺项动作，或包含不支持的参数。')
    ledger = getattr(getattr(getattr(service, 'api', None), 'client', None), 'rows', None)
    service._routine_action_start = len(ledger) if isinstance(ledger, list) else None
    before = service.read('MissionInfo')
    condition = ACTIONS[name][0]
    if not _missions(service, before, condition, pending=True):
        return _result(service, name, before, before, [])
    if name == 'daily_arcade_menu':
        service.read('MiniGameHubInfo')
        post, updates = _report_local_action(service, condition, before)
        return _result(service, name, before, post,
                       [dict(action='arcade_menu_visit', updates=updates)])
    if name == 'daily_room_visit':
        return _visit(service, before)
    if name == 'daily_room_like':
        return _like(service, before)
    return _explore(service, before)


def _exploration_catalog(service):
    """Older settlement-only adapters do not carry pack-local source tables."""
    tables=getattr(service,'tables',None)
    return hasattr(tables,'pool') and isinstance(getattr(tables,'databases',None),dict)


def run(service, name, values=None):
    if name=='exploration_quest':
        from assistant_exploration import run_exploration
        return run_exploration(service,values)
    if name=='daily_explore'and _exploration_catalog(service):
        if values not in(None,{}):raise ValueError('探索不接受伪造任务进度或额外参数。')
        from assistant_exploration import run_exploration
        return run_exploration(service)
    result = _run_daily(service, name, values)
    if name not in ('daily_arcade_menu', 'daily_room_visit'):
        return result
    from routine_mission_events import run as run_events, supported
    if not supported(service) or result.get('partial'):
        return result
    before = service.read('MissionInfo')
    extra = run_events(service, ACTIONS[name][0], before)
    result['events'].extend(extra['events'])
    result['items'].extend(extra['items'])
    result.update(changed=bool(result['events']), skipped=not result['events'],
                  incomplete=result['incomplete'] or extra['incomplete'], partial=extra['partial'])
    if extra['events'] or extra['items']:
        result['status'] = 'partial' if result['incomplete'] else 'completed' if result['events'] else result['status']
        result['reason'] = ('已按当前日程及通行证资格推进本地动作；奖励留在末尾领取。'
                            if not extra['incomplete'] else '仍有未解锁或未达标活动任务，保留其真实状态。')
        result['checks'].extend(['current_event_and_pass_gate', 'event_schedule_and_day_checked'])
    return result


def routine_case(case):
    """Bind a recovery to the latest durable interrupted daily atomic send."""
    from assistant_recovery import RecoveryCondition, read_rows
    directory = Path(case.get('evidence', '')).resolve()
    rows = read_rows(case)
    if case.get('name') not in ('daily_run', 'daily_resume'):
        if case.get('name') not in {*ACTIONS,'exploration_quest'}:
            raise RecoveryCondition('该操作不是日周常缺项动作。')
        return dict(case, evidence=str(directory)), rows, None
    from assistant_daily import load_daily_checkpoint
    checkpoint = load_daily_checkpoint(directory)
    if Path(checkpoint['_checkpoint_path']).parent.resolve() != directory:
        raise RecoveryCondition('日常已有更新的续跑记录，请核对最新操作。')
    steps = [s for s in checkpoint['steps'] if s['status'] in ('running', 'uncertain')]
    if len(steps) != 1 or steps[0]['name'] not in ACTIONS:
        raise RecoveryCondition('没有唯一的日周常缺项中断步骤。')
    step = steps[0]
    start = step.get('operation_start', step.get('ledger_start'))
    proof = step.get('proof') or {}
    end = proof.get('end', len(rows))
    if type(start) is not int or type(end) is not int or not 0 <= start <= end <= len(rows):
        raise RecoveryCondition('日常缺项账本区间不完整，继续保留锁。')
    return dict(case, name=step['name'], evidence=str(directory)), rows[start:end], start


def reconcile_routine(service, case):
    """Read-only reconciliation of a received final action; never resend it."""
    from assistant_recovery import RecoveryCondition, read_rows
    original_case=case
    case, rows, boundary = routine_case(case)
    if case['name']in('daily_explore','exploration_quest')and(Path(case['evidence'])/'exploration-action.private.json').is_file():
        from assistant_exploration import reconcile_exploration
        return reconcile_exploration(service,original_case)
    directory = Path(case['evidence'])
    current_context = getattr(service.api.client, 'state_context', {})
    if (not isinstance(current_context, dict)
            or any(not case.get(k) or not current_context.get(k)
                   or case[k] != current_context[k] for k in ('account', 'data_version'))):
        raise RecoveryCondition('原操作账号或数据版本缺失／不一致，继续保留锁。')
    unknown = [r for r in rows if r.get('path', '').lstrip('/') not in READS]
    if not unknown:
        return dict(resolved=True, not_started=True, name=case['name'], mutation_requests_sent=0,
                    incomplete=True, remaining=None,
                    validation='原步骤只做过查询，没有发送日周常进度或人气变更。')
    source = directory/JOURNAL_NAME
    if not source.is_file():
        raise RecoveryCondition('缺少日周常原动作检查点，继续保留锁。')
    journal = json.loads(source.read_text(encoding='utf-8'))
    if (journal.get('schema') != 1
            or any(journal.get(k) != current_context[k] or journal.get(k) != case[k]
                   for k in ('account', 'data_version'))
            or journal.get('owner_index') != str(getattr(service.api.client, 'owner_index', ''))):
        raise RecoveryCondition('原账号、数据版本或小屋主人标识不一致，继续保留锁。')
    start = journal.get('ledger_start')
    action_start = journal.get('action_start')
    all_rows = read_rows(case)
    if type(start) is not int or not 0 <= start < len(all_rows) or boundary is not None and start != boundary:
        raise RecoveryCondition('原动作与当前日常单发边界不一致。')
    if type(action_start) is not int or not 0 <= action_start <= start:
        raise RecoveryCondition('原动作缺少本次实际执行的前查范围。')
    rows = all_rows[start:start+len(rows)] if boundary is not None else all_rows[start:]
    mutations = [r for r in rows if r.get('path', '').lstrip('/') not in READS]
    if len(mutations) != 1 or mutations[0].get('path') != '/'+str(journal.get('operation')):
        raise RecoveryCondition('原动作区间包含其他变更或缺少唯一单发记录。')
    mutation = mutations[0]
    transport = mutation.get('transport', {})
    if not (mutation.get('status')=='returned' and mutation.get('decoded') is True
            and transport.get('http_status')==200 and transport.get('error_type')==0):
        raise RecoveryCondition('原变更没有已解码成功回执；继续保留锁，不重发。')

    def original(row, *, request=False):
        prefix = row.get('prefix', '')
        if not prefix or Path(prefix).name != prefix:
            raise RecoveryCondition('原请求证据路径无效。')
        name = row.get('path', '').lstrip('/')
        suffix = '.request.private.pb' if request else '.response.private.pb'
        return getattr(pb, name+('Request' if request else 'Response')).FromString(
            (directory/(prefix+suffix)).read_bytes())

    request = original(mutation, request=True)
    request.ClearField('seq')
    expected = getattr(pb, journal['operation']+'Request')(**journal['request'])
    if (request.SerializeToString(deterministic=True) != expected.SerializeToString(deterministic=True)
            or hashlib.sha256(request.SerializeToString(deterministic=True)).hexdigest() != journal['request_sha256']):
        raise RecoveryCondition('原请求与动作检查点不一致。')
    condition = ACTIONS[case['name']][0]
    context = journal.get('context') or {}
    if context.get('condition') != condition:
        raise RecoveryCondition('原动作任务条件与中断步骤不一致。')
    before = _decode(context['before'], pb.MissionInfoResponse)
    # The persisted precondition must be an actual successful query from this
    # operation's source ledger, rather than a locally invented mission value.
    def certain(row):
        transport = row.get('transport', {})
        return (row.get('status')=='returned' and row.get('decoded') is True
                and transport.get('http_status')==200 and transport.get('error_type')==0)

    preceding = all_rows[action_start:start]
    matching = [r for r in preceding if r.get('path')=='/MissionInfo' and certain(r)]
    if not matching or not any(original(r) == before for r in matching):
        raise RecoveryCondition('原任务前查缺少相同的服务器回执。')
    after = service.read('MissionInfo')
    _same_cycle(service, before, after, 'Routine recovery')
    if context.get('event_scope'):
        from routine_mission_events import reconcile
        return dict(reconcile(service, journal, request, original, preceding), name=case['name'])
    pending = {_key(m):(m, row) for m, row, _ in _missions(service, before, condition, pending=True)}
    if not pending:
        raise RecoveryCondition('原动作没有当前未达标的对应任务。')
    result_checks = ['original_single_success_receipt', 'same_account_and_data_version',
                     'same_daily_weekly_period', 'no_mutation_resend']
    by_key = {_key(m):m for m in after.mission_info}
    if journal['operation']=='MissionUpdate' and condition in (37,312):
        if not request.update_info:
            raise RecoveryCondition('原任务上报列表为空。')
        for update in request.update_info:
            candidates=[(k,m,row) for k,(m,row) in pending.items()
                        if k[1:]==(update.group_id,update.id)]
            if (update.event_id or len(candidates)!=1 or update.value != candidates[0][1].value+1
                    or candidates[0][0] not in by_key or by_key[candidates[0][0]].value < update.value):
                raise RecoveryCondition('当前任务值未满足原动作的绝对值上报。')
        proof_name = 'MiniGameHubInfo' if condition==37 else 'MyRoomUserInfo'
        proofs = [r for r in preceding if r.get('path')=='/'+proof_name and certain(r)]
        if not proofs:
            raise RecoveryCondition('缺少原菜单或小屋实际加载证据。')
        if condition==312:
            room = _decode(context['room'], pb.MyRoomUserInfo)
            if room.owner_index==int(journal['owner_index']) or room.primary_my_room_id<=0 or not any(
                    original(r).room_info==room and original(r,request=True).target_owner_index==room.owner_index for r in proofs):
                raise RecoveryCondition('原他人小屋加载证据不一致。')
        result_checks.append('local_action_absolute_progress_confirmed')
    elif journal['operation']=='MyRoomLike' and condition==36:
        room = _decode(context['room'], pb.MyRoomUserInfo)
        receipt = original(mutation)
        post_room = _load_room(service, request.target_owner_index)
        now = service.read('ServerNowTime').server_time
        start_month = month_start_ms(context['now'])
        if (room.owner_index!=request.target_owner_index or room.owner_index==int(journal['owner_index'])
                or room.my_room_like_date>=start_month or receipt.date<start_month or receipt.date>now
                or post_room is None or post_room.my_room_like_date!=receipt.date
                or receipt.total_count<room.my_room_like_count+1
                or post_room.my_room_like_count<receipt.total_count
                or any(k not in by_key or by_key[k].value<m.value+1 for k,(m,_) in pending.items())):
            raise RecoveryCondition('原人气回执、月份、目标房间或任务进度未核对一致。')
        result_checks.append('original_monthly_like_and_mission_progress_confirmed')
    elif journal['operation']=='QuestClear' and condition==1:
        quest = _decode(context['quest'], pb.QuestDBInfo)
        quests = _decode(context['quests'], pb.TodayQuestInfoResponse)
        row = service.tables.rows('TodayQuestTable').get(quest.id)
        post = service.read('TodayQuestInfo')
        receipt = original(mutation)
        if (row is None or row.type!=2 or row.conditionCount<=0 or quest.value<row.conditionCount
                or not any(q==quest for q in quests.quest_info) or quest.id in quests.clear_quest_ids
                or quest.pack_id!=row.packId or request.quest_id!=quest.id or request.pack_id!=quest.pack_id
                or request.quest_opt!=quest.quest_opt or request.is_quick_play or receipt.clear_quest_id!=quest.id
                or not (quest.id in post.clear_quest_ids or row.nextQuestId>0
                        and not any(q.id==quest.id for q in post.quest_info)
                        and any(q.id==row.nextQuestId and q.pack_id==quest.pack_id for q in post.quest_info))):
            raise RecoveryCondition('原探索达标值、普通结算回执或当前后续阶段未确认。')
        result_checks.append('original_earned_quest_stage_settled')
    else:
        raise RecoveryCondition('原变更类型与当前日周常缺项动作不匹配。')
    items = _summary(service, after, condition)
    remaining = max((i['remaining'] for i in items if i['status'] in ('pending','locked')), default=0)
    return service.verified('routine_recovery', dict(resolved=True, name=case['name'],
        incomplete=bool(remaining), remaining=remaining, items=items,
        mutation_requests_sent=0, checks=result_checks,
        validation='已只读核对原单发成功回执与当前状态；未重发浏览、拜访、人气或探索结算。'), result_checks)


def resolve_routine_step(checkpoint, *, evidence, outcome, result):
    """Independently replay raw read-only proof before resolving a daily step."""
    pending=[s for s in checkpoint.get('steps',[])if s.get('status')in('running','uncertain')]
    if(len(pending)==1 and pending[0]['name']=='daily_explore'
        and(Path(checkpoint['_checkpoint_path']).parent/'exploration-action.private.json').is_file()):
        if isinstance(result,dict)and result.get('exploration_battle'):
            from assistant_exploration import resolve_exploration_battle_step
            return resolve_exploration_battle_step(checkpoint,evidence=evidence,outcome=outcome,result=result)
        from assistant_exploration import resolve_exploration_step
        return resolve_exploration_step(checkpoint,evidence=evidence,outcome=outcome,result=result)
    from types import SimpleNamespace as NS
    from game_catalog import NameCatalog
    from assistant_daily import (DailyPlanError, _step_proof, _digest, _now, _save,
                                 summarize_daily, _protobuf, _certain)
    if outcome != 'completed' or not isinstance(result, dict) or result.get('resolved') is not True or result.get('mutation_requests_sent') != 0:
        raise DailyPlanError('日周常核对必须成功且没有重发变更，不能直接跳过。')
    unresolved = [s for s in checkpoint['steps'] if s['status'] in ('running','uncertain')]
    if len(unresolved) != 1 or unresolved[0]['name'] not in ACTIONS:
        raise DailyPlanError('没有唯一的日周常缺项中断步骤。')
    step = unresolved[0]
    source_path = Path(checkpoint['_checkpoint_path'])
    before_bytes = source_path.read_bytes()
    original = source_path.parent.resolve()
    recovery = Path(evidence).resolve()
    if original == recovery:
        raise DailyPlanError('日周常核对必须使用独立的新证据目录。')
    if any(not checkpoint.get(k) for k in ('account','data_version')):
        raise DailyPlanError('日常缺少原账号或数据版本。')
    original_rows = json.loads((original/'ledger.private.json').read_text(encoding='utf-8'))
    recovered = json.loads((recovery/'ledger.private.json').read_text(encoding='utf-8'))
    if any(r.get('path','').lstrip('/') not in READS or not _certain(r) for r in recovered):
        raise DailyPlanError('日周常核对包含变更或未确认的查询。')
    start = (step.get('proof') or {}).get('start', step.get('ledger_start'))
    end = (step.get('proof') or {}).get('end', len(original_rows))
    if type(start) is not int or type(end) is not int or not 0 <= start <= end <= len(original_rows):
        raise DailyPlanError('原步骤的账本范围无效。')
    if step.get('proof'):
        _step_proof(step)
    operation_start = step.get('operation_start', start)
    if type(operation_start) is not int or not start <= operation_start <= end:
        raise DailyPlanError('日周常缺少最后单发的准确边界。')
    journal_path = original/JOURNAL_NAME
    journal = json.loads(journal_path.read_text(encoding='utf-8')) if journal_path.is_file() else {}
    cursor = 0

    def read(name, **params):
        nonlocal cursor
        if name not in READS or cursor >= len(recovered):
            raise DailyPlanError('缺少日周常核对的当前后查证据。')
        row = recovered[cursor]
        if row.get('path') != '/'+name:
            raise DailyPlanError('日周常核对查询顺序不一致。')
        saved = _protobuf(recovery, row, request=True)
        saved.ClearField('seq')
        expected = getattr(pb, name+'Request')(**params)
        if saved != expected:
            raise DailyPlanError('日周常当前后查参数与原目标不一致。')
        cursor += 1
        return _protobuf(recovery, row)

    replay = NS(tables=NameCatalog().tables, read=read, pending=False,
        api=NS(client=NS(owner_index=int(journal.get('owner_index') or 0),
                         login_context=(journal.get('context') or {}).get('login_context',{}),
                         state_context={k:checkpoint[k] for k in ('account','data_version')})),
        verified=lambda name, value, checks=None:value)
    case = dict(name='daily_run', evidence=str(original),
                **{k:checkpoint[k] for k in ('account','data_version')})
    try:
        verified = reconcile_routine(replay, case)
    except (ValueError, WorkflowFailure, KeyError, TypeError, OSError) as exc:
        raise DailyPlanError('日周常原回执与当前后查未能独立核对，继续保留原状态。') from exc
    if cursor != len(recovered) or any(result.get(k) != verified.get(k)
            for k in ('resolved','name','not_started','incomplete','remaining')):
        raise DailyPlanError('恢复结果与原始 protobuf 后查不一致。')
    checks = dict(original_step_proof_integrity=True, last_atomic_operation_bound=True,
                  original_identity_confirmed=True, current_business_postconditions_verified=True,
                  no_mutations_replayed=True)
    prior = {k:deepcopy(step.get(k)) for k in ('status','result','result_hash','proof','mutation_count')}
    proof = dict(evidence=str(original), start=start, end=end,
                 ledger_hash=_digest(original_rows[start:end]))
    recovery_proof = dict(evidence=str(recovery), start=0, end=len(recovered), ledger_hash=_digest(recovered))
    resolution = dict(operation='routine_tasks', outcome='completed', checks=checks, proof=recovery_proof,
                      original_state=prior, resolved_at=_now())
    claim = dict(source=str(source_path), evidence=str(recovery), outcome='completed',
                 original_checkpoint_hash=hashlib.sha256(before_bytes).hexdigest())
    claim_path = original/('daily-resolution-'+step['name']+'.private.json')
    try:
        with claim_path.open('x', encoding='utf-8') as stream:
            json.dump(claim, stream, ensure_ascii=False, indent=2)
            stream.flush();os.fsync(stream.fileno())
    except FileExistsError:
        if json.loads(claim_path.read_text(encoding='utf-8')) != claim:
            raise DailyPlanError('该日周常步骤已有其他恢复记录。')
    if source_path.read_bytes() != before_bytes:
        raise DailyPlanError('恢复期间日常检查点已变化，未覆盖新记录。')
    remaining = verified.get('remaining')
    resumable = verified.get('not_started') or verified.get('incomplete') or remaining is None
    step.update(status='partial' if resumable else 'completed', proof=proof,
        resolution=resolution, finished_at=_now(), operation_start=end,
        mutation_count=sum(r.get('path','').lstrip('/') not in READS for r in original_rows[start:end]),
        reason='原单发已核对，可继续剩余任务。' if resumable else '当前日周常任务进度已通过服务器后查。',
        result=dict(recovery=result, checks=checks, outcome='completed', incomplete=bool(resumable)))
    step['result_hash'] = _digest(step['result'])
    checkpoint.setdefault('resolutions', []).append(resolution)
    checkpoint.update(status='paused', reason='日周常原动作已核对，可以继续原计划。')
    _save(checkpoint)
    return dict(operation='routine_tasks', outcome='completed', step=step['name'],
                remaining=remaining, incomplete=bool(resumable), checks=checks,
                summary=summarize_daily(checkpoint), checkpoint=checkpoint['_checkpoint_path'])
