"""Equipment and potential contributions from current design tables.

Pairs contain an additive value and a multiplicative contribution. They are
kept separate; percentages must not be applied once per equipment item.
Evidence: 0x060031E5, 0x060031F0/1, 0x0600322F/30/32, 0x0600147D/E.
"""
from dataclasses import dataclass
from decimal import Decimal, localcontext
from .numeric import client_truncate, decimal_from_double, decimal_to_double
from .random import f32

OPTION_STAT = {1: 1, 2: 1, 3: 2, 4: 2, 5: 3, 6: 3, 7: 4, 8: 5, 9: 6, 10: 7,
               11: 8, 12: 8, 13: 8, 14: 8, 15: 8, 16: 9, 17: 9, 18: 9, 19: 8, 20: 9}
PERCENT_OPTIONS = {2, 4, 6}

def applies_to_element(option, element):
    limited = {11: {0}, 17: {0}, 12: {1}, 18: {1}, 13: {2}, 16: {2},
               14: {3}, 15: {4}, 20: {0, 1, 2}}
    return option not in limited or element in limited[option]

def as_decimal(value):
    coefficient, scale = decimal_from_double(float(value))
    return Decimal(coefficient).scaleb(-scale)

def as_client_double(value):
    sign, digits, exponent = value.as_tuple()
    coefficient = int(''.join(map(str, digits)) or '0') * (-1 if sign else 1)
    if exponent > 0:
        coefficient *= 10 ** exponent
        exponent = 0
    return decimal_to_double(coefficient, -exponent)

@dataclass(frozen=True)
class Modifier:
    additive: float = 0.0
    percent: float = 0.0

def option_value(tables, option, level, ranks):
    row = tables.get('EquipmentOptionTable', (option.group_id, option.id))
    if len(ranks) != 3:
        raise ValueError('Current equipment requires all three rank slots')
    bonuses = []
    for slot, rank in enumerate(ranks, 1):
        values = getattr(row, 'rankValue' + str(slot))
        if rank == 0 or not values:
            bonuses.append(0.0)
        elif not 1 <= rank <= len(values):
            raise ValueError('Equipment rank does not exist in its current table')
        else:
            bonuses.append(values[rank - 1])
    # All three rank terms are float before being promoted to double.
    bonus = f32(f32(bonuses[0] + bonuses[1]) + bonuses[2])
    growth = row.levelValue[level] if row.levelValue else 0.0
    value = row.growthValue * (growth + bonus) + row.defaultValue
    return client_truncate(value, 4 if option.id in PERCENT_OPTIONS or 7 <= option.id <= 20 else 0)

def equipment_modifiers(tables, equipment, element):
    result = {stat: [Decimal(0), Decimal(0)] for stat in range(1, 10)}
    for item in equipment:
        base = item.base_info
        options = [(base.private_option, False)] + [(value, False) for value in base.main_option] + [(value, True) for value in base.sub_option]
        for option, is_sub in options:
            if not option.id or not applies_to_element(option.id, element):
                continue
            if option.id not in OPTION_STAT:
                raise ValueError('Unimplemented equipment stat option: ' + str(option.id))
            if is_sub:
                row = tables.get('EquipmentOptionTable', (option.group_id, option.id))
                value = client_truncate(row.defaultValue, 4 if option.id in PERCENT_OPTIONS or 7 <= option.id <= 20 else 0)
            else:
                value = option_value(tables, option, base.level, base.rank)
            result[OPTION_STAT[option.id]][int(option.id in PERCENT_OPTIONS)] += as_decimal(value)
    return {stat: Modifier(*(as_client_double(value) for value in pair)) for stat, pair in result.items()}

def potential_modifiers(tables, unique_char_id, costumes, connected_costume, *, pvp=True):
    result = {stat: [0.0, 0.0] for stat in range(1, 10)}
    groups = tables.rows('CostumeNodeGroupTable')
    for costume in costumes:
        group = groups.get(costume.id)
        if group is not None and group.charUniqueId != unique_char_id:
            continue
        for node_id in costume.potential_id:
            if not pvp and node_id in costume.potential_lock_id:
                continue
            node = tables.get('CostumeNodeTable', (costume.id, node_id))
            if node.nodeType != 2 and not (node.nodeType == 1 and costume.id == connected_costume):
                continue
            option = node.statType
            if not option:
                continue
            if option not in OPTION_STAT:
                raise ValueError('Unimplemented potential stat: ' + str(option))
            result[OPTION_STAT[option]][int(option in PERCENT_OPTIONS)] += node.statValue
    return {stat: Modifier(*pair) for stat, pair in result.items()}

def pictorial_modifiers(buffs):
    result = {stat: [0.0, 0.0] for stat in range(1, 10)}
    for entry in buffs:
        option = entry.stat_type
        if not option:
            continue
        if option not in OPTION_STAT:
            raise ValueError('Unimplemented collection stat: ' + str(option))
        # The original loop assigns (not sums) each corresponding contribution.
        result[OPTION_STAT[option]][int(option in PERCENT_OPTIONS)] = entry.stat_value
    return {stat: Modifier(*pair) for stat, pair in result.items()}

def awakening_modifiers(tables, unique_char_id, awakening):
    result = {stat: [0.0, 0.0] for stat in range(1, 10)}
    active = tables.rows('CharAwakeTable').get(unique_char_id)
    if active is None or active.active != 1 or awakening is None:
        return {stat: Modifier(*pair) for stat, pair in result.items()}
    growth = []
    for slot in (1, 2, 3):
        level = getattr(awakening, f'imprint_slot_{slot}_level')
        if level:
            imprint = tables.get('CharImprintTable', getattr(active, f'imprintSlot{slot}'))
            if not 1 <= level <= len(imprint.growthId):
                raise ValueError('Awakening slot level is absent from current design table')
            growth.append(tables.get('CharAwakeGrowthTable', imprint.growthId[level - 1]))
    if awakening.is_awake:
        growth.extend(tables.get('CharAwakeGrowthTable', index) for index in active.growthId)
    for row in growth:
        option = row.statType
        if not option:
            continue
        if option not in OPTION_STAT:
            raise ValueError('Unimplemented awakening stat: ' + str(option))
        result[OPTION_STAT[option]][int(option in PERCENT_OPTIONS)] += row.statValue
    return {stat: Modifier(*pair) for stat, pair in result.items()}

def combine_stat(base, stat, modifiers, attack_cap):
    with localcontext() as context:
        context.prec = 29
        additive = sum((as_decimal(value.additive) for value in modifiers), Decimal(0))
        percent = sum((as_decimal(value.percent) for value in modifiers), Decimal(0))
        delta = as_client_double((as_decimal(base) + additive) * (Decimal(1) + percent) - as_decimal(base))
    if stat in (2, 3):
        delta = client_truncate(min(delta, attack_cap), 0)
    else:
        delta = client_truncate(delta, 4 if 4 <= stat <= 9 else 0)
    addition = client_truncate(delta, 4) * 100.0 if 4 <= stat <= 9 else client_truncate(delta, 0)
    return base + addition
