"""Current-client attribute-refinement rules, independent of requests and UI.

Sources: 060031F2, 060031C9, 0600AB6C/76/78/79/7C, 0600ABD7.
The first main option is selected separately by the game; it is never randomly
rerolled here. A locked option costs materials only when the user locked a
changeable slot, not merely because its group has one possible value.
"""
import re
from weakref import WeakKeyDictionary

from equipment_rules import equipment_fingerprint
from battle_engine.modifiers import option_value, PERCENT_OPTIONS


OPTION_NAMES = {1: '生命力(N)', 2: '生命力(%)', 3: '攻击力(N)', 4: '攻击力(%)',
                5: '魔法力(N)', 6: '魔法力(%)', 7: '防御力(%)', 8: '魔法抵抗(%)',
                9: '暴击率(%)', 10: '暴击伤害(%)', 11: '火属性伤害', 12: '水属性伤害',
                13: '风属性伤害', 14: '光属性伤害', 15: '暗属性伤害', 16: '风属性抵抗',
                17: '火属性抵抗', 18: '水属性抵抗', 19: '属性伤害', 20: '属性抵抗'}
OPTION_TEXT = {1: 76, 2: 7397, 3: 336, 4: 7398, 5: 337, 6: 7399,
               7: 7400, 8: 7401, 9: 7402, 10: 7403,
               **dict.fromkeys((11, 12, 13, 14, 15, 19), 1013),
               **dict.fromkeys((16, 17, 18, 20), 1017)}
COMMON_FIELDS = {'equipment', 'expected', 'main_locks', 'sub_locks', 'gold_budget', 'material_budget'}
_OPTION_GROUPS = WeakKeyDictionary()


def normalize_refinement(name, value, integer):
    expected_fields = ({'equipment', 'expected', 'candidate_expected', 'is_confirm'}
                       if name == 'equip_refine_confirm' else COMMON_FIELDS |
                       ({'attempts', 'targets'} if name == 'equip_refine_auto' else set()))
    if name not in ('equip_refine', 'equip_refine_confirm', 'equip_refine_auto') or not isinstance(value, dict) or set(value) != expected_fields:
        raise ValueError('属性精炼参数不完整或含未知字段。')
    result = dict(equipment=integer(value['equipment']), expected=_fingerprint(value['expected']))
    if name == 'equip_refine_confirm':
        if type(value['is_confirm']) is not bool:
            raise ValueError('请选择采用新属性或维持原有属性。')
        return dict(result, candidate_expected=_fingerprint(value['candidate_expected']), is_confirm=value['is_confirm'])
    for name_ in ('main_locks', 'sub_locks'):
        locks = value[name_]
        if not isinstance(locks, list) or len(locks) > (2 if name_ == 'main_locks' else 3) or any(type(x) is not bool for x in locks):
            raise ValueError('属性锁定必须为与当前主／副属性逐项对应的布尔列表。')
        result[name_] = list(locks)
    result['gold_budget'] = integer(value['gold_budget'], 0, 10**15)
    budgets = value['material_budget']
    if not isinstance(budgets, dict) or len(budgets) > 10 or any(not isinstance(k, str) or re.fullmatch(r'8:[1-9][0-9]*', k) is None for k in budgets):
        raise ValueError('材料预算需要当前道具类型与 ID，例如 8:16；不允许货币替换。')
    result['material_budget'] = {k: integer(v, 0, 10**12) for k, v in budgets.items()}
    if name == 'equip_refine_auto':
        result['attempts'] = integer(value['attempts'], 1, 100)
        targets = value['targets']
        if not isinstance(targets, list) or not 1 <= len(targets) <= 5:
            raise ValueError('自动属性精炼需要 1–5 项明确目标。')
        parsed, seen = [], set()
        for t in targets:
            if not isinstance(t, dict) or set(t) != {'kind', 'index', 'ids'} or t['kind'] not in ('main', 'sub'):
                raise ValueError('目标必须指定主／副属性、位置和允许的属性 ID。')
            index = integer(t['index'], 0, 1 if t['kind'] == 'main' else 2)
            ids = t['ids']
            if not isinstance(ids, list) or not 1 <= len(ids) <= 20:
                raise ValueError('每项目标需要有效且不重复的属性选择。')
            ids = [integer(i, 1, 1000) for i in ids]
            if len(set(ids)) != len(ids) or (t['kind'], index) in seen:
                raise ValueError('目标位置或属性选择重复。')
            seen.add((t['kind'], index))
            parsed.append(dict(kind=t['kind'], index=index, ids=sorted(ids)))
        result['targets'] = sorted(parsed, key=lambda t: (t['kind'], t['index']))
    return result


def _fingerprint(value):
    if not isinstance(value, str) or re.fullmatch('[0-9a-f]{64}', value) is None:
        raise ValueError('装备或候选快照缺失，请刷新后重新选择。')
    return value


def options_signature(equipment):
    base = equipment.base_info
    return dict(id=base.id, level=base.level, rank=list(base.rank),
                private=base.private_option.SerializeToString().hex(),
                main=[(v.group_id, v.id) for v in base.main_option],
                sub=[(v.group_id, v.id) for v in base.sub_option])


def option_rows(tables, group):
    groups = _OPTION_GROUPS.get(tables)
    if groups is None:
        groups = {}
        for row in tables.rows('EquipmentOptionTable').values():
            groups.setdefault(row.groupId, []).append(row)
        groups = {key: tuple(sorted(rows, key=lambda r: r.id)) for key, rows in groups.items()}
        _OPTION_GROUPS[tables] = groups
    return groups.get(group, ())


def _view_option(option, equipment, catalog, kind, index):
    choices = option_rows(catalog.tables, option.group_id)
    rollable = kind in ('main', 'sub') and len(choices) >= 2 and not (kind == 'main' and index == 0)
    row = next((r for r in choices if r.id == option.id), None)
    value = None
    if row is not None:
        try:
            value = (float(row.defaultValue) if kind == 'sub' else
                     option_value(catalog.tables, option, equipment.base_info.level, equipment.base_info.rank))
        except (ValueError, KeyError, IndexError):
            pass
    percent = option.id in PERCENT_OPTIONS or 7 <= option.id <= 20
    def name(ident):
        text = catalog.text('LocalTextTable', OPTION_TEXT.get(ident, 0))[0]
        return text or OPTION_NAMES.get(ident, '属性 ' + str(ident))
    return dict(kind=kind, index=index, group_id=option.group_id, id=option.id,
                name=name(option.id),
                value=value, display_value=(f'{value*100:.2f}%' if percent else f'{value:g}') if value is not None else '数值待确认',
                changeable=rollable, reason='' if rollable else '首条主属性通过独立切换功能调整' if kind == 'main' and index == 0 and len(choices) >= 2 else '固定属性',
                choices=[dict(id=r.id, group_id=r.groupId, name=name(r.id),
                              weight=r.getRatio) for r in choices if r.getRatio > 0])


def refinement_options(equipment, catalog):
    row = catalog.tables.rows('EquipmentTable').get(equipment.base_info.id)
    if row is None:
        return dict(available=False, reason='装备不在当前设计表。', main=[], sub=[], costs=[])
    costs = catalog.tables.rows('EquipmentOptionRerollTable').get(row.optionRerollId)
    main = [_view_option(o, equipment, catalog, 'main', i) for i, o in enumerate(equipment.base_info.main_option)]
    sub = [_view_option(o, equipment, catalog, 'sub', i) for i, o in enumerate(equipment.base_info.sub_option)]
    supported = costs is not None and any(o['changeable'] for o in main + sub)
    reason = '' if supported else '当前装备尚无可随机精炼属性或缺少精炼费用配置。'
    valid_costs = costs is not None and len(costs.rerollItemType) == len(costs.rerollItemId) == len(costs.rerollItemCount) == len(costs.lockItemCount)
    if valid_costs:
        valid_costs = all(t in (4, 8) and n >= 0 and lock >= 0 for t, n, lock in zip(costs.rerollItemType, costs.rerollItemCount, costs.lockItemCount))
    if not valid_costs:
        supported, reason = False, '当前精炼费用配置无法完整核对。'
    # 060031C9 copies EquipmentTable.MaxLevel into the equipment wrapper;
    # 0600AB6C only exposes the attribute-refinement tab at that level.
    # The protocol level is used directly (the UI may display it differently).
    if row.maxLevel <= 0 or equipment.base_info.level < row.maxLevel:
        supported, reason = False, f'装备需要先强化至满级才能进行属性精炼（当前 {equipment.base_info.level}/{row.maxLevel}）。'
    # Client 0600ABD7: new reroll type is selected when an exclusive weapon has
    # a selectable first main option. It is not an auto-accept flag.
    reroll_type = int(bool(row.privateUniqueCharId and main and len(option_rows(catalog.tables, main[0]['group_id'])) >= 2))
    return dict(available=supported, reason=reason, equipment=str(equipment.inven_index),
                expected=equipment_fingerprint(equipment), main=main, sub=sub, reroll_type=reroll_type,
                private_option=_view_option(equipment.base_info.private_option, equipment, catalog, 'private', 0)
                    if equipment.base_info.private_option.id else None,
                costs=[dict(type=t, id=i, count=n, lock_count=lock, name=catalog.item(t, i)['display_name'])
                       for t, i, n, lock in zip(costs.rerollItemType, costs.rerollItemId, costs.rerollItemCount, costs.lockItemCount)] if valid_costs else [])


def refinement_cost(equipment, catalog, main_locks, sub_locks):
    info = refinement_options(equipment, catalog)
    if not info['available']:
        raise ValueError(info['reason'])
    for kind, locks in (('main', main_locks), ('sub', sub_locks)):
        if len(locks) != len(info[kind]) or any(locked and not slot['changeable'] for locked, slot in zip(locks, info[kind])):
            raise ValueError('锁定选择与当前可精炼属性不一致；固定属性无需支付锁定费用。')
    changeable = [(s, locked) for kind, locks in (('main', main_locks), ('sub', sub_locks)) for s, locked in zip(info[kind], locks) if s['changeable']]
    if not any(not locked for s, locked in changeable):
        raise ValueError('至少要有一个可精炼属性未被锁定。')
    count = sum(main_locks) + sum(sub_locks)
    result = {}
    for cost in info['costs']:
        key = f"{cost['type']}:{cost['id']}"
        result[key] = result.get(key, 0) + cost['count'] + cost['lock_count'] * count
    return {key: amount for key, amount in result.items() if amount > 0}, info


def validate_targets(equipment, catalog, targets, main_locks, sub_locks):
    info = refinement_options(equipment, catalog)
    for t in targets:
        slots = info[t['kind']]
        if t['index'] >= len(slots):
            raise ValueError('目标属性尚未解锁或不存在。')
        slot = slots[t['index']]
        allowed = {i['id'] for i in slot['choices']}
        if not set(t['ids']) <= allowed:
            raise ValueError('目标属性不在该位置的当前随机属性池中。')
        locked = (main_locks if t['kind'] == 'main' else sub_locks)[t['index']]
        if (locked or not slot['changeable']) and slot['id'] not in t['ids']:
            raise ValueError('固定或锁定属性与目标冲突，请调整目标或解锁。')


def targets_met(equipment, targets):
    return all(t['index'] < len(getattr(equipment.base_info, t['kind'] + '_option')) and
               getattr(equipment.base_info, t['kind'] + '_option')[t['index']].id in t['ids'] for t in targets)


def validate_candidate(original, candidate, catalog, main_locks, sub_locks):
    if candidate.inven_index != original.inven_index:
        raise ValueError('服务器精炼候选对应的装备发生变化。')
    before, after = options_signature(original), options_signature(candidate)
    if any(before[k] != after[k] for k in ('id', 'level', 'rank', 'private')):
        raise ValueError('服务器候选改变了精炼范围外的装备属性。')
    info = refinement_options(original, catalog)
    for kind, locks in (('main', main_locks), ('sub', sub_locks)):
        old, new = before[kind], after[kind]
        if len(old) != len(new) or len(locks) != len(old):
            raise ValueError('服务器候选属性数量与原装备不一致。')
        for i, (left, right) in enumerate(zip(old, new)):
            if locks[i] or not info[kind][i]['changeable']:
                if left != right:
                    raise ValueError('服务器候选未保留固定或锁定属性。')
            elif right[0] != left[0] or right[1] not in {r['id'] for r in info[kind][i]['choices']}:
                raise ValueError('服务器候选属性不在当前属性池中。')
    return True
