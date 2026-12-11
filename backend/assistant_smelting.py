"""Finite enhancement-rank refinement and evidence-bound read-only recovery."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path

import protos_pb2 as pb
from asset_plan_common import identity, save, payment
from equipment_rules import equipment_fingerprint
from shop_reward_audit import USER_WALLET_FIELDS, _items, _entities
from smelting_rules import check, smelt_quote, upper_cost, verify_smelt

JOURNAL = 'equipment-smelting.private.json'
RECOVERY = 'equipment-smelting-recovery.private.json'


def _checked_single_receipt(response, request):
    check(response.result_type in (pb.UPGRADE_SUCCESS, pb.UPGRADE_FAIL), '单次精炼结果类型')
    check(len(response.result_grade) == 3 and all(r > 0 for r in response.result_grade), '单次精炼三段结果')
    value = pb.EquipSequenceSmeltingResponse(equip_info=response.equip_info,
        result_type=response.result_type, try_count=1, success_count=int(response.result_type == pb.UPGRADE_SUCCESS),
        consume_item_info=request.item_info, equip_mileage_exchange_gage=response.equip_mileage_exchange_gage)
    if response.HasField('char_info'):
        value.char_info.CopyFrom(response.char_info)
    if response.HasField('reward_info_bundle'):
        value.reward_info_bundle.CopyFrom(response.reward_info_bundle)
    return value


def snapshot(service, phase):
    refresh = getattr(service.api.client, 'managed_refresh_wallet', None)
    if not callable(refresh):
        raise ValueError('缺少当前钱包独立后查入口。')
    user = refresh(phase)
    if not isinstance(user, pb.UserDBInfo):
        raise ValueError('未获得当前服务器钱包。')
    now = service.read('ServerNowTime').server_time
    if now <= 0:
        raise ValueError('当前服务器时间未确认。')
    items = service.read('ItemInfo')
    gear = service.read('EquipInfo')
    result = inventory_snapshot(user, items, gear, service.read('CharInfo'), service.read('CostumeInfo'))
    return result, items, now, gear


def inventory_snapshot(user, items, gear, chars, costumes):
    pending = gear.HasField('equip_option_re_roll_info') and gear.equip_option_re_roll_info.inven_index > 0
    return dict(wallet={f'{kind}:0': int(getattr(user, field)) for kind, field in USER_WALLET_FIELDS.items()},
                items=_items(items.item_info), kinds=[68], equip_info=_entities(gear.equip_info),
                char_info=_entities(chars.char_info), costume_info=_entities(costumes.costume_info),
                mileage_gage=user.equip_mileage_exchange_gage, pending=bool(pending))


def smelt_payment(before, items, now, cost):
    balances = {key: before['wallet'].get(key, before['items'].get(key, 0)) for key in cost}
    return payment(dict(items=items, now=now, balances=balances), cost)


def run_smelt(service, params, *, daily=False):
    bound = identity(service)
    directory = getattr(service.api.client, 'directory', None)
    if not isinstance(directory, (str, Path)) or (Path(directory)/JOURNAL).exists():
        raise ValueError('缺少新的精炼证据目录，或已有原精炼记录；请核对原操作，不会重发。')
    before, items, now, inventory = snapshot(service, 'smelt_precheck')
    if before['pending']:
        if daily:
            return dict(skipped=True, reason='有待确认的属性精炼候选，日常精炼已跳过。')
        raise ValueError('请先处理现有属性精炼候选。')
    if daily:
        from assistant_daily_equipment import daily_smelt_parameters
        params = daily_smelt_parameters(service.tables, inventory, before, items, now)
        if params is None:
            return dict(skipped=True, reason='没有符合条件且材料充足的满级装备，日常精炼已跳过。')
    original = next((e for e in inventory.equip_info if e.inven_index == params['equipment']), None)
    if original is None or equipment_fingerprint(original) != params['expected']:
        raise ValueError('所选装备已变化，请刷新后重选。')
    quote = smelt_quote(original, service.catalog.tables)
    if quote['score'] >= quote['maximum_score'] or params['target_score'] and quote['score'] >= params['target_score']:
        return dict(skipped=True, attempts=0, spent={}, reason='当前评分已达到停止条件，未发送精炼。')
    cost = upper_cost(quote, params)
    selected = smelt_payment(before, items, now, cost)
    stopped = getattr(service, 'stopped', None)
    if callable(stopped) and stopped():
        return dict(skipped=True, attempts=0, spent={}, reason='用户已停止，未发送强化级别精炼。')
    if params.get('single'):
        route = 'EquipSmelting'
        request = pb.EquipSmeltingRequest(inven_index=params['equipment'], item_info=selected)
    else:
        route = 'EquipSequenceSmelting'
        request = pb.EquipSequenceSmeltingRequest(inven_index=params['equipment'], smelting_count=params['attempts'], target_score=params['target_score'])
    journal = dict(schema=1, operation='smelt', **bound, parameters=deepcopy(params), original=original.SerializeToString().hex(),
                   before=before, quote=quote, request=request.SerializeToString().hex(), route=route, status='sending')
    save(service, journal, JOURNAL)
    if params.get('single'):
        response = service.mutation(route, inven_index=params['equipment'], item_info=selected)
    else:
        response = service.mutation(route, inven_index=params['equipment'], smelting_count=params['attempts'], target_score=params['target_score'])
    journal.update(status='received', response=response.SerializeToString().hex())
    save(service, journal, JOURNAL)
    after, _, _, _ = snapshot(service, 'smelt_postcheck')
    result = _verify(journal, response, after, service.catalog.tables, request)
    journal.update(status='verified', result=result)
    save(service, journal, JOURNAL)
    return service.verified('smelt', result, ['exact_original_receipt', 'exact_actual_attempt_cost',
        'equipment_rank_and_full_inventory_verified', 'mileage_receipt_and_wallet_verified', 'single_send'])


def _verify(journal, response, after, tables, request=None):
    if journal['parameters'].get('single'):
        request = request or pb.EquipSmeltingRequest.FromString(bytes.fromhex(journal['request']))
        result = verify_smelt(journal, _checked_single_receipt(response, request), after, tables)
        return dict(result, rolled_rank=list(response.result_grade))
    return verify_smelt(journal, response, after, tables)


def original_receipt(directory, journal, readonly, *, rows=None):
    """Require the original successful raw request and response, never resend."""
    if rows is None:
        rows = json.loads((directory/'ledger.private.json').read_text('utf8'))
    changes = [r for r in rows if r.get('path', '').lstrip('/') not in readonly | {'LoginUser'}]
    single = journal['parameters'].get('single', False)
    route = 'EquipSmelting' if single else 'EquipSequenceSmelting'
    check(journal.get('route', 'EquipSequenceSmelting') == route and len(changes) == 1
          and changes[0].get('path') == '/'+route, '唯一原始精炼请求')
    row = changes[0]
    transport = row.get('transport', {})
    check(row.get('status') == 'returned' and row.get('decoded') and transport.get('http_status') == 200 and
          transport.get('error_type') == 0, '原始成功业务回执')
    prefix = row.get('prefix')
    check(isinstance(prefix, str) and Path(prefix).name == prefix and '/' not in prefix and '\\' not in prefix,
          '原始文件前缀')
    request_bytes = (directory/(prefix+'.request.private.pb')).read_bytes()
    response_bytes = (directory/(prefix+'.response.private.pb')).read_bytes()
    request_type = getattr(pb, route+'Request')
    response_type = getattr(pb, route+'Response')
    request = request_type.FromString(request_bytes)
    request.seq = 0
    check(request == request_type.FromString(bytes.fromhex(journal['request'])), '原请求与检查点绑定')
    params = journal['parameters']
    check(request.inven_index == params['equipment'] and (single or
          (request.smelting_count, request.target_score) == (params['attempts'], params['target_score'])), '原请求与参数绑定')
    if journal.get('response'):
        check(response_type.FromString(response_bytes) ==
              response_type.FromString(bytes.fromhex(journal['response'])), '原回执与检查点绑定')
    return response_type.FromString(response_bytes), dict(request_sha256=hashlib.sha256(request_bytes).hexdigest(),
        response_sha256=hashlib.sha256(response_bytes).hexdigest(), prefix=prefix)


def reconcile_smelt(service, case, readonly, *, rows=None):
    directory = Path(case.get('evidence', ''))
    journal = json.loads((directory/JOURNAL).read_text('utf8'))
    identity(service, journal, case)
    check(journal.get('schema') == 1 and journal.get('operation') == 'smelt' and
          journal.get('parameters') == case.get('parameters'), '原操作身份和参数')
    response, source = original_receipt(directory, journal, readonly, rows=rows)
    after, _, _, _ = snapshot(service, 'smelt_recovery_postcheck')
    result = _verify(journal, response, after, service.catalog.tables)
    proof = dict(schema=1, **identity(service), source_evidence=str(directory), **source, result=result,
                 resolved=True, mutation_requests_sent=0)
    save(service, proof, RECOVERY)
    return service.verified('smelt_recovery', proof, ['original_raw_receipt_bound', 'full_inventory_and_cost_verified',
        'original_evidence_preserved', 'no_mutation_resend'])
