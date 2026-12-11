"""Finite, user-reviewed warehouse salvage; no automatic mutation retries."""
from collections import Counter
import json
from pathlib import Path
import re

from account_inventory_module import InventorySnapshot, prepare_equipment_break
from durable_file import replace_file
from equipment_cleanup import TARGETS, cleanup_option, cleanup_receipt, duplicate_exclusives, preset_equipment
from equipment_rules import equipment_fingerprint
from game_workflows import EquipmentFlow, WorkflowFailure


def normalize_salvage(value, integer):
    if not isinstance(value, dict):
        raise ValueError('装备批处理参数不完整。')
    mode = value.get('mode')
    cleanup = isinstance(mode, str) and mode in TARGETS
    fields = {'ids', 'mode', 'expected', 'include_exclusive'}
    if cleanup:
        fields.update(('max_grade', 'gold_estimate'))
    if set(value) != fields:
        raise ValueError('装备批处理参数不完整。')
    ids = value['ids']
    if not isinstance(ids, list) or not 1 <= len(ids) <= 10000:
        raise ValueError('请选择 1–10000 件装备。')
    ids = [integer(i) for i in ids]
    if len(set(ids)) != len(ids):
        raise ValueError('不可重复选择同一装备。')
    if (not cleanup and mode not in ('r', 'upgrade', 'selected') or
            type(value['include_exclusive']) is not bool):
        raise ValueError('装备处理方式无效。')
    expected = value['expected']
    if (not isinstance(expected, dict) or set(expected) != {str(i) for i in ids} or
            any(not isinstance(v, str) or re.fullmatch('[0-9a-f]{64}', v) is None for v in expected.values())):
        raise ValueError('缺少所选装备的完整库存快照，请刷新仓库后重新选择。')
    result = dict(ids=ids, mode=mode, expected=dict(expected), include_exclusive=value['include_exclusive'])
    if cleanup:
        result.update(max_grade=integer(value['max_grade'], 2, 4),
                      gold_estimate=integer(value['gold_estimate'], 0, 2**53-1))
    return result


STOP_REASONS = {1: '强化失败', 4: '强化材料或金币不足', 5: '达到服务端金币限制', 7: '达到服务端尝试次数限制'}


def salvage(service, snapshot, parameters):
    # Import here to keep normalization and metadata independent of the service.
    from assistant_service import AssistantCondition
    ids = parameters['ids']
    mode = parameters['mode']
    cleanup = mode in TARGETS
    presets, duplicates, exclusive_ids = set(), set(), set()
    forecasts = {}
    if cleanup:
        presets = preset_equipment(service)
        snapshot = InventorySnapshot(snapshot.items, snapshot.characters, snapshot.costumes, service.read('EquipInfo'))
        if snapshot.equipment.equip_option_re_roll_info.inven_index:
            raise AssistantCondition('请先处理待确认的属性精炼候选。')
        if parameters['include_exclusive']:
            duplicates = duplicate_exclusives(snapshot.equipment, service.tables, presets)
    owned = {e.inven_index: e for e in snapshot.equipment.equip_info}
    selected = []
    for ident in ids:
        equipment = owned.get(ident)
        if equipment is None or equipment_fingerprint(equipment) != parameters['expected'][str(ident)]:
            raise AssistantCondition('所选装备已变化或已不在仓库，请刷新并重新预览；未发送本次分解。')
        row = service.tables.rows('EquipmentTable').get(equipment.base_info.id)
        if row is None:
            raise AssistantCondition('所选装备缺少当前设计配置，不能批量处理。')
        if row.privateUniqueCharId and not parameters['include_exclusive']:
            raise AssistantCondition('当前批处理未允许包含专武。')
        if mode == 'r' and row.grade != 2:
            raise AssistantCondition('R 级一键分解只能包含 R 级装备。')
        if mode == 'upgrade' and row.isMonsterHunt:
            raise AssistantCondition('魔兽装备无法批量强化后分解，请取消选择该装备。')
        if mode == 'upgrade' and (row.grade not in (3, 4) or not 1 <= row.maxLevel <= 9):
            raise AssistantCondition('强化满级后分解仅接受有已知满级配置的 SR／UR 装备。')
        target = row.maxLevel if mode == 'upgrade' else 0
        if cleanup:
            option = cleanup_option(equipment, service.tables, presets, duplicates)
            forecast = option.get('options', {}).get(mode)
            if forecast is None or (not option['exclusive_duplicate'] and option['grade'] > parameters['max_grade']):
                raise AssistantCondition('整理范围内包含应保留的装备或缺少回收配置，请同步后重新预览。')
            if option['exclusive_duplicate']:
                exclusive_ids.add(ident)
            forecasts[ident] = forecast
            if forecast['level'] > equipment.base_info.level:
                target = forecast['level']
        selected.append((ident, target))
    if cleanup and sum(forecast['gold'] for forecast in forecasts.values()) != parameters['gold_estimate']:
        raise AssistantCondition('预计金币已变化，请同步装备后重新预览。')
    try:
        prepare_equipment_break(snapshot, ids)
    except ValueError as exc:
        raise AssistantCondition('所选装备中有穿戴、锁定或保护状态，请刷新后重新选择。') from exc

    # Group the reviewed cleanup list by target level, with up to 100 per request.
    batches = []
    if cleanup:
        selected.sort(key=lambda entry: entry[1])
    for ident, target in selected:
        if not batches or batches[-1][0] != target or len(batches[-1][1]) >= 100:
            batches.append((target, []))
        batches[-1][1].append(ident)
    summary = dict(planned=len(ids), dismantled=0, remaining=len(ids), processed=0,
                   upgrade_attempts=0, upgrade_gold=0, stopped=False, stop_reason='')
    if cleanup:
        summary.update(gold_estimate=parameters['gold_estimate'], materials={})
    journal = dict(mode=parameters['mode'], selected=[str(i) for i in ids],
                   expected=parameters['expected'], summary=summary, batches=[])
    directory = getattr(service.api.client, 'directory', None)

    def save():
        if isinstance(directory, (str, Path)):
            root = Path(directory)
            root.mkdir(parents=True, exist_ok=True)
            destination = root / 'equipment-batch.private.json'
            temporary = destination.with_suffix('.tmp')
            temporary.write_text(json.dumps(journal, ensure_ascii=False, indent=2), encoding='utf-8')
            replace_file(temporary, destination)

    save()
    flow = EquipmentFlow(service.api)
    responses, removed, post = [], [], snapshot.equipment
    for batch_index, (target, batch) in enumerate(batches):
        if service.stopped():
            summary.update(stopped=True, stop_reason='用户停止，未发送后续批次')
            break
        if cleanup and batch_index:
            presets = preset_equipment(service)
            post = service.read('EquipInfo')
            exclusive_batch = exclusive_ids.intersection(batch)
            if exclusive_batch and not exclusive_batch.issubset(duplicate_exclusives(post, service.tables, presets)):
                summary.update(stopped=True, stop_reason='专武保留名单已变化，保留剩余装备')
                break
        if cleanup and (post.equip_option_re_roll_info.inven_index or presets.intersection(batch)):
            summary.update(stopped=True, stop_reason='后续装备已用于预设或出现待确认精炼，保留剩余装备')
            break
        current = {e.inven_index: e for e in post.equip_info}
        for ident in batch:
            if ident not in current or equipment_fingerprint(current[ident]) != parameters['expected'][str(ident)]:
                summary.update(stopped=True, stop_reason='后续装备状态变化，未发送后续批次')
                break
        if summary['stopped']:
            break
        current_snapshot = InventorySnapshot(snapshot.items, snapshot.characters, snapshot.costumes, post)
        record = dict(index=batch_index + 1, ids=[str(i) for i in batch], target_level=target, status='sending')
        if cleanup:
            record['forecast'] = {str(i): forecasts[i] for i in batch}
        journal['batches'].append(record)
        save()
        service.progress(summary['processed'], len(ids), f'装备处理 · 第 {batch_index + 1}/{len(batches)} 批', 'running')
        service.begin()
        try:
            change = (flow.upgrade_to_break(current_snapshot, batch, target) if target else
                      flow.dismantle(current_snapshot, batch))
            post = change.post_inventory
            after = {e.inven_index: e for e in post.equip_info}
            gone = set(current) - set(after)
            if gone - set(batch):
                raise WorkflowFailure('Equipment salvage unselected removal', reconciliation_required=True, observation=post)
            left = [i for i in batch if i in after]
            response = change.responses[-1]
            result_type = int(response.result_type) if target else None
            # A successful target/max-level reply must actually remove the batch.
            # Resource/attempt exhaustion is a known partial result, never a retry.
            if left and (not target or result_type not in STOP_REASONS):
                raise WorkflowFailure('Equipment salvage post-state mismatch', reconciliation_required=True, observation=post)
            if target:
                returned = {e.inven_index: e for e in response.equip_info}
                if any(i in returned and returned[i].base_info != after[i].base_info for i in left):
                    raise WorkflowFailure('Equipment salvage remaining state mismatch', reconciliation_required=True, observation=post)
            if cleanup:
                if any(not current[i].base_info.level <= after[i].base_info.level <= target for i in left):
                    raise WorkflowFailure('Cleanup remaining equipment level', reconciliation_required=True, observation=post)
                try:
                    rewards, gold = cleanup_receipt(response, gone, forecasts, target)
                except ValueError as exc:
                    raise WorkflowFailure(str(exc), reconciliation_required=True, observation=post) from exc
                materials = Counter(summary['materials'])
                materials.update(rewards)
                summary['materials'] = dict(materials)
                record.update(materials=dict(rewards), gold=gold)
                if gold > sum(forecasts[i]['gold'] for i in batch):
                    summary.update(stopped=True, stop_reason='该批金币实扣高于预估，保留后续装备')
            responses.extend(change.responses)
            removed.extend(i for i in batch if i not in after)
            summary['processed'] += len(batch)
            summary['dismantled'] = len(removed)
            summary['remaining'] = len(ids) - len(removed)
            if target:
                summary['upgrade_attempts'] += response.try_count
                summary['upgrade_gold'] += response.upgrade_used_gold
            record.update(status='verified', removed=[str(i) for i in batch if i not in after],
                          remaining=[str(i) for i in left], result_type=result_type)
            service.pending = False
            if left:
                summary.update(stopped=True, stop_reason=STOP_REASONS[result_type] + '；保留剩余装备并停止')
            save()
        except Exception:
            record['status'] = 'unverified'
            save()
            raise
        service.progress(summary['processed'], len(ids), '装备批次已核对', 'completed')
        if summary['stopped']:
            break
    save()
    validation = f"装备处理已核对：分解 {summary['dismantled']} / {summary['planned']} 件，剩余 {summary['remaining']} 件。"
    if cleanup:
        validation += f"实扣金币 {summary['upgrade_gold']:,}。"
        if summary['materials']:
            rewards = '、'.join(
                f"{service.catalog.item(*map(int, key.split(':')))['display_name']} × {count:,}"
                for key, count in summary['materials'].items())
            validation += f"回收 {rewards}。"
    if summary['stopped']:
        validation += summary['stop_reason'] + '。'
    removed_set = set(removed)
    return service.verified('equipment_salvage', dict(equipment_summary=summary, validation=validation,
        removed_ids=[str(i) for i in removed], remaining_ids=[str(i) for i in ids if i not in removed_set],
        responses=service.export(responses)), checks=['fixed_reviewed_inventory', 'each_batch_inventory_checked', 'no_mutation_retry'])
