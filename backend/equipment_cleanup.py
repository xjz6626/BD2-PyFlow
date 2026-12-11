"""Whole-warehouse selection and forecasts from the current gear design tables."""
from collections import Counter

from asset_plan_common import costs
from equipment_rules import dismantle_reason, equipment_score


TARGETS = {'cleanup_max': 9, 'cleanup_efficient': 7, 'cleanup_direct': 0}
PROTECTION_ROUTES = ('PresetInfo', 'EquipPresetInfo', 'PvpBattleDeckInfo')
SALVAGE_ITEMS = ('8:10', '8:16', '8:17')


def preset_equipment(service):
    presets = service.read('PresetInfo')
    character_presets = service.read('EquipPresetInfo')
    arena = service.read('PvpBattleDeckInfo')
    return {
        *(item.equip_inven_index for preset in presets.preset_info
          for deck in preset.deck_info for item in deck.equip_info),
        *(item.equip_inven_index for char in character_presets.char_info
          for preset in char.preset_info for item in preset.item_info),
        *(item.equip_inven_index for char in (*arena.attack_deck_item_info, *arena.defense_deck_item_info)
          for item in char.equip_info),
    }


def duplicate_exclusives(info, tables, presets):
    """Keep the strongest copy of each exclusive equipment family."""
    designs = tables.rows('EquipmentTable')
    best, duplicates = {}, set()
    for gear in info.equip_info:
        row = designs.get(gear.base_info.id)
        if (row is None or not row.privateUniqueCharId or row.isMonsterHunt or not row.uniqueEquipId or
                not 1 <= row.grade <= 4 or not 0 <= row.qualityType <= 3 or
                not 0 <= gear.base_info.level <= row.maxLevel <= 9):
            continue
        family = (row.privateUniqueCharId, row.uniqueEquipId)
        score = equipment_score(gear, row, tables)['score']
        protected = bool(dismantle_reason(gear) or gear.mark or gear.inven_index in presets)
        rank = (row.grade, row.qualityType, gear.base_info.level,
                score if score is not None else -1, protected, -gear.inven_index)
        previous = best.get(family)
        if previous is None or rank > previous[0]:
            if previous is not None:
                duplicates.add(previous[1])
            best[family] = rank, gear.inven_index
        else:
            duplicates.add(gear.inven_index)
    return duplicates


def salvage_forecast(tables, row, current, target):
    if not 0 <= current <= target <= row.maxLevel <= 9:
        raise ValueError('Invalid salvage upgrade range')
    growth = tables.rows('EquipmentGrowthTable')
    gold = 0
    for level in range(current, target):
        step = growth[row.growthGroupId, level]
        price = costs(step, 'upgradeItem')
        # Bulk upgrades charge expected gold per step, rounded to the nearest integer.
        probability = round(step.upgradeSuccessRatio, 6)
        if set(price) != {'4:0'} or not 0 < probability <= 1:
            raise ValueError('Unsupported bulk upgrade payment')
        gold += round(price['4:0'] / probability)
    rewards = costs(growth[row.growthGroupId, target], 'breakResultItem')
    if '8:10' not in rewards or set(rewards) - set(SALVAGE_ITEMS):
        raise ValueError('Unsupported salvage rewards')
    return dict(level=target, gold=gold, rewards=rewards)


def cleanup_option(equipment, tables, presets, duplicates=frozenset()):
    row = tables.rows('EquipmentTable').get(equipment.base_info.id)
    reason = dismantle_reason(equipment)
    if reason:
        return dict(reason=reason)
    if equipment.inven_index in presets:
        return dict(reason='已用于装备预设或竞技场阵容')
    if equipment.mark:
        return dict(reason='已标记')
    if row is None or not 1 <= row.grade <= 4 or not 0 <= row.qualityType <= 3:
        return dict(reason='缺少装备配置')
    duplicate = equipment.inven_index in duplicates and bool(row.privateUniqueCharId)
    if row.isMonsterHunt:
        return dict(reason='魔兽装备')
    if row.privateUniqueCharId and not duplicate:
        return dict(reason='保留专武')
    if not duplicate and row.grade == 4 and row.qualityType >= 2:
        return dict(reason='UR III／IV')

    current = equipment.base_info.level
    if not 0 <= current <= row.maxLevel <= 9:
        return dict(reason='强化等级配置无效')
    options = {}
    for mode, limit in TARGETS.items():
        target = max(current, min(limit, row.maxLevel))
        try:
            options[mode] = salvage_forecast(tables, row, current, target)
        except (KeyError, ValueError):
            continue
    return dict(grade=row.grade, exclusive_duplicate=duplicate, options=options) if options else dict(reason='缺少可核对的分解配置')


def cleanup_panel(service, info, presets=None):
    if presets is None:
        presets = preset_equipment(service)
    duplicates = duplicate_exclusives(info, service.tables, presets)
    return dict(
        equipment={str(e.inven_index): cleanup_option(e, service.tables, presets, duplicates) for e in info.equip_info},
        materials={key: service.catalog.item(*map(int, key.split(':')))['display_name'] for key in SALVAGE_ITEMS},
    )


def cleanup_receipt(response, removed, forecasts, target):
    """Return quantities verified against the actual removed gear and its target level."""
    expected, received = Counter(), Counter()
    for ident in removed:
        expected.update(forecasts[ident]['rewards'])
    for item in response.reward_info_bundle.item_info:
        received[f'{item.type}:{item.item_id}'] += item.item_count
    if expected != received:
        raise ValueError('Cleanup rewards differ from the removed equipment at the reviewed levels')
    gold = response.upgrade_used_gold if target else 0
    if gold < 0 or target and response.try_count < 0:
        raise ValueError('Invalid cleanup upgrade receipt')
    return received, gold
