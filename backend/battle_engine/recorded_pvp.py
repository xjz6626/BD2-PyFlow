"""Recover a server-recorded invalid-game loss, without resending settlement."""
import json
from pathlib import Path

from arena_rules import arena_idle, arena_postcheck
from assistant_resources import free_balances
from game_workflows import WorkflowFailure, arena_claim_send, observe_after, require_mutation


def rejected_settlement(row):
    t = row.get('transport', {})
    return (row.get('path') == '/PvpBattleEnd' and row.get('status') == 'returned'
            and t.get('http_status') == 200 and t.get('error_type') == 2)


def no_game_receipt(records, history, observed_at):
    """Bind one attack receipt by opponent AND the original server time window.

    History time_value is elapsed seconds. Its integer precision gives a one
    second interval; it is never treated as a wall-clock timestamp or a seed.
    History is used solely to reconcile its own rejected, already-sent match.
    """
    from .resume import _confirmed, _message
    def fail():raise WorkflowFailure('No unique server receipt for this rejected PvP settlement', reconciliation_required=True)
    matches = [e for e in records if e[1].get('path') == '/PvpBattleMatching']
    ends = [e for e in records if e[1].get('path') == '/PvpBattleEnd']
    if (len(matches) != 1 or not _confirmed(matches[0][1]) or len(ends) != 1
            or not rejected_settlement(ends[0][1]) or type(observed_at) is not int):fail()
    start = matches[0][1].get('transport', {}).get('server_now_time')
    finish = ends[0][1].get('transport', {}).get('server_now_time')
    if type(start) is not int or type(finish) is not int or not 0 < start <= finish <= observed_at:fail()
    matched = _message(matches[0], 'PvpBattleMatching')
    before_end = records[records.index(matches[0])+1:records.index(ends[0])]
    frozen = [e for e in before_end if e[1].get('path') == '/BattleVerifyState' and _confirmed(e[1])]
    if not frozen:fail()
    state = _message(frozen[-1], 'BattleVerifyState')
    candidates = [h for h in history.attack_history_info
                  if h.is_no_game and h.battle_result == 2 and state.team_type == 2
                  and h.enemy_owner_index == matched.enemy_owner_index and h.enemy_vp == matched.enemy_vp
                  and h.time_value >= 0 and h.change_vp >= 0
                  and start-1000 <= observed_at-h.time_value*1000 <= finish+1500]
    if len(candidates) != 1:fail()
    receipt = candidates[0]
    return dict(battle_result=receipt.battle_result, change_vp=receipt.change_vp,
                battle_index=receipt.battle_index, is_no_game=True), state


def recover_recorded_pvp(api, source, records, *, postcheck_only=False):
    from .resume import _latest, _message, _register_attempt
    matches = [e for e in records if e[1].get('path') == '/PvpBattleMatching']
    prior = records[:records.index(matches[0])]
    before_user = _latest(prior, 'PvpBattleUserInfo')
    before_free = free_balances(_latest(prior, 'ChargeCostInfo')).get(15)
    tickets = _message(matches[0], 'PvpBattleMatching', request=True).boost_pvp_ticket
    if before_free is None or not 1 <= tickets <= before_free:
        raise WorkflowFailure('Recorded PvP recovery requires a frozen free-ticket payment', reconciliation_required=True)
    destination = Path(api.client.directory).resolve()
    if any(destination == d for d, _ in records):
        raise WorkflowFailure('Recorded PvP recovery requires a new journal', reconciliation_required=True)
    _register_attempt(source, destination)
    history = observe_after('Rejected PvP server receipt', lambda: api.call('PvpBattleHistory'))
    receipt, frozen = no_game_receipt(records, history, getattr(api.client, 'last_result', {}).get('server_now_time'))
    final = observe_after('Rejected PvP state', lambda: api.call('BattleVerifyState'))
    info = observe_after('Rejected PvP account', lambda: api.call('PvpBattleUserInfo'))
    costs = observe_after('Rejected PvP payment', lambda: api.call('ChargeCostInfo', element_type=[15]))
    checked = arena_postcheck(before_user, before_free, tickets, receipt, final, info, costs)
    if not all(v for k, v in checked['checks'].items() if k != 'idle'):
        raise WorkflowFailure('Rejected PvP receipt does not match current payment and account', reconciliation_required=True)
    exits = [e for e in records if e[1].get('path') == '/BattleExit']
    if len(exits) > 1:raise WorkflowFailure('Ambiguous rejected PvP exit', reconciliation_required=True)
    if not arena_idle(final):
        if postcheck_only or exits or final.SerializeToString(deterministic=True) != frozen.SerializeToString(deterministic=True):
            raise WorkflowFailure('Rejected PvP scene differs or exit was already attempted', reconciliation_required=True)
        arena_claim_send(api, 'exit', source=source)
        require_mutation(api.call('BattleExit', is_resume_cancel=False), 'Exit server-recorded invalid PvP')
        final = observe_after('Recorded PvP final state', lambda: api.call('BattleVerifyState'))
        info = observe_after('Recorded PvP final account', lambda: api.call('PvpBattleUserInfo'))
        costs = observe_after('Recorded PvP final payment', lambda: api.call('ChargeCostInfo', element_type=[15]))
    checked = arena_postcheck(before_user, before_free, tickets, receipt, final, info, costs)
    if not checked['verified']:
        raise WorkflowFailure('Server-recorded PvP final postcheck failed', reconciliation_required=True)
    result = dict(recovery_mode='server_recorded_no_game', server_receipt=receipt,
                  checks=dict(checked['checks'], server_receipt_bound=True), resource_changes=checked['resource_changes'],
                  validation='服务器已将本场记为异常败局；已按本场战报核对扣票、扣分和败场，仅退出原场景，未重发结算。')
    (destination/'completion.private.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    return result
