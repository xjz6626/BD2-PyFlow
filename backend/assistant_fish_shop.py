"""Fishing inventory, equipment, shop and life-world actions."""
import protos_pb2 as pb
from assistant_daily_rewards import checked
from shop_reward_audit import USER_WALLET_FIELDS


def _wallet(service, kind, phase):
    refresh = getattr(service.api.client, 'managed_refresh_wallet', None)
    if not callable(refresh):
        raise ValueError('当前会话无法实时核对支付余额。')
    user = refresh(phase)
    if not isinstance(user, pb.UserDBInfo):
        raise ValueError('未取得当前钱包。')
    return getattr(user, USER_WALLET_FIELDS[kind])


def _bought(info, group, ident):
    return sum(r.buy_count for r in info.buy_info if (r.groupId, r.id) == (group, ident))


def _shop_limit(row, shop, now):
    if row.purchaseLimitType == 0:
        return None
    if row.purchaseLimitType == 4:
        return max(0, row.purchaseLimitCount - _bought(shop, row.groupId, row.id))
    reset_fields = {1: 'daily_reset_time', 2: 'weekly_reset_time', 3: 'monthly_reset_time'}
    reset = reset_fields.get(row.purchaseLimitType)
    if reset is None or getattr(shop, reset) <= now:
        return 0
    return max(0, row.purchaseLimitCount - _bought(shop, row.groupId, row.id))


def _boat_name(service, row):
    return service.catalog.text('NameTextTable', row.nameTextId)[0] or f'#{row.id}'


def fishing_shop_panel(service, info, items, shop, now):
    state = info.fish_info
    products = []
    for row in service.tables.rows('FishingBuyItemTable').values():
        remaining = _shop_limit(row, shop, now)
        owned = row.itemType == 57 and any(r.id == row.itemId for r in items.rod_info)
        products.append(dict(group=row.groupId, id=row.id, name=service.catalog.item(row.itemType, row.itemId)['display_name'],
                             price=row.priceCount, units=row.itemCount, remaining=remaining,
                             max_count=0 if owned or row.priceType != 54 else min(100, remaining if remaining is not None else 100)))
    sell = {row.itemId: row for row in service.tables.rows('FishingSellItemTable').values() if row.groupId == 1}
    return dict(available=state.level > 0 and now > 0,
                waters=[dict(id=r.id, name=_boat_name(service, r), level=r.recommendFishingLevel)
                        for r in service.tables.rows('FishingMapGroupTable').values() if r.id in info.map_id],
                rods=[dict(index=str(r.inven_index), name=service.catalog.lookup('rod', r.id)['display_name'],
                           equipped=r.inven_index == state.use_rod_inven_index) for r in items.rod_info],
                skins=[dict(id=r.id, name=_boat_name(service, r), owned=r.id in info.boat_skin_id,
                            equipped=r.id == state.boat_skin_id, price=r.priceCount)
                       for r in service.tables.rows('FishingBoatDesignTable').values() if r.type == 1 and r.priceType == 44],
                fish=[dict(index=str(r.inven_index), name=service.catalog.lookup('fish', r.id)['display_name'],
                           size=r.size, locked=r.is_lock, sellable=r.id in sell and sell[r.id].priceType == 54 and not r.is_lock)
                      for r in items.fish_info],
                products=products)


def life_world_panel(service, info):
    current = info.life_user_info.life_world_id
    return dict(current=current, worlds=[dict(id=r.id, name=service.catalog.text('NameTextTable', r.nameTextId)[0] or f'世界 {r.id}')
                                        for r in service.tables.rows('LifeWorldTable').values()])


def life_world_choose(service, ident):
    row = service.tables.rows('LifeWorldTable').get(ident)
    before = service.read('LifeInfo')
    if row is None or before.life_user_info.life_world_id or not row.defaultChunkId:
        raise ValueError('仅可为尚未选择世界的生活账号选择当前设计表中的一个世界。')
    receipt = service.mutation('LifeWorldChoice', world_id=ident)
    after = service.read('LifeUserInfo')
    checked(after.life_user_info.life_world_id == ident
            and set(receipt.chunk_id) == set(row.defaultChunkId)
            and set(after.life_user_info.chunk_id) >= set(receipt.chunk_id), '生活世界与初始区域后查')
    return service.verified('life_world_choose', service.export(dict(response=receipt, world=ident)),
                            ['world_and_initial_chunks_confirmed'])


def _rod_set(service, info, items, index):
    if index == info.fish_info.use_rod_inven_index or not any(r.inven_index == index for r in items.rod_info):
        raise ValueError('请选择当前鱼仓中尚未装备的鱼竿。')
    receipt = service.mutation('FishingRodSet', rod_inven_index=index)
    post = service.read('FishingInfo')
    checked(receipt.equipped_rod_inven_index == post.fish_info.use_rod_inven_index == index, '装备鱼竿后查')
    return service.verified('fishing_rod_set', service.export(dict(response=receipt, rod=str(index))),
                            ['owned_rod_equipped'])


def _skin(service, name, info, params):
    ident = params['skin_id']
    row = service.tables.rows('FishingBoatDesignTable').get(ident)
    if row is None or info.fish_info.boat_level <= 0:
        raise ValueError('当前外观或渔船不可用。')
    if name == 'fishing_skin_set':
        if ident not in info.boat_skin_id or ident == info.fish_info.boat_skin_id:
            raise ValueError('请选择已拥有且尚未使用的外观。')
        receipt = service.mutation('FishingBoatSkinSet', skin_id=ident)
        post = service.read('FishingInfo')
        checked(post.fish_info.boat_skin_id == ident, '船外观后查')
    else:
        if ident in info.boat_skin_id or row.type != 1 or row.priceType != 44 or not 0 < row.priceCount == params['price']:
            raise ValueError('船外观或显示价格变化，请刷新。')
        balance = _wallet(service, 44, 'fishing_skin_pre')
        if balance < row.priceCount:
            raise ValueError('当前小屋装饰币不足。')
        receipt = service.mutation('FishingBoatSkinBuy', skin_id=ident)
        post = service.read('FishingInfo')
        checked(ident in post.boat_skin_id and _wallet(service, 44, 'fishing_skin_post') == balance-row.priceCount,
                '船外观入库及小屋装饰币扣款后查')
    return service.verified(name, service.export(dict(response=receipt, skin=ident)), ['boat_skin_confirmed'])


def _sell(service, items, indices):
    fish = {r.inven_index: r for r in items.fish_info}
    products = {r.itemId: r for r in service.tables.rows('FishingSellItemTable').values() if r.groupId == 1 and r.priceType == 54}
    selection = []
    for index in indices:
        if index not in fish or fish[index].is_lock or fish[index].id not in products:
            raise ValueError('所选鱼已变化、已锁定或当前不可出售。')
        product = products[fish[index].id]
        selection.append(dict(inven_index=index, group_id=product.groupId, id=product.id, sell_count=1))
    before = _wallet(service, 54, 'fishing_sell_pre')
    receipt = service.mutation('FishingShopSell', sell_item_info=selection)
    after = {r.inven_index: r for r in service.read('FishingItemInfo').fish_info}
    coins = sum(i.item_count for i in receipt.reward_info.item_info if i.type == 54)
    checked(coins > 0 and _wallet(service, 54, 'fishing_sell_post') == before+coins
            and after == {i: r for i, r in fish.items() if i not in indices}, '所选鱼出库、其余鱼保留与钓鱼币后查')
    return service.verified('fishing_sell', service.export(dict(response=receipt, sold=len(indices), fishing_coin=coins)),
                            ['selected_fish_removed_and_coin_confirmed'])


def _buy(service, items, params):
    group, ident, count = (params[k] for k in ('group', 'id', 'count'))
    shop = service.read('FishingShopBuyInfo')
    now = service.read('ServerNowTime').server_time
    row = next((r for r in service.tables.rows('FishingBuyItemTable').values()
                if (r.groupId, r.id) == (group, ident)), None)
    if row is None or now <= 0 or row.priceType != 54 or row.itemType not in (57, 58) or row.priceCount != params['price']:
        raise ValueError('当前钓鱼商品或单价变化，请刷新。')
    remaining = _shop_limit(row, shop, now)
    if (remaining is not None and count > remaining) or (row.itemType == 57 and (count != 1 or any(r.id == row.itemId for r in items.rod_info))):
        raise ValueError('商品已持有或超过当前限购。')
    cost = count * row.priceCount
    before = _wallet(service, 54, 'fishing_buy_pre')
    if cost <= 0 or before < cost:
        raise ValueError('当前钓鱼币不足或商品价格无效。')
    receipt = service.mutation('FishingShopBuy', group_id=group, id=ident, buy_count=count,
                               use_item_info=[pb.ItemDBInfo(type=54, item_count=cost)])
    post = service.read('FishingItemInfo')
    if row.itemType == 57:
        qty = lambda data: sum(r.id == row.itemId for r in data.rod_info)
    else:
        qty = lambda data: sum(r.count for r in data.item_info if r.id == row.itemId)
    checked(qty(post)-qty(items) == count*row.itemCount and _wallet(service, 54, 'fishing_buy_post') == before-cost,
            '所选商品入库与钓鱼币扣款后查')
    if remaining is not None:
        after_shop = service.read('FishingShopBuyInfo')
        checked(_bought(after_shop, group, ident) == _bought(shop, group, ident)+count, '钓鱼商店限购后查')
    return service.verified('fishing_buy', service.export(dict(response=receipt, count=count, spent=cost)),
                            ['fish_shop_inventory_and_payment_confirmed'])


def run_fishing_shop(service, name, params):
    info = service.read('FishingInfo')
    if info.fish_info.level <= 0:
        raise ValueError('请先解锁钓鱼。')
    if name in ('fishing_skin_buy', 'fishing_skin_set'):
        return _skin(service, name, info, params)
    items = service.read('FishingItemInfo')
    if name == 'fishing_rod_set':
        return _rod_set(service, info, items, params['rod'])
    if name == 'fishing_sell':
        return _sell(service, items, params['ids'])
    return _buy(service, items, params)
