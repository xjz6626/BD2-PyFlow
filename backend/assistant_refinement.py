"""Finite attribute refinement with real candidate selection and recovery.

Every roll and choice is sent once. A known, paid candidate is an intentional
intermediate state that can be reviewed after refreshing the equipment page;
an unknown payment/choice remains an unresolved mutation until reconciled.
"""
import base64
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re

import protos_pb2 as pb
from durable_file import replace_file
from equipment_rules import equipment_fingerprint
from game_workflows import WorkflowFailure, observe_after
from assistant_events import item_stacks
from refinement_rules import (normalize_refinement, refinement_options,
    refinement_cost, options_signature, validate_candidate, validate_targets,
    targets_met)


JOURNAL_NAME = 'attribute-refinement.private.json'
RECOVERY_NAME = 'attribute-refinement-recovery.private.json'


def _checked(value, phase):
    if not value:
        raise WorkflowFailure(phase, reconciliation_required=True)


def _blob(equipment):
    return base64.b64encode(equipment.SerializeToString()).decode('ascii')


def _equipment(blob):
    return pb.EquipDBInfo.FromString(base64.b64decode(blob, validate=True))


def _find(info, ident):
    item = next((e for e in info.equip_info if e.inven_index == ident), None)
    if item is None:
        raise ValueError('所选装备已不在库存，请刷新装备工坊。')
    return item


def _pending(info):
    return info.equip_option_re_roll_info if info.HasField('equip_option_re_roll_info') and info.equip_option_re_roll_info.inven_index > 0 else None


def _same_equipment(left, right):
    return (left.inven_index == right.inven_index and options_signature(left) == options_signature(right)
            and (left.use_char, left.lock_flag, left.keep_flag, left.mark) ==
                (right.use_char, right.lock_flag, right.keep_flag, right.mark))


def _inventory_fingerprint(info):
    """Compare every owned equipment field, independent of inventory ordering."""
    identities = [e.inven_index for e in info.equip_info]
    _checked(all(i > 0 for i in identities) and len(set(identities)) == len(identities),
             'Attribute refinement complete inventory identities')
    canonical = pb.EquipInfoResponse(equip_info=sorted(info.equip_info, key=lambda e: e.inven_index))
    if info.HasField('equip_option_re_roll_info'):
        canonical.equip_option_re_roll_info.CopyFrom(info.equip_option_re_roll_info)
    return hashlib.sha256(canonical.SerializeToString(deterministic=True)).hexdigest()


def refinement_candidate(info, catalog):
    candidate = _pending(info)
    if candidate is None:
        return None
    original = next((e for e in info.equip_info if e.inven_index == candidate.inven_index), None)
    if original is None:
        return dict(available=False, reason='服务器有待确认精炼结果，但未返回原装备；请重新同步。', equipment=str(candidate.inven_index))
    return dict(available=True, equipment=str(candidate.inven_index),
                expected=equipment_fingerprint(original), candidate_expected=equipment_fingerprint(candidate),
                original=refinement_options(original, catalog), candidate=refinement_options(candidate, catalog),
                reason='精炼费用已在生成候选时扣除；请选择采用新属性或维持原有属性。')


def _wallet(service, phase):
    reader = getattr(service.api.client, 'managed_refresh_wallet', None)
    if not callable(reader):
        reader = getattr(service.api.client, 'event_refresh_wallet', None)
    if not callable(reader):
        raise ValueError('当前缺少可核实的金币查询，未发送新的精炼请求。')
    user = reader(phase)
    if not isinstance(user, pb.UserDBInfo):
        raise ValueError('属性精炼需要本次服务器返回的真实钱包，未使用缓存授权扣费。')
    return int(user.gold)


def _balance(items, key):
    kind, ident = map(int, key.split(':'))
    return sum(i.item_count for i in items.item_info if i.type == kind and i.item_id == ident)


def _payment(items, cost, now):
    selection = []
    for key, amount in cost.items():
        kind, ident = map(int, key.split(':'))
        if kind == 4:
            if ident:
                raise ValueError('金币支付配置不一致。')
            selection.append(pb.ItemDBInfo(type=4, item_id=0, item_count=amount))
            continue
        if kind != 8:
            raise ValueError('当前精炼材料类型尚未核对。')
        remaining = amount
        for stack in item_stacks(items, kind, ident, now):
            take = min(remaining, stack.item_count)
            if take:
                selected = pb.ItemDBInfo(item_unique_id=stack.item_unique_id, item_id=ident, type=kind, item_count=take)
                selection.append(selected)
                remaining -= take
            if not remaining:
                break
        if remaining:
            raise ValueError('可用精炼材料不足；已保护或过期道具不会用于支付。')
    return selection


def _within_budget(cost, params, spent):
    return all(amount + spent.get(key, 0) <= (params['gold_budget'] if key == '4:0' else params['material_budget'].get(key, 0))
               for key, amount in cost.items())


def _save(service, journal):
    directory = getattr(service.api.client, 'directory', None)
    if not isinstance(directory, (str, Path)):
        raise ValueError('属性精炼需要持久证据目录，未发送请求。')
    destination = Path(directory) / JOURNAL_NAME
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_suffix('.tmp')
    journal['updated_at'] = datetime.now(timezone.utc).isoformat()
    with temporary.open('w', encoding='utf-8') as f:
        json.dump(journal, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    replace_file(temporary, destination)


def _new_journal(service, name, params):
    context = getattr(service.api.client, 'state_context', {})
    context = context if isinstance(context, dict) else {}
    return dict(schema=1, operation=name, account=context.get('account'), data_version=context.get('data_version'),
                parameters=deepcopy(params), actions=[], spent={}, completed_attempts=0, status='precheck')


def _generate(service, params, journal):
    before = service.read('EquipInfo')
    if _pending(before) is not None:
        raise ValueError('已有尚未确认的属性精炼结果，请先采用或维持原有属性。')
    original = _find(before, params['equipment'])
    if equipment_fingerprint(original) != params['expected']:
        raise ValueError('所选装备状态已变化，请同步后重新预览。')
    cost, info = refinement_cost(original, service.catalog, params['main_locks'], params['sub_locks'])
    if not _within_budget(cost, params, journal['spent']):
        raise ValueError('剩余金币或精炼材料预算不足一次，未发送新的精炼请求。')
    gold = _wallet(service, 'attribute_refine_precheck') if '4:0' in cost else None
    # A wallet refresh can change the session. Recheck owned gear and pending
    # candidate after it, rather than paying from the previous session's state.
    fresh = service.read('EquipInfo')
    if _pending(fresh) is not None or not _same_equipment(original, _find(fresh, params['equipment'])):
        raise ValueError('钱包刷新后装备或待确认结果发生变化，请重新预览。')
    now = service.read('ServerNowTime').server_time
    if now <= 0:
        raise ValueError('服务器时间尚未确认，未发送精炼请求。')
    items = service.read('ItemInfo')
    if gold is not None and gold < cost.get('4:0', 0):
        raise ValueError('当前金币不足，未发送精炼请求。')
    selection = _payment(items, cost, now)
    request = pb.EquipOptionReRollRequest(equip_inven_index=params['equipment'],
        main_opt_lock=params['main_locks'], sub_opt_lock=params['sub_locks'],
        consume_item=selection, reroll_type=info['reroll_type'])
    action = dict(kind='generate', status='sending', original=_blob(original), cost=cost,
                  before={key: gold if key == '4:0' else _balance(items, key) for key in cost},
                  main_locks=list(params['main_locks']), sub_locks=list(params['sub_locks']),
                  inventory_before=_inventory_fingerprint(fresh), request=_blob(request))
    journal['actions'].append(action)
    journal['status'] = 'generating'
    _save(service, journal)
    result = service.mutation('EquipOptionReRoll', equip_inven_index=params['equipment'],
        main_opt_lock=params['main_locks'], sub_opt_lock=params['sub_locks'], consume_item=selection,
        reroll_type=info['reroll_type'])
    action.update(status='received', response=base64.b64encode(result.SerializeToString()).decode('ascii'))
    _save(service, journal)
    post = observe_after('Attribute refinement candidate', lambda: service.read('EquipInfo'))
    candidate = _pending(post)
    _checked(candidate is not None and _same_equipment(original, _find(post, params['equipment'])), 'Attribute refinement original preserved')
    try:
        validate_candidate(original, candidate, service.catalog, params['main_locks'], params['sub_locks'])
    except ValueError as exc:
        raise WorkflowFailure('Attribute refinement candidate rules', reconciliation_required=True) from exc
    _checked(list(result.main_option) == list(candidate.base_info.main_option) and
             list(result.sub_option) == list(candidate.base_info.sub_option), 'Attribute refinement receipt matches candidate')
    action['candidate'] = _blob(candidate)
    _save(service, journal)
    _check_payment(service, action)
    action['status'] = 'verified'
    journal['completed_attempts'] += 1
    for key, amount in cost.items():
        journal['spent'][key] = journal['spent'].get(key, 0) + amount
    journal['status'] = 'awaiting_choice'
    _save(service, journal)
    service.verified('equip_refine_candidate', {}, ['server_candidate_matches_receipt', 'original_and_locked_attributes_preserved', 'exact_gold_and_material_cost'])
    return original, candidate, post


def _check_payment(service, action):
    cost = action['cost']
    items = observe_after('Attribute refinement materials', lambda: service.read('ItemInfo'))
    gold = observe_after('Attribute refinement gold', lambda: _wallet(service, 'attribute_refine_postcheck')) if '4:0' in cost else None
    after = {key: gold if key == '4:0' else _balance(items, key) for key in cost}
    _checked(all(after[key] == action['before'][key] - amount for key, amount in cost.items()), 'Attribute refinement exact payment')
    action['after'] = after


def _confirm(service, original, candidate, is_confirm, journal):
    action = dict(kind='confirm', status='sending', original=_blob(original), candidate=_blob(candidate), is_confirm=is_confirm)
    journal['actions'].append(action)
    journal['status'] = 'confirming'
    _save(service, journal)
    response = service.mutation('EquipOptionReRollConfirm', equip_inven_index=original.inven_index, is_confirm=is_confirm)
    action['status'] = 'received'
    _save(service, journal)
    post = observe_after('Attribute refinement choice', lambda: service.read('EquipInfo'))
    _verify_choice(original, candidate, is_confirm, post)
    observed = _find(post, original.inven_index)
    if response.HasField('equip_info'):
        _checked(options_signature(response.equip_info) == options_signature(observed), 'Attribute refinement choice receipt')
    action['status'] = 'verified'
    journal['status'] = 'adopted' if is_confirm else 'kept_original'
    _save(service, journal)
    service.verified('equip_refine_confirm', {}, ['pending_candidate_cleared', 'selected_option_set_installed'])
    return post


def _verify_choice(original, candidate, is_confirm, post):
    _checked(_pending(post) is None, 'Attribute refinement pending choice cleared')
    chosen = candidate if is_confirm else original
    observed = _find(post, original.inven_index)
    _checked(options_signature(observed) == options_signature(chosen), 'Attribute refinement selected options')
    _checked((observed.use_char, observed.keep_flag, observed.lock_flag, observed.mark) ==
             (original.use_char, original.keep_flag, original.lock_flag, original.mark), 'Attribute refinement equipment ownership preserved')


def _result(service, journal, post, **extra):
    return dict(attempts=journal['completed_attempts'], spent=dict(journal['spent']),
                status=journal['status'], candidate=refinement_candidate(post, service.catalog),
                **extra)


def _evidence_file(directory, prefix, route, suffix):
    _checked(isinstance(prefix, str) and re.fullmatch(r'[0-9]+-' + re.escape(route), prefix) is not None,
             'Attribute refinement original evidence prefix')
    destination = (directory / (prefix + suffix)).resolve()
    _checked(destination.parent == directory.resolve(), 'Attribute refinement original evidence boundary')
    return destination


def _source_read(directory, entries, before_index, route):
    """Use the last typed successful read before the original rejected request."""
    matches = [(index, entry) for index, entry in enumerate(entries[:before_index])
               if isinstance(entry, dict) and entry.get('path') == '/' + route]
    _checked(bool(matches), 'Attribute refinement original ' + route + ' baseline')
    index, entry = matches[-1]
    transport = entry.get('transport', {})
    _checked(isinstance(transport, dict) and entry.get('status') == 'returned' and entry.get('decoded') is True and
             transport.get('path') == '/' + route and transport.get('http_status') == 200 and
             type(transport.get('error_type')) is int and transport['error_type'] == 0 and
             type(transport.get('request_seq')) is int and transport['request_seq'] > 0,
             'Attribute refinement trusted ' + route + ' baseline')
    prefix = entry.get('prefix')
    request = getattr(pb, route + 'Request').FromString(
        _evidence_file(directory, prefix, route, '.request.private.pb').read_bytes())
    _checked(request.seq == transport['request_seq'], 'Attribute refinement baseline request sequence')
    response = getattr(pb, route + 'Response').FromString(
        _evidence_file(directory, prefix, route, '.response.private.pb').read_bytes())
    return index, response


def _rejected_roll_source(service, directory, journal, action):
    """Bind an explicit rejection to its actual original typed request, never a guess."""
    _checked(journal.get('operation') in ('equip_refine', 'equip_refine_auto'),
             'Attribute refinement original generate operation')
    ledger_path = directory / 'ledger.private.json'
    _checked(ledger_path.is_file(), 'Attribute refinement original transport evidence')
    entries = json.loads(ledger_path.read_text(encoding='utf-8'))
    _checked(isinstance(entries, list) and all(isinstance(e, dict) for e in entries),
             'Attribute refinement original transport ledger')
    rolls = [(i, e) for i, e in enumerate(entries) if e.get('path') == '/EquipOptionReRoll']
    rejected = []
    for index, entry in rolls:
        t = entry.get('transport', {})
        if (isinstance(t, dict) and entry.get('status') == 'returned' and t.get('path') == '/EquipOptionReRoll' and
                t.get('http_status') == 200 and type(t.get('error_type')) is int and t['error_type'] > 0):
            rejected.append((index, entry))
    _checked(len(rejected) == 1 and rolls and rejected[0] == rolls[-1] and
             len(rolls) == sum(a.get('kind') == 'generate' for a in journal['actions']),
             'Attribute refinement unique original explicit rejection')
    index, entry = rejected[0]
    t = entry['transport']
    _checked(entry.get('decoded') is False and type(t.get('request_seq')) is int and t['request_seq'] > 0 and
             'response' not in action and 'candidate' not in action and action.get('status') == 'sending',
             'Attribute refinement rejection without successful receipt')
    prefix = entry.get('prefix')
    response_path = _evidence_file(directory, prefix, 'EquipOptionReRoll', '.response.private.pb')
    _checked(not response_path.exists(), 'Attribute refinement rejection has no normal response')
    request_bytes = _evidence_file(directory, prefix, 'EquipOptionReRoll', '.request.private.pb').read_bytes()
    request = pb.EquipOptionReRollRequest.FromString(request_bytes)
    original = _equipment(action['original'])
    params = journal.get('parameters', {})
    _checked(request.seq == t['request_seq'] and request.equip_inven_index == original.inven_index == params.get('equipment') and
             params.get('expected') == equipment_fingerprint(original) and
             list(request.main_opt_lock) == action.get('main_locks') == params.get('main_locks') and
             list(request.sub_opt_lock) == action.get('sub_locks') == params.get('sub_locks'),
             'Attribute refinement original request identity and locks')
    info = refinement_options(original, service.catalog)
    locks = [('main', list(request.main_opt_lock)), ('sub', list(request.sub_opt_lock))]
    _checked(info.get('costs') and request.reroll_type == info.get('reroll_type') and
             all(len(values) == len(info[kind]) and
                 all(not locked or slot['changeable'] for slot, locked in zip(info[kind], values))
                 for kind, values in locks) and
             any(slot['changeable'] and not locked for kind, values in locks for slot, locked in zip(info[kind], values)),
             'Attribute refinement original request option rules')
    # Historical rejections may precede a newly enforced eligibility rule.
    # Validate the exact original configured fee without authorizing another roll.
    cost, lock_count = {}, sum(request.main_opt_lock) + sum(request.sub_opt_lock)
    for row in info['costs']:
        key, amount = f"{row['type']}:{row['id']}", row['count'] + row['lock_count'] * lock_count
        if amount:
            cost[key] = cost.get(key, 0) + amount
    before = action.get('before')
    _checked(cost == action.get('cost') and isinstance(before, dict) and set(before) == set(cost) and
             all(type(v) is int and v >= cost[k] for k, v in before.items()),
             'Attribute refinement original configured cost and balances')
    baseline_index, baseline = _source_read(directory, entries, index, 'EquipInfo')
    _, items = _source_read(directory, entries, index, 'ItemInfo')
    _, clock = _source_read(directory, entries, index, 'ServerNowTime')
    _checked(clock.server_time > 0 and _pending(baseline) is None and
             _find(baseline, original.inven_index) == original and
             all(e.get('path') in ('/ServerNowTime', '/ItemInfo') for e in entries[baseline_index + 1:index]) and
             not any(e.get('path') not in ('/EquipInfo', '/ItemInfo', '/ServerNowTime', '/LoginUser')
                     for e in entries[index + 1:]),
             'Attribute refinement unchanged baseline request interval')
    _checked(all(before[k] == _balance(items, k) for k in cost if k != '4:0') and
             list(request.consume_item) == _payment(items, cost, clock.server_time),
             'Attribute refinement original typed payment stacks')
    request_without_seq = pb.EquipOptionReRollRequest()
    request_without_seq.CopyFrom(request)
    request_without_seq.seq = 0
    if action.get('request'):
        _checked(request_without_seq == pb.EquipOptionReRollRequest.FromString(
            base64.b64decode(action['request'], validate=True)), 'Attribute refinement journal typed request')
    inventory = _inventory_fingerprint(baseline)
    _checked(not action.get('inventory_before') or inventory == action['inventory_before'],
             'Attribute refinement journal complete inventory baseline')
    return dict(schema=1, status='rejected_no_effect', request_prefix=prefix, request_seq=request.seq,
                request_sha256=hashlib.sha256(request_bytes).hexdigest(), error_type=t['error_type'],
                http_status=200, inventory_before=inventory, equipment_count=len(baseline.equip_info),
                before=before, cost=cost)


def _reconcile_rejected_roll(service, directory, journal, action, observed):
    proof = _rejected_roll_source(service, directory, journal, action)
    _checked(_pending(observed) is None and _inventory_fingerprint(observed) == proof['inventory_before'],
             'Attribute refinement rejected complete inventory unchanged')
    gold = _wallet(service, 'attribute_refine_rejected_postcheck') if '4:0' in proof['cost'] else None
    # The wallet refresh may renew the session. Verify the full equipment
    # inventory again in that session, followed by actual material totals.
    current = service.read('EquipInfo')
    _checked(_pending(current) is None and _inventory_fingerprint(current) == proof['inventory_before'],
             'Attribute refinement rejected final complete inventory unchanged')
    items = service.read('ItemInfo')
    after = {key: gold if key == '4:0' else _balance(items, key) for key in proof['cost']}
    _checked(after == proof['before'], 'Attribute refinement rejected zero gold and material cost')
    proof.update(account=journal['account'], data_version=journal['data_version'], after=after,
                 source_evidence=str(directory), checked_at=datetime.now(timezone.utc).isoformat())
    destination = Path(service.api.client.directory) / RECOVERY_NAME
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_suffix('.tmp')
    with temporary.open('w', encoding='utf-8') as handle:
        json.dump(proof, handle, ensure_ascii=False, indent=2)
        handle.flush()
        os.fsync(handle.fileno())
    replace_file(temporary, destination)
    return service.verified('equip_refine_recovery', dict(resolved=True, status='rejected_no_effect',
        candidate=None, error_type=proof['error_type'], attempts=journal.get('completed_attempts', 0),
        validation=f"服务器已明确拒绝原精炼请求（业务码 {proof['error_type']}）；已核对完整装备库存未变、无候选、金币和材料均未扣除。原操作已结束，没有重发或继续精炼。"),
        ['original_typed_request_and_explicit_rejection_bound', 'complete_inventory_unchanged',
         'no_pending_candidate', 'zero_gold_and_material_cost', 'original_evidence_preserved', 'no_mutation_resend'])


def run(service, name, params):
    journal = _new_journal(service, name, params)
    if name == 'equip_refine_confirm':
        before = service.read('EquipInfo')
        candidate = _pending(before)
        original = _find(before, params['equipment'])
        if candidate is None or candidate.inven_index != params['equipment']:
            raise ValueError('所选装备没有待确认精炼结果，请同步装备工坊。')
        if equipment_fingerprint(original) != params['expected'] or equipment_fingerprint(candidate) != params['candidate_expected']:
            raise ValueError('原装备或精炼候选已变化，请重新预览。')
        post = _confirm(service, original, candidate, params['is_confirm'], journal)
        return service.verified(name, _result(service, journal, post,
            validation='已采用新属性。' if params['is_confirm'] else '已维持原有属性；生成候选时的消耗不会退还。'),
            ['pending_candidate_cleared', 'selected_option_set_installed'])

    # The same constraints are used for one roll and all rolls in an automatic
    # plan. A rejected candidate never silently replaces the reviewed original.
    before = service.read('EquipInfo')
    if _pending(before) is not None:
        raise ValueError('已有尚未确认的精炼结果，请先处理候选属性。')
    original = _find(before, params['equipment'])
    if equipment_fingerprint(original) != params['expected']:
        raise ValueError('所选装备状态已变化，请同步后重新预览。')
    cost, _ = refinement_cost(original, service.catalog, params['main_locks'], params['sub_locks'])
    automatic = name == 'equip_refine_auto'
    if automatic:
        validate_targets(original, service.catalog, params['targets'], params['main_locks'], params['sub_locks'])
        if targets_met(original, params['targets']):
            return dict(skipped=True, attempts=0, spent={}, reason='当前属性已满足全部目标，未消耗材料。')
    count = params['attempts'] if automatic else 1
    post = before
    for index in range(count):
        if service.stopped():
            journal['status'] = 'stopped'
            _save(service, journal)
            return service.verified(name, _result(service, journal, post, reason='用户已停止，未开始新的精炼。', partial=True), ['no_new_roll_after_stop'])
        if not _within_budget(cost, params, journal['spent']):
            journal['status'] = 'budget_exhausted'
            _save(service, journal)
            return service.verified(name, _result(service, journal, post, skipped=not index,
                reason='剩余金币或材料预算不足一次，已停止。'), ['fixed_budget_not_exceeded'])
        service.progress(index, count, f'属性精炼 {index + 1}/{count}', 'running')
        original, candidate, post = _generate(service, params, journal)
        if not automatic:
            return service.verified(name, _result(service, journal, post, validation='候选属性与实际消耗已核对，请采用新属性或维持原有属性。'),
                ['server_candidate_and_payment_verified'])
        if service.stopped():
            return service.verified(name, _result(service, journal, post, reason='已停止并保留本次候选，待手动确认。', partial=True), ['verified_candidate_preserved_on_stop'])
        matched = targets_met(candidate, params['targets'])
        post = _confirm(service, original, candidate, matched, journal)
        service.progress(index + 1, count, '已采用达标属性' if matched else '未达标，已维持原有属性', 'completed')
        if matched:
            return service.verified(name, _result(service, journal, post, target_reached=True,
                validation='已达到全部目标并采用新属性，立即停止。'), ['all_targets_reached', 'bounded_attempts_and_budget', 'selected_options_installed'])
    journal['status'] = 'attempt_limit'
    _save(service, journal)
    return service.verified(name, _result(service, journal, post, target_reached=False,
        validation='已达到最多次数；未命中目标的候选均已放弃，保留原属性。'), ['bounded_attempts_and_budget', 'original_preserved_for_unmatched_candidates'])


def reconcile_refinement(service, case):
    """Read back an interrupted final action; never repeat a roll or choice."""
    source = Path(case.get('evidence', '')) / JOURNAL_NAME
    if not source.is_file():
        raise ValueError('缺少原属性精炼记录，继续保留核对锁。')
    journal = json.loads(source.read_text(encoding='utf-8'))
    if journal.get('schema') != 1 or not isinstance(journal.get('actions'), list) or not journal['actions']:
        raise ValueError('属性精炼记录不完整，继续保留核对锁。')
    context = getattr(service.api.client, 'state_context', {})
    if (not isinstance(context, dict) or not context.get('account') or not context.get('data_version') or
            any(journal.get(k) != context.get(k) or case.get(k) != context.get(k)
                for k in ('account', 'data_version'))):
        raise ValueError('属性精炼原账号或数据版本尚未确认，继续保留核对锁。')
    action = journal['actions'][-1]
    original = _equipment(action['original'])
    post = service.read('EquipInfo')
    if action['kind'] == 'confirm':
        candidate = _equipment(action['candidate'])
        _verify_choice(original, candidate, action['is_confirm'], post)
        return service.verified('equip_refine_recovery', dict(resolved=True, status='adopted' if action['is_confirm'] else 'kept_original',
            candidate=None, validation='已核对原确认操作的最终属性；没有重发精炼或确认请求。'),
            ['original_choice_postconditions_verified', 'no_mutation_resend'])
    if action['kind'] != 'generate':
        raise ValueError('未知的属性精炼中断动作，继续保留核对锁。')
    candidate = _pending(post)
    if candidate is None:
        return _reconcile_rejected_roll(service, source.parent, journal, action, post)
    _checked(candidate is not None and _same_equipment(original, _find(post, original.inven_index)), 'Attribute refine recovery candidate and original')
    validate_candidate(original, candidate, service.catalog, action['main_locks'], action['sub_locks'])
    if action.get('candidate'):
        _checked(options_signature(_equipment(action['candidate'])) == options_signature(candidate), 'Attribute refinement recovery candidate identity')
    if action.get('response'):
        receipt = pb.EquipOptionReRollResponse.FromString(base64.b64decode(action['response'], validate=True))
        _checked(list(receipt.main_option) == list(candidate.base_info.main_option) and list(receipt.sub_option) == list(candidate.base_info.sub_option),
                 'Attribute refinement recovery original receipt')
    _check_payment(service, action)
    return service.verified('equip_refine_recovery', dict(resolved=True, status='awaiting_choice',
        candidate=refinement_candidate(post, service.catalog),
        validation='已核对生成候选和实际消耗；候选仍保留，请回装备工坊选择采用或维持原有属性。未重发精炼。'),
        ['original_preserved', 'server_candidate_and_payment_verified', 'no_mutation_resend'])
