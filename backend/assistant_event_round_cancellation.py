"""Refresh interrupted event rounds and abandon any remaining uncompleted entry.

An idle verifier, unchanged stage/payment and stable party allow a fresh entry.
Source BattleUI callback 06008FB0 -> 0601912F(true) cleans a remaining entry;
unknown Start and Exit replies are never rewritten as successful receipts.
"""
import hashlib
import json
from pathlib import Path

import protos_pb2 as pb
from arena_rules import arena_idle
from battle_engine.native_pve import decode
from event_combat import CombatPlan, EVENT_MODE
from assistant_event_start_rejection import (
    STABLE, OBSERVATIONS, ORIGINAL_READS, _json, _sha, _hashes, _request,
    _packets, _anchor, _observe, _validate_observation,
    _checks as _zero_effect_checks)


PROOF = 'event-round-cancellation-proof.private.json'
SOURCE = 'mode17_acknowledged_first_Start_abandon_06008FB0_0601912F_true'
NETWORK_PROOF = 'event-network-refresh-proof.private.json'
NETWORK_SOURCE = 'mode17_unknown_Start_refresh_idle_then_source_Exit_true'
WORKER_PROOF = 'event-worker-refresh-proof.private.json'
WORKER_SOURCE = 'mode17_acknowledged_Start_worker_failure_refresh_idle_then_source_Exit_true'


def event_round_cancellation_candidate(case):
    if case.get('name') not in ('event_battle', 'daily_run', 'daily_resume'):
        return False
    try:
        root = Path(case['evidence'])
        saved = _json(root / 'combat-context.private.json')
        rows = _json(root / 'ledger.private.json')
        starts = [r for r in rows if r.get('path') == '/BattleStart']
        return (saved.get('plan', {}).get('mode') == EVENT_MODE and bool(rows)
            and len(starts) == 1 and starts[0].get('status') == 'returned'
            and starts[0].get('decoded') is True
            and (starts[0].get('transport') or {}).get('http_status') == 200
            and (starts[0].get('transport') or {}).get('error_type') == 0
            and rows[-1].get('path') == '/BattleVerifyState'
            and (root / 'combat-received-turn-1.private.pb').is_file()
            and not any(r.get('path') in ('/BattleEnd', '/BattleExit') for r in rows))
    except (OSError, ValueError, KeyError, TypeError):
        return False


def event_network_recovery_candidate(case):
    if case.get('name') not in ('event_battle','daily_run','daily_resume'):
        return False
    try:
        root=Path(case['evidence']);saved=_json(root/'combat-context.private.json')
        rows=_json(root/'ledger.private.json');last=rows[-1];meta=last.get('transport') or {}
        return (saved.get('plan',{}).get('mode')==EVENT_MODE and last.get('path')=='/BattleStart'
            and last.get('decoded') is not True and bool(meta.get('transport_error') or last.get('status')=='pending')
            and meta.get('http_status') is None and meta.get('error_type') is None
            and not any(r.get('path') in ('/BattleEnd','/BattleExit') for r in rows))
    except (OSError,ValueError,KeyError,TypeError,IndexError):
        return False


def event_worker_recovery_candidate(case):
    if case.get('name') not in ('event_battle','daily_run','daily_resume'):
        return False
    try:
        root=Path(case['evidence'])
        saved=_json(root/'combat-context.private.json')
        failure=_json(root/'pve-rounds-failure.private.json')
        rows=_json(root/'ledger.private.json');last=rows[-1];meta=last.get('transport') or {}
        return (saved.get('plan',{}).get('mode')==EVENT_MODE and bool(failure.get('exception'))
            and last.get('path')=='/BattleStart' and last.get('status')=='returned' and last.get('decoded') is True
            and meta.get('http_status')==200 and meta.get('error_type')==0
            and not any(r.get('path') in ('/BattleEnd','/BattleExit') for r in rows))
    except (OSError,ValueError,KeyError,TypeError,IndexError):
        return False


def load_event_network_recovery(source, context=None):
    return load_event_round_cancellation(source,context,network=True)


def load_event_worker_recovery(source, context=None):
    return load_event_round_cancellation(source,context,worker=True)


def load_event_round_cancellation(source, context=None, *, network=False, worker=False):
    """Reconstruct the exact accepted source from raw, typed and input files."""
    root = Path(source).resolve()
    hashes = _hashes(root)
    saved = _json(root / 'combat-context.private.json')
    plan = CombatPlan(**saved['plan'])
    if plan.mode != EVENT_MODE:
        raise ValueError('原回合取消仅支持mode17活动挑战。')
    claims = {p.name: _json(p) for p in root.glob('combat-send-*.private.json')}
    turns=sorted(int(c['phase'][5:]) for c in claims.values() if
                 isinstance(c.get('phase'),str) and c['phase'].startswith('turn-') and c['phase'][5:].isdigit())
    refresh=network or worker
    if refresh:
        candidate=event_network_recovery_candidate if network else event_worker_recovery_candidate
        if (not candidate(dict(name='event_battle',evidence=str(root))) or not turns
                or turns!=list(range(1,turns[-1]+1))):
            raise ValueError('原活动回合不是连续且有账本证据的中断。')
    phases=['enter']+['turn-'+str(i) for i in turns] if refresh else ['enter','turn-1']
    if set(claims) != {'combat-send-'+phase+'.private.json' for phase in phases}:
        raise ValueError('原回合取消只支持唯一Enter和唯一成功首Start。')
    current = claims['combat-send-enter.private.json'].get('context')
    if (not isinstance(current, dict) or set(current) != {'account', 'data_version'}
            or any(not current[k] for k in current) or context is not None and current != context):
        raise ValueError('原活动回合账号或数据版本不一致。')
    expected_files = {'combat-request-'+p+'.private.pb' for p in phases} | {
        'combat-received-'+p+'.private.pb' for p in (phases[:-1] if network else phases)}
    if {p.name for pattern in ('combat-request-*.private.pb', 'combat-received-*.private.pb')
            for p in root.glob(pattern)} != expected_files:
        raise ValueError('原活动回合包含后续回合、终局、退出或无主阶段。')
    requests = {}
    phase_requests={}
    for phase in phases:
        route='BattleEnter' if phase=='enter' else 'BattleStart'
        claim = claims['combat-send-' + phase + '.private.json']
        raw = (root / ('combat-request-' + phase + '.private.pb')).read_bytes()
        message = getattr(pb, route + 'Request').FromString(raw)
        if (claim != dict(phase=phase, plan=plan.__dict__, context=current, request_sha256=_sha(raw))
                or message.seq or message.SerializeToString(deterministic=True) != raw):
            raise ValueError('原活动回合请求、单发凭证或身份不一致。')
        phase_requests[phase]=message
        if route not in requests:requests[route] = message
    if (requests['BattleEnter'] != pb.BattleEnterRequest(**plan.enter_parameters())
            or requests['BattleStart'].battle_index != plan.battle_deck):
        raise ValueError('原活动回合进入关卡或首Start索引不一致。')
    entered = pb.BattleEnterResponse.FromString((root / 'combat-received-enter.private.pb').read_bytes())
    started = (pb.BattleStartResponse.FromString((root / 'combat-received-turn-1.private.pb').read_bytes())
               if not network or len(turns)>1 else None)
    if entered.battle_deck != plan.battle_deck or entered.engine_type != pb.BATTLE_ENGINE_V2:
        raise ValueError('原活动回合Enter成功回执与预定关卡不一致。')
    data = _json(root / 'native-input.private.json')
    digest = hashlib.sha256(json.dumps(data, separators=(',', ':')).encode('utf8')).hexdigest()
    if (digest != saved.get('input_sha256') or data.get('runtime', {}).get('mode') != plan.mode
            or len(data.get('cases', [])) != 1 or data['cases'][0].get('mode') != 'PackEventBattle'):
        raise ValueError('原活动回合原生输入指纹或模式不一致。')
    packets = _packets(root, current, unknown_start=network, managed_wallet=worker)
    routes = [p['route'] for p in packets]
    if routes.count('BattleEnter') != 1 or routes.count('BattleStart') != (len(turns) if refresh else 1) or routes.count('LoginUser') != 1:
        raise ValueError('原活动回合必须有唯一Enter、首Start及受管钱包。')
    enter_index = routes.index('BattleEnter')
    if refresh:
        if (routes[enter_index:]!=['BattleEnter','SupporterBattleInfo']+['BattleStart']*len(turns)
                or any(r not in ORIGINAL_READS|{'LoginUser'} for r in routes[:enter_index])):
            raise ValueError('活动网络中断原场包含无关变更或非连续回合。')
        for phase,packet in zip(phases, [packets[enter_index]]+packets[enter_index+2:]):
            if packet['request']!=phase_requests[phase]:
                raise ValueError('活动网络中断请求与单发凭证不一致。')
            if not network or phase!=phases[-1]:
                raw=(root/('combat-received-'+phase+'.private.pb')).read_bytes()
                if getattr(pb,packet['route']+'Response').FromString(raw)!=packet['response']:
                    raise ValueError('活动网络中断之前的回执与账本不一致。')
        if network and packets[-1]['response'] is not None:
            raise ValueError('最后Start并非缺回执的网络中断。')
    elif (routes[enter_index:enter_index+3] != ['BattleEnter', 'SupporterBattleInfo', 'BattleStart']
            or any(r not in ORIGINAL_READS | {'LoginUser'} for r in routes[:enter_index])
            or not 1 <= len(packets) - enter_index - 3 <= 30
            or any(r != 'BattleVerifyState' for r in routes[enter_index+3:])):
        raise ValueError('原活动回合不是首Start后仅空验证轮询的中断。')
    for packet in ([] if refresh else packets[enter_index+3:]):
        if packet['request'] != pb.BattleVerifyStateRequest() or not arena_idle(packet['response']):
            raise ValueError('原活动首回合后存在非空结果、计算中状态或额外请求。')
    baselines = {}
    for packet in packets[:enter_index]:
        route, request, response = (packet[k] for k in ('route', 'request', 'response'))
        if route == 'LoginUser':
            wallet = response.user_info
        elif route == 'ChargeCostInfo':
            if set(request.element_type) != {15, 21, 30, 32, 35, 41, 55, 71}:
                raise ValueError('原活动回合缺少完整资源时钟初始化。')
        elif request != _request(route, plan):
            raise ValueError('原活动回合前查超出原定卡带或活动。')
        if route == 'BattleVerifyState' and not arena_idle(response):
            raise ValueError('原活动回合进入前验证器并非空闲。')
        if route in baselines and baselines[route] != response:
            raise ValueError('原活动回合前置基线不稳定。')
        baselines[route] = response
    enter_packet, supporter_packet, start_packet = packets[enter_index:enter_index+3]
    if (enter_packet['request'] != requests['BattleEnter'] or enter_packet['response'] != entered
            or supporter_packet['request'] != pb.SupporterBattleInfoRequest(battle_mode=plan.mode)
            or start_packet['request'] != requests['BattleStart'] or start_packet['response'] != started):
        raise ValueError('原活动回合typed回执与真实成功传输不一致。')
    if (pb.BattleVerifyStateResponse.FromString((root / 'combat-observed-initial.private.pb').read_bytes())
            != baselines.get('BattleVerifyState')
            or pb.SupporterBattleInfoResponse.FromString((root / 'combat-observed-supporter.private.pb').read_bytes())
            != supporter_packet['response']):
        raise ValueError('原活动回合观察回包与原始账本不一致。')
    for route in STABLE:
        if route not in baselines:
            raise ValueError('原活动回合缺少完整角色、服装、装备、觉醒或配队基线。')
        if route in STABLE[:4] and decode(data['party']['raw_messages'][route],
                getattr(pb, route + 'Response')) != baselines[route]:
            raise ValueError('原活动回合原生输入资产与真实前查不一致。')
    teams = data['runtime'].get('teams', [])
    expected_team = pb.MonsterHuntDeckDBInfo(team=1,
        deck_info=[r for r in baselines['DeckInfo'].deck_info if r.position >= 0])
    if len(teams) != 1 or decode(teams[0], pb.MonsterHuntDeckDBInfo) != expected_team:
        raise ValueError('原活动回合原生队伍与真实配队不一致。')
    before = decode(saved['before'], pb.PackEventBattleInfoResponse)
    if (before != baselines.get('PackEventBattleInfo')
            or decode(saved['charge_initialized'], pb.ChargeCostInfoResponse) != baselines.get('ChargeCostInfo')
            or saved.get('wallet') != dict(free=wallet.event_ap_free, stack=wallet.event_ap_stack)):
        raise ValueError('原活动回合进度、资源时钟或真实次数钱包不一致。')
    if worker:
        clocks=[r.cost_item_info.item_count for r in baselines['ChargeCostInfo'].cost_time_info if r.cost_item_info.type==30]
        if clocks!=[wallet.event_ap_free]:
            raise ValueError('原活动免费次数钱包与资源时钟不一致。')
    pack_context = saved.get('pack_context') or {}
    pack_fields = dict(pack_info='PackInfo', field_objects='FieldObjectInfo',
                       field_traps='FieldTrapInfo', pack_state='PackInGameInfo')
    if set(pack_context) != {'pack_id', *pack_fields} or pack_context.get('pack_id') != plan.pack_id:
        raise ValueError('原活动回合缺少完整隐藏卡带进入上下文。')
    for key, route in pack_fields.items():
        if route not in baselines or decode(pack_context[key], getattr(pb, route+'Response')) != baselines[route]:
            raise ValueError('原活动回合卡带进入上下文与真实前查不一致。')
    owned = [r for r in baselines['PackInfo'].pack_info if r.id == plan.pack_id]
    if len(owned) != 1 or owned[0].is_retry or baselines['PackInGameInfo'].has_active_battle:
        raise ValueError('原活动回合进入前不是唯一持有且无活动战斗的卡带。')
    if not refresh or len(turns)>1:
        boundary = _json(root / 'native-boundary.private.json')
        last_phase='turn-'+str(turns[-2]) if refresh else 'turn-1'
        if (boundary.get('request_sha256') != _sha(phase_requests[last_phase])
                or boundary.get('response_sha256') != _sha((root/('combat-received-'+last_phase+'.private.pb')).read_bytes())
                or not isinstance(boundary.get('snapshot'), dict)):
            raise ValueError('原活动回合本机检查点与最后成功Start不一致。')
    elif worker and (root/'native-boundary.private.json').exists():
        raise ValueError('原活动首回合已经完成本机计算，当前不属于回合计算崩溃。')
    if _hashes(root) != hashes:
        raise ValueError('原活动回合绑定期间原件发生变化。')
    return dict(root=root, saved=saved, plan=plan, context=current, hashes=hashes,
                 baselines=baselines, before=before, wallet=wallet, packets=packets, network=network, worker=worker)


def _refresh(bundle):
    return bundle['network'] or bundle['worker']


def _proof_name(bundle):
    return WORKER_PROOF if bundle['worker'] else NETWORK_PROOF if bundle['network'] else PROOF


def _journal(bundle):
    prefix='event-worker-reset-' if bundle['worker'] else 'event-network-reset-' if bundle['network'] else 'event-round-cancel-'
    return _anchor(bundle['root']) / (prefix + _sha(dict(
        root=str(bundle['root']), context=bundle['context']))[:24])


def _binding(bundle):
    source=WORKER_SOURCE if bundle['worker'] else NETWORK_SOURCE if bundle['network'] else SOURCE
    return dict(schema=1, source=source, original_evidence=str(bundle['root']),
        context=bundle['context'], plan=bundle['plan'].__dict__, source_sha256=bundle['hashes'])


def _claim(bundle, target, packets):
    return dict(_binding(bundle), submission_evidence=str(target),
        before_ledger_sha256=_sha([p['row'] for p in packets]),
        request_sha256=_sha(pb.BattleExitRequest(is_resume_cancel=True)))


def event_round_cancellation_status(case):
    if not event_round_cancellation_candidate(case):
        return None
    context = {k: case.get(k) for k in ('account', 'data_version')}
    bundle = load_event_round_cancellation(case['evidence'], context if any(context.values()) else None)
    claimed = (_journal(bundle) / 'cancel-claim.private.json').exists()
    return dict(can_resume=True, can_check=True, can_cancel=not claimed,
        round_cancellation=True, rejected=False, battle_completed=False,
        cancellation_already_claimed=claimed,
        reason='活动首Start已成功，但逐回合空验证并非战果；只核对零消耗并单次放弃原入场，不重发原Start。')


def _cancel_claim(bundle, journal, *, recover_copy=False):
    from assistant_permanent_combat import _save_once
    claim = _json(journal / 'cancel-claim.private.json')
    submission = Path(claim.get('submission_evidence', '')).resolve()
    if submission.parent != _anchor(bundle['root']) or submission in (bundle['root'], journal):
        raise ValueError('活动回合取消必须使用原件之外的独立任务。')
    packets = _packets(submission, bundle['context'], allow_incomplete=True, managed_wallet=bundle['worker'])
    before = packets[:len(OBSERVATIONS)]
    _validate_observation(before, bundle)
    if (not before[3]['response'].has_active_battle or claim != _claim(bundle, submission, before)
            or _json(journal / 'binding.private.json') != _binding(bundle)
            or (journal / 'cancel-request.private.pb').read_bytes()
                != pb.BattleExitRequest(is_resume_cancel=True).SerializeToString(deterministic=True)):
        raise ValueError('活动回合取消单发凭证、原件或前查不一致。')
    mutations = [p for p in packets if p['route'] not in ORIGINAL_READS | {'LoginUser'}]
    if len(mutations) != 1 or mutations[0] is not packets[len(OBSERVATIONS)] or mutations[0]['route'] != 'BattleExit':
        raise ValueError('活动回合取消没有唯一原位置Exit。')
    packet = mutations[0]
    if packet['request'] != pb.BattleExitRequest(is_resume_cancel=True):
        raise ValueError('活动回合取消不是来源允许的Exit(true)。')
    response = packet['response']
    receipt = journal / 'cancel-response.private.pb'
    if response is None:
        if receipt.exists():
            raise ValueError('活动回合取消未知传输与本地成功回执冲突。')
        return claim, before, None
    raw = response.SerializeToString(deterministic=True)
    if receipt.exists():
        if receipt.read_bytes() != raw:
            raise ValueError('活动回合取消持久回执与真实传输不一致。')
    elif recover_copy:
        _save_once(receipt, raw, binary=True)
    else:
        raise ValueError('活动回合取消缺少持久成功回执。')
    return claim, before, response


def _checks(bundle, before, after):
    # Reuse only the established wallet/assets/pack zero-effect checks. The
    # source loader above proves acceptance, so omit the rejected-Start label.
    checks = _zero_effect_checks(bundle, before, after, cancelled=True)
    checks.pop('original_first_start_explicitly_rejected')
    checks.update(original_first_start_acknowledged=True,
                  original_only_empty_verifier_polls=True,
                  no_original_end_exit_or_later_start=True,
                  no_empty_verifier_used_as_computed_result=True)
    if _refresh(bundle):
        for key in ('original_first_start_acknowledged','original_only_empty_verifier_polls','no_original_end_exit_or_later_start'):
            checks.pop(key)
        checks.update(no_original_settlement_sent=True,current_server_idle_and_progress_unchanged=True)
        checks['last_start_transport_unknown' if bundle['network'] else 'last_start_acknowledged_before_worker_failure']=True
    return checks


def _unresolved(reason, **extra):
    return dict(resolved=False, round_cancellation=True, rejected=False, cancelled=False,
        battle_completed=False, stage_completed=False, battle_result=None, result=None,
        free_event_ap_spent=0, can_resume=False, mutation_requests_sent=0, reason=reason, **extra)


def event_network_recovery_status(case):
    if not event_network_recovery_candidate(case):return None
    context={k:case.get(k) for k in ('account','data_version')}
    bundle=load_event_network_recovery(case['evidence'],context if any(context.values()) else None)
    return dict(can_resume=True,can_check=True,network_refresh=True,
        reason='原回合网络中断；核对时刷新服务器进度与次数，清理未结算入场后继续日常，不重发旧回合。')


def event_worker_recovery_status(case):
    if not event_worker_recovery_candidate(case):return None
    context={k:case.get(k) for k in ('account','data_version')}
    load_event_worker_recovery(case['evidence'],context if any(context.values()) else None)
    return dict(can_resume=True,can_check=True,worker_refresh=True,
        reason='原回合已有服务器回执，本机计算中断。核对次数、进度与空闲战斗状态后，可恢复当前日常。')


def recover_event_network_recovery(service,case,*,cancel=True):
    return recover_event_round_cancellation(service,case,cancel=cancel,network=True)


def recover_event_worker_recovery(service,case,*,cancel=True):
    return recover_event_round_cancellation(service,case,cancel=cancel,worker=True)


def recover_event_round_cancellation(service, case, *, cancel=False, network=False, worker=False):
    """Abandon one accepted entry once; never replay Start or claim a win."""
    from assistant_permanent_combat import _save_once
    context = {k: getattr(service.api.client, 'state_context', {}).get(k) for k in ('account', 'data_version')}
    if any(not context[k] or case.get(k) != context[k] for k in context):
        raise ValueError('活动回合取消当前账号或设计版本不一致。')
    bundle = load_event_round_cancellation(case['evidence'], context,network=network,worker=worker)
    refresh = _refresh(bundle)
    if case.get('parameters') != dict(uid=bundle['plan'].event_uid, id=bundle['plan'].stage_id):
        raise ValueError('活动回合取消不是日常原定关卡。')
    root, target = bundle['root'], Path(service.api.client.directory).resolve()
    journal = _journal(bundle)
    if target.parent != _anchor(root) or target in (root, journal):
        raise ValueError('活动回合取消需要原件之外的独立任务目录。')
    if _json(target / 'ledger.private.json') if (target / 'ledger.private.json').exists() else []:
        raise ValueError('活动回合取消必须从独立空账本开始。')
    claim_path = journal / 'cancel-claim.private.json'
    receipt_path = journal / 'cancel-response.private.pb'
    if receipt_path.exists() and not claim_path.exists():
        raise ValueError('活动回合取消回执缺少单发记录。')
    sent = 0
    if claim_path.exists():
        claim, before, response = _cancel_claim(bundle, journal, recover_copy=True)
        before_evidence = claim['submission_evidence']
        _observe(service, bundle)
        after = _packets(target, context, managed_wallet=worker)
        _validate_observation(after, bundle, inactive=True)
        if response is None and not refresh:
            return _unresolved('活动取消已经唯一发送但成功回执未知；只后查，不重发。',
                               cancellation_already_claimed=True)
    else:
        _observe(service, bundle)
        before = _packets(target, context, managed_wallet=worker)
        observed = _validate_observation(before, bundle)
        if not observed['PackInGameInfo'].has_active_battle and refresh:
            before_evidence=str(target)
            _observe(service,bundle)
            after=_packets(target,context,managed_wallet=worker)[len(OBSERVATIONS):]
        elif not observed['PackInGameInfo'].has_active_battle:
            return _unresolved('原成功Start当前无活动入场，但没有本模块的取消回执；未伪称取消或战斗完成。',
                               can_cancel=False)
        elif not cancel:
            return _unresolved('原回合已有成功回执且仍保留入场；只读核对未发送放弃。',
                               can_cancel=True, cancellation_required=True)
        elif callable(getattr(service, 'stopped', None)) and service.stopped():
            raise ValueError('活动回合唯一取消前已停止。')
        else:
            if _hashes(root) != bundle['hashes']:
                raise ValueError('活动回合原件在唯一取消前发生变化。')
            _save_once(journal / 'binding.private.json', _binding(bundle))
            request = pb.BattleExitRequest(is_resume_cancel=True)
            _save_once(journal / 'cancel-request.private.pb', request.SerializeToString(deterministic=True), binary=True)
            _save_once(claim_path, _claim(bundle, target, before))
            response = service.mutation('BattleExit', request=request)
            if not isinstance(response, pb.BattleExitResponse):
                raise ValueError('活动回合取消没有typed成功回执，保留单发记录。')
            _save_once(receipt_path, response.SerializeToString(deterministic=True), binary=True)
            before_evidence, sent = str(target), 1
            _observe(service, bundle)
            after = _packets(target, context, managed_wallet=worker)[len(OBSERVATIONS)+1:]
    checks = _checks(bundle, before, after)
    result = dict(resolved=True, round_cancellation=not refresh, cancelled=not refresh, rejected=False,
        status='refreshed_interrupted_event_round' if refresh else 'cancelled_unfinished_event_round', battle_completed=False, stage_completed=False,
        battle_result=None, result=None, free_event_ap_spent=0, can_resume=True,
        mutation_requests_sent=sent, checks=checks, original_evidence=str(root),
        cancellation_evidence=str(journal))
    if refresh:
        result.update(cleanup_confirmed=True,
            cleanup_receipt_available=receipt_path.is_file(),
            validation='已按服务器当前状态刷新：原场未结算、进度和次数未变，残留入场已清理，可继续剩余日常。')
        result['network_refresh' if network else 'worker_refresh']=True
    proof = dict(_binding(bundle), before_evidence=before_evidence,
        before_ledger_sha256=_sha([p['row'] for p in before]), after_evidence=str(target),
        after_ledger_sha256=_sha([p['row'] for p in after]), **result)
    _save_once(target / _proof_name(bundle), proof)
    verified = verify_event_round_cancellation(root, target, context=context,network=network,worker=worker)
    return service.verified('event_round_cancellation', service.export(result), list(verified['checks']))


def verify_event_network_recovery(original,recovery,*,context=None):
    return verify_event_round_cancellation(original,recovery,context=context,network=True)


def verify_event_worker_recovery(original,recovery,*,context=None):
    return verify_event_round_cancellation(original,recovery,context=context,worker=True)


def verify_event_round_cancellation(original, recovery, *, context=None, network=False, worker=False):
    """Recompute cancellation and zero payment from complete original packets."""
    bundle = load_event_round_cancellation(original, context,network=network,worker=worker)
    refresh = _refresh(bundle)
    root, target = bundle['root'], Path(recovery).resolve()
    proof = _json(target / _proof_name(bundle))
    journal = _journal(bundle)
    if (target.parent != _anchor(root) or target in (root, journal)
            or any(proof.get(k) != v for k, v in _binding(bundle).items())
            or proof.get('after_evidence') != str(target)
            or proof.get('cancellation_evidence') != str(journal)):
        raise ValueError('活动回合取消证明与原件、账号或独立目录不一致。')
    has_claim=(journal/'cancel-claim.private.json').is_file()
    if not has_claim and refresh:
        claim=dict(submission_evidence=str(target));before=_packets(target,bundle['context'],managed_wallet=worker)[:len(OBSERVATIONS)];response=None
        _validate_observation(before,bundle,inactive=True)
    else:claim, before, response = _cancel_claim(bundle, journal)
    if response is None and not refresh:
        raise ValueError('活动回合取消缺少唯一成功Exit回执。')
    packets = _packets(target, bundle['context'], managed_wallet=worker)
    same = has_claim and Path(claim['submission_evidence']).resolve() == target
    expected = (list(OBSERVATIONS)*2 if refresh and not has_claim else
                list(OBSERVATIONS)+['BattleExit']+list(OBSERVATIONS) if same else list(OBSERVATIONS))
    after = packets[len(OBSERVATIONS):] if refresh and not has_claim else packets[len(OBSERVATIONS)+1:] if same else packets
    sent = int(same)
    if ([p['route'] for p in packets] != expected
            or proof.get('before_evidence') != claim['submission_evidence']
            or proof.get('before_ledger_sha256') != _sha([p['row'] for p in before])
            or proof.get('after_ledger_sha256') != _sha([p['row'] for p in after])
            or proof.get('mutation_requests_sent') != sent):
        raise ValueError('活动回合取消证明与完整前后查及单发账本不一致。')
    checks = _checks(bundle, before, after)
    if (any(proof.get(k) is not True for k in ('resolved', 'can_resume'))
            or proof.get('round_cancellation') is not (not refresh) or proof.get('cancelled') is not (not refresh)
            or refresh and (proof.get('network_refresh' if network else 'worker_refresh') is not True or proof.get('cleanup_confirmed') is not True
                            or proof.get('cleanup_receipt_available') is not (response is not None))
            or any(proof.get(k) is not False for k in ('rejected', 'battle_completed', 'stage_completed'))
            or proof.get('battle_result', 'missing') is not None or proof.get('result', 'missing') is not None
            or proof.get('free_event_ap_spent') != 0 or proof.get('checks') != checks
            or proof.get('status') != ('refreshed_interrupted_event_round' if refresh else 'cancelled_unfinished_event_round')):
        raise ValueError('活动回合取消不能伪称拒绝、胜利、完成或非零消耗。')
    return dict(resolved=True, round_cancellation=not refresh, cancelled=not refresh, rejected=False,
        network_refresh=network, worker_refresh=worker, cleanup_confirmed=True,
        battle_completed=False, stage_completed=False, battle_result=None, result=None,
        free_event_ap_spent=0, can_resume=True, checks=checks, original_evidence=str(root),
        recovery_evidence=str(target), proof=proof, source_sha256=bundle['hashes'], plan=bundle['plan'])
