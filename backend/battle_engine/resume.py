"""Continue one evidenced match; never repeat an attempted end or exit.

Unsettled matches support independent calculation and the client's verified skip.
Confirmed settlements only exit or finish read-only postchecks. A rejected
invalid-game settlement additionally requires its own exact server history
receipt. Immutable send claims are local protection, not server idempotency.
"""
import hashlib
import json
from pathlib import Path

import protos_pb2 as pb
from arena_rules import arena_postcheck
from assistant_resources import free_balances
from assistant_recovery import arena_match_verified, arena_finish
from game_workflows import WorkflowFailure, require, require_mutation, observe_after, arena_claim_send
from .provider import PythonPvpResultProvider


def _failure(reason):
    return WorkflowFailure(reason, reconciliation_required=True)


def _confirmed(row):
    t = row.get('transport', {})
    return (row.get('status') == 'returned' and row.get('decoded') is True
            and t.get('http_status') == 200 and type(t.get('error_type')) is int and t['error_type'] == 0)


def _load_chain(source):
    source = Path(source).resolve()
    paths = [source]
    marker = source / 'resume-attempts.private.json'
    if marker.exists():
        attempts = json.loads(marker.read_text(encoding='utf-8'))
        if not isinstance(attempts, list):
            raise _failure('Invalid resume attempt index')
        paths.extend(Path(a['evidence']).resolve() for a in attempts)
    claims = {}
    for phase in ('end', 'exit'):
        claim = source / ('arena-' + phase + '-claim.private.json')
        if claim.exists():
            value = json.loads(claim.read_text(encoding='utf-8'))
            if value.get('phase') != phase or Path(value.get('source', '')).resolve() != source:
                raise _failure('Arena send claim does not belong to this match')
            claims[phase] = value
            paths.append(Path(value['evidence']).resolve())
    records = []
    for directory in dict.fromkeys(paths):
        ledger = directory / 'ledger.private.json'
        if not ledger.is_file():
            raise _failure('Missing previous arena journal')
        rows = json.loads(ledger.read_text(encoding='utf-8'))
        if not isinstance(rows, list):
            raise _failure('Invalid arena journal')
        records.extend((directory, row) for row in rows)
    for phase, value in claims.items():
        endpoint = '/PvpBattleEnd' if phase == 'end' else '/BattleExit'
        directory = Path(value['evidence']).resolve()
        if not any(d == directory and r.get('path') == endpoint for d, r in records):
            raise _failure('Arena ' + phase + ' reserved without a completed send record')
    return records


def _message(entry, name, request=False):
    directory, row = entry
    if not request and not _confirmed(row):
        raise _failure('Unconfirmed frozen ' + name)
    suffix = '.request.private.pb' if request else '.response.private.pb'
    path = directory / (row['prefix'] + suffix)
    if not path.is_file():
        raise _failure('Missing frozen ' + name)
    return getattr(pb, name + ('Request' if request else 'Response')).FromString(path.read_bytes())


def _latest(records, name):
    selected = [r for r in records if r[1].get('path') == '/' + name and _confirmed(r[1])]
    if not selected:
        raise _failure('Missing frozen ' + name)
    return _message(selected[-1], name)


def recovery_status(source):
    """Determine the allowed next stage from durable evidence; no network."""
    try:
        records = _load_chain(source)
        matches = [r for r in records if r[1].get('path') == '/PvpBattleMatching']
        if len(matches) != 1 or not _confirmed(matches[0][1]):
            return dict(can_resume=False, stage='matching_unknown', resume_label=None)
        ends = [r for r in records if r[1].get('path') == '/PvpBattleEnd']
        exits = [r for r in records if r[1].get('path') == '/BattleExit']
        if len(ends) > 1 or len(exits) > 1:
            return dict(can_resume=False, stage='duplicate_mutation', resume_label=None)
        if not ends:
            return dict(can_resume=not exits, stage='calculation', resume_label='继续计算并结算当前对局')
        if not _confirmed(ends[0][1]):
            from .recorded_pvp import rejected_settlement
            if rejected_settlement(ends[0][1]):
                return dict(can_resume=True, stage='rejected_recorded_result', resume_label='核对服务器异常败局并退出原场')
            return dict(can_resume=False, stage='settlement_unknown', resume_label=None)
        return dict(can_resume=True, stage='postcheck' if exits else 'exit',
                    resume_label='核对已结算对局' if exits else '完成当前对局退出与核对')
    except (OSError, ValueError, KeyError, TypeError, WorkflowFailure):
        return dict(can_resume=False, stage='evidence_incomplete', resume_label=None)


def _register_attempt(source, destination, digest=None):
    # Persist an initially empty journal before indexing the new attempt. A crash
    # before its first query is then different from missing historical evidence.
    ledger = destination / 'ledger.private.json'
    if not ledger.exists():
        with ledger.open('x', encoding='utf-8') as stream:
            stream.write('[]')
    marker = source / 'resume-attempts.private.json'
    attempts = json.loads(marker.read_text(encoding='utf-8')) if marker.exists() else []
    if str(destination) not in {str(Path(a['evidence']).resolve()) for a in attempts}:
        attempts.append(dict(evidence=str(destination), calculation_sha256=digest))
    temporary = marker.with_name(marker.name + '.' + destination.name + '.tmp')
    temporary.write_text(json.dumps(attempts, indent=2), encoding='utf-8')
    temporary.replace(marker)


def resume_pvp(api, tables, source, *, postcheck_only=False, client_verified_skip=False):
    source = Path(source).resolve()
    records = _load_chain(source)
    matches = [r for r in records if r[1].get('path') == '/PvpBattleMatching']
    if len(matches) != 1 or not _confirmed(matches[0][1]) or matches[0][0] != source:
        raise _failure('Resume requires one confirmed original match')
    matching_index = records.index(matches[0])
    prior = records[:matching_index]
    matched = _message(matches[0], 'PvpBattleMatching')
    before_user = _latest(prior, 'PvpBattleUserInfo')
    before_tickets = free_balances(_latest(prior, 'ChargeCostInfo')).get(15)
    spent = _message(matches[0], 'PvpBattleMatching', request=True).boost_pvp_ticket
    if before_tickets is None or before_tickets < 0 or spent < 1:
        raise _failure('Missing verified frozen ticket payment baseline')
    persistent_spent=max(0,spent-before_tickets)
    before_persistent=after_persistent=None
    refresh_wallet=getattr(api.client,'arena_refresh_wallet',None)
    if persistent_spent:
        login=_latest(prior,'LoginUser')
        if not login.HasField('user_info') or login.user_info.pvp_ticket_stack<persistent_spent:
            raise _failure('Missing verified frozen persistent-ticket payment baseline')
        before_persistent=int(login.user_info.pvp_ticket_stack)
        if not callable(refresh_wallet):
            raise _failure('Persistent-ticket recovery requires a fresh login wallet reader')
    ends = [r for r in records if r[1].get('path') == '/PvpBattleEnd']
    exits = [r for r in records if r[1].get('path') == '/BattleExit']
    if len(ends) > 1 or len(exits) > 1 or (exits and not ends):
        raise _failure('Ambiguous arena mutation history')
    if ends and not _confirmed(ends[0][1]):
        from .recorded_pvp import rejected_settlement, recover_recorded_pvp
        if rejected_settlement(ends[0][1]):
            return recover_recorded_pvp(api, source, records, postcheck_only=postcheck_only)
        raise _failure('Settlement outcome unknown; do not resend')
    if postcheck_only and (not ends or not exits or persistent_spent):
        # The read-only check action must never calculate/settle, send an exit,
        # or refresh a login wallet. The separate resume action handles those.
        raise _failure('Read-only PvP check requires an attempted exit and free-ticket payment')
    destination = Path(api.client.directory).resolve()
    if destination == source or any(destination == d for d, _ in records):
        raise _failure('Resume requires a new evidence directory')
    provider = None
    digest = None
    if not ends:
        observed = _latest([r for r in records[matching_index+1:] if r[0] == source], 'BattleVerifyState')
        if not arena_match_verified(observed, before_user.engine_type):
            raise _failure('Frozen post-match verification incomplete or teams missing')
        inputs = [_latest(prior, n) for n in
                  ('PvpBattleDeckInfo', 'CharInfo', 'CostumeInfo', 'EquipInfo', 'CharAwakeInfo')]
        provider = PythonPvpResultProvider(tables, *inputs)
        try:
            finish = arena_finish(provider, matched, observed, client_verified_skip=client_verified_skip)
        finally:
            raw = json.dumps(provider.report(), ensure_ascii=False, indent=2).encode('utf-8')
            (destination / 'calculation.private.json').write_bytes(raw)
        if finish.get('battle_result') not in (1, 2):
            raise _failure('Computed terminal PvP result missing')
        digest = hashlib.sha256(raw).hexdigest()
        _register_attempt(source, destination, digest)
        current = require(api.call('BattleVerifyState'), 'BattleVerifyState before resume')
        if current.SerializeToString(deterministic=True) != observed.SerializeToString(deterministic=True):
            raise _failure('Current battle differs from frozen match')
        arena_claim_send(api, 'end', source=source, details=finish)
        ended = require_mutation(api.call('PvpBattleEnd', **finish), 'PvpBattleEnd resume')
        if ended.battle_result != finish['battle_result']:
            raise _failure('Resumed PvP result mismatch')
        observe_after('PvpBattleEnd resume', lambda: api.call('BattleVerifyState'))
        arena_claim_send(api, 'exit', source=source)
        require_mutation(api.call('BattleExit', is_resume_cancel=False), 'BattleExit resume')
        final = observe_after('BattleExit resume', lambda: api.call('BattleVerifyState'))
        info = observe_after('PvP account resume', lambda: api.call('PvpBattleUserInfo'))
        costs = observe_after('PvP payment resume', lambda: api.call('ChargeCostInfo', element_type=[15]))
        mode = 'computed_and_settled'
    else:
        # This accepted response audits its OWN submitted request. It is never
        # used as input to a new battle computation or new result submission.
        ended = _message(ends[0], 'PvpBattleEnd')
        submitted = _message(ends[0], 'PvpBattleEnd', request=True)
        if ended.battle_result not in (1, 2) or ended.battle_result != submitted.battle_result:
            raise _failure('Accepted settlement differs from its submitted result')
        _register_attempt(source, destination)
        final = observe_after('Settled PvP state', lambda: api.call('BattleVerifyState'))
        info = observe_after('Settled PvP account', lambda: api.call('PvpBattleUserInfo'))
        costs = observe_after('Settled PvP payment', lambda: api.call('ChargeCostInfo', element_type=[15]))
        check = arena_postcheck(before_user, before_tickets, spent, ended, final, info, costs,
                                before_persistent=before_persistent)
        if not all(v for k, v in check['checks'].items() if k not in ('idle','persistent_tickets')):
            raise _failure('Settled PvP payment or account drift')
        sparse_match = (not exits and before_user.engine_type == pb.BATTLE_ENGINE_V2 and
                        _latest([r for r in records[matching_index+1:] if r[0] == source],
                                'BattleVerifyState').SerializeToString(deterministic=True) == b'\x08\x03')
        if not check['checks']['idle'] or sparse_match and not exits:
            if exits:
                raise _failure('Exit already attempted and battle not idle; never resend')
            end_index = records.index(ends[0])
            checkpoints = [r for r in records[end_index+1:]
                           if r[1].get('path') == '/BattleVerifyState' and _confirmed(r[1])]
            expected = _message(checkpoints[0], 'BattleVerifyState') if checkpoints else _latest(
                [r for r in records[matching_index+1:end_index] if r[0] == source], 'BattleVerifyState')
            if (not arena_match_verified(expected, before_user.engine_type)
                    or final.SerializeToString(deterministic=True) != expected.SerializeToString(deterministic=True)):
                raise _failure('Settled battle differs from its evidenced checkpoint')
            arena_claim_send(api, 'exit', source=source)
            require_mutation(api.call('BattleExit', is_resume_cancel=False), 'BattleExit after accepted settlement')
            final = observe_after('BattleExit recovery', lambda: api.call('BattleVerifyState'))
            info = observe_after('PvP account recovery', lambda: api.call('PvpBattleUserInfo'))
            costs = observe_after('PvP payment recovery', lambda: api.call('ChargeCostInfo', element_type=[15]))
            mode = 'exit_only'
        else:
            mode = 'postcheck_only'
    if persistent_spent:
        from arena_rules import arena_idle
        if not arena_idle(final):
            raise _failure('Paid-ticket recovery requires an idle match before wallet refresh')
        wallet=observe_after('PvP persistent payment recovery',lambda: refresh_wallet('resume-after'))
        after_persistent=int(wallet.pvp_ticket_stack)
        final=observe_after('PvP state after wallet refresh',lambda: api.call('BattleVerifyState'))
        info=observe_after('PvP account after wallet refresh',lambda: api.call('PvpBattleUserInfo'))
        costs=observe_after('PvP payment after wallet refresh',lambda: api.call('ChargeCostInfo',element_type=[15]))
    postcheck = arena_postcheck(before_user, before_tickets, spent, ended, final, info, costs,
                               before_persistent=before_persistent,after_persistent=after_persistent)
    if not postcheck['verified']:
        failed = ','.join(k for k, v in postcheck['checks'].items() if not v)
        raise _failure('Resumed PvP post-state mismatch: ' + failed)
    base = info.base_info
    completion = dict(online_settlement_accepted=True, battle_result=ended.battle_result,
                      change_vp=ended.change_vp, final_state=final.state, recovery_mode=mode,
                      vp=base.vp, win_count=base.win_count, lose_count=base.lose_count,
                      before_vp=before_user.base_info.vp, before_win_count=before_user.base_info.win_count,
                      before_lose_count=before_user.base_info.lose_count,
                      resource_changes=postcheck['resource_changes'], checks=postcheck['checks'],
                      source_evidence=str(source), calculation_sha256=digest)
    (destination / 'completion.private.json').write_text(json.dumps(completion, ensure_ascii=False, indent=2), encoding='utf-8')
    messages = dict(computed_and_settled=('当前对局已按原客户端的本场验证跳过流程单次结算、退出，资源与账号后查通过。'
                                        if provider and provider.finish_source == 'current_match_client_verified_skip'
                                        else '当前对局已由 Python 独立计算并单次结算、退出，资源与账号后查通过。'),
                    exit_only='沿用本场已确认结算，仅完成尚未发送的退出；未重新匹配或重发结算。',
                    postcheck_only='仅通过只读后查确认本场结算和退出结果；未发送任何变更。')
    return dict(message=messages[mode], recovery_mode=mode, battle_result=ended.battle_result,
                change_vp=ended.change_vp, turns=provider.outcome.final_turn if provider and provider.outcome else None,
                events=len(provider.battle.trace) if provider and provider.battle else None,
                resource_changes=postcheck['resource_changes'], checks=postcheck['checks'],
                validation='门票、VP、胜负计数和最终空闲状态均后查通过。')
