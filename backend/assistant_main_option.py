"""Exclusive first-main-attribute switch, client 0600AB6C/ABD7/070C0/07109.

The source switch has no payment or random candidate. All group members are
selectable, including rows whose random weight is zero. Do not use reroll locks.
"""
from copy import deepcopy
import json
import os
from pathlib import Path
import re

import protos_pb2 as pb
from durable_file import replace_file
from equipment_rules import equipment_fingerprint
from game_workflows import WorkflowFailure, observe_after
from refinement_rules import _view_option, option_rows

JOURNAL = 'equipment-main-option.private.json'


def normalize_main_option(value, integer):
    if not isinstance(value, dict) or set(value) != {'equipment', 'expected', 'group_id', 'id'}:
        raise ValueError('主属性切换参数不完整。')
    if not isinstance(value['expected'], str) or not re.fullmatch('[0-9a-f]{64}', value['expected']):
        raise ValueError('缺少当前装备快照，请同步后重选。')
    return dict(equipment=integer(value['equipment']), expected=value['expected'],
                group_id=integer(value['group_id'], 1, 2**31-1), id=integer(value['id'], 1, 2**31-1))


def main_option_choices(equipment, catalog):
    row = catalog.tables.rows('EquipmentTable').get(equipment.base_info.id)
    first = equipment.base_info.main_option[0] if equipment.base_info.main_option else None
    choices = option_rows(catalog.tables, first.group_id) if first is not None else ()
    available = bool(row and row.privateUniqueCharId and first and len(choices) >= 2 and any(r.id == first.id for r in choices))
    reason = '首条专武主属性直接切换，无随机、无材料费用。' if available else '当前装备没有可独立切换的首条专武主属性。'
    # Its only source entry is the OPTION tab (0600AB33), which 0600AB6C
    # exposes only after reaching EquipmentTable.MaxLevel (060031C9).
    if available and (row.maxLevel <= 0 or equipment.base_info.level < row.maxLevel):
        available, reason = False, '装备需要先强化至满级才能切换首条专武主属性。'
    result = []
    if available:
        for choice in choices:
            option = pb.EquipOptionInfo(group_id=choice.groupId, id=choice.id)
            result.append(_view_option(option, equipment, catalog, 'main', 0))
    return dict(available=available, equipment=str(equipment.inven_index), expected=equipment_fingerprint(equipment),
                current=first.id if first is not None else None, group_id=first.group_id if first is not None else None,
                choices=result, cost=[],
                reason=reason)


def _identity(service, journal=None, case=None):
    context = getattr(service.api.client, 'state_context', {})
    if (not isinstance(context, dict) or any(not context.get(k) for k in ('account','data_version')) or
            journal is not None and any(journal.get(k) != context[k] or (case or {}).get(k) != context[k] for k in ('account','data_version'))):
        raise ValueError('主属性切换原账号或数据版本未确认，继续保留原记录。')
    return {k: context[k] for k in ('account', 'data_version')}


def _save(service, journal, path=None):
    directory = getattr(service.api.client, 'directory', None)
    if path is None and not isinstance(directory, (str, Path)):
        raise ValueError('缺少主属性切换证据目录，未发送请求。')
    path = path or Path(directory)/JOURNAL
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix('.tmp')
    with temporary.open('w',encoding='utf-8')as handle:
        json.dump(journal,handle,ensure_ascii=False,indent=2);handle.flush();os.fsync(handle.fileno())
    replace_file(temporary, path)


def _verify(journal, post):
    expected = dict(journal['inventory'])
    expected[str(journal['parameters']['equipment'])] = journal['target']
    actual = {str(e.inven_index): equipment_fingerprint(e) for e in post.equip_info}
    if actual != expected or post.HasField('equip_option_re_roll_info') and post.equip_option_re_roll_info.inven_index:
        raise WorkflowFailure('Exclusive main attribute exact inventory', reconciliation_required=True)


def run_main_option(service, value):
    identity = _identity(service)
    before = service.read('EquipInfo')
    if before.HasField('equip_option_re_roll_info') and before.equip_option_re_roll_info.inven_index:
        raise ValueError('先采用或维持已有的属性精炼候选，再切换主属性。')
    gear = next((e for e in before.equip_info if e.inven_index == value['equipment']), None)
    if gear is None or equipment_fingerprint(gear) != value['expected']:
        raise ValueError('装备已变化，请重新同步并预览。')
    options = main_option_choices(gear, service.catalog)
    if not options['available']:
        raise ValueError(options['reason'])
    if not any((o['group_id'],o['id']) == (value['group_id'],value['id']) for o in options['choices']):
        raise ValueError('目标不属于这件专武首条主属性的可切换范围。')
    if options['current'] == value['id']:
        return dict(skipped=True, reason='当前已经是所选主属性。')
    target = pb.EquipDBInfo.FromString(gear.SerializeToString())
    target.base_info.main_option[0].CopyFrom(pb.EquipOptionInfo(group_id=value['group_id'], id=value['id']))
    journal = dict(schema=1, **identity, parameters=deepcopy(value), status='sending',
                   inventory={str(e.inven_index): equipment_fingerprint(e) for e in before.equip_info},
                   target=equipment_fingerprint(target))
    _save(service, journal)
    response = service.mutation('EquipMainOptChange', inven_index=value['equipment'], group_id=value['group_id'], id=value['id'])
    journal.update(status='received', response=response.SerializeToString().hex())
    _save(service, journal)
    post = observe_after('Exclusive main attribute', lambda: service.read('EquipInfo'))
    _verify(journal, post)
    journal['status'] = 'verified'; _save(service, journal)
    return service.verified('equip_main_option', dict(equipment=str(gear.inven_index), id=value['id'], resolved=True,
        validation='首条专武主属性已切换，全部其余装备状态已核对。'), ['selected_main_attribute_installed','all_other_inventory_preserved','no_mutation_retry'])


def reconcile_main_option(service, case):
    path = Path(case.get('evidence',''))/JOURNAL
    if not path.is_file():
        raise ValueError('缺少原主属性切换记录，继续保留锁。')
    journal = json.loads(path.read_text(encoding='utf-8'))
    _identity(service, journal, case)
    if journal.get('schema') != 1 or journal.get('parameters') != case.get('parameters'):
        raise ValueError('原主属性切换参数不一致，继续保留锁。')
    _verify(journal, service.read('EquipInfo'))
    journal['status']='verified'; _save(service, journal, path)
    return dict(resolved=True, mutation_requests_sent=0, validation='已核对首条专武主属性和完整装备库存；未重发请求。')
