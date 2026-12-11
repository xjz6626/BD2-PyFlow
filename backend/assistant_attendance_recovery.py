"""Separate a received Attendance reward from obsolete popup acknowledgements.

No reward amount is reconstructed, no failed acknowledgement is called a
success, and no game mutation is sent. Original protobufs remain untouched.
"""
from pathlib import Path

from assistant_daily_rewards import attendance_history_confirmed
from assistant_recovery import RecoveryCondition


def reconcile_attendance_acknowledgements(api, case, rows, catalog):
    from assistant_daily import _certain, _protobuf

    directory = Path(case['evidence'])
    prefix = ['EventScheduleInfo', 'ServerNowTime', 'AttendanceInfo',
              'EventRewardHistory', 'Attendance', 'AttendanceInfo', 'ServerNowTime']
    if [r.get('path') for r in rows[:7]] != ['/' + name for name in prefix] or len(rows) < 8:
        raise RecoveryCondition('原签到缺少完整的单发回执和独立后查，继续保留记录。')
    if any(not _certain(r) for r in rows[:7]):
        raise RecoveryCondition('签到本身或原始后查尚未确认成功，不能按展示标记恢复。')

    def request(row, allowed=()):
        value = _protobuf(directory, row, request=True)
        if any(field.name not in {'seq', *allowed} for field, _ in value.ListFields()):
            raise RecoveryCondition('原签到请求含有未核对参数，继续保留记录。')
        return value

    for row in rows[:7]:
        request(row)
    schedules, clock, before, history, receipt, original_post, post_clock = [
        _protobuf(directory, row) for row in rows[:7]]
    if not attendance_history_confirmed(before, original_post, clock.server_time, post_clock.server_time):
        raise RecoveryCondition('原签到时间和后查不一致，继续保留记录。')

    valid = {s.id for s in schedules.event_schedule_info if s.event_type in (0, 1)
             and s.is_active and s.start_date <= post_clock.server_time < s.end_date}
    known = {(h.event_schedule_id, h.event_group_id, ident)
             for h in history.history_info for ident in h.reward_id}
    # Match precisely what the old workflow could have acknowledged. Always
    # counts are server-returned, and the controller binds the original tables'
    # data version before entering recovery.
    entitled = {(r.event_schedule_id, r.group_id, r.id)
                for r in receipt.attendance_event_reward_obtain_info}
    for attendance in receipt.attendance_always_info:
        entitled.update((attendance.event_schedule_id, r.groupId, r.id)
                        for r in catalog.tables.rows('AttendanceAlwaysRewardTable').values()
                        if r.groupId == attendance.attendance_group_id
                        and r.attendanceCount <= attendance.attendance_count)
    allowed = {key for key in entitled - known if key[0] in valid}
    attempted = []
    index = 7
    while index < len(rows):
        row = rows[index]
        if row.get('path') != '/EventReward':
            raise RecoveryCondition('签到后包含其他操作，不能按展示标记恢复。')
        sent = request(row, ('event_schedule_id', 'reward_group_id', 'reward_id'))
        key = (sent.event_schedule_id, sent.reward_group_id, sent.reward_id)
        if key not in allowed or key in attempted:
            raise RecoveryCondition('展示标记与原签到获得记录不匹配，继续保留记录。')
        attempted.append(key)
        index += 1
        if not _certain(row):
            if index != len(rows):
                raise RecoveryCondition('未确认展示标记后还有其他请求，继续保留记录。')
            break
        _protobuf(directory, row)  # Require the actual empty acknowledgement.
        if index == len(rows):
            break
        post = rows[index]
        if post.get('path') != '/EventRewardHistory':
            raise RecoveryCondition('原展示标记后查时序不匹配。')
        request(post)
        index += 1
        if not _certain(post):
            if index != len(rows):
                raise RecoveryCondition('未确认展示后查后还有其他请求。')
            break
        observed = _protobuf(directory, post)
        if not any((h.event_schedule_id, h.event_group_id) == key[:2] and key[2] in h.reward_id
                   for h in observed.history_info):
            if index != len(rows):
                raise RecoveryCondition('展示后查不一致且包含后续请求。')
            break

    post = api.call('AttendanceInfo')
    now = api.call('ServerNowTime')
    stamps = api.call('EventRewardHistory')
    if any(value is None for value in (post, now, stamps)):
        raise RecoveryCondition('签到只读核对未完成；请稍后再次核对，不会补发领奖请求。')
    if not attendance_history_confirmed(original_post, post, post_clock.server_time, now.server_time):
        raise RecoveryCondition('当前签到记录或服务器时间尚未核对一致，继续保留记录。')
    current = {(h.event_schedule_id, h.event_group_id, ident)
               for h in stamps.history_info for ident in h.reward_id}
    value = dict(resolved=True, name='attendance', completed=['attendance'],
                 mutation_requests_sent=0, attendance_receipt_confirmed=True,
                 display_acknowledgements_separated=True,
                 acknowledgement_status=[dict(event_schedule_id=key[0], group_id=key[1], id=key[2],
                                              recorded=key in current) for key in attempted],
                 validation='原签到成功回执及当前记录已核对；旧弹窗展示标记不计为领奖，'
                            '未确认的标记仍如实保留，未重发签到或奖励请求。')
    recorder = getattr(api.client, 'record_verified', None)
    if callable(recorder):
        recorder(dict(workflow='attendance', validation=dict(
            level='business_postconditions', checks=['original_attendance_receipt_confirmed',
                'current_attendance_history_confirmed', 'display_acknowledgements_separated'])))
    return value
