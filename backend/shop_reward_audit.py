"""Independent inventory reconciliation of actual shop awards.

view/original lists and auto-exchange metadata describe presentation, not extra
awards. Only actual reward containers contribute to the expected inventory.
"""
from collections import defaultdict

from assistant_daily_rewards import checked

USER_WALLET_FIELDS = {
    2:'jewelry',3:'free_jewelry',4:'gold',12:'catalyst',15:'pvp_ticket',16:'medal',
    18:'evil_castle_coin',20:'mileage',21:'free_hunting_ap',22:'hope_powder',
    23:'bonus_hunting_ap',24:'pvp_ticket_stack',30:'event_ap_free',31:'event_ap_stack',
    32:'free_torch_light_ap',33:'torch_light_ap',35:'rogue_like_ap',38:'rogue_like_ap_stack',
    39:'guild_coin',40:'cafeteria_coin',41:'dating_ap_free',42:'dating_ap_stack',
    43:'mini_game_coin',44:'my_room_deco_coin',52:'colosseum_ap_free',53:'colosseum_ap',
    54:'fishing_coin',55:'fishing_multi_ap',60:'colosseum_coin',68:'equip_mileage',
    70:'ib_gold',71:'friendship_ap_free',72:'friendship_ap_stack',
}
ENTITY_FIELDS = {'char_info':('CharInfo','char_info'),
                 'costume_info':('CostumeInfo','costume_info'),
                 'equip_info':('EquipInfo','equip_info')}


def potential_types(tables, box_id, seen=None):
    """Include unopened boxes and their possible contents for forward updates."""
    seen = set(seen or ())
    if box_id in seen:
        raise ValueError('商品奖励箱配置形成循环，请先更新适配。')
    seen.add(box_id)
    box = tables.rows('RandomBoxTable').get(box_id)
    group = tables.rows('RewardGroupTable').get(box.rewardGroupId) if box else None
    if group is None:
        raise ValueError('商品奖励箱缺少当前设计配置，未发送兑换。')
    if not len(group.itemType) == len(group.itemId) == len(group.itemCount):
        raise ValueError('商品奖励配置不完整，未发送兑换。')
    result = set(group.itemType)
    for kind, ident in zip(group.itemType, group.itemId):
        if kind == 9:
            result.update(potential_types(tables, ident, seen))
    return result


def _entities(rows):
    result = {}
    for row in rows:
        ident = str(row.inven_index)
        if ident in result:
            raise ValueError('库存索引重复，不能核对商店奖励。')
        result[ident] = row.SerializeToString().hex()
    return result


def _items(rows):
    result = defaultdict(int)
    for row in rows:
        result[f'{row.type}:{row.item_id}'] += row.item_count
    return dict(result)


def snapshot(service, refresh, kinds, phase):
    if not callable(refresh):
        raise ValueError('缺少当前钱包刷新入口，不能完整核对商店奖励。')
    user = refresh(phase)
    if user is None:
        raise ValueError('商店当前钱包刷新失败。')
    result = dict(wallet={f'{kind}:0':int(getattr(user, field)) for kind, field in USER_WALLET_FIELDS.items()},
                  items=_items(service.read('ItemInfo').item_info), kinds=sorted(kinds))
    for key, (route, field) in ENTITY_FIELDS.items():
        result[key] = _entities(getattr(service.read(route), field))
    if 28 in kinds:
        owner = int(getattr(user,'owner_index',0) or getattr(service.api.client,'owner_index',0))
        if owner <= 0:
            raise ValueError('缺少当前小屋所有者，不能核对奖杯奖励。')
        room = service.read('MyRoomUserInfo', target_owner_index=owner, all=True).room_info
        result['my_room_trophy_info'] = _entities(room.trophy_info)
    if 56 in kinds:
        result['fish_info'] = _entities(service.read('FishingItemInfo').fish_info)
    return result


def verify(before, after, bundle, price, cost):
    if before.get('kinds') != after.get('kinds'):
        raise ValueError('商店奖励核对范围发生变化。')
    gains = defaultdict(int)
    for item in bundle.item_info:
        checked(item.item_count >= 0, 'Shop nonnegative award amount')
        gains[f'{item.type}:{item.item_id}'] += item.item_count
    # The repaid container is a separate actual award, unlike view/original.
    for item in bundle.repaid_currency:
        checked(item.reward_count >= 0, 'Shop nonnegative repaid amount')
        gains[f'{item.reward_type}:{item.reward_id}'] += item.reward_count
    expected_delta = dict(gains)
    expected_delta[price] = expected_delta.get(price,0)-cost
    changed = []
    for category in ('wallet','items'):
        keys = set(before[category]) | set(after[category])
        keys.update(k for k in expected_delta if (int(k.split(':')[0]) in USER_WALLET_FIELDS) == (category=='wallet'))
        for key in sorted(keys):
            expected = before[category].get(key,0)+expected_delta.get(key,0)
            checked(after[category].get(key,0) == expected, f'Shop exact {category} inventory delta')
            if expected_delta.get(key):
                changed.append(dict(category=category, type=int(key.split(':')[0]), id=int(key.split(':')[1]),
                                    before=before[category].get(key,0), after=expected, delta=expected_delta[key]))
    from google.protobuf import message_factory
    for field in ('char_info','costume_info','equip_info','my_room_trophy_info','fish_info'):
        rows = list(getattr(bundle,field))
        if field not in before:
            checked(not rows, 'Shop unexpected reward category needs snapshot')
            continue
        expected = dict(before[field])
        for row in rows:
            expected[str(row.inven_index)] = row.SerializeToString().hex()
        # Duplicate costumes may be levelled in-place. The metadata describes
        # that transition; require both its exact old and new levels.
        if field == 'costume_info':
            cls = message_factory.GetMessageClass(bundle.DESCRIPTOR.fields_by_name[field].message_type)
            for upgrade in bundle.item_auto_upgrade_info:
                if upgrade.item_type != 11:
                    continue
                key = str(upgrade.inven_index)
                checked(key in before[field] and key in after[field], 'Shop duplicate costume exists')
                old = cls.FromString(bytes.fromhex(before[field][key]))
                new = cls.FromString(bytes.fromhex(after[field][key]))
                checked(old.id == new.id == upgrade.item_id and old.level == upgrade.before_level and
                        new.level == upgrade.after_level, 'Shop duplicate costume exact upgrade')
                old.level = upgrade.after_level
                if key not in {str(r.inven_index) for r in rows}:
                    expected[key] = old.SerializeToString().hex()
        checked(after[field] == expected, 'Shop exact '+field+' inventory')
        changed.extend(dict(category=field, inventory_index=key, acquired=key not in before[field])
                       for key in expected if before[field].get(key) != expected[key])
    # Auto exchange/upgrade lists explain already-awarded values and must not
    # be counted twice. Unhandled upgrade kinds are never silently accepted.
    checked(all(u.item_type == 11 for u in bundle.item_auto_upgrade_info), 'Shop supported automatic upgrade kind')
    return dict(verified=True, changes=changed, categories=['wallet','items',*ENTITY_FIELDS],
                auto_exchanges=len(bundle.item_auto_exchange_info), auto_upgrades=len(bundle.item_auto_upgrade_info))
