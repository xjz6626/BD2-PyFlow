"""Single-send source ResumePopup cancellation of one pending Rogue battle.

8FB0 -> 1912F(true) -> BattleExit is distinct from RogueLikeGiveUp.  Complete
server rosters identify the abandoned battle; this module never asserts HP
agreement, battle completion, a reward, or permission to enter another run.
"""
import hashlib
import json
from pathlib import Path
import re

import protos_pb2 as pb
from arena_rules import arena_idle
from battle_engine.inputs import clone
from battle_engine.native_pve import decode
from battle_engine.permanent import source_boundary_matches
from battle_engine.roguelike import RoguePlan, validate_pending_state
from permanent_combat_rules import signature


SOURCE = '0601947A_06008FB0_0601912F_true_06019130_no_RogueLikeGiveUp'
PROOF = 'permanent-roguelike-cancellation.private.json'
READS = ('BattleVerifyState', 'PackInfo', 'PackInGameInfo',
         'EvilCastleRogueLikeInfo', 'ChargeCostInfo', 'BattleVerifyState')
OBSERVATIONS = (('verifier-initial', 'BattleVerifyState'), ('pack-owned', 'PackInfo'),
    ('pack-state', 'PackInGameInfo'), ('roguelike', 'EvilCastleRogueLikeInfo'),
    ('charge', 'ChargeCostInfo'), ('verifier-final', 'BattleVerifyState'))
ORIGINAL_READS = frozenset(('BattleVerifyState', 'ChargeCostInfo',
    'EvilCastleRogueLikeInfo', 'PackInfo', 'PackInGameInfo', 'CharInfo',
    'CostumeInfo', 'EquipInfo', 'CharAwakeInfo', 'SupporterBattleInfo'))


def _hashes(directory):
    root = Path(directory)
    files = sorted(p for p in root.rglob('*') if p.is_file())
    if any(p.is_symlink() for p in files):
        raise ValueError('Original Rogue cancellation evidence cannot contain linked files')
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in files}


def _json(path):
    return json.loads(Path(path).read_text('utf8'))


def _journal(root, context):
    return root.parent / ('roguelike-battle-cancel-' + signature(dict(
        original_evidence=str(root.resolve()), context=context))[:24])


def _charge35(value):
    if not isinstance(value, pb.ChargeCostInfoResponse):
        raise ValueError('Rogue cancellation requires a current typed free-ticket response')
    rows = [r for r in value.cost_time_info if r.HasField('cost_item_info')
            and r.cost_item_info.type == 35]
    if len(rows) != 1 or rows[0].cost_item_info.item_count < 0 or rows[0].last_charge_time < 0:
        raise ValueError('Rogue cancellation free tickets are absent, duplicated or invalid')
    return rows[0]


def _charge_preserved(before, after):
    old, new = _charge35(before), _charge35(after)
    left, right = clone(old), clone(new)
    for row in (left, right):
        row.ClearField('last_charge_time')
        row.cost_item_info.ClearField('item_count')
    return (left == right and new.cost_item_info.item_count >= old.cost_item_info.item_count
            and new.last_charge_time >= old.last_charge_time)


def _roster(snapshot):
    result = {}
    for side in ('blue', 'red'):
        units = snapshot.get('teams', {}).get(side, {}).get('units')
        if (not isinstance(units, list) or not units or any(not isinstance(u, dict)
                or any(type(u.get(k)) is not int for k in
                    ('unique_index', 'char', 'inventory', 'position', 'hp'))
                or u['unique_index'] <= 0 or u['char'] <= 0 or u['inventory'] < 0
                or u['position'] < 0 or u['hp'] < 0 for u in units)):
            raise ValueError('Original Rogue cancellation has no complete source roster')
        result[side] = {(u['unique_index'], u['char'], u['inventory'], u['position']) for u in units}
        if len(result[side]) != len(units) or len({u['unique_index'] for u in units}) != len(units):
            raise ValueError('Original Rogue cancellation contains repeated source identities')
    if {r[0] for r in result['blue']} & {r[0] for r in result['red']}:
        raise ValueError('Original Rogue cancellation source sides share a unit identity')
    return result


def _terminal_identity(state, roster):
    """Only identifies this pending terminal, never validates computed HP."""
    if (not isinstance(state, pb.BattleVerifyStateResponse)
            or state.state != 3 or state.team_type not in (1, 2)):
        return False
    teams = {}
    for side in ('blue', 'red'):
        units = list(getattr(state, side + '_char_info'))
        actual = {(r.unique_index, r.id, r.inven_index, r.grid_index) for r in units}
        if (len(units) != len(roster[side]) or len(actual) != len(units)
                or len({r.unique_index for r in units}) != len(units)
                or actual != roster[side] or any(r.hp < 0 for r in units)):
            return False
        teams[side] = units
    winner, loser = ('blue', 'red') if state.team_type == 1 else ('red', 'blue')
    return any(r.hp > 0 for r in teams[winner]) and all(r.hp == 0 for r in teams[loser])


def _pack_owned(value, plan):
    if not isinstance(value, pb.PackInfoResponse):
        return False
    rows = [r for r in value.pack_info if r.id == plan.pack_id]
    return len(rows) == 1 and not rows[0].is_retry


def _read_request(route, plan):
    params = dict(pack_id=plan.pack_id) if route == 'PackInGameInfo' else (
        dict(element_type=[35]) if route == 'ChargeCostInfo' else {})
    return getattr(pb, route + 'Request')(**params)


def _cancel_packets(packets, plan):
    for packet in packets:
        route = packet['route']
        expected = (pb.BattleExitRequest(is_resume_cancel=True) if route == 'BattleExit'
                    else _read_request(route, plan) if route in READS else None)
        if expected is None or packet['request'] != expected:
            raise ValueError('Rogue cancellation raw request is not its exact source cancel or scoped read')


def _wire(directory, *, allow_failed_reads=False):
    root = Path(directory)
    rows = _json(root / 'ledger.private.json')
    if not isinstance(rows, list) or not rows:
        raise ValueError('Rogue cancellation transport ledger is missing')
    result, previous = [], 0
    for number, row in enumerate(rows, 1):
        route = row.get('path', '').lstrip('/')
        prefix = f'{number:03d}-{route}'
        meta = row.get('transport') or {}
        seq = meta.get('request_seq')
        if (not route or row.get('prefix') != prefix or meta.get('path') != '/' + route
                or type(seq) is not int or seq <= previous):
            raise ValueError('Rogue cancellation transport identity or sequence changed')
        previous = seq
        request_cls, response_cls = getattr(pb, route + 'Request', None), getattr(pb, route + 'Response', None)
        if request_cls is None or response_cls is None:
            raise ValueError('Rogue cancellation contains an unknown transport route')
        request = request_cls.FromString((root / (prefix + '.request.private.pb')).read_bytes())
        if request.seq != seq:
            raise ValueError('Rogue cancellation typed request sequence changed')
        request.ClearField('seq')
        certain = (row.get('status') == 'returned' and row.get('decoded') is True
                   and meta.get('http_status') == 200 and meta.get('error_type') == 0)
        response_path = root / (prefix + '.response.private.pb')
        if not certain:
            if not allow_failed_reads or route not in READS or response_path.exists():
                raise ValueError('Rogue cancellation transport has an uncertain or rejected action')
            response = None
        else:
            response = response_cls.FromString(response_path.read_bytes())
        result.append(dict(route=route, request=request, response=response, prefix=prefix, row=row))
    return result


def roguelike_cancel_bundle(directory, context=None):
    """Bind original claims, all raw transports and every immutable source file."""
    root = Path(directory).resolve()
    hashes = _hashes(root)
    saved = _json(root / 'permanent-field-context.private.json')
    parent = _json(root / 'permanent-context.private.json')
    current = saved.get('context')
    if (not isinstance(current, dict) or any(not current.get(k) for k in ('account', 'data_version'))
            or context is not None and current != context or parent.get('context') != current
            or parent.get('operation') != 'roguelike_battle'
            or parent.get('data', {}).get('parameters') != {}):
        raise ValueError('Original Rogue cancellation account, version or operation changed')
    plan = RoguePlan(**saved['plan'])
    data = _json(root / 'native-input.private.json')
    before = decode(saved['before'], pb.EvilCastleRogueLikeInfoResponse)
    validate_pending_state(plan, before)
    runtime = data.get('runtime', {})
    if (signature(data) != saved.get('native_input_sha256') or runtime.get('mode') != plan.mode
            or runtime.get('battle_index') != plan.stage_index
            or decode(runtime.get('roguelike'), pb.EvilCastleRogueLikeInfoResponse) != before
            or before.level <= 0 or not before.char_info or not before.costume_info or not before.deck_info):
        raise ValueError('Original Rogue cancellation temporary run or native input changed')
    phases = {}
    for path in root.glob('combat-send-*.private.json'):
        claim = _json(path)
        phase = claim.get('phase', '')
        if (not re.fullmatch(r'enter|turn-[1-9][0-9]*', phase)
                or path.name != 'combat-send-' + phase + '.private.json'
                or phase in phases or claim.get('context') != current or claim.get('plan') != plan.__dict__):
            raise ValueError('Original Rogue cancellation includes an end, exit or changed phase')
        route = 'BattleEnter' if phase == 'enter' else 'BattleStart'
        raw = (root / ('combat-request-' + phase + '.private.pb')).read_bytes()
        request = getattr(pb, route + 'Request').FromString(raw)
        response = getattr(pb, route + 'Response').FromString(
            (root / ('combat-received-' + phase + '.private.pb')).read_bytes())
        if (request.seq or signature(raw) != claim.get('request_sha256')
                or request.SerializeToString(deterministic=True) != raw):
            raise ValueError('Original Rogue cancellation single-send request fingerprint changed')
        phases[phase] = (route, request, response)
    turns = sorted(int(p[5:]) for p in phases if p.startswith('turn-'))
    if ('enter' not in phases or not turns or turns != list(range(1, turns[-1] + 1))
            or any((root / n).exists() for n in ('combat-request-end.private.pb',
                'combat-received-end.private.pb', 'combat-request-exit.private.pb',
                'combat-received-exit.private.pb', 'permanent-final-verified.private.pb',
                'permanent-terminal-source-link.private.json'))):
        raise ValueError('Original Rogue cancellation must be an acknowledged, unsettled battle')
    actions = [phases['enter']] + [phases['turn-' + str(t)] for t in turns]
    expected_phase_files = {f'combat-{kind}-{phase}.private.pb'
                            for phase in phases for kind in ('request', 'received')}
    actual_phase_files = {path.name for pattern in ('combat-request-*.private.pb', 'combat-received-*.private.pb')
                          for path in root.glob(pattern)}
    if actual_phase_files != expected_phase_files:
        raise ValueError('Original Rogue cancellation contains an unclaimed or missing phase file')
    entered = actions[0][2]
    if (actions[0][1] != pb.BattleEnterRequest(**plan.enter_parameters())
            or entered.battle_deck != plan.battle_deck or entered.engine_type != pb.BATTLE_ENGINE_V2
            or any(r[1].battle_index != plan.battle_deck for r in actions[1:])):
        raise ValueError('Original Rogue cancellation Enter, engine or Start deck changed')
    packets = _wire(root)
    observed, baselines, entered_seen, supporter_seen = [], {}, False, False
    terminal = None
    for index, packet in enumerate(packets):
        route, request, response = (packet[k] for k in ('route', 'request', 'response'))
        if route not in ORIGINAL_READS | {'BattleEnter', 'BattleStart'}:
            raise ValueError('Original Rogue cancellation includes a different mutation')
        if route == 'BattleEnter':
            if entered_seen:
                raise ValueError('Original Rogue cancellation contains repeated Enter')
            entered_seen = True
            observed.append((route, request, response))
        elif route == 'BattleStart':
            if not entered_seen or not supporter_seen:
                raise ValueError('Original Rogue cancellation Start order changed')
            observed.append((route, request, response))
        elif route == 'SupporterBattleInfo':
            if (not entered_seen or supporter_seen or len(observed) != 1
                    or request != pb.SupporterBattleInfoRequest(battle_mode=plan.mode)):
                raise ValueError('Original Rogue cancellation supporter context changed')
            supporter_seen = True
        elif entered_seen:
            if (route != 'BattleVerifyState' or index != len(packets) - 1
                    or len(observed) != len(actions)):
                raise ValueError('Original Rogue cancellation has an unknown post-start query')
            terminal = response
        else:
            if route == 'BattleVerifyState' and not arena_idle(response):
                raise ValueError('Original Rogue cancellation entered from a non-idle verifier')
            if route in baselines and baselines[route] != response:
                raise ValueError('Original Rogue cancellation pre-state was unstable')
            baselines[route] = response
            if route == 'PackInGameInfo' and request != pb.PackInGameInfoRequest(pack_id=plan.pack_id):
                raise ValueError('Original Rogue cancellation physical pack request changed')
    if observed != actions or not supporter_seen or terminal is None:
        raise ValueError('Original Rogue cancellation claims differ from the complete raw chain')
    if (baselines.get('EvilCastleRogueLikeInfo') != before
            or decode(saved.get('charge_initialized'), pb.ChargeCostInfoResponse) != baselines.get('ChargeCostInfo')
            or saved.get('pack_context', {}).get('pack_id') != plan.pack_id
            or decode(saved['pack_context']['owned'], pb.PackInfoResponse) != baselines.get('PackInfo')
            or decode(saved['pack_context']['state'], pb.PackInGameInfoResponse) != baselines.get('PackInGameInfo')
            or not _pack_owned(baselines.get('PackInfo'), plan)
            or baselines['PackInGameInfo'].has_active_battle):
        raise ValueError('Original Rogue cancellation saved run, charge or pack differs from raw evidence')
    _charge35(baselines['ChargeCostInfo'])
    boundary = _json(root / 'native-boundary.private.json')
    if (boundary.get('request_sha256') != signature(actions[-1][1])
            or boundary.get('response_sha256') != signature(actions[-1][2])
            or not source_boundary_matches(boundary, entered, plan)):
        raise ValueError('Original Rogue cancellation source boundary is not bound to its last accepted Start')
    roster = _roster(boundary.get('snapshot', {}))
    if not _terminal_identity(terminal, roster):
        raise ValueError('Original Rogue cancellation needs its complete original unclaimed terminal identity')
    if (root / 'web-result.private.json').is_file():
        public = _json(root / 'web-result.private.json')
        if public.get('state') != 'failed' or public.get('reconciliation_required') is not True:
            raise ValueError('Original Rogue cancellation is not a failed pending operation')
        exposed = public.get('requests')
        if not isinstance(exposed, list) or len(exposed) != len(packets):
            raise ValueError('Original Rogue cancellation public transport record changed')
        for packet, row in zip(packets, exposed):
            meta = packet['row']['transport']
            if any(row.get(k) != v for k, v in dict(path='/' + packet['route'],
                    prefix=packet['prefix'], decoded=True, http_status=200, error_type=0,
                    request_seq=meta['request_seq']).items()):
                raise ValueError('Original Rogue cancellation public and private transport records differ')
    if _hashes(root) != hashes:
        raise ValueError('Original Rogue cancellation source files changed during binding')
    return dict(root=root, saved=saved, plan=plan, hashes=hashes, before=before,
        baselines=baselines, roster=roster, source_roster=boundary['snapshot']['teams'],
        terminal=terminal, acknowledged_rounds=len(turns), context=current)


def roguelike_cancel_candidate(case):
    if case.get('name') != 'roguelike_battle':
        return False
    root = Path(case.get('evidence', ''))
    if not (root / 'permanent-field-context.private.json').is_file():
        return False
    if (root / 'combat-send-end.private.json').exists() or (root / 'combat-send-exit.private.json').exists():
        return False
    if not (root / 'native-boundary.private.json').is_file():
        return False
    rows = _json(root / 'ledger.private.json')
    return (isinstance(rows, list) and bool(rows)
            and rows[-1].get('path') == '/BattleVerifyState')


def roguelike_cancel_claimed(case):
    if not roguelike_cancel_candidate(case):
        return False
    root = Path(case['evidence']).resolve()
    return (_journal(root, {k: case.get(k) for k in ('account', 'data_version')}) /
            'cancel-claim.private.json').is_file()


def roguelike_cancel_status(case):
    bundle = roguelike_cancel_bundle(case['evidence'],
        {k: case.get(k) for k in ('account', 'data_version')})
    if case.get('parameters') != {}:
        raise ValueError('Original Rogue cancellation parameters changed')
    claimed = (_journal(bundle['root'], bundle['context']) / 'cancel-claim.private.json').is_file()
    return dict(can_resume=False, can_cancel=not claimed, can_check=True, cancellation_only=True,
        evidence=str(bundle['root']), acknowledged_rounds=bundle['acknowledged_rounds'],
        reason='原场已发送回合均有真实回执，完整终局只用于识别待取消原场；不会把本地计算差异算作通关。',
        cancel_reason=('原取消已单发，只能继续核对，绝不重发。' if claimed else
            '可只取消这一场待恢复战斗；先后核对整轮进度不变，不放弃救赎之塔整轮，也不自动重开。'))


def _observe(service, bundle, directory, label, *, active):
    from assistant_permanent_combat import _save_once
    messages = {}
    for key, route in OBSERVATIONS:
        params = dict(pack_id=bundle['plan'].pack_id) if route == 'PackInGameInfo' else (
            dict(element_type=[35]) if route == 'ChargeCostInfo' else {})
        value = service.read(route, **params)
        if not isinstance(value, getattr(pb, route + 'Response')):
            raise ValueError('Rogue cancellation observation has no typed response')
        messages[key] = value
        _save_once(directory / ('roguelike-cancel-' + label + '-' + key + '.private.pb'),
                   value.SerializeToString(deterministic=True), binary=True)
    _validate_observation(messages, bundle, active=active)
    return messages


def _validate_observation(messages, bundle, *, active):
    initial, final = messages['verifier-initial'], messages['verifier-final']
    valid = _terminal_identity(initial, bundle['roster']) if active else arena_idle(initial)
    if (not valid or initial != final or not _pack_owned(messages['pack-owned'], bundle['plan'])
            or messages['pack-state'].has_active_battle is not active
            or messages['roguelike'] != bundle['before']
            or not _charge_preserved(bundle['baselines']['ChargeCostInfo'], messages['charge'])):
        raise ValueError('Rogue cancellation verifier, active pack, complete run or free tickets changed')


def _load_observation(directory, label):
    directory = Path(directory)
    return {key: getattr(pb, route + 'Response').FromString((directory /
        ('roguelike-cancel-' + label + '-' + key + '.private.pb')).read_bytes())
        for key, route in OBSERVATIONS}


def _observation_hashes(directory, label):
    directory = Path(directory)
    return {key: signature((directory / ('roguelike-cancel-' + label + '-' + key + '.private.pb')).read_bytes())
            for key, _ in OBSERVATIONS}


def _binding(bundle):
    return dict(schema=1, source=SOURCE, original_evidence=str(bundle['root']),
        context=bundle['context'], plan=bundle['plan'].__dict__, source_sha256=bundle['hashes'],
        acknowledged_rounds=bundle['acknowledged_rounds'])


def _claim(bundle, submission):
    return dict(_binding(bundle), route='BattleExit', request_sha256=signature(
        pb.BattleExitRequest(is_resume_cancel=True)), submission_evidence=str(submission.resolve()),
        before_sha256=_observation_hashes(submission, 'before'))


def _cancel_receipt(bundle, journal, claim, *, recover=False):
    request = pb.BattleExitRequest(is_resume_cancel=True)
    if ((journal / 'cancel-request.private.pb').read_bytes() != request.SerializeToString(deterministic=True)
            or claim != _claim(bundle, Path(claim['submission_evidence']))):
        raise ValueError('Rogue cancellation single-send claim, request or pre-state changed')
    submission = Path(claim['submission_evidence']).resolve()
    if submission.parent != bundle['root'].parent or submission == bundle['root'] or submission == journal:
        raise ValueError('Rogue cancellation submission is not an independent sibling job')
    packets = _wire(submission, allow_failed_reads=True)
    _cancel_packets(packets, bundle['plan'])
    mutations = [p for p in packets if p['route'] not in READS]
    if (len(mutations) != 1 or mutations[0]['route'] != 'BattleExit'
            or mutations[0]['request'] != request or mutations[0]['response'] is None
            or [p['route'] for p in packets[:6]] != list(READS)
            or packets[6] is not mutations[0]):
        raise ValueError('Rogue cancellation has no unique acknowledged source Exit(true)')
    for index, (_, route) in enumerate(OBSERVATIONS):
        expected = _load_observation(submission, 'before')[OBSERVATIONS[index][0]]
        if packets[index]['response'] != expected:
            raise ValueError('Rogue cancellation pre-state differs from its raw response')
    response = mutations[0]['response']
    receipt = journal / 'cancel-response.private.pb'
    raw = response.SerializeToString(deterministic=True)
    if receipt.exists():
        if receipt.read_bytes() != raw:
            raise ValueError('Rogue cancellation typed receipt differs from its raw response')
    else:
        if not recover:
            raise ValueError('Rogue cancellation has no durable typed receipt')
        from assistant_permanent_combat import _save_once
        _save_once(receipt, raw, binary=True)
    return response


def cancel_pending_roguelike_battle(service, case, *, allow_send=True):
    """Explicit cancel sends once; subsequent calls only verify the same claim."""
    from assistant_permanent_combat import _save_once
    if case.get('name') != 'roguelike_battle' or case.get('parameters') != {}:
        raise ValueError('Only an exact pending Rogue room battle can use this cancellation')
    context = dict(getattr(service.api.client, 'state_context', {}) or {})
    if any(not context.get(k) or case.get(k) != context[k] for k in ('account', 'data_version')):
        raise ValueError('Rogue cancellation current account or data version changed')
    bundle = roguelike_cancel_bundle(case['evidence'], context)
    root, target = bundle['root'], Path(service.api.client.directory).resolve()
    journal = _journal(root, context)
    if target.parent != root.parent or target in (root, journal):
        raise ValueError('Rogue cancellation requires its own sibling evidence job')
    descriptor = _binding(bundle)
    binding = journal / 'binding.private.json'
    if binding.exists() and _json(binding) != descriptor:
        raise ValueError('Rogue cancellation original immutable binding changed')
    claim_path = journal / 'cancel-claim.private.json'
    receipt_path = journal / 'cancel-response.private.pb'
    if receipt_path.exists() and not claim_path.exists():
        raise ValueError('Rogue cancellation receipt has no sole send claim')
    sent = 0
    if not claim_path.exists():
        if not allow_send:
            return dict(resolved=False, can_resume=False, can_cancel=True, can_check=True,
                cancellation_only=True, reason='原场尚未明确取消；只读核对不会发送取消。')
        before = _observe(service, bundle, target, 'before', active=True)
        if callable(getattr(service, 'stopped', None)) and service.stopped():
            raise ValueError('Rogue cancellation stopped before its sole send')
        if _hashes(root) != bundle['hashes']:
            raise ValueError('Original Rogue cancellation files changed before its sole send')
        if not binding.exists():
            _save_once(binding, descriptor)
        request = pb.BattleExitRequest(is_resume_cancel=True)
        request_path = journal / 'cancel-request.private.pb'
        if request_path.exists():
            if request_path.read_bytes() != request.SerializeToString(deterministic=True):
                raise ValueError('Rogue cancellation unsent request changed')
        else:
            _save_once(request_path, request.SerializeToString(deterministic=True), binary=True)
        _save_once(claim_path, _claim(bundle, target))
        response = service.mutation('BattleExit', request=request)
        if not isinstance(response, pb.BattleExitResponse):
            raise ValueError('Rogue cancellation has no typed Exit response; keep its claim and never resend')
        _save_once(receipt_path, response.SerializeToString(deterministic=True), binary=True)
        sent = 1
    claim = _json(claim_path)
    if not binding.exists() or _json(binding) != descriptor:
        raise ValueError('Rogue cancellation durable binding is absent or changed')
    # Even a lost local receipt is recovered only from the acknowledged raw
    # response of the original cancellation job, never by sending Exit again.
    _cancel_receipt(bundle, journal, claim, recover=True)
    before = _load_observation(claim['submission_evidence'], 'before')
    _validate_observation(before, bundle, active=True)
    after = _observe(service, bundle, target, 'after', active=False)
    if not _charge_preserved(before['charge'], after['charge']):
        raise ValueError('Rogue cancellation free tickets decreased or metadata changed after Exit')
    checks = dict(original_all_files_unchanged=_hashes(root) == bundle['hashes'],
        original_sent_phases_acknowledged=True, original_pending_room_bound=True,
        single_source_cancel_claim=True, typed_cancel_receipt=True,
        pre_active_pack=True, pre_complete_terminal_identity=True,
        complete_run_unchanged=before['roguelike'] == after['roguelike'] == bundle['before'],
        post_idle_verifier=arena_idle(after['verifier-final']),
        post_pack_inactive=not after['pack-state'].has_active_battle,
        free35_no_additional_decrease=_charge_preserved(before['charge'], after['charge']),
        free35_original_metadata_preserved=_charge_preserved(bundle['baselines']['ChargeCostInfo'], after['charge']),
        no_new_run_or_room_entry=True, only_source_cancel_mutation=True)
    if not all(checks.values()):
        raise ValueError('Rogue cancellation postconditions did not close; retain its claim and lock')
    old, new = _charge35(before['charge']), _charge35(after['charge'])
    result = dict(resolved=True, cancelled=True, status='cancelled_pending_roguelike_battle',
        stage_completed=False, battle_completed=False, run_completed=False, battle_result=None,
        run_preserved=True, remaining_not_resumed=True, can_resume=False, can_cancel=False,
        original_evidence=str(root), cancellation_evidence=str(journal),
        source_sha256=bundle['hashes'], checks=checks, mutation_requests_sent=sent,
        typed_cancel_receipt=True, acknowledged_rounds=bundle['acknowledged_rounds'],
        free35_before=old.cost_item_info.item_count, free35_after=new.cost_item_info.item_count,
        natural_free35_increase=new.cost_item_info.item_count - old.cost_item_info.item_count,
        free35_clock_before=str(old.last_charge_time), free35_clock_after=str(new.last_charge_time),
        persistent_balance_current=False, persistent_balance_type=38,
        persistent_balance_source='无独立只读钱包接口；活动战斗内未登录。仅发送Exit(true)，未发送支付或新进入请求。')
    proof = dict(schema=1, source=SOURCE, context=context, plan=bundle['plan'].__dict__,
        before_evidence=claim['submission_evidence'], before_sha256=claim['before_sha256'],
        after_evidence=str(target), after_sha256=_observation_hashes(target, 'after'), **result)
    _save_once(target / PROOF, proof)
    audit_roguelike_cancellation(root, target, context)
    return service.verified('roguelike_cancel', service.export(result), list(checks))


def audit_roguelike_cancellation(original_directory, cancellation_directory, context=None):
    """Independently verify raw receipts and pre/post state of a cancellation."""
    bundle = roguelike_cancel_bundle(original_directory, context)
    root, target = bundle['root'], Path(cancellation_directory).resolve()
    proof = _json(target / PROOF)
    journal = _journal(root, bundle['context'])
    claim = _json(journal / 'cancel-claim.private.json')
    if (proof.get('schema') != 1 or proof.get('source') != SOURCE
            or proof.get('context') != bundle['context'] or proof.get('plan') != bundle['plan'].__dict__
            or proof.get('source_sha256') != bundle['hashes']
            or proof.get('original_evidence') != str(root) or proof.get('cancellation_evidence') != str(journal)
            or proof.get('before_evidence') != claim.get('submission_evidence')
            or proof.get('before_sha256') != claim.get('before_sha256')
            or proof.get('after_evidence') != str(target)
            or proof.get('after_sha256') != _observation_hashes(target, 'after')
            or _json(journal / 'binding.private.json') != _binding(bundle)):
        raise ValueError('Rogue cancellation proof is not bound to its original files and sole claim')
    if (proof.get('status') != 'cancelled_pending_roguelike_battle'
            or any(proof.get(k) is not True for k in ('resolved', 'cancelled', 'run_preserved', 'typed_cancel_receipt'))
            or any(proof.get(k) is not False for k in ('stage_completed', 'battle_completed', 'run_completed'))
            or proof.get('battle_result', 'missing') is not None
            or proof.get('persistent_balance_current') is not False
            or type(proof.get('mutation_requests_sent')) is not int
            or proof.get('mutation_requests_sent') not in (0, 1)
            or not isinstance(proof.get('checks'), dict) or not proof['checks']
            or any(value is not True for value in proof['checks'].values())):
        raise ValueError('Rogue cancellation proof is not a complete non-battle result')
    _cancel_receipt(bundle, journal, claim)
    before = _load_observation(claim['submission_evidence'], 'before')
    after = _load_observation(target, 'after')
    _validate_observation(before, bundle, active=True)
    _validate_observation(after, bundle, active=False)
    packets = _wire(target)
    _cancel_packets(packets, bundle['plan'])
    same = target == Path(claim['submission_evidence']).resolve()
    names = list(READS) + ['BattleExit'] + list(READS) if same else list(READS)
    if [p['route'] for p in packets] != names or proof['mutation_requests_sent'] != int(same):
        raise ValueError('Rogue cancellation current job has an extra mutation or incomplete raw postcheck')
    offset = 7 if same else 0
    for index, (key, _) in enumerate(OBSERVATIONS):
        if packets[offset + index]['response'] != after[key]:
            raise ValueError('Rogue cancellation post-state differs from the raw response')
    old, new = _charge35(before['charge']), _charge35(after['charge'])
    if (not _charge_preserved(before['charge'], after['charge'])
            or proof.get('free35_before') != old.cost_item_info.item_count
            or proof.get('free35_after') != new.cost_item_info.item_count
            or proof.get('natural_free35_increase') != new.cost_item_info.item_count - old.cost_item_info.item_count
            or proof.get('free35_clock_before') != str(old.last_charge_time)
            or proof.get('free35_clock_after') != str(new.last_charge_time)
            or _hashes(root) != bundle['hashes']):
        raise ValueError('Rogue cancellation full ticket metadata or original source changed')
    return dict(root=root, cancellation=target, journal=journal, saved=bundle['saved'],
        plan=bundle['plan'], before=bundle['before'], after=after['roguelike'],
        hashes=bundle['hashes'], source_sha256=bundle['hashes'], proof=proof,
        typed_cancel_receipt=True, run_preserved=True, battle_completed=False, run_completed=False)
