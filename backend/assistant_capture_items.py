"""Open an owned random box or redeem an explicit costume selection ticket."""
from assistant_daily_rewards import checked


def consumable(catalog, stack):
    tables = catalog.tables
    if stack.type == 9:
        row = tables.rows('RandomBoxTable').get(stack.item_id)
        if row is not None and row.rewardGroupId > 0:
            return dict(kind='box')
    if stack.type == 8:
        resource = tables.rows('ResourceTable').get(stack.item_id)
        if resource is not None and resource.type == 6:
            selector = tables.rows('CostumeSelectTable').get(resource.magicValue)
            reward = tables.rows('RewardGroupTable').get(selector.costumeRewardGroupId) if selector else None
            if reward is not None and len(reward.itemType) == len(reward.itemId):
                options = [dict(id=i, name=catalog.lookup('costume', i)['display_name'])
                           for i, kind in zip(reward.itemId, reward.itemType) if kind == 11 and i > 0]
                if options:
                    return dict(kind='costume', choices=options)
    return None


def use_inventory_item(service, params):
    index, count, selected = (params[k] for k in ('index', 'count', 'choice'))
    now = service.read('ServerNowTime').server_time
    items = service.read('ItemInfo')
    stack = next((r for r in items.item_info if r.item_unique_id == index), None)
    if now <= 0 or stack is None or stack.keep_flag or stack.item_count < count or 0 < stack.expiry_time <= now:
        raise ValueError('道具库存、数量、保护状态或有效期已变化。')
    if (stack.type, stack.item_id) != (params['type'], params['id']):
        raise ValueError('道具已变化，请刷新当前库存。')
    options = consumable(service.catalog, stack)
    if options is None:
        raise ValueError('该道具缺少可验证的使用配置。')
    costumes = None
    if options['kind'] == 'costume':
        if count != 1 or not any(r['id'] == selected for r in options['choices']):
            raise ValueError('请选择该券配置中明确列出的一件服装。')
        costumes = service.read('CostumeInfo')
        receipt = service.mutation('UseResourceItem', inven_index=index, use_count=count, select_value=selected)
    else:
        if selected:
            raise ValueError('随机箱的内容由服务器决定。')
        receipt = service.mutation('UseRandomBox', inven_index=index, use_count=count)
    checked(receipt.HasField('reward_info_bundle'), '道具使用奖励回执')
    bundle = receipt.reward_info_bundle
    after_items = service.read('ItemInfo')
    post = next((r for r in after_items.item_info if r.item_unique_id == index), None)
    same_box = sum(r.item_count for r in bundle.item_info if r.item_unique_id == index
                   and (r.type, r.item_id) == (stack.type, stack.item_id))
    expected = stack.item_count-count+same_box
    checked((post is None and expected == 0) or (post is not None and post.item_count == expected
            and (post.type, post.item_id) == (stack.type, stack.item_id)), '原道具栈消耗后查')
    from shop_reward_audit import _items
    gains = _items(r for r in bundle.item_info if r.type in (8, 9, 13, 14, 19))
    if gains:
        source = f'{stack.type}:{stack.item_id}'
        prior_items, current_items = _items(items.item_info), _items(after_items.item_info)
        checked(all(current_items.get(key, 0) == prior_items.get(key, 0)+amount-(count if key == source else 0)
                    for key, amount in gains.items()), '道具奖励入库后查')
    if costumes is not None:
        after = service.read('CostumeInfo')
        prior = {x.inven_index: x for x in costumes.costume_info}
        current = {x.inven_index: x for x in after.costume_info if x.id == selected}
        gained = [x for x in bundle.costume_info if x.id == selected and current.get(x.inven_index) == x]
        upgraded = [x for x in bundle.item_auto_upgrade_info if (x.item_type, x.item_id) == (11, selected)
                    and x.inven_index in prior and x.inven_index in current
                    and prior[x.inven_index].level == x.before_level < x.after_level == current[x.inven_index].level]
        viewed = any((x.type, x.item_id) == (11, selected) and x.item_count > 0 for x in bundle.view_item_info)
        checked(bool(gained or upgraded or viewed and any(x.id == selected and x.level >= 5 for x in prior.values())),
                '所选服装的获得、突破或满级转换回执')
    return service.verified('inventory_use', service.export(dict(response=receipt, used=count, choice=selected)),
                            ['receipt_and_inventory_postchecked'])


def all_rounder_products(service, shop, counts, now):
    if now <= 0 or shop.monthly_reset_time <= now:
        return []
    boxes = service.tables.rows('RandomBoxTable')
    rewards = service.tables.rows('RewardGroupTable')
    result = []
    for row in service.tables.rows('CashProductTable').values():
        if (row.priceType, row.priceId, row.purchaseLimitType, row.saleGroup) != (20, 0, 3, 0) or row.priceCount <= 0:
            continue
        box = boxes.get(row.randomboxId)
        reward = rewards.get(box.rewardGroupId) if box else None
        if reward is None or list(zip(reward.itemType, reward.itemId, reward.itemCount)) != [(29, 1, 1)]:
            continue
        bought = sum(r.count for r in counts.purchase_count_info
                     if (r.group_id, r.id, r.sale_group) == (row.groupId, row.id, row.saleGroup))
        result.append(dict(group=row.groupId, id=row.id, price=row.priceCount, reset=str(shop.monthly_reset_time),
                           remaining=max(0, row.purchaseLimitCount-bought),
                           name=service.catalog.item(29, 1)['display_name']))
    return result


def upgrade_all_rounder(service, params):
    import protos_pb2 as pb
    from assistant_fish_shop import _wallet
    now = service.read('ServerNowTime').server_time
    counts = service.read('CashShopPurchaseCountInfo')
    shop = service.read('CashShopInfo')
    product = next((p for p in all_rounder_products(service, shop, counts, now)
                    if (p['group'], p['id'], p['price'], p['reset']) ==
                       (params['group'], params['id'], params['price'], str(params['reset']))), None)
    before = service.read('CostumeInfo')
    costume = next((r for r in before.costume_info if r.inven_index == params['index']), None)
    if product is None or product['remaining'] < 1 or costume is None or costume.id != params['costume_id'] or costume.level != params['level'] or costume.level >= 5:
        raise ValueError('服装、突破等级、价格或本期购买资格已变化，请刷新。')
    coins = _wallet(service, 20, 'all_rounder_pre')
    if coins < product['price']:
        raise ValueError('当前抽卡积分不足。')
    receipt = service.mutation('CostumeAllRounderUpgrade', costume_inven_index=costume.inven_index,
                               product_group_id=product['group'], product_id=product['id'],
                               use_item_info=[pb.ItemDBInfo(type=20, item_count=product['price'])])
    after = next((r for r in service.read('CostumeInfo').costume_info if r.inven_index == costume.inven_index), None)
    counts_after = service.read('CashShopPurchaseCountInfo')
    later = next((p for p in all_rounder_products(service, shop, counts_after, now)
                  if (p['group'], p['id']) == (product['group'], product['id'])), None)
    checked(after is not None and after.id == costume.id and after.level == costume.level+1 and later is not None
            and later['remaining'] == product['remaining']-1
            and _wallet(service, 20, 'all_rounder_post') == coins-product['price'], '万能突破等级、限购与抽卡积分后查')
    return service.verified('costume_all_rounder', service.export(dict(response=receipt,
                            costume=after, level_before=costume.level, spent=product['price'])),
                            ['costume_level_and_purchase_count_and_payment_confirmed'])
