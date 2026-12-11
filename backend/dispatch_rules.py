"""Dispatch candidates and costs reconstructed from client 2.38.11.

0x0600D1A2 / 0x06003FFB: current TalentSkillTable.valueList, all group-level
values and current dispatches determine candidates. 0x060193A5 rebuilds the
excluded prefab set from DispatchInfo; it is not an unknown scene unlock list.
0x0600D216 / 0x0600D1E3: cost is catalystValue per dispatched object.
No protocol is sent by this module.
"""
from assistant_state import decision
from assistant_wallet import wallet_cost_gate


def _missing(names, context=None, reason='缺少派遣所需的当前状态，请补查后再判断。'):
    return decision('missing_state', reason, missing=names, context=context)


def _character_skill(tables, chars, character, context):
    if chars is None:
        return None, _missing(['CharInfo'], context)
    char = next((c for c in chars.char_info if c.inven_index == character), None)
    if char is None:
        return None, decision('unavailable', '所选角色不在当前持有列表中。', context=context)
    row = tables.rows('CharTable').get(char.id)
    talent = tables.rows('TalentTable').get(row.talentId) if row is not None else None
    if row is None or talent is None:
        return None, decision('unsupported', '当前设计表缺少所选角色的天赋定义。', context=context)
    if talent.classType != 18:
        return None, decision('unavailable', '所选角色没有派遣天赋。', context=context)
    skill = tables.rows('TalentSkillTable').get((talent.talentSkillGroupId, char.talent_level))
    if skill is None or skill.classType != 18 or skill.catalystValue < 0:
        return None, decision('unsupported', '当前派遣天赋等级或费用缺少已核实的设计数据。', context=context)
    return (char, talent, skill), None


def _candidates(tables, dispatch_info, skill):
    """Port the client candidate selection, including occupied prefab variants."""
    dispatches = tables.rows('DispatchTable')
    records = {r.id: r for r in dispatch_info.dispatch_info}
    unknown = sorted(ident for ident in records if ident not in dispatches)
    if unknown:
        return None, records, unknown
    occupied_prefabs = {dispatches[ident].prefabName for ident in records}
    group_values = {int(value) for row in tables.rows('TalentSkillTable').values()
                    if row.groupId == skill.groupId for value in row.valueList}
    selected = {ident for ident in records if ident in group_values}
    for value in skill.valueList:
        ident = int(value)
        if not ident or ident in selected:
            continue
        row = dispatches.get(ident)
        if row is None:
            return None, records, [ident]
        if row.prefabName not in occupied_prefabs:
            selected.add(ident)
    return sorted(selected), records, []


def dispatch_plan(tables, chars, dispatch_info, character, ids, *, now=None,
                  wallet=None, context=None):
    """Return a shared business decision and parameters only when executable."""
    context = dict(context or {})
    if now is not None:
        context['server_time'] = str(now)
    if type(character) is not int or character <= 0:
        return decision('unavailable', '请选择一个有效角色。', context=context)
    if not isinstance(ids, (list, tuple)) or not ids or any(type(i) is not int or i <= 0 for i in ids):
        return decision('unavailable', '请至少选择一个有效派遣目标。', context=context)
    if len(ids) != len(set(ids)):
        return decision('unavailable', '同一派遣目标不能重复选择。', context=context)
    missing = []
    if chars is None:
        missing.append('CharInfo')
    if dispatch_info is None:
        missing.append('DispatchInfo')
    if type(now) is not int or now <= 0:
        missing.append('ServerNowTime')
    if missing:
        return _missing(missing, context)
    info, failure = _character_skill(tables, chars, character, context)
    if failure:
        return failure
    char, talent, skill = info
    candidate_ids, records, unknown = _candidates(tables, dispatch_info, skill)
    if unknown:
        return decision('unsupported', '派遣状态引用了当前设计表未包含的目标，需先更新设计数据。',
                        context=context, unknown_dispatch_ids=unknown)
    if any(ident not in candidate_ids for ident in ids):
        return decision('unavailable', '所选目标不在当前天赋的派遣候选中，或同一对象已有其他等级的派遣。',
                        context=context, candidate_ids=candidate_ids)
    occupied = [ident for ident in ids if ident in records]
    if occupied:
        running = [ident for ident in occupied if records[ident].end_time > now]
        reason = '所选目标仍在派遣中。' if running else '请先领取所选目标已完成的派遣奖励，再重新派遣。'
        return decision('unavailable', reason, context=context, occupied_ids=occupied,
                        claimable_ids=[ident for ident in occupied if records[ident].end_time <= now])
    dispatches = tables.rows('DispatchTable')
    prefabs = [dispatches[ident].prefabName for ident in ids]
    if len(set(prefabs)) != len(prefabs):
        return decision('unavailable', '不能同时选择同一派遣对象的多个等级。', context=context)
    amount = int(skill.catalystValue) * len(ids)
    gate = wallet_cost_gate(wallet, 12, amount, context=context)
    # TalentSkillUseResponse carries no catalyst balance/debit field. A
    # current pre-balance alone does not establish the full payment loop.
    # Keep that distinct from missing/insufficient pre-payment funds.
    payment_gate = dict(gate, missing_state=list(gate['missing_state']))
    if amount > 0:
        post_missing = 'wallet.12.post_balance_source'
        if gate['available']:
            gate = _missing([post_missing], context,
                            '派遣费用已核实，但尚无已核实的催化剂余额后查来源，不能完成扣费核对。')
            gate['expected_cost'] = payment_gate['expected_cost']
        elif gate['status'] == 'missing_state' and post_missing not in gate['missing_state']:
            gate['missing_state'].append(post_missing)
    gate.update(catalyst_per_dispatch=int(skill.catalystValue), candidate_ids=candidate_ids,
                selected_ids=list(ids), character=str(character),
                payment_eligibility=payment_gate,
                rule_sources=['0x0600D1A2', '0x06003FFB', '0x060193A5', '0x0600D216', '0x0600D1E3'])
    if gate['available']:
        gate['request_parameters'] = dict(inven_index=character, object_id=list(ids), food_index=0)
    return gate


def dispatch_options(tables, chars, dispatch_info, *, now=None, wallet=None, context=None):
    """Describe actual per-character candidates even when payment data is absent."""
    context = dict(context or {})
    if now is not None:
        context['server_time'] = str(now)
    missing = ([name for name, value in [('CharInfo', chars), ('DispatchInfo', dispatch_info)] if value is None])
    if missing:
        return dict(characters=[], eligibility=_missing(missing, context))
    result = []
    for char in chars.char_info:
        row = tables.rows('CharTable').get(char.id)
        talent = tables.rows('TalentTable').get(row.talentId) if row is not None else None
        if talent is None or talent.classType != 18:
            continue
        info, failure = _character_skill(tables, chars, char.inven_index, context)
        entry = dict(index=str(char.inven_index), id=char.id, level=char.talent_level,
                     catalyst_per_dispatch=None, options=[], eligibility=failure)
        result.append(entry)
        if failure:
            continue
        skill = info[2]
        candidate_ids, records, unknown = _candidates(tables, dispatch_info, skill)
        entry['catalyst_per_dispatch'] = int(skill.catalystValue)
        if unknown:
            entry['eligibility'] = decision('unsupported', '当前设计表缺少派遣目标定义。',
                                            context=context, unknown_dispatch_ids=unknown)
            continue
        for ident in candidate_ids:
            record = records.get(ident)
            state = ('missing_state' if type(now) is not int or now <= 0 else
                     'claimable' if record is not None and record.end_time <= now else
                     'running' if record is not None else 'ready')
            entry['options'].append(dict(
                id=ident, level=tables.rows('DispatchTable')[ident].dispatchLevel,
                state=state, end_time=str(record.end_time) if record else None,
                eligibility=dispatch_plan(tables, chars, dispatch_info, char.inven_index, [ident],
                                          now=now, wallet=wallet, context=context),
            ))
        options = entry['options']
        eligible = [o['eligibility'] for o in options if o['eligibility']['available']]
        ready = [o['eligibility'] for o in options if o['state'] == 'ready']
        entry['eligibility'] = (eligible or ready or [o['eligibility'] for o in options] or
                                [decision('unavailable', '当前天赋没有派遣候选。', context=context)])[0]
    candidates = [c['eligibility'] for c in result]
    available = [g for g in candidates if g['available']]
    unresolved = [g for g in candidates if g['status'] == 'missing_state']
    gate = (available or unresolved or candidates or
            [decision('unavailable', '当前持有角色没有可用派遣天赋。', context=context)])[0]
    return dict(characters=result, eligibility=gate)
