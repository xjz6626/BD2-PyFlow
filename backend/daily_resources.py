"""Pure daily resource defaults, validation and inventory-driven torch targeting."""
from collections.abc import Mapping
import re

from assistant_resources import hunt_currency, hunt_gate


LEGACY_PARAMETER_FIELDS = frozenset(('steps', 'hunt_group_id', 'hunt_id', 'rice_budget'))
LEGACY_STEP_ORDER = ('mail', 'dispatch_claim', 'cafeteria', 'free_all', 'home',
                     'daily_hunt', 'arena', 'totalwar', 'daily', 'weekly', 'events', 'passes')
LEGACY_REWARDS = frozenset(('daily', 'weekly', 'events', 'passes'))
V2_STEP_ORDER = ('free_all', 'home', 'daily_room_visit', 'daily_room_like', 'daily_arcade_menu', 'daily_arcade',
              'daily_explore', 'daily_hunt', 'daily_torch', 'arena',
              'daily_event_battle', 'daily_dating', 'daily_friendship', 'mail', 'dispatch_claim', 'cafeteria',
              'statue', 'tower', 'totalwar', 'attendance', 'relationship_claim', 'events',
              'daily_event_mini', 'daily_event_rewards', 'daily', 'weekly', 'passes')
V2_REWARDS = frozenset(('mail', 'dispatch_claim', 'cafeteria', 'statue', 'tower', 'totalwar', 'attendance',
                     'relationship_claim', 'events', 'daily_event_mini', 'daily_event_rewards', 'daily', 'weekly', 'passes'))
# Schema2 checkpoint graphs must retain the exact old order on recovery.
# New plans play the event minigame before EVERY selected claim, using only
# the free uses/tokens already present when the minigame step begins.
STEP_ORDER = tuple(s for s in V2_STEP_ORDER if s!='daily_event_mini')
_mini_index = STEP_ORDER.index('mail')
STEP_ORDER = STEP_ORDER[:_mini_index]+('daily_event_mini',)+STEP_ORDER[_mini_index:]
_fishing_index = STEP_ORDER.index('cafeteria')+1
STEP_ORDER = STEP_ORDER[:_fishing_index]+('fishing_claim',)+STEP_ORDER[_fishing_index:]
DAILY_EQUIPMENT_STEPS = ('daily_smelt', 'daily_dismantle')
_equipment_index = STEP_ORDER.index('mail')
STEP_ORDER = STEP_ORDER[:_equipment_index]+DAILY_EQUIPMENT_STEPS+STEP_ORDER[_equipment_index:]
REWARDS = (V2_REWARDS-{'daily_event_mini'}) | {'fishing_claim'}
DAILY_V2_DEFAULTS = dict(rice_mode='all', torch_mode='all', torch_budget=0, torch_auto=True,
                         torch_group_id=2, torch_hunt_id=0, arena_mode='all',
                         arena_ticket_budget=0, arena_tickets=1, dating_buy_deco=False)
DAILY_PARAMETER_FIELDS = LEGACY_PARAMETER_FIELDS | frozenset(DAILY_V2_DEFAULTS) | {'fishing_auto_sell'}


def _integer(value, low, high):
    if type(value) is bool or not re.fullmatch(r'[0-9]+', str(value)) or not low <= int(value) <= high:
        raise ValueError('日常计划预算、倍率或关卡参数超出范围，必须为有效整数。')
    return int(value)


def is_legacy_parameters(value):
    return (isinstance(value, dict) and set(value) == LEGACY_PARAMETER_FIELDS
            and isinstance(value.get('steps'), list)
            and all(s in LEGACY_STEP_ORDER for s in value['steps'] if isinstance(s, str)))


def normalize_daily_parameters(value, *, schema=None):
    if not isinstance(value, dict) or not LEGACY_PARAMETER_FIELDS <= set(value) <= DAILY_PARAMETER_FIELDS:
        raise ValueError('日常计划参数不完整或包含未知字段。')
    legacy = is_legacy_parameters(value)
    if schema not in(None,1,2,3)or(schema==1 and not legacy)or(schema in(2,3)and legacy):
        raise ValueError('日常参数格式与检查点版本不一致。')
    selected = value['steps']
    order = LEGACY_STEP_ORDER if legacy else V2_STEP_ORDER if schema==2 else STEP_ORDER
    if (not isinstance(selected, list) or not selected or any(not isinstance(s, str) for s in selected)
            or len(selected) != len(set(selected)) or any(s not in order for s in selected)):
        raise ValueError('日常步骤必须是已支持且不重复的选择。')
    result = dict(steps=[s for s in order if s in selected],
                  hunt_group_id=_integer(value['hunt_group_id'], 1, 2),
                  hunt_id=_integer(value['hunt_id'], 1, 10000),
                  rice_budget=_integer(value['rice_budget'], 0, 200 if legacy else 100000))
    if legacy:
        return result
    extended = dict(DAILY_V2_DEFAULTS, **{k: v for k, v in value.items() if k in DAILY_V2_DEFAULTS})
    for key in ('rice_mode', 'torch_mode', 'arena_mode'):
        if extended[key] not in ('all', 'budget'):
            raise ValueError('日常资源模式只允许全部免费资源或指定预算。')
    for key in ('torch_auto', 'dating_buy_deco'):
        if type(extended[key]) is not bool:
            raise ValueError('自动属性选择和装饰币购买选项必须为布尔值。')
    for key, low, high in (('torch_budget', 0, 100000), ('torch_group_id', 1, 2),
                           ('torch_hunt_id', 0, 10000), ('arena_ticket_budget', 0, 100000),
                           ('arena_tickets', 1, 40)):
        extended[key] = _integer(extended[key], low, high)
    if not extended['torch_auto'] and extended['torch_hunt_id'] < 1:
        raise ValueError('手选火炬副本时需要选择实际关卡。')
    selected = set(result['steps'])
    if selected & {'daily_dating', 'daily_friendship'}:
        selected.add('relationship_claim')
    if 'daily_event_mini' in selected:
        selected.update(('events','daily_event_rewards'))
    result['steps'] = [s for s in order if s in selected]
    result.update(extended)
    # Optional extension: omission must keep old checkpoint parameter hashes.
    if 'fishing_auto_sell' in value:
        if type(value['fishing_auto_sell']) is not bool:
            raise ValueError('捕鱼自动出售设置必须为布尔值。')
        result['fishing_auto_sell']=value['fishing_auto_sell']
    return result


def _field(value, name, default=None):
    return value.get(name, default) if isinstance(value, Mapping) else getattr(value, name, default)


def torch_target(tables, responses, *, auto=True, group_id=2, hunt_id=0):
    """Pick the least-stocked attribute, then its highest cleared difficulty.

    Reward item IDs come from the design rows; no hardcoded element order or
    stale UI inventory authorizes the selection. Ties use item ID for stability.
    """
    rows = tables.rows('HuntDispatchTable')
    if not auto:
        row = rows.get((group_id, hunt_id))
        if row is None:
            return dict(available=False, status='unsupported', reason='所选火炬副本不在当前设计表。')
        if hunt_currency(row, tables) != 32:
            return dict(available=False, status='unavailable', reason='所选副本不消耗火炬，未改用其他副本。')
        gate = hunt_gate(row, responses)
        return dict(gate, row=row, group_id=group_id, id=hunt_id, automatic=False)
    items = responses.get('ItemInfo')
    if items is None:
        return dict(available=False, status='missing_state', reason='缺少当前属性石库存，未自动选择火炬副本。',
                    missing_state=['ItemInfo'])
    balances = {}
    for item in _field(items, 'item_info', ()):
        key = (int(_field(item, 'type', 0)), int(_field(item, 'item_id', 0)))
        balances[key] = balances.get(key, 0) + max(0, int(_field(item, 'item_count', 0)))
    candidates = {}
    missing = set()
    for row in rows.values():
        if _field(row, 'groupId') != 2 or _field(row, 'typeGroupId', 0) < 3:
            continue
        if hunt_currency(row, tables) != 32:
            continue
        reward_keys = list(zip(_field(row, 'visualItemType', ()), _field(row, 'visualItemId', ())))
        if len(reward_keys) != 1:
            continue
        gate = hunt_gate(row, responses)
        if not gate['available']:
            if gate['status'] == 'missing_state':missing.update(gate.get('missing_state', ()))
            continue
        reward = tuple(map(int, reward_keys[0]))
        previous = candidates.get(reward)
        if previous is None or (_field(row, 'difficulty', 0), _field(row, 'id', 0)) > (
                _field(previous, 'difficulty', 0), _field(previous, 'id', 0)):
            candidates[reward] = row
    if not candidates:
        return dict(available=False, status='missing_state' if missing else 'unavailable',
                    reason='未取得已解锁属性石副本，未消耗火炬。', missing_state=sorted(missing))
    reward, row = min(candidates.items(), key=lambda pair: (balances.get(pair[0], 0), pair[0]))
    return dict(available=True, status='available', reason='', row=row,
                group_id=int(_field(row, 'groupId')), id=int(_field(row, 'id')), automatic=True,
                reward_type=reward[0], reward_id=reward[1], observed_stock=balances.get(reward, 0),
                selection_reason='当前已解锁属性石副本中库存最少的属性，选择该属性已通关的最高难度。')
