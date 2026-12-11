"""Bind an explicitly rejected first event Start and recover without replay.

Only a mode17 Enter followed by one HTTP200/error2/packet0 empty Start is
eligible. A source Exit(true) may cancel its remaining hidden-pack entry once;
neither an idle verifier nor a saved result dictionary proves zero payment.
"""
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re

import protos_pb2 as pb
from arena_rules import arena_idle
from battle_engine.inputs import clone
from battle_engine.native_pve import decode
from event_combat import CombatPlan, EVENT_MODE


PROOF = 'event-start-rejection-proof.private.json'
SOURCE = 'mode17_explicit_first_Start_rejection_06008FB0_0601912F_true'
STABLE = ('CharInfo', 'CostumeInfo', 'EquipInfo', 'CharAwakeInfo', 'DeckInfo', 'DeckCostumeSettingInfo')
OBSERVATIONS = ('BattleVerifyState', 'LoginUser', 'PackInfo', 'PackInGameInfo', *STABLE,
                'PackEventBattleInfo', 'BattleVerifyState')
ORIGINAL_READS = frozenset(('BattleVerifyState', 'ChargeCostInfo', 'EventScheduleInfo',
    'ServerNowTime', 'EventHubInfo', 'PackEventBattleInfo', 'PackInfo', 'PackInGameInfo',
    'FieldObjectInfo', 'FieldTrapInfo', 'PresetInfo', *STABLE))


def _json(path):
    return json.loads(Path(path).read_text('utf8'))


def _sha(value):
    if hasattr(value, 'SerializeToString'):
        value = value.SerializeToString(deterministic=True)
    if not isinstance(value, bytes):
        value = json.dumps(value, sort_keys=True, separators=(',', ':')).encode()
    return hashlib.sha256(value).hexdigest()


def _hashes(root):
    paths = sorted(p for p in root.rglob('*') if p.is_file())
    if any(p.is_symlink() for p in paths):
        raise ValueError('活动原场证据不能包含链接。')
    return {p.relative_to(root).as_posix(): _sha(p.read_bytes()) for p in paths}


def _path(root, relative):
    path = (root / relative).resolve()
    if not path.is_relative_to(root) or path.is_symlink():
        raise ValueError('活动原场证据路径越界。')
    return path


def _request(route, plan):
    params = ({'pack_id': plan.pack_id} if route in ('PackInGameInfo', 'FieldObjectInfo') else
        {'pack_id': plan.pack_id, 'map_id': 0} if route == 'FieldTrapInfo' else
        {'event_uid': [plan.event_uid]} if route == 'PackEventBattleInfo' else {})
    return getattr(pb, route + 'Request')(**params)


def _login(root, row, following, context, *, managed_wallet=False):
    prefix = row.get('prefix', '')
    if not re.fullmatch(r'wallet-refresh-[0-9]{4}/login', prefix):
        raise ValueError('活动次数钱包不是独立受管登录。')
    directory = _path(root, prefix).parent
    first = (directory / 'login-response.private.pb').read_bytes()
    second = (directory / 'login.response.private.pb').read_bytes()
    message = pb.LoginUserResponse.FromString(first)
    meta = row.get('transport') or {}
    result_path=directory/'login-result.private.json'
    session_path=directory/'session-before.private.json'
    if (managed_wallet and not meta and not result_path.exists() and not session_path.exists()
            and row.get('wallet_purpose')=='event_shop'
            and row.get('arena_wallet_phase') in ('combat-before','event-start-rejection-postcheck')):
        # The WebUI account manager writes two sanitized typed receipts after
        # checking the live owner. It does not emit the legacy CLI metadata.
        if (row.get('status')!='returned' or row.get('decoded') is not True or first!=second
                or not message.HasField('user_info') or message.user_info.owner_index<=0 or message.user_info.user_key
                or hashlib.sha256(str(message.user_info.owner_index).encode()).hexdigest()[:24]!=context['account']):
            raise ValueError('受管活动钱包回执不完整或账号不一致。')
        return message
    result = _json(result_path)
    session = _json(session_path)
    seq = meta.get('request_seq')
    before = int(datetime.fromisoformat(row['time']).timestamp())
    after = int(datetime.fromisoformat(following['time']).timestamp())
    if (row.get('status') != 'returned' or row.get('decoded') is not True
            or result != meta or meta.get('path') != '/LoginUser'
            or meta.get('credential_source') != 'game_client' or meta.get('http_status') != 200
            or meta.get('error_type') != 0 or type(seq) is not int or not before <= seq <= after
            or first != second or not message.HasField('user_info') or message.user_info.owner_index <= 0
            or str(message.user_info.owner_index) != str(session.get('owner_index'))
            or hashlib.sha256(str(message.user_info.owner_index).encode()).hexdigest()[:24] != context['account']):
        raise ValueError('活动次数钱包账号、真实登录回执或时间窗口不一致。')
    return message


def _packets(root, context, *, rejected_start=False, allow_incomplete=False, unknown_start=False, managed_wallet=False):
    rows = _json(root / 'ledger.private.json')
    if not isinstance(rows, list) or not rows:
        raise ValueError('活动原场缺少完整传输账本。')
    from assistant_event_presets import verified_preparation_range
    preparation=verified_preparation_range(root,context)
    packets, previous, sequences = [], 0, set()
    for index, row in enumerate(rows):
        route = row.get('path', '').lstrip('/')
        if route == 'LoginUser':
            if index + 1 >= len(rows):
                raise ValueError('受管登录后没有对应业务后查。')
            value = _login(root, row, rows[index + 1], context, managed_wallet=managed_wallet)
            packets.append(dict(route=route, request=None, response=value, row=row))
            continue
        prefix = f'{index + 1:03d}-{route}'
        meta = row.get('transport') or {}
        seq = meta.get('request_seq')
        if (not route or row.get('prefix') != prefix or meta.get('path') != '/' + route
                or type(seq) is not int or seq <= previous or seq in sequences):
            raise ValueError('活动账本序号、请求路由或目录不一致。')
        previous = seq
        sequences.add(seq)
        request = getattr(pb, route + 'Request').FromString(
            _path(root, prefix + '.request.private.pb').read_bytes())
        if request.seq != seq:
            raise ValueError('活动typed请求序号与传输不一致。')
        request.ClearField('seq')
        wire_path = _path(root, prefix + '.wire-response.private.txt')
        response_path = _path(root, prefix + '.response.private.pb')
        success = (row.get('status') == 'returned' and row.get('decoded') is True
                   and meta.get('http_status') == 200 and meta.get('error_type') == 0)
        rejected = rejected_start and route == 'BattleStart' and index == len(rows) - 1
        if not success and not rejected:
            if (unknown_start and route == 'BattleStart' and index == len(rows)-1
                    and row.get('decoded') is not True and not response_path.exists()
                    and not wire_path.exists() and (meta.get('transport_error') or row.get('status')=='pending')
                    and meta.get('http_status') is None and meta.get('error_type') is None):
                packets.append(dict(route=route, request=request, response=None, row=row))
                continue
            if allow_incomplete and route in ORIGINAL_READS | {'BattleExit'} and not response_path.exists():
                packets.append(dict(route=route, request=request, response=None, row=row))
                continue
            raise ValueError('活动账本包含未确认请求。')
        wire = _json(wire_path)
        if (not _path(root, prefix + '.wire-request.private.txt').read_bytes()
                or wire.get('errorType') != meta.get('error_type')
                or wire.get('packetCode') != meta.get('packet_code')
                or wire.get('serverNowTime') != meta.get('server_now_time')):
            raise ValueError('活动wire响应与原传输元数据不一致。')
        if rejected:
            if (row.get('status') != 'returned' or row.get('decoded') is not False
                    or meta.get('http_status') != 200 or meta.get('error_type') != 2
                    or wire.get('errorType') != 2 or wire.get('packetCode') != 0
                    or wire.get('length') != 0 or wire.get('data') != ''
                    or wire.get('errorMessage') != '' or wire.get('notify') is not None
                    or response_path.exists()):
                raise ValueError('不是首个活动Start的明确空数据业务2拒绝。')
            response = None
        else:
            raw = response_path.read_bytes()
            response = getattr(pb, route + 'Response').FromString(raw)
            # Transport counts the received protobuf bytes; the journal stores
            # ParseFromString -> SerializeToString output, which can canonicalize
            # explicit default values (notably CostumeInfo). Bind both artifacts
            # through their immutable source hashes instead of equating lengths.
            if type(meta.get('response_bytes', len(raw))) is not int or meta.get('response_bytes', len(raw)) < 0:
                raise ValueError('活动原传输响应长度无效。')
        packets.append(dict(route=route, request=request, response=response, row=row))
    # Keep the already verified configuration transaction out of combat's
    # stable baseline comparison. Original numbered wire packets stay intact.
    if preparation:
        start,end=preparation
        packets=[p for i,p in enumerate(packets) if not start<=i<end]
    return packets


def event_start_rejection_candidate(case):
    if case.get('name') not in ('event_battle', 'daily_run', 'daily_resume'):
        return False
    try:
        root = Path(case['evidence'])
        saved = _json(root / 'combat-context.private.json')
        rows = _json(root / 'ledger.private.json')
        return (saved.get('plan', {}).get('mode') == EVENT_MODE and bool(rows)
            and rows[-1].get('path') == '/BattleStart'
            and (rows[-1].get('transport') or {}).get('http_status') == 200
            and (rows[-1].get('transport') or {}).get('error_type') == 2
            and not (root / 'combat-received-turn-1.private.pb').exists())
    except (OSError, ValueError, KeyError, TypeError):
        return False


def load_event_start_rejection(source, context=None):
    root = Path(source).resolve()
    hashes = _hashes(root)
    saved = _json(root / 'combat-context.private.json')
    plan = CombatPlan(**saved['plan'])
    if plan.mode != EVENT_MODE:
        raise ValueError('活动首Start拒绝恢复只支持mode17。')
    claims = {p.name: _json(p) for p in root.glob('combat-send-*.private.json')}
    if set(claims) != {'combat-send-enter.private.json', 'combat-send-turn-1.private.json'}:
        raise ValueError('活动原场并非仅进入和首次Start的单发记录。')
    current = claims['combat-send-enter.private.json'].get('context')
    if (not isinstance(current, dict) or set(current) != {'account', 'data_version'}
            or any(not current[k] for k in current) or context is not None and current != context):
        raise ValueError('活动原场账号或数据版本不一致。')
    expected_files = {'combat-request-enter.private.pb', 'combat-received-enter.private.pb',
                      'combat-request-turn-1.private.pb'}
    if {p.name for pattern in ('combat-request-*.private.pb', 'combat-received-*.private.pb')
            for p in root.glob(pattern)} != expected_files:
        raise ValueError('活动首Start拒绝含无主阶段、成功回合或终局。')
    requests = {}
    for phase, route in (('enter', 'BattleEnter'), ('turn-1', 'BattleStart')):
        claim = claims['combat-send-' + phase + '.private.json']
        raw = (root / ('combat-request-' + phase + '.private.pb')).read_bytes()
        message = getattr(pb, route + 'Request').FromString(raw)
        if (claim != dict(phase=phase, plan=plan.__dict__, context=current, request_sha256=_sha(raw))
                or message.seq or message.SerializeToString(deterministic=True) != raw):
            raise ValueError('活动原场单发请求、身份或指纹不一致。')
        requests[route] = message
    if (requests['BattleEnter'] != pb.BattleEnterRequest(**plan.enter_parameters())
            or requests['BattleStart'].battle_index != plan.battle_deck):
        raise ValueError('活动原场进入关卡或Start索引不一致。')
    entered = pb.BattleEnterResponse.FromString((root / 'combat-received-enter.private.pb').read_bytes())
    if entered.battle_deck != plan.battle_deck or entered.engine_type != pb.BATTLE_ENGINE_V2:
        raise ValueError('活动原场进入回执不一致。')
    data = _json(root / 'native-input.private.json')
    digest = hashlib.sha256(json.dumps(data, separators=(',', ':')).encode('utf8')).hexdigest()
    if (digest != saved.get('input_sha256') or data.get('runtime', {}).get('mode') != plan.mode
            or len(data.get('cases', [])) != 1 or data['cases'][0].get('mode') != 'PackEventBattle'):
        raise ValueError('活动原场原生输入或模式指纹不一致。')
    packets = _packets(root, current, rejected_start=True)
    routes = [p['route'] for p in packets]
    if (routes.count('BattleEnter') != 1 or routes.count('BattleStart') != 1
            or routes[-3:] != ['BattleEnter', 'SupporterBattleInfo', 'BattleStart']
            or any(r not in ORIGINAL_READS | {'LoginUser'} for r in routes[:-3])
            or routes.count('LoginUser') != 1):
        raise ValueError('活动首Start原始完整链包含额外操作或时序不一致。')
    baselines = {}
    for packet in packets[:-3]:
        route, request, response = (packet[k] for k in ('route', 'request', 'response'))
        if route == 'LoginUser':
            wallet = response.user_info
        elif route == 'ChargeCostInfo':
            if set(request.element_type) != {15, 21, 30, 32, 35, 41, 55, 71}:
                raise ValueError('活动原场不是来源要求的完整资源时钟读取。')
        elif request != _request(route, plan):
            raise ValueError('活动原场只读请求不是原定关卡范围。')
        if route == 'BattleVerifyState' and not arena_idle(response):
            raise ValueError('活动原场进入前并非真实空闲。')
        if route in baselines and baselines[route] != response:
            raise ValueError('活动原场前置状态不稳定。')
        baselines[route] = response
    if (packets[-3]['request'] != requests['BattleEnter'] or packets[-3]['response'] != entered
            or packets[-2]['request'] != pb.SupporterBattleInfoRequest(battle_mode=plan.mode)
            or packets[-1]['request'] != requests['BattleStart']):
        raise ValueError('活动原场typed请求与单发凭证不一致。')
    if (pb.BattleVerifyStateResponse.FromString((root / 'combat-observed-initial.private.pb').read_bytes())
            != baselines.get('BattleVerifyState')
            or pb.SupporterBattleInfoResponse.FromString((root / 'combat-observed-supporter.private.pb').read_bytes())
            != packets[-2]['response']):
        raise ValueError('活动原场观察回包与原始账本不一致。')
    for route in STABLE:
        if route not in baselines:
            raise ValueError('活动原场缺少完整库存及配队基线。')
        if route in STABLE[:4] and decode(data['party']['raw_messages'][route],
                getattr(pb, route + 'Response')) != baselines[route]:
            raise ValueError('活动原场原生输入库存与真实前查不一致。')
    teams = data['runtime'].get('teams', [])
    expected_team = pb.MonsterHuntDeckDBInfo(team=1,
        deck_info=[r for r in baselines['DeckInfo'].deck_info if r.position >= 0])
    if len(teams) != 1 or decode(teams[0], pb.MonsterHuntDeckDBInfo) != expected_team:
        raise ValueError('活动原场原生输入队伍与真实配队不一致。')
    before = decode(saved['before'], pb.PackEventBattleInfoResponse)
    if (before != baselines.get('PackEventBattleInfo')
            or decode(saved['charge_initialized'], pb.ChargeCostInfoResponse) != baselines.get('ChargeCostInfo')
            or saved.get('wallet') != dict(free=wallet.event_ap_free, stack=wallet.event_ap_stack)):
        raise ValueError('活动原场进度、完整资源时钟或免费次数与原始回包不一致。')
    if _hashes(root) != hashes:
        raise ValueError('活动原场绑定期间原件发生变化。')
    return dict(root=root, saved=saved, plan=plan, context=current, hashes=hashes,
                baselines=baselines, before=before, wallet=wallet, packets=packets)


def _anchor(root):
    return root.parent.parent if (root.parent / 'daily-checkpoint.private.json').is_file() else root.parent


def _journal(bundle):
    return _anchor(bundle['root']) / ('event-start-cancel-' + _sha(dict(
        root=str(bundle['root']), context=bundle['context']))[:24])


def event_start_rejection_status(case):
    if not event_start_rejection_candidate(case):
        return None
    context = {k: case.get(k) for k in ('account', 'data_version')}
    if not any(context.values()):
        context = None
    bundle = load_event_start_rejection(case['evidence'], context)
    claimed = (_journal(bundle) / 'cancel-claim.private.json').exists()
    return dict(can_resume=True, can_check=True, can_cancel=not claimed,
        rejected=True, battle_completed=False, cancellation_already_claimed=claimed,
        reason='活动首回合明确拒绝；仅核对零消耗及取消残留入场，不重发原Start。')


def _validate_observation(packets, bundle, *, inactive=False):
    if [p['route'] for p in packets] != list(OBSERVATIONS):
        raise ValueError('活动拒绝后查链不完整。')
    plan = bundle['plan']
    for packet in packets:
        if packet['route'] != 'LoginUser' and packet['request'] != _request(packet['route'], plan):
            raise ValueError('活动拒绝后查请求越出原关卡。')
    if not arena_idle(packets[0]['response']) or not arena_idle(packets[-1]['response']):
        raise ValueError('活动拒绝后服务器存在战斗结果，不能取消或解除原记录。')
    observed = {p['route']: p['response'] for p in packets}
    owned = [r for r in observed['PackInfo'].pack_info if r.id == plan.pack_id]
    if len(owned) != 1 or owned[0].is_retry:
        raise ValueError('活动隐藏卡带持有状态不明确。')
    user = observed['LoginUser'].user_info
    if (user.event_ap_free != bundle['wallet'].event_ap_free
            or user.event_ap_stack != bundle['wallet'].event_ap_stack):
        raise ValueError('活动拒绝后的免费或累积次数与原操作前不一致。')
    if any(observed[r] != bundle['baselines'][r] for r in STABLE):
        raise ValueError('活动拒绝后完整库存或配队发生变化。')
    if observed['PackEventBattleInfo'] != bundle['before']:
        raise ValueError('活动拒绝后原活动进度发生变化。')
    if inactive and observed['PackInGameInfo'].has_active_battle:
        raise ValueError('活动取消后仍有残留入场。')
    return observed


def _observe(service, bundle):
    refresh = getattr(service.api.client, 'event_refresh_wallet', None)
    if not callable(refresh):
        raise ValueError('活动拒绝核对缺少受管实时次数钱包。')
    for route in OBSERVATIONS:
        if route == 'LoginUser':
            value = refresh('event-start-rejection-postcheck')
            if not isinstance(value, pb.UserDBInfo):
                raise ValueError('活动拒绝核对没有真实次数钱包。')
        else:
            parameters = ({'pack_id': bundle['plan'].pack_id} if route == 'PackInGameInfo' else
                {'event_uid': [bundle['plan'].event_uid]} if route == 'PackEventBattleInfo' else {})
            service.read(route, **parameters)


def _binding(bundle):
    return dict(schema=1, source=SOURCE, original_evidence=str(bundle['root']),
        context=bundle['context'], plan=bundle['plan'].__dict__, source_sha256=bundle['hashes'])


def _claim(bundle, target, packets):
    return dict(_binding(bundle), submission_evidence=str(target),
        before_ledger_sha256=_sha([p['row'] for p in packets]),
        request_sha256=_sha(pb.BattleExitRequest(is_resume_cancel=True)))


def _cancel_claim(bundle, journal, *, recover_copy=False):
    from assistant_permanent_combat import _save_once
    claim = _json(journal / 'cancel-claim.private.json')
    submission = Path(claim.get('submission_evidence', '')).resolve()
    if submission.parent != _anchor(bundle['root']) or submission in (bundle['root'], journal):
        raise ValueError('活动取消必须在原件之外的独立任务中发送。')
    packets = _packets(submission, bundle['context'], allow_incomplete=True)
    before = packets[:len(OBSERVATIONS)]
    _validate_observation(before, bundle)
    if (not before[3]['response'].has_active_battle or claim != _claim(bundle, submission, before)
            or _json(journal / 'binding.private.json') != _binding(bundle)
            or (journal / 'cancel-request.private.pb').read_bytes()
                != pb.BattleExitRequest(is_resume_cancel=True).SerializeToString(deterministic=True)):
        raise ValueError('活动取消单发凭证、原件绑定或前查不一致。')
    mutations = [p for p in packets if p['route'] not in ORIGINAL_READS | {'LoginUser'}]
    if len(mutations) != 1 or mutations[0] is not packets[len(OBSERVATIONS)] or mutations[0]['route'] != 'BattleExit':
        raise ValueError('活动取消不存在唯一原位置Exit。')
    packet = mutations[0]
    if packet['request'] != pb.BattleExitRequest(is_resume_cancel=True):
        raise ValueError('活动取消不是来源允许的Exit(true)。')
    response = packet['response']
    receipt = journal / 'cancel-response.private.pb'
    if response is None:
        if receipt.exists():
            raise ValueError('活动取消未确认传输与本地成功回执冲突。')
        return claim, before, None
    raw = response.SerializeToString(deterministic=True)
    if receipt.exists():
        if receipt.read_bytes() != raw:
            raise ValueError('活动取消持久回执与真实传输不一致。')
    elif recover_copy:
        _save_once(receipt, raw, binary=True)
    else:
        raise ValueError('活动取消缺少持久回执。')
    return claim, before, response


def _checks(bundle, before, after, *, cancelled):
    left, right = _validate_observation(before, bundle), _validate_observation(after, bundle, inactive=True)
    old_pack, new_pack = clone(left['PackInGameInfo']), clone(right['PackInGameInfo'])
    from assistant_field_talents import _verify_reputation
    # Source 020F9 advances ElapsedSeconds while the server clock runs. Retain
    # every group/state/unknown field and bound only that passive counter by
    # the two authenticated PackInGameInfo response timestamps.
    _verify_reputation(old_pack, pb.TalentSkillUseResponse(), new_pack,
        before_time=(before[3]['row'].get('transport') or {}).get('server_now_time'),
        after_time=(after[3]['row'].get('transport') or {}).get('server_now_time'))
    old_pack.ClearField('reputation_info')
    new_pack.ClearField('reputation_info')
    old_pack.ClearField('has_active_battle')
    new_pack.ClearField('has_active_battle')
    checks = dict(original_files_unchanged=_hashes(bundle['root']) == bundle['hashes'],
        original_enter_acknowledged=True, original_first_start_explicitly_rejected=True,
        original_claims_and_native_input_bound=True, original_account_and_version_bound=True,
        complete_assets_and_decks_unchanged=all(left[r] == right[r] for r in STABLE),
        original_event_progress_unchanged=left['PackEventBattleInfo'] == right['PackEventBattleInfo'],
        original_free_and_stacked_event_ap_unchanged=left['LoginUser'].user_info.event_ap_free ==
            right['LoginUser'].user_info.event_ap_free and left['LoginUser'].user_info.event_ap_stack ==
            right['LoginUser'].user_info.event_ap_stack,
        target_pack_unchanged_except_active=old_pack == new_pack,
        reputation_passive_elapsed_within_server_interval=True,
        owned_packs_unchanged=left['PackInfo'] == right['PackInfo'],
        final_verifier_idle=arena_idle(after[-1]['response']),
        final_hidden_pack_inactive=not right['PackInGameInfo'].has_active_battle,
        sole_source_cancel_or_no_game_mutation=True,
        acknowledged_cancel_or_no_cancel_needed=cancelled or not left['PackInGameInfo'].has_active_battle)
    if not all(checks.values()):
        raise ValueError('活动拒绝后查未全部通过。')
    return checks


def recover_event_start_rejection(service, case, *, cancel=False):
    """Only a proved rejection is eligible; a claimed Exit is never resent."""
    from assistant_permanent_combat import _save_once
    context = {k: getattr(service.api.client, 'state_context', {}).get(k) for k in ('account', 'data_version')}
    if any(not context[k] or case.get(k) != context[k] for k in context):
        raise ValueError('活动拒绝核对的当前账号或数据版本不一致。')
    bundle = load_event_start_rejection(case['evidence'], context)
    if case.get('parameters') != dict(uid=bundle['plan'].event_uid, id=bundle['plan'].stage_id):
        raise ValueError('活动拒绝核对不是日常原定关卡。')
    root, target = bundle['root'], Path(service.api.client.directory).resolve()
    journal = _journal(bundle)
    if target.parent != _anchor(root) or target in (root, journal):
        raise ValueError('活动拒绝核对需要原件之外的独立任务目录。')
    claim_path = journal / 'cancel-claim.private.json'
    receipt_path = journal / 'cancel-response.private.pb'
    if receipt_path.exists() and not claim_path.exists():
        raise ValueError('活动取消回执没有对应单发记录。')
    if _json(target / 'ledger.private.json') if (target / 'ledger.private.json').exists() else []:
        raise ValueError('活动首Start拒绝恢复必须从独立空账本开始。')
    sent = 0
    if claim_path.exists():
        claim, before, response = _cancel_claim(bundle, journal, recover_copy=True)
        before_evidence = claim['submission_evidence']
        _observe(service, bundle)
        after = _packets(target, context)
        _validate_observation(after, bundle, inactive=True)
        if response is None:
            return dict(resolved=False, rejected=True, cancelled=False, battle_completed=False,
                battle_result=None, free_event_ap_spent=0, can_resume=False,
                cancellation_already_claimed=True, mutation_requests_sent=0,
                reason='取消已保留唯一发送记录但成功回执未知；本次仅后查，不重发。')
        cancelled = True
    else:
        _observe(service, bundle)
        before = _packets(target, context)
        observed = _validate_observation(before, bundle)
        active = observed['PackInGameInfo'].has_active_battle
        if active and not cancel:
            return dict(resolved=False, rejected=True, cancelled=False, battle_completed=False,
                battle_result=None, free_event_ap_spent=0, can_resume=True, can_cancel=True,
                cancellation_required=True, mutation_requests_sent=0,
                reason='原首次Start已明确拒绝，但隐藏卡带仍保留入场；只读核对不会发送取消。')
        before_evidence = str(target)
        cancelled = False
        if active:
            if callable(getattr(service, 'stopped', None)) and service.stopped():
                raise ValueError('活动原入场取消前已停止。')
            if _hashes(root) != bundle['hashes']:
                raise ValueError('活动原件在唯一取消前发生变化。')
            _save_once(journal / 'binding.private.json', _binding(bundle))
            request = pb.BattleExitRequest(is_resume_cancel=True)
            _save_once(journal / 'cancel-request.private.pb', request.SerializeToString(deterministic=True), binary=True)
            _save_once(claim_path, _claim(bundle, target, before))
            response = service.mutation('BattleExit', request=request)
            if not isinstance(response, pb.BattleExitResponse):
                raise ValueError('活动取消没有成功typed回执，保留唯一发送记录。')
            _save_once(receipt_path, response.SerializeToString(deterministic=True), binary=True)
            cancelled, sent = True, 1
            _observe(service, bundle)
            after = _packets(target, context)[len(OBSERVATIONS) + 1:]
        else:
            # A second independent frame confirms the inactive state and all
            # original business baselines even when no cancellation was sent.
            _observe(service, bundle)
            after = _packets(target, context)[len(OBSERVATIONS):]
    checks = _checks(bundle, before, after, cancelled=cancelled)
    result = dict(resolved=True, rejected=True, cancelled=cancelled,
        status='cancelled_rejected_event_entry' if cancelled else 'rejected_event_start_no_effect',
        battle_completed=False, stage_completed=False, battle_result=None, result=None,
        free_event_ap_spent=0, can_resume=True, mutation_requests_sent=sent, checks=checks,
        original_evidence=str(root), cancellation_evidence=str(journal) if cancelled else None)
    proof = dict(_binding(bundle), before_evidence=before_evidence,
        before_ledger_sha256=_sha([p['row'] for p in before]), after_evidence=str(target),
        after_ledger_sha256=_sha([p['row'] for p in after]), **result)
    _save_once(target / PROOF, proof)
    verified = verify_event_start_rejection(root, target, context=context)
    return service.verified('event_start_rejection', service.export(result), list(verified['checks']))


def verify_event_start_rejection(original, recovery, *, context=None):
    """Reconstruct success from typed/raw packets, not stored check booleans."""
    bundle = load_event_start_rejection(original, context)
    root, target = bundle['root'], Path(recovery).resolve()
    proof = _json(target / PROOF)
    if (target.parent != _anchor(root) or target == root
            or any(proof.get(k) != v for k, v in _binding(bundle).items())
            or proof.get('after_evidence') != str(target)):
        raise ValueError('活动拒绝恢复证明与原件、账号或数据版本不一致。')
    packets = _packets(target, bundle['context'])
    cancelled = proof.get('cancelled')
    if type(cancelled) is not bool:
        raise ValueError('活动拒绝恢复没有明确取消状态。')
    if cancelled:
        journal = _journal(bundle)
        claim, before, response = _cancel_claim(bundle, journal)
        if response is None or proof.get('cancellation_evidence') != str(journal):
            raise ValueError('活动拒绝恢复缺少唯一取消成功回执。')
        same = Path(claim['submission_evidence']).resolve() == target
        expected = list(OBSERVATIONS) + ['BattleExit'] + list(OBSERVATIONS) if same else list(OBSERVATIONS)
        after = packets[len(OBSERVATIONS) + 1:] if same else packets
        before_evidence, sent = claim['submission_evidence'], int(same)
    else:
        if (_journal(bundle) / 'cancel-claim.private.json').exists() or proof.get('cancellation_evidence') is not None:
            raise ValueError('活动拒绝恢复不能隐藏已经保留的取消记录。')
        expected = list(OBSERVATIONS) * 2
        before, after = packets[:len(OBSERVATIONS)], packets[len(OBSERVATIONS):]
        before_evidence, sent = str(target), 0
        if before[3]['response'].has_active_battle:
            raise ValueError('活动原入场仍活动，不能按零影响解除。')
    if ([p['route'] for p in packets] != expected or proof.get('before_evidence') != before_evidence
            or proof.get('before_ledger_sha256') != _sha([p['row'] for p in before])
            or proof.get('after_ledger_sha256') != _sha([p['row'] for p in after])
            or proof.get('mutation_requests_sent') != sent):
        raise ValueError('活动拒绝恢复证明与完整前后查或单发账本不一致。')
    checks = _checks(bundle, before, after, cancelled=cancelled)
    if (any(proof.get(k) is not True for k in ('resolved', 'rejected', 'can_resume'))
            or any(proof.get(k) is not False for k in ('battle_completed', 'stage_completed'))
            or proof.get('battle_result', 'missing') is not None or proof.get('result', 'missing') is not None
            or proof.get('free_event_ap_spent') != 0 or proof.get('checks') != checks):
        raise ValueError('活动拒绝恢复不能伪称战斗完成、胜利或非零支付。')
    return dict(resolved=True, rejected=True, cancelled=cancelled, battle_completed=False,
        result=None, free_event_ap_spent=0, can_resume=True, checks=checks,
        original_evidence=str(root), recovery_evidence=str(target), proof=proof,
        source_sha256=bundle['hashes'], plan=bundle['plan'])
