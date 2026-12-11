"""Shared, side-effect-free ordinary-arena eligibility and result checks.

Free tickets (type 15) are spent first; an explicitly authorized shortfall may
use persistent tickets (type 24) only with a freshly refreshed login baseline.
Missing observations are never interpreted as zero or as an unsupported engine.
"""
from collections.abc import Mapping


def _field(value, name, default=None):
    return value.get(name, default) if isinstance(value, Mapping) else getattr(value, name, default)


def _tickets(costs):
    for record in _field(costs, 'cost_time_info', ()) or ():
        item = _field(record, 'cost_item_info', {})
        if int(_field(item, 'type', 0)) == 15:
            amount = _field(item, 'item_count')
            return int(amount) if amount is not None else None
    return None


def arena_idle(state):
    """Verified empty state, not merely verifier success (state=3).

    Client Define_BattleVerifyState (0x02004676) defines 3 as Success;
    both matched battles and empty post-exit observations return that value.
    """
    return (state is not None and _field(state, 'state') in (3, '3')
            and _field(state, 'team_type', 0) in (0, '0', 'TT_NONE')
            and not _field(state, 'blue_char_info', ()) and not _field(state, 'red_char_info', ()))


def arena_verified_match(state):
    """The verifier has finished and supplied both teams for this match.

    The client callback 0x06000AC9 waits at InProgress=1 and rejects
    None=0/Error=4. Known PvP evidence has Success=3 plus TT_BLUE/TT_RED;
    the separately frozen complete protobuf still binds the same match.
    """
    return (state is not None and _field(state, 'state') in (3, '3')
            and _field(state, 'team_type') in (1, 2, '1', '2', 'TT_BLUE', 'TT_RED')
            and bool(_field(state, 'blue_char_info', ())) and bool(_field(state, 'red_char_info', ())))


def arena_boost_max(tables=None):
    """BattleAutoSettingPopupUI clamps to PvpDefault.apBoostMaxCount (40)."""
    reader = getattr(tables, 'rows', None)
    if callable(reader):
        rows = reader('PvpDefaultTable')
        if isinstance(rows, Mapping) and rows:
            value = _field(next(iter(rows.values())), 'apBoostMaxCount')
            if type(value) is int and value > 0:
                return value
    return 40


def arena_client_skip_finish(tables, inputs, state):
    """Original client 0x0600088B/0x060007F9 and 0x06007BCB/0x06007C0C.

    The skip callback applies THIS match's verified character states before
    building the winner and blue-survivor request. No previous result is input.
    Callers must also recheck that the complete verifier has not changed.
    """
    if not arena_verified_match(state):
        raise ValueError('Current PvP skip verification is incomplete')
    blue = None
    for source, observed in ((inputs.blue, state.blue_char_info), (inputs.red, state.red_char_info)):
        expected = {(a.character.inven_index, a.character.id) for a in source.actors}
        originals = [c for c in observed if tables.get('CharTable', c.id).type == 0]
        actual = {(c.inven_index, c.id) for c in originals}
        if actual != expected or len(actual) != len(originals) or any(c.hp < 0 for c in originals):
            raise ValueError('PvP skip character states do not belong to the matched teams')
        if source is inputs.blue:
            blue = {c.inven_index: c for c in originals}
    return dict(battle_result=state.team_type,
                end_inven_index=[a.character.inven_index for a in inputs.blue.actors
                                 if blue[a.character.inven_index].hp > 0])


def arena_eligibility(responses, tickets=1, context=None, *, persistent_tickets=0,
                      persistent_balance=None, persistent_balance_current=False,
                      max_tickets=40):
    """Evaluate the same observations used by the page and payment preflight."""
    context = dict(context or {})
    result = dict(status='available', available=True, reason='', missing_state=[],
                  expected_cost=[dict(type=15, name='免费竞技场券', count=tickets,
                                      payment_order=0, allow_stacked=False)],
                  freshness=context, recovery_action=None,
                  max_multiplier=max_tickets, match_conditions_available=False,
                  available_free_tickets=None, available_persistent_tickets=persistent_balance,
                  persistent_balance_current=persistent_balance_current,
                  persistent_ticket_budget=persistent_tickets)

    def reject(status, reason, missing=(), recovery=None):
        result.update(status=status, available=False, reason=reason,
                      missing_state=list(missing), recovery_action=recovery)
        return result

    if type(tickets) is not int or not 1 <= tickets <= max_tickets:
        return reject('unavailable', f'竞技场倍率必须为 1–{max_tickets} 的整数。')
    if type(persistent_tickets) is not int or persistent_tickets < 0:
        return reject('unavailable', '持久竞技场券预算必须为非负整数。')
    if context.get('reconciliation_required'):
        return reject('reconciliation_required', '上一操作结果尚未核对，暂不开始新的竞技场匹配。',
                      recovery='arena_check')
    names = ('BattleVerifyState', 'ChargeCostInfo', 'PvpBattleUserInfo')
    missing = [name for name in names if responses.get(name) is None]
    if context.get('validity') in ('stale', 'expired', 'invalid'):
        missing = list(dict.fromkeys(missing + list(names)))
    if missing:
        return reject('missing_state', '竞技场资格数据尚未齐备或已过期，需要只读补查。', missing)
    state, costs, user = (responses[name] for name in names)
    state_value = _field(state, 'state')
    if state_value is None:
        return reject('missing_state', '当前战斗状态尚未确认。', ['BattleVerifyState.state'])
    if not arena_idle(state):
        return reject('reconciliation_required', '服务器仍有进行中的对局，需先核对同一场。', recovery='arena_check')
    engine = _field(user, 'engine_type')
    if engine is None:
        return reject('missing_state', '尚未取得当前竞技场引擎类型。', ['PvpBattleUserInfo.engine_type'])
    # protobuf JSON uses enum names unless use_integers_for_enums is selected.
    if engine not in (0, 1, '0', '1', 'BATTLE_ENGINE_V1', 'BATTLE_ENGINE_V2'):
        return reject('unsupported', '当前竞技场引擎类型尚未支持，未发送匹配请求。')
    result['match_conditions_available'] = True
    amount = _tickets(costs)
    if amount is None:
        return reject('missing_state', '当前免费竞技场券数量未确认，需要只读补查。', ['ChargeCostInfo.type15'])
    result['available_free_tickets'] = amount
    free_cost = min(amount, tickets)
    persistent_cost = tickets - free_cost
    result['expected_cost'] = [dict(type=15, name='免费竞技场券', count=free_cost,
                                    payment_order=0, allow_stacked=persistent_cost > 0)]
    result['payment'] = dict(free=free_cost, persistent=persistent_cost,
                             persistent_budget=persistent_tickets)
    if persistent_cost:
        result['expected_cost'].append(dict(type=24, name='持久竞技场券', count=persistent_cost,
                                            payment_order=1, explicitly_authorized=True))
        if persistent_cost > persistent_tickets:
            return reject('unavailable', f'当前免费竞技场券 {amount}，本场倍率 {tickets}；'
                          f'需要另用 {persistent_cost} 张持久券，超过已选择的 {persistent_tickets} 张预算。')
        if (not persistent_balance_current or type(persistent_balance) is not int
                or persistent_balance < 0):
            return reject('missing_state', '持久券付款前需要重新登录取得当前余额。',
                          ['LoginUser.user_info.pvp_ticket_stack'])
        if persistent_balance < persistent_cost:
            return reject('unavailable', f'当前持久竞技场券 {persistent_balance}，本场还需 {persistent_cost}。')
    return result


def arena_postcheck(before_user, before_free, tickets, ended, state, user, costs, *,
                    before_persistent=None, after_persistent=None):
    """Return explicit postcondition assertions; callers keep the lock on failure."""
    before = _field(before_user, 'base_info')
    after = _field(user, 'base_info')
    result = _field(ended, 'battle_result')
    # The server returns the magnitude for both outcomes: a loss with
    # change_vp=7 subtracts 7 VP. It is already adjusted for the ticket boost.
    delta = _field(ended, 'change_vp')
    remaining = _tickets(costs)
    free_cost = min(before_free, tickets) if before_free is not None else None
    persistent_cost = tickets - free_cost if free_cost is not None else None
    checks = dict(
        terminal_result=result in (1, 2),
        idle=arena_idle(state),
        tickets=before_free is not None and remaining is not None and remaining == before_free - free_cost,
        vp=before is not None and after is not None and delta is not None and delta >= 0
           and result in (1, 2)
           and _field(after, 'vp') == _field(before, 'vp') + (delta if result == 1 else -delta),
        wins=before is not None and after is not None
             and _field(after, 'win_count') == _field(before, 'win_count') + (result == 1),
        losses=before is not None and after is not None
               and _field(after, 'lose_count') == _field(before, 'lose_count') + (result == 2),
    )
    if persistent_cost:
        checks['persistent_tickets'] = (before_persistent is not None and after_persistent is not None
                                         and after_persistent == before_persistent - persistent_cost)
    changes = []
    if before_free is not None and remaining is not None:
        changes.append(dict(type=15, name='免费竞技场券', before=before_free,
                            after=remaining, delta=remaining-before_free))
    if before_persistent is not None and after_persistent is not None:
        changes.append(dict(type=24, name='持久竞技场券', before=before_persistent,
                            after=after_persistent, delta=after_persistent-before_persistent))
    if before is not None and after is not None:
        changes.append(dict(name='竞技场 VP', before=_field(before, 'vp'),
                            after=_field(after, 'vp'), delta=_field(after, 'vp')-_field(before, 'vp')))
    return dict(verified=all(checks.values()), checks=checks, resource_changes=changes)
