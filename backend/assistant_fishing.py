"""Collect the fishing trap's server-generated catch, preserving fish by default.

Client 2.39.10: AvatarFishTrapResultPopupUI 0600F418/0600F42A/0600F42B;
request builder 0600735A. Boat frequency and accumulation cap use current tables.
"""
from assistant_daily_rewards import checked


def fishing_details(info, trap, items, tables, now, capacity=None, auto_sell=False):
    fish = info.fish_info
    boat = tables.rows('FishingBoatTable').get(fish.boat_level)
    config = next(iter(tables.rows('FishingDefaultTable').values()), None)
    frequency = boat.fishTrapFrequency if boat else 0
    cap = config.fishTrapMaxTime if config else 0
    receipt = trap.trap_reward_receipt_time
    elapsed = min(max(0, now-receipt), cap*1000) if receipt > 0 and cap > 0 else 0
    available = bool(frequency > 0 and receipt > 0 and now > receipt
                     and elapsed >= frequency*1000 and trap.fish_trap_info)
    reason = '当前可领取捕鱼装置累计收益。'
    if fish.boat_level <= 0 or frequency <= 0 or receipt <= 0:
        reason = '捕鱼装置尚未开启，请先在游戏内开启并升级渔船。'
    elif now <= 0 or receipt > now:
        reason = '服务器时间尚未确认，请重新同步。'
    elif not available:
        reason = '捕鱼装置正在累积收益，当前没有可领取的鱼。'
    can_collect = available
    inventory_full = capacity is not None and len(items.fish_info) >= capacity
    if available and inventory_full and not auto_sell:
        available = False
        reason = '鱼仓已满，请先在游戏内整理鱼仓，再领取捕鱼收益。'
    return dict(eligible=available, can_collect=can_collect, inventory_full=inventory_full,
                reason=reason, fish_count=len(trap.fish_trap_info),
                total_add_exp=trap.total_add_exp, level=fish.level, exp=fish.exp,
                after_level=trap.after_level, after_exp=trap.after_exp, boat_level=fish.boat_level,
                inventory_count=len(items.fish_info), inventory_capacity=capacity,
                receipt_time=str(receipt), next_catch_time=str(receipt+frequency*1000) if receipt > 0 and frequency > 0 else None,
                frequency_seconds=frequency, max_accumulation_seconds=cap,
                accumulated_seconds=elapsed//1000, full=bool(cap > 0 and elapsed >= cap*1000),
                auto_sell=auto_sell)


def claim_fishing(service, *, auto_sell=False):
    info = service.read('FishingInfo')
    before = service.read('FishingTrapInfo')
    inventory = service.read('FishingItemInfo')
    now = service.read('ServerNowTime').server_time
    gate = fishing_details(info, before, inventory, service.tables, now,
                           getattr(service.api.client, 'fishing_capacity', None),auto_sell)
    if not gate['eligible']:
        return dict(skipped=True, reason=gate['reason'], fishing=gate)
    response = service.mutation('FishingTrapCumulativeReward', is_auto_sell_enabled=auto_sell)
    post = service.read('FishingTrapInfo')
    after = service.read('FishingInfo')
    items = service.read('FishingItemInfo')
    post_now = service.read('ServerNowTime').server_time
    checked(before.trap_reward_receipt_time < response.trap_reward_receipt_time <= post_now
            and post_now >= now and post.trap_reward_receipt_time == response.trap_reward_receipt_time,
            'Fishing trap receipt timestamp postcheck')
    checked(response.level > 0 and response.exp >= 0 and response.total_add_exp >= 0
            and (after.fish_info.level, after.fish_info.exp) == (response.level, response.exp)
            and response.level >= info.fish_info.level,
            'Fishing trap experience postcheck')
    checked(response.HasField('reward_info'), 'Fishing trap reward receipt')
    prior = {f.inven_index: f for f in inventory.fish_info}
    current = {f.inven_index: f for f in items.fish_info}
    gained = {f.inven_index: f for f in response.reward_info.fish_info}
    checked(len(prior) == len(inventory.fish_info) and len(current) == len(items.fish_info)
            and len(gained) == len(response.reward_info.fish_info)
            and all(i > 0 for i in gained) and not (prior.keys() & gained.keys())
            and current.keys() == prior.keys() | gained.keys()
            and all(current[i] == f for i, f in {**prior, **gained}.items()),
            'Fishing trap inventory postcheck')
    fishing_coin = sum(i.item_count for i in response.reward_info.item_info if i.type==54)
    if auto_sell:
        checked(not gained and fishing_coin > 0,'Fishing trap auto-sale receipt')
    # Fish previews can change at a production boundary. Validate the actual
    # server receipt instead of requiring the earlier preview to be identical.
    return service.verified('fishing_claim', service.export(dict(response=response, post=post,
        fishing=fishing_details(after, post, items, service.tables, post_now,
                               getattr(service.api.client, 'fishing_capacity', None),auto_sell),
        collected_fish=len(gained), gained_exp=response.total_add_exp, fishing_coin=fishing_coin, auto_sell=auto_sell)),
        ['trap_receipt_time_advanced', 'current_fishing_level_and_exp_confirmed',
         'trap_sale_reward_and_existing_inventory_preserved' if auto_sell
         else 'reward_fish_present_and_existing_inventory_preserved'])


def reconcile_fishing_refresh(api, case, rows, catalog, readonly):
    """A lost receipt can be resolved by an advanced server collection time.

No reward is reconstructed and no mutation is replayed. Preserve the original
ledger and use fresh trap, experience and inventory observations for recovery.
"""
    from pathlib import Path
    from assistant_recovery import RecoveryCondition
    from assistant_daily import _protobuf
    directory = Path(case['evidence'])
    mutations = [(i,r) for i,r in enumerate(rows) if r.get('path','').lstrip('/') not in readonly
                 and r.get('path') != '/LoginUser']
    if len(mutations) != 1 or mutations[0][1].get('path') != '/FishingTrapCumulativeReward':
        raise RecoveryCondition('原捕鱼记录不是一次独立领取，请核对原操作。')
    at, row = mutations[0]
    names = ['FishingInfo','FishingTrapInfo','FishingItemInfo','ServerNowTime']
    if [r.get('path') for r in rows[:at]] != ['/'+n for n in names]:
        raise RecoveryCondition('原捕鱼领取缺少完整前查，不能核对。')
    request = _protobuf(directory, row, request=True)
    auto_sell=case.get('parameters',{}).get('auto_sell',False)
    if request.is_auto_sell_enabled != auto_sell:
        raise RecoveryCondition('原捕鱼请求的自动出售设置与本次核对不一致。')
    info, before, inventory, clock = [_protobuf(directory, r) for r in rows[:at]]
    gate = fishing_details(info, before, inventory, catalog.tables, clock.server_time,auto_sell=auto_sell)
    if not gate['eligible']:
        raise RecoveryCondition('原捕鱼前查未确认领取条件。')
    post = api.call('FishingTrapInfo')
    after = api.call('FishingInfo')
    items = api.call('FishingItemInfo')
    now = api.call('ServerNowTime')
    if any(v is None for v in (post,after,items,now)):
        raise RecoveryCondition('当前捕鱼状态刷新未完成，请重新核对。')
    if not (before.trap_reward_receipt_time < post.trap_reward_receipt_time <= now.server_time
            and now.server_time >= clock.server_time):
        raise RecoveryCondition('当前服务器领取时间尚未推进，暂未确认原领取结果；可稍后再次核对。')
    prior = {f.inven_index:f for f in inventory.fish_info}
    current = {f.inven_index:f for f in items.fish_info}
    if not (len(prior)==len(inventory.fish_info) and len(current)==len(items.fish_info)
            and (prior.keys()==current.keys() if auto_sell else prior.keys()<current.keys())
            and all(current[i]==f for i,f in prior.items())
            and all(i>0 for i in current.keys()-prior.keys())
            and (after.fish_info.level,after.fish_info.exp) >= (info.fish_info.level,info.fish_info.exp)):
        raise RecoveryCondition('服务器领取时间已推进，但鱼库存或经验尚未核对一致，请保留原记录继续核对。')
    return dict(resolved=True, name='fishing_claim', mutation_requests_sent=0,
        result=dict(refreshed=True, fishing=fishing_details(after,post,items,catalog.tables,now.server_time,auto_sell=auto_sell),
                    additional_fish_observed=len(current.keys()-prior.keys())),
        validation='服务器领取时间已推进，鱼仓及钓鱼经验已核对；未重发领取，也未重建丢失的随机回包。')
