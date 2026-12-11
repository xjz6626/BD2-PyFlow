"""One automatically selected rank refinement and one low-grade dismantle."""
import json
from pathlib import Path
import re

import protos_pb2 as pb
from asset_plan_common import checked
from daily_resources import DAILY_EQUIPMENT_STEPS
from equipment_rules import dismantle_reason, equipment_fingerprint
from smelting_rules import smelt_quote


def _ordinary(gear, row):
    return bool(row and gear.inven_index > 0 and not row.privateUniqueCharId
                and not dismantle_reason(gear) and not gear.mark)


def daily_smelt_parameters(tables, inventory, before, items, now):
    from assistant_smelting import smelt_payment
    equipment = tables.rows('EquipmentTable')
    candidates = []
    for gear in inventory.equip_info:
        row = equipment.get(gear.base_info.id)
        if not _ordinary(gear, row):
            continue
        try:
            quote = smelt_quote(gear, tables)
            if quote['score'] >= quote['maximum_score']:
                continue
            costs = quote['unit_cost']
            smelt_payment(before, items, now, costs)
        except ValueError:
            continue
        gold = costs.get('4:0', 0)
        materials = {key: count for key, count in costs.items() if key != '4:0'}
        order = (sum(materials.values()), gold, row.grade, quote['score'], gear.inven_index)
        candidates.append((order, dict(equipment=gear.inven_index, expected=quote['expected'], single=True,
            attempts=1, target_score=0, gold_budget=gold, material_budget=materials)))
    return min(candidates, key=lambda entry: entry[0])[1] if candidates else None


def dismantle_target(tables, inventory):
    if inventory.HasField('equip_option_re_roll_info') and inventory.equip_option_re_roll_info.inven_index:
        return None
    equipment = tables.rows('EquipmentTable')
    candidates = []
    for gear in inventory.equip_info:
        row = equipment.get(gear.base_info.id)
        if _ordinary(gear, row) and row.grade in (1, 2) and gear.base_info.level == 0:
            candidates.append((row.grade, gear.inven_index))
    return min(candidates)[1] if candidates else None


def verify_dismantle(before, after, target):
    initial = {gear.inven_index: equipment_fingerprint(gear) for gear in before.equip_info}
    current = {gear.inven_index: equipment_fingerprint(gear) for gear in after.equip_info}
    checked(len(initial) == len(before.equip_info) and len(current) == len(after.equip_info)
            and target in initial and current == {i: key for i, key in initial.items() if i != target},
            '日常单件分解库存后查')


def run_daily_equipment(service, name):
    if name == 'daily_smelt':
        from assistant_smelting import run_smelt
        return run_smelt(service, None, daily=True)
    before = service.read('EquipInfo')
    target = dismantle_target(service.tables, before)
    if target is None:
        return dict(skipped=True, reason='没有可分解的未强化闲置 N／R 装备，或有待确认的属性精炼候选。')
    if service.stopped():
        return dict(skipped=True, reason='用户已停止，未分解装备。')
    receipt = service.mutation('EquipBreak', inven_index=[target])
    verify_dismantle(before, service.read('EquipInfo'), target)
    return service.verified(name, service.export(dict(equipment=str(target), dismantled=1, response=receipt)),
                            ['one_selected_equipment_removed', 'remaining_equipment_preserved'])


def pending_equipment_step(case):
    from assistant_daily import load_daily_checkpoint
    root = Path(case.get('evidence', ''))
    if case.get('name') not in ('daily_run', 'daily_resume') or not (root/'daily-checkpoint.private.json').is_file():
        return None
    checkpoint = load_daily_checkpoint(root)
    if Path(checkpoint['_checkpoint_path']).parent != root.resolve():
        raise ValueError('该日常记录已有续跑，请核对最新的中断步骤。')
    steps = [step for step in checkpoint['steps'] if step['status'] in ('running', 'uncertain')]
    return steps[0] if len(steps) == 1 and steps[0]['name'] in DAILY_EQUIPMENT_STEPS else None


def original_dismantle(tables, directory, rows):
    from assistant_daily import DailyPlanError, _latest_message, _mutations, _protobuf
    changes = _mutations(rows)
    if len(changes) != 1 or changes[0].get('path') != '/EquipBreak':
        raise DailyPlanError('原日常分解缺少唯一发送记录。')
    record = changes[0]
    before = _latest_message(directory, rows[:rows.index(record)], 'EquipInfo')
    target = dismantle_target(tables, before)
    request = _protobuf(directory, record, request=True)
    if target is None or list(request.inven_index) != [target]:
        raise DailyPlanError('原日常分解目标与库存前查不一致。')
    return before, target, _protobuf(directory, record)


def reconcile_daily_equipment(service, case, step, readonly):
    from assistant_daily import DailyPlanError, _proof_integrity
    directory = Path(case['evidence'])
    rows = json.loads((directory/'ledger.private.json').read_text(encoding='utf8'))
    proof = step.get('proof')
    if proof:
        _proof_integrity(proof)
        if Path(proof['evidence']).resolve() != directory.resolve():
            raise DailyPlanError('原日常装备账本属于其他作业。')
    start = proof['start'] if proof else step.get('ledger_start')
    end = proof['end'] if proof else len(rows)
    if type(start) is not int or type(end) is not int or not 0 <= start < end <= len(rows):
        raise DailyPlanError('原日常装备操作缺少准确的账本区间。')
    rows = rows[start:end]
    if step['name'] == 'daily_smelt':
        from assistant_smelting import JOURNAL, reconcile_smelt
        journal = json.loads((directory/JOURNAL).read_text(encoding='utf8'))
        return reconcile_smelt(service, dict(case, parameters=journal['parameters']), readonly, rows=rows)
    before, target, receipt = original_dismantle(service.tables, directory, rows)
    verify_dismantle(before, service.read('EquipInfo'), target)
    return dict(resolved=True, equipment=str(target), dismantled=1, response=service.export(receipt))


def _wallet_evidence(directory, rows, phase):
    from assistant_daily import DailyPlanError
    found = [r for r in rows if r.get('path') == '/LoginUser' and r.get('arena_wallet_phase') == phase]
    if len(found) != 1 or found[0].get('status') != 'returned' or found[0].get('decoded') is not True:
        raise DailyPlanError('原精炼缺少当前钱包回执。')
    prefix = found[0].get('prefix', '')
    if not re.fullmatch(r'wallet-refresh-\d{4}/login', prefix):
        raise DailyPlanError('原精炼钱包证据路径无效。')
    return pb.LoginUserResponse.FromString((directory/(prefix+'.response.private.pb')).read_bytes()).user_info


def verify_daily_equipment_proof(original, rows, recovery, recovered, name):
    from assistant_daily import DailyPlanError, DAILY_READS, _latest_message, _mutations
    from game_catalog import default_tables
    if _mutations(recovered):
        raise DailyPlanError('日常装备核对账本包含额外变更。')
    gear = _latest_message(recovery, recovered, 'EquipInfo')
    tables = default_tables()
    if name == 'daily_dismantle':
        before, target, _ = original_dismantle(tables, original, rows)
        verify_dismantle(before, gear, target)
        return dict(original_single_dismantle=True, selected_equipment_removed=True)
    from assistant_smelting import JOURNAL, _verify, inventory_snapshot, original_receipt
    journal = json.loads((original/JOURNAL).read_text(encoding='utf8'))
    params = journal['parameters']
    if params.get('single') is not True or params['attempts'] != 1 or params['target_score'] != 0:
        raise DailyPlanError('原日常精炼参数与单次操作不一致。')
    user = _wallet_evidence(recovery, recovered, 'smelt_recovery_postcheck')
    before_user = _wallet_evidence(original, rows, 'smelt_precheck')
    if not user.owner_index or user.owner_index != before_user.owner_index:
        raise DailyPlanError('精炼核对钱包与原账号不一致。')
    receipt, _ = original_receipt(original, journal, DAILY_READS, rows=rows)
    items, chars, costumes = (_latest_message(recovery, recovered, n) for n in ('ItemInfo', 'CharInfo', 'CostumeInfo'))
    _verify(journal, receipt, inventory_snapshot(user, items, gear, chars, costumes), tables)
    return dict(original_single_refinement=True, equipment_and_payment_confirmed=True)
