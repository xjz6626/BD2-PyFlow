"""Single-send daily collection with independent, fresh business postchecks."""
from game_workflows import WorkflowFailure, RewardFlow
from assistant_resources import cafeteria_gate


def checked(condition, phase):
    if not condition:
        raise WorkflowFailure(phase, reconciliation_required=True)


def cafeteria_details(info, notes, tables):
    current = info.cafeteria_info
    waiting = sorted(set(current.daily_regular_costume_id) - set(current.rewarded_daily_regular_costume_id))
    config = next(iter(tables.rows('CafeteriaDefaultTable').values()), None)
    threshold = config.cafeteriaNoteConditionValue if config else None
    ready = [n.costume_id for n in notes.regular_costume_info
             if threshold is not None and n.serve_count >= threshold and not n.is_received_reward]
    return dict(waiting=waiting, note_ready=ready, note_threshold=threshold)


def claim_cafeteria(service, *, received_rewards=None):
    before = service.read('CafeteriaInfo')
    now = service.read('ServerNowTime').server_time
    gate = cafeteria_gate(before, service.tables, now)
    results = []
    if gate['eligible']:
        service.begin()
        response, income_before, income_post = RewardFlow(service.api).cafeteria(before=before)
        results.append(service.verified('cafeteria_income',
            service.export(dict(response=response, before=income_before, post=income_post)),
            ['reward_receipt_time_advanced']))
    else:
        results.append(dict(skipped=True, reason=gate['reason']))
    # Regular customers are independent of accumulated income's minimum time.
    current = service.read('CafeteriaInfo') if gate['eligible'] else before
    notes = service.read('CafeteriaRegularCostumeNoteInfo')
    detail = cafeteria_details(current, notes, service.tables)
    if detail['waiting'] and (received_rewards is None or 'CafeteriaRegularCostumeInteractionAllReward' in received_rewards):
        response = service.mutation('CafeteriaRegularCostumeInteractionAllReward')
        post = service.read('CafeteriaInfo')
        checked(set(detail['waiting']) <= set(response.rewarded_costume_id), 'Cafeteria regular receipt')
        checked(set(detail['waiting']) <= set(post.cafeteria_info.rewarded_daily_regular_costume_id), 'Cafeteria regular postcheck')
        results.append(service.verified('cafeteria_regular', service.export(dict(response=response, post=post)),
                                        ['all_selected_regular_customers_rewarded']))
        notes = service.read('CafeteriaRegularCostumeNoteInfo')
        detail = cafeteria_details(post, notes, service.tables)
    if detail['note_ready'] and (received_rewards is None or 'CafeteriaRegularCostumeNoteAllReward' in received_rewards):
        response = service.mutation('CafeteriaRegularCostumeNoteAllReward')
        post = service.read('CafeteriaRegularCostumeNoteInfo')
        received = {n.costume_id for n in post.regular_costume_info if n.is_received_reward}
        checked(set(detail['note_ready']) <= set(response.reward_received_costume_id) & received, 'Cafeteria notebook postcheck')
        results.append(service.verified('cafeteria_notes', service.export(dict(response=response, post=post)),
                                        ['ready_notebook_rewards_received']))
    return dict(skipped=all(r.get('skipped') for r in results), results=results, regular=detail)


def claim_daily_reward(service, name):
    query, mutation = {'statue': ('SquareRewardInfo', 'SquareReward'),
                       'tower': ('EvilCastleDailyRewardState', 'EvilCastleDailyReward')}[name]
    before = service.read(query)
    if not before.is_obtainable_daily_reward:
        return dict(skipped=True, reason='当前没有可领取的女神像许愿奖励' if name == 'statue' else '当前没有可领取的傲慢之塔每日奖励')
    # Received operations from older builds must retain their original query
    # order when replayed offline; new live claims always record both queries.
    track_missions = name == 'statue' and getattr(service.api.client, '_statue_mission_tracking', True)
    missions_before = service.read('MissionInfo') if track_missions else None
    response = service.mutation(mutation)
    post = service.read(query)
    checked(not post.is_obtainable_daily_reward, mutation + ' postcheck')
    checked(response.HasField('reward_info_bundle'), mutation + ' reward receipt')
    result = dict(response=response, post=post)
    checks = ['daily_reward_no_longer_obtainable', 'reward_receipt_present']
    if missions_before is not None:
        from mission_rules import mission_index
        missions_after = service.read('MissionInfo')
        indexed = mission_index(service.tables)
        def progress(info):
            return [dict(group_type=m.group_type, group_id=m.group_id, id=m.id,
                         value=m.value, target=indexed[(m.group_type,m.group_id,m.id)].conditionValue,
                         claimed=m.is_complete)
                    for m in info.mission_info if (m.group_type,m.group_id,m.id) in indexed
                    and indexed[(m.group_type,m.group_id,m.id)].conditionType == 344]
        actual = progress(missions_after)
        result['mission_progress'] = dict(before=progress(missions_before), after=actual,
            period_changed=(missions_before.daily_mission_reset_time,missions_before.weekly_mission_reset_time) !=
                           (missions_after.daily_mission_reset_time,missions_after.weekly_mission_reset_time))
        result['incomplete'] = any(not m['claimed'] and m['value'] < m['target'] for m in actual)
        result['validation'] = '女神像许愿奖励已核对；任务进度按服务器后查显示，未重复许愿或自行增加次数。'
        checks.append('server_mission_progress_observed')
    return service.verified(name, service.export(result), checks)


def attendance_history_confirmed(before, post, now, post_now):
    """An empty legacy timestamp list is valid; a regressing clock is not."""
    previous_times = set(before.attendance_time)
    current_times = set(post.attendance_time)
    return (now > 0 and post_now >= now and (
        (not previous_times and not current_times)
        or (bool(current_times) and max(current_times) >= max(previous_times, default=0)
            and all(0 < t <= post_now for t in current_times))))


def claim_attendance(service):
    """Claim once; popup stamps are local display state in the current client.

    2.39.10 EventPopupUI.Open -> 0600E951 consumes Attendance's obtained list
    with local history/stamp updates. The old EventReward sender still exists
    in the assembly, but is not part of that active path. Never send it as an
    extra daily reward claim or derive entitlements from calendar days.
    """
    # Keep the recorded prequery order compatible with historical recovery.
    service.read('EventScheduleInfo')
    now=service.read('ServerNowTime').server_time
    if now <= 0:
        raise ValueError('服务器当前时间未确认，请刷新后再领取签到奖励。')
    before=service.read('AttendanceInfo')
    service.read('EventRewardHistory')
    response=service.mutation('Attendance')
    post=service.read('AttendanceInfo')
    post_now=service.read('ServerNowTime').server_time
    # 06019624 accepts an empty historical list; Attendance's independent
    # always/limit/obtained records are handled by 0601961D. Do not invent a
    # timestamp or a new entitlement when both snapshots are empty. Nonempty
    # history still needs a fresh, post-Attendance server-clock upper bound.
    previous_times=set(before.attendance_time)
    current_times=set(post.attendance_time)
    checked(attendance_history_confirmed(before, post, now, post_now),
            'Attendance timestamp postcheck')
    service.verified('attendance',{},['attendance_timestamp_confirmed' if current_times
        else 'attendance_empty_history_confirmed','fresh_post_attendance_server_clock'])
    return service.export(dict(response=response,post=post,stamped=[],
                               stamp_mode='client_local_only',
                               newly_attended=bool(current_times-previous_times)))
