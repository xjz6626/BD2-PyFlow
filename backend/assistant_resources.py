"""Payment/eligibility facts from client 2.38.11, never guessed currency IDs.

Enum 0200046A; QuickBattleUI 12A53; HuntDispatchPopupUI 106C0;
HuntOrAirwayUI 1072E; currency subtraction in the installed account manager.
Only rechargeable types belong in ChargeCostInfo. Stacked wallet currencies
have no independent HTTP query in the audited protocol: label their provenance
honestly and never use an old login balance to authorize a new payment.
"""
from datetime import datetime, timedelta, timezone
from assistant_state import decision


PAIRS = {
    15: dict(name='竞技场券', free_name='免费竞技场券', stack_type=24,
             free_field='pvp_ticket', stack_field='pvp_ticket_stack', maximum='maxFreePvpTicket'),
    21: dict(name='米饭', free_name='免费米饭', stack_type=23,
             free_field='free_hunting_ap', stack_field='bonus_hunting_ap', maximum='huntingApMax'),
    30: dict(name='活动次数', free_name='免费活动次数', stack_type=31,
             free_field='event_ap_free', stack_field='event_ap_stack', maximum='eventApMax'),
    32: dict(name='火把', free_name='免费火把', stack_type=33,
             free_field='free_torch_light_ap', stack_field='torch_light_ap', maximum='torchLightApMax'),
}


DISPATCH_BLOCKED = '开始派遣需实时催化剂钱包和当前场景解锁证据；现有只读协议未提供完整输入，暂不可执行。不会用登录快照授权扣费。'


def cafeteria_gate(info, tables, now):
    """Client A281/BD67: CafeteriaDefault.minRewardTime is in minutes."""
    rows = tables.rows('CafeteriaDefaultTable')
    if not rows:
        return dict(decision('unsupported', '餐厅最短累计时间配置缺失'), eligible=False)
    if info is None or not now or now <= 0:
        missing = ([] if info is not None else ['CafeteriaInfo']) + ([] if now and now > 0 else ['ServerNowTime'])
        return dict(decision('missing_state', '餐厅状态或服务器时间尚未确认', missing=missing), eligible=False)
    row = next(iter(rows.values()))
    receipt = info.cafeteria_info.reward_receipt_time
    unlock = receipt + row.minRewardTime * 60_000
    eligible = info.cafeteria_info.level > 0 and receipt > 0 and now > unlock
    result = decision('available' if eligible else 'unavailable',
                      '' if eligible else '餐厅尚未解锁或累计收益未超过最短 '+str(row.minRewardTime)+' 分钟；未发送领取请求。')
    return dict(result, eligible=eligible, minimum_minutes=row.minRewardTime, next_claim_time=str(unlock))


def hunt_currency(row, tables):
    if row.typeGroupId >= 3:
        sky = tables.rows('SkyWayFieldTable').get((row.typeGroupId, row.typeId))
        if sky is None:
            sky = next((r for r in tables.rows('SkyWayFieldTable').values()
                        if r.groupId == row.typeGroupId and r.id == row.typeId), None)
        if sky is None or sky.apType not in (1, 2):
            raise ValueError('当前设计表缺少已核实的副本支付类型；未发送扫荡请求。')
        return 32 if sky.apType == 2 else 21
    return 21


def free_balances(costs):
    return {c.cost_item_info.type: c.cost_item_info.item_count for c in costs.cost_time_info}


def resource_cards(costs, tables, now, wallet=None):
    default = next(iter(tables.rows('GameDefaultTable').values()))
    records = {c.cost_item_info.type: c for c in costs.cost_time_info}
    result = []
    for kind, spec in PAIRS.items():
        if kind not in records:
            continue
        c = records[kind]
        maximum = getattr(default, spec['maximum'])
        schedules = [s for s in costs.event_schedule_info
                     if s.item_type == kind and s.start_time <= now < s.end_time]
        if schedules:
            maximum = max(s.max_count for s in schedules)
        # Scheduler 1AA28 uses GetRemainDayResetMiliseconds for ALL three.
        # chargeTimePerPvpTicket's name alone is not evidence of minute regen.
        hour, minute, second = map(int, default.dailyResetTime.split(':'))
        kst = datetime.fromtimestamp(now / 1000, timezone.utc) + timedelta(hours=9)
        boundary = kst.replace(hour=hour, minute=minute, second=second, microsecond=0)
        if boundary <= kst:
            boundary += timedelta(days=1)
        next_time = int((boundary - timedelta(hours=9)).timestamp() * 1000)
        recovery = '客户端按每日重置刷新；显示基础补充上限，实际数量可因奖励超过上限'
        entry = dict(type=kind, name=spec['free_name'], count=c.cost_item_info.item_count,
                     max=maximum, last_charge_time=str(c.last_charge_time), recovery=recovery,
                     next_recovery_time=str(next_time) if next_time else None,
                     stack_type=spec['stack_type'], stack_name='可堆叠' + spec['name'],
                     stack_count=None, stack_source='缺少同账号的显式登录钱包快照',
                     stack_current=False, expiry='钱包字段未附有效期，不能据此保证永久',
                     source='ChargeCostInfo 当前服务器响应')
        if wallet and str(spec['stack_type']) in wallet.get('balances', {}):
            entry.update(stack_count=wallet['balances'][str(spec['stack_type'])],
                         stack_source='显式登录快照 · ' + wallet.get('observed_at', ''),
                         stack_current=False)
        result.append(entry)
    return result


def hunt_gate(row, responses, context=None):
    """Source 1072E: clear difficulty AND complete the containing story pack."""
    needed = ['PackInfo', 'SkyWayInfo' if row.groupId == 2 else 'HuntingGroundInfoList']
    missing = [name for name in needed if responses.get(name) is None]
    if missing:
        return decision('missing_state', '缺少当前副本进度，需先补查', missing=missing, context=context)
    packs = {p.id: p for p in responses['PackInfo'].pack_info}
    pack = packs.get(row.packId)
    if pack is None:
        return decision('unavailable', '当前卡带进度中没有对应卡带，尚未确认解锁', context=context)
    if row.groupId == 2:
        sky = next((s for s in responses['SkyWayInfo'].sky_way_info
                    if s.group_id == row.typeGroupId), None) if 'SkyWayInfo' in responses else None
        if not pack.is_pack_complete:
            return decision('unavailable', '对应卡带剧情尚未完成', context=context)
        if sky is None or sky.max_clear_level < row.difficulty:
            return decision('unavailable', '尚未通关此副本难度，暂不可扫荡', context=context)
        return decision('available', context=context)
    ground = next((g for g in responses['HuntingGroundInfoList'].hunting_ground_info
                   if g.pack_id == row.packId), None)
    if ground is None or row.difficulty >= ground.highest_id:
        return decision('unavailable', '尚未通关此狩猎难度，暂不可扫荡', context=context)
    if pack.quest_level > row.difficulty:
        return decision('available', context=context)
    if pack.quest_level != row.difficulty or not pack.is_pack_complete:
        return decision('unavailable', '对应卡带难度剧情尚未完成', context=context)
    if row.difficulty > 0:
        level = next((p for p in responses['PackInfo'].quest_level_info if p.pack_id == row.packId), None)
        # The other client branch uses per-quest completion ratios. Without
        # that full input, do not invent a 100% completion ratio.
        if level is None:
            return decision('missing_state', '较高狩猎难度缺少完整剧情完成度证据',
                            missing=['PackInfo.quest_level_info'], context=context)
        if level.quest_level <= pack.quest_level:
            return decision('unavailable', '较高狩猎难度需完整剧情完成度证据；当前未满足', context=context)
    return decision('available', context=context)


def hunt_eligibility(row, responses):
    """Compatibility for existing callers; new callers retain the full status."""
    result = hunt_gate(row, responses)
    return result['available'], result['reason']


def hunt_plan(row, responses, tables, count=1, context=None):
    if type(count) is not int or not 1 <= count <= 100:
        return decision('unavailable', '扫荡次数必须为 1–100 的整数', context=context, max_count=0)
    try:
        currency = hunt_currency(row, tables)
    except ValueError as exc:
        return decision('unsupported', str(exc), context=context, max_count=0)
    if row.apPerTime <= 0:
        return decision('unsupported', '当前副本单次费用尚未确认', context=context, max_count=0)
    cost = [dict(type=currency, name=PAIRS[currency]['free_name'], count=row.apPerTime * count,
                 unit_count=row.apPerTime, payment_order=0, free_only=True)]
    result = hunt_gate(row, responses, context)
    result.update(expected_cost=cost, max_count=0)
    if not result['available']:
        return result
    costs = responses.get('ChargeCostInfo')
    available = free_balances(costs).get(currency) if costs is not None else None
    if available is None:
        return decision('missing_state', '未取得当前'+PAIRS[currency]['free_name']+'数量',
                        missing=['ChargeCostInfo:'+str(currency)], cost=cost, context=context, max_count=0)
    maximum = max(0, min(100, available // row.apPerTime))
    if count > maximum:
        return decision('unavailable', f'当前{PAIRS[currency]["free_name"]} {available}，本次需要 {cost[0]["count"]}；不会使用堆叠资源或购买。',
                        cost=cost, context=context, max_count=maximum)
    return decision('available', cost=cost, context=context, max_count=maximum)
