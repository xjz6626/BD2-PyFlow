"""Current-client enhancement-rank refinement rules and receipt verification.

Sources: 060070B5/B6, 0600AB40, 0600AA71/72 and EquipmentGradeTable.
This is distinct from attribute rerolling and cannot select a random result.
"""
from copy import deepcopy
import re

import protos_pb2 as pb
from equipment_rules import equipment_fingerprint, equipment_score
from game_workflows import WorkflowFailure
from shop_reward_audit import USER_WALLET_FIELDS, verify as verify_rewards


def check(condition, phase):
    if not condition:
        raise WorkflowFailure('Enhancement rank refinement: ' + phase, reconciliation_required=True)


def normalize_smelt(value, integer):
    fields = {'equipment', 'expected', 'attempts', 'target_score', 'gold_budget', 'material_budget'}
    if not isinstance(value, dict) or set(value)-{'single'} != fields:
        raise ValueError('强化级别精炼需要装备快照、次数、目标和固定预算。')
    if not isinstance(value['expected'], str) or not re.fullmatch('[0-9a-f]{64}', value['expected']):
        raise ValueError('请刷新所选装备。')
    materials = value['material_budget']
    if not isinstance(materials, dict) or len(materials) > 10 or any(
            not isinstance(k, str) or re.fullmatch('8:[1-9][0-9]*', k) is None for k in materials):
        raise ValueError('强化级别精炼材料预算无效。')
    result = dict(equipment=integer(value['equipment']), expected=value['expected'],
                attempts=integer(value['attempts'], 1, 100),
                target_score=integer(value['target_score'], 0, 24),
                gold_budget=integer(value['gold_budget'], 0, 10**15),
                material_budget={k: integer(v, 0, 10**12) for k, v in materials.items()})
    if 'single' in value:
        if value['single'] is not True or result['attempts'] != 1 or result['target_score'] != 0:
            raise ValueError('单次精炼需要一次尝试，并且不设停止分数。')
        result['single'] = True
    return result


def smelt_quote(equipment, tables):
    row = tables.rows('EquipmentTable').get(equipment.base_info.id)
    if row is None or row.maxLevel <= 0 or equipment.base_info.level < row.maxLevel:
        raise ValueError('装备需强化至满级后进行强化级别精炼。')
    score = equipment_score(equipment, row, tables)
    if not score['score_complete'] or score['score'] is None:
        raise ValueError('三段强化级别或当前评分配置不完整。')
    grade = tables.rows('EquipmentGradeTable').get(row.grade)
    if grade is None or not len(grade.rankSmeltItemType) == len(grade.rankSmeltItemId) == len(grade.rankSmeltItemCount):
        raise ValueError('强化级别精炼费用配置不完整。')
    unit = {}
    for kind, ident, count in zip(grade.rankSmeltItemType, grade.rankSmeltItemId, grade.rankSmeltItemCount):
        if kind not in (4, 8) or ident < 0 or kind == 4 and ident or count <= 0:
            raise ValueError('强化级别精炼费用类型尚未适配。')
        key = f'{kind}:{ident}'
        unit[key] = unit.get(key, 0) + count
    if not unit:
        raise ValueError('强化级别精炼费用为空。')
    # 0600AA72 uses current + 1 through 24; never extrapolate a new cap.
    return dict(equipment=str(equipment.inven_index), expected=equipment_fingerprint(equipment),
                score=score['score'], maximum_score=24, unit_cost=unit)


def upper_cost(quote, params):
    cost = {key: amount * params['attempts'] for key, amount in quote['unit_cost'].items()}
    if any(amount > (params['gold_budget'] if key == '4:0' else params['material_budget'].get(key, 0))
           for key, amount in cost.items()):
        raise ValueError('固定预算不足以覆盖所选最多次数。')
    return cost


def smelting_options(equipment, catalog):
    """Pure page quote; does not authorize payment or issue any request."""
    result = dict(equipment=str(equipment.inven_index), expected=equipment_fingerprint(equipment),
                  available=False, reason='', costs=[], score=None, maximum_score=24)
    try:
        quote = smelt_quote(equipment, catalog.tables)
    except ValueError as exc:
        result['reason'] = str(exc)
        return result
    result.update(quote)
    result['available'] = quote['score'] < quote['maximum_score']
    result['reason'] = ('按固定次数与预算精炼强化级别；结果由服务器决定。' if result['available'] else
                        '已达到当前强化级别最高评分，无需继续精炼。')
    result['costs'] = [dict(type=int(key.split(':')[0]), id=int(key.split(':')[1]), count=amount,
                          name=catalog.item(*map(int, key.split(':')))['display_name'])
                       for key, amount in quote['unit_cost'].items()]
    return result


def _costs(rows):
    result = {}
    for row in rows:
        check(row.item_count > 0, '消耗回执必须为正数')
        key = f'{row.type}:{row.item_id}'
        result[key] = result.get(key, 0) + row.item_count
    return result


def verify_smelt(journal, response, after, tables):
    """Pure original-receipt + independent inventory verification.

    All caller snapshots must be from the same bound account/data version.
    No nondecreasing-score or guaranteed-target assumption is made.
    """
    params = journal['parameters']
    original = pb.EquipDBInfo.FromString(bytes.fromhex(journal['original']))
    check(journal['before']['equip_info'].get(str(original.inven_index)) == journal['original'], '原装备与完整库存基线')
    quote = smelt_quote(original, tables)
    check(quote == journal['quote'] and quote['expected'] == params['expected'], '原装备与设计费用绑定')
    upper_cost(quote, params)
    check(response.HasField('equip_info') and response.equip_info.inven_index == original.inven_index == params['equipment'],
          '回执目标装备')
    check(0 <= response.try_count <= params['attempts'] and 0 <= response.success_count <= response.try_count,
          '实际次数与成功次数')
    check(response.result_type in range(8), '已知停止原因')
    cost = {key: amount * response.try_count for key, amount in quote['unit_cost'].items() if response.try_count}
    check(_costs(response.consume_item_info) == cost, '逐次费用乘实际次数与原始扣费回执')
    restored = pb.EquipDBInfo.FromString(response.equip_info.SerializeToString())
    del restored.base_info.rank[:]
    restored.base_info.rank.extend(original.base_info.rank)
    check(equipment_fingerprint(restored) == equipment_fingerprint(original), '装备词条、等级、穿戴与保护等未被改写')
    result_quote = smelt_quote(response.equip_info, tables)
    if response.try_count == 0:
        check(equipment_fingerprint(response.equip_info) == equipment_fingerprint(original), '零次精炼不得改写强化级别')
    if response.result_type == 6:
        check(params['target_score'] > 0 and result_quote['score'] >= params['target_score'], '目标停止回执与实际评分')
    check(not after.get('pending'), '无新属性精炼候选')
    before = deepcopy(journal['before'])
    # Apply exactly the selected mutation, then verify all actual reward
    # containers and all unrelated wallet/item/entity balances independently.
    before['equip_info'][str(original.inven_index)] = response.equip_info.SerializeToString().hex()
    if response.HasField('char_info'):
        check(original.use_char > 0 and response.char_info.inven_index == original.use_char, '穿戴角色回执')
        key = str(response.char_info.inven_index)
        check(key in before['char_info'], '原穿戴角色存在')
        before['char_info'][key] = response.char_info.SerializeToString().hex()
    for key, amount in cost.items():
        category = 'wallet' if int(key.split(':')[0]) in USER_WALLET_FIELDS else 'items'
        check(before[category].get(key, 0) >= amount, '原库存足额')
        before[category][key] -= amount
    rewards = verify_rewards(before, after, response.reward_info_bundle, '4:0', 0)
    check(after['mileage_gage'] == response.equip_mileage_exchange_gage, '精炼里程进度独立后查')
    return dict(verified=True, equipment=str(original.inven_index), requested_attempts=params['attempts'],
                attempts=response.try_count, successes=response.success_count,
                target_score=params['target_score'], score_before=quote['score'], score_after=result_quote['score'],
                target_reached=bool(params['target_score'] and result_quote['score'] >= params['target_score']),
                result_type=response.result_type, stop_reason=pb.Define_EquipUpgradeResultType.Name(response.result_type),
                spent=cost, rewards=rewards)
