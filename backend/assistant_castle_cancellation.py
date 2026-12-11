"""Source-legal abandonment of a precisely bound rejected castle Boss.

EA40 MoveLobby calls 715E(0,false,false), then 7161.  Neither a missing
receipt nor an idle verifier is permission to repeat a Start or a cancel.
All original battles and transport files remain immutable.
"""
import hashlib
import json
from pathlib import Path
import re

import protos_pb2 as pb
from arena_rules import arena_idle
from battle_engine.native_pve import decode
from battle_engine.permanent import FieldPlan
from permanent_combat_rules import signature


CHAIN = ('BattleVerifyState', 'PackInfo', 'PackInGameInfo', 'CharInfo',
         'CostumeInfo', 'EquipInfo', 'CharAwakeInfo', 'DeckInfo',
         'DeckCostumeSettingInfo', 'EvilCastleInfo', 'BattleVerifyState', 'BattleStart')
STABLE = ('CharInfo', 'CostumeInfo', 'EquipInfo', 'CharAwakeInfo',
          'DeckInfo', 'DeckCostumeSettingInfo')
SOURCE = '0600EA40_MoveLobby_0600715E_stage0_false_06007161'


def _journal(root, context):
    return root.parent / ('castle-boss-cancel-' + signature(dict(
        original_evidence=str(root.resolve()), context=context))[:24])


def castle_cancel_candidate(case):
    if case.get('name') != 'castle_battle':
        return False
    root = Path(case.get('permanent_evidence', case.get('evidence', ''))).resolve()
    if root.name.startswith('event-battle-'):
        root = root.parent
    return (_journal(root, {k: case.get(k) for k in ('account', 'data_version')}) /
            'binding.private.json').is_file()


def _bundle(case, submission):
    """Validate original victories, accepted turns and the explicit rejection."""
    from assistant_permanent_recovery import (_load, field_terminal_proof,
        _castle_progress_unchanged)
    from assistant_castle_ping_rejection import castle_parent_actions
    from game_catalog import default_tables
    parent = Path(case.get('permanent_evidence', case.get('evidence', ''))).resolve()
    if parent.name.startswith('event-battle-'):
        parent = parent.parent
    canonical = dict(case, evidence=str(parent))
    canonical.pop('permanent_evidence', None)
    root, saved, actions = _load(None, canonical)
    root = root.resolve()
    if case.get('name') != 'castle_battle':
        raise ValueError('不是傲慢之塔原Boss拒绝。')
    castle_parent_actions(canonical, root, saved, actions)
    params, context = saved['data']['parameters'], saved['context']
    if not all(context.get(k) for k in ('account', 'data_version')):
        raise ValueError('原Boss缺少账号或数据版本。')
    hashes = {}
    def raw(path):
        path = Path(path).resolve()
        value = path.read_bytes()
        hashes[str(path)] = hashlib.sha256(value).hexdigest()
        return value
    def read(path):
        return json.loads(raw(path))
    children = sorted(p for p in root.glob('event-battle-*') if p.is_dir())
    table = default_tables().get('EvilCastleTable', params['stage_index'])
    expected = list(table.monsterId) + [table.bossId]
    if (len(children) != len(expected) or len(children) != 5
            or [p.name for p in children] != [f'event-battle-{i:04d}' for i in range(1, 6)]):
        raise ValueError('原Boss不是四场普通遭遇后的第五场。')
    monsters = {m.monster_id: m for m in actions[0]['response'].monster_info}
    if len(monsters) != len(expected) or set(monsters) != set(expected):
        raise ValueError('原楼层Enter不是源码表定义的全部遭遇。')
    for index, child in enumerate(children):
        field = read(child/'permanent-field-context.private.json')
        plan = FieldPlan(**field['plan'])
        monster = monsters[expected[index]]
        if (field.get('context') != context or plan.mode != 7
                or plan.pack_id != params['pack_id'] or plan.stage_index != params['stage_index']
                or plan.monster_id != expected[index] or plan.battle_deck != monster.battle_deck
                or plan.group_id != monster.group_id):
            raise ValueError('原遭遇顺序、场景或Boss输入不一致。')
        if index < 4 and field_terminal_proof(child)['battle_result'] != 1:
            raise ValueError('前四场缺少真实成功End和Exit。')
    boss = children[-1]
    native = read(boss/'native-input.private.json')
    if signature(native) != field.get('native_input_sha256'):
        raise ValueError('原Boss输入指纹已变化。')
    phases = ['enter'] + [f'turn-{i}' for i in range(1, 5)]
    if ({p.name for p in boss.glob('combat-send-*.private.json')} !=
            {'combat-send-'+p+'.private.json' for p in phases}
            or any((boss/n).exists() for n in ('permanent-final-verified.private.pb',
                'permanent-terminal-source-link.private.json'))):
        raise ValueError('原Boss不是三次已接受Start和唯一未接受第四次Start。')
    original = []
    for phase in phases:
        route = 'BattleEnter' if phase == 'enter' else 'BattleStart'
        claim = read(boss/('combat-send-'+phase+'.private.json'))
        payload = raw(boss/('combat-request-'+phase+'.private.pb'))
        request = getattr(pb, route+'Request').FromString(payload)
        if (claim.get('phase') != phase or claim.get('plan') != plan.__dict__
                or claim.get('context') != context or request.seq
                or hashlib.sha256(payload).hexdigest() != claim.get('request_sha256')):
            raise ValueError('原Boss单发claim或请求已变化。')
        response_path = boss/('combat-received-'+phase+'.private.pb')
        if phase == 'turn-4':
            if response_path.exists():
                raise ValueError('原Boss第四次Start存在冲突成功回执。')
            rejected_request = request
        else:
            response = getattr(pb, route+'Response').FromString(raw(response_path))
            if route == 'BattleEnter' and (request != pb.BattleEnterRequest(**plan.enter_parameters())
                    or response.battle_deck != plan.battle_deck or response.engine_type != pb.BATTLE_ENGINE_V2):
                raise ValueError('原Boss Enter身份或引擎不一致。')
            if route == 'BattleStart' and request.battle_index != plan.battle_deck:
                raise ValueError('原Boss Start不属于原战斗。')
            original.append((route, request, response))
    rows = read(boss/'ledger.private.json')
    if not isinstance(rows, list) or len(rows) != 15:
        raise ValueError('原Boss最初15条传输链已变化。')
    observed, previous = [], 0
    for index, row in enumerate(rows, 1):
        route = row.get('path', '').lstrip('/')
        meta = row.get('transport') or {}
        seq = meta.get('request_seq')
        if (row.get('prefix') != f'{index:03d}-{route}' or row.get('status') != 'returned'
                or row.get('decoded') is not True or meta.get('path') != '/'+route
                or meta.get('http_status') != 200 or meta.get('error_type') != 0
                or type(seq) is not int or seq <= previous):
            raise ValueError('原Boss已接受传输链不完整。')
        previous = seq
        request = getattr(pb, route+'Request').FromString(raw(boss/(row['prefix']+'.request.private.pb')))
        response = getattr(pb, route+'Response').FromString(raw(boss/(row['prefix']+'.response.private.pb')))
        if request.seq != seq:
            raise ValueError('原Boss传输序号与typed请求冲突。')
        request.ClearField('seq')
        if route in ('BattleEnter', 'BattleStart'):
            observed.append((route, request, response))
    if original != observed:
        raise ValueError('原Boss回执与最初成功传输链冲突。')
    submission = Path(submission).resolve()
    suffix = '-submission.private.json'
    if not submission.name.endswith(suffix):
        raise ValueError('原Boss拒绝缺少完整提交记录。')
    label = submission.name[:-len(suffix)]
    sent = read(submission)
    summary, job, before, meta = [read(submission.with_name(label+'-'+kind+'.private.json'))
        for kind in ('summary', 'job', 'before-state', 'before-meta')]
    job_id = sent.get('job_id')
    workspace = Path(__file__).resolve().parents[1]
    attempt = (workspace/job.get('evidence', '')).resolve()
    recovery = before.get('recovery') or {}
    if (not isinstance(job_id, str) or not re.fullmatch('[0-9a-f]{16}', job_id)
            or any(d.get('name') != 'permanent_resume' for d in (sent, summary, job))
            or sent.get('parameters') != {} or sent.get('status') != 'finished'
            or summary.get('job_id') != job_id or job.get('id') != job_id
            or summary.get('state') != 'failed' or job.get('state') != 'failed'
            or not attempt.name.endswith('-'+job_id) or attempt.parent != root.parent
            or attempt == root or attempt != (workspace/summary.get('evidence', '')).resolve()
            or meta.get('data_version') != context['data_version']
            or recovery.get('operation') != 'permanent' or recovery.get('can_resume') is not True
            or recovery.get('action') != 'permanent_check' or recovery.get('resume_action') != 'permanent_resume'
            or Path(recovery.get('evidence', '')).resolve() != boss.resolve()
            or before.get('reconciliation_required') is not True):
        raise ValueError('原Boss第四次Start拒绝没有绑定原恢复任务。')
    originals = [j for j in before.get('jobs', []) if j.get('name') == 'castle_battle'
        and (workspace/j.get('evidence', '')).resolve() == root]
    if len(originals) != 1 or not root.name.endswith('-'+str(originals[0].get('id', ''))):
        raise ValueError('拒绝前状态没有唯一的原楼层任务。')
    if (summary.get('failed_requests') != [dict(path='/BattleStart', http=200, code=2)]
            or summary.get('requests') != 12 or summary.get('mutation_requests') != 1
            or summary.get('recovery') is not True or summary.get('reconciliation_required') is not True):
        raise ValueError('不是唯一第四次Start明确业务拒绝。')
    result = read(attempt/'web-result.private.json')
    if (result.get('state') != 'failed' or result.get('failure_category') != 'business_rejected'
            or result.get('error_type') != 'WorkflowFailure' or result.get('reconciliation_required') is not True
            or result.get('network_requests_sent') != 12 or result.get('mutation_requests_sent') != 1
            or result.get('completed_mutations') != []
            or (workspace/result.get('evidence', '')).resolve() != attempt):
        raise ValueError('原Boss拒绝的失败记录存在冲突。')
    rows = read(attempt/'ledger.private.json')
    if not isinstance(rows, list) or len(rows) != len(CHAIN):
        raise ValueError('原Boss拒绝的12条传输链不完整。')
    baselines, previous = {}, 0
    for index, (route, row) in enumerate(zip(CHAIN, rows), 1):
        prefix = f'{index:03d}-{route}'
        rejected = index == len(CHAIN)
        transport = row.get('transport') or {}
        seq = transport.get('request_seq')
        if (row.get('path') != '/'+route or row.get('prefix') != prefix
                or row.get('status') != 'returned' or row.get('decoded') is not (not rejected)
                or transport.get('path') != '/'+route or transport.get('http_status') != 200
                or transport.get('error_type') != (2 if rejected else 0)
                or type(seq) is not int or seq <= previous):
            raise ValueError('原Boss拒绝的HTTP、业务码或序号不一致。')
        previous = seq
        request = getattr(pb, route+'Request').FromString(raw(attempt/(prefix+'.request.private.pb')))
        if request.seq != seq:
            raise ValueError('原Boss拒绝的typed序号冲突。')
        request.ClearField('seq')
        expected_request = rejected_request if rejected else getattr(pb, route+'Request')(
            **(dict(pack_id=plan.pack_id) if route in ('PackInGameInfo', 'EvilCastleInfo') else {}))
        if request != expected_request:
            raise ValueError('原Boss拒绝的typed请求与原claim冲突。')
        if rejected:
            wire = json.loads(raw(attempt/(prefix+'.wire-response.private.txt')))
            if (transport.get('packet_code') != 14 or transport.get('error_message') != ''
                    or (attempt/(prefix+'.response.private.pb')).exists()
                    or wire.get('packetCode') != 14 or wire.get('errorType') != 2
                    or wire.get('errorMessage') != '' or wire.get('length') != 0
                    or wire.get('data') != '' or wire.get('notify') is not None
                    or wire.get('serverNowTime') != transport.get('server_now_time')):
                raise ValueError('原Boss不是packet14/error2空数据明确拒绝，或存在冲突成功回执。')
        else:
            response = getattr(pb, route+'Response').FromString(raw(attempt/(prefix+'.response.private.pb')))
            if route == 'BattleVerifyState' and not arena_idle(response):
                raise ValueError('原拒绝前战斗核对不是空闲。')
            if route in baselines and response != baselines[route]:
                raise ValueError('原拒绝前快照不稳定。')
            baselines[route] = response
        for external in (job.get('requests'), result.get('requests')):
            if (not isinstance(external, list) or len(external) != len(CHAIN)
                    or any(external[index-1].get(k) != v for k, v in dict(path='/'+route,
                        prefix=prefix, decoded=not rejected, http_status=200, request_seq=seq).items())):
                raise ValueError('原拒绝任务请求链与传输证据不一致。')
    if not _castle_progress_unchanged(decode(field['before'], pb.EvilCastleInfoResponse), baselines['EvilCastleInfo']):
        raise ValueError('原Boss拒绝前楼层进度已变化。')
    for route in ('CharInfo', 'CostumeInfo', 'EquipInfo', 'CharAwakeInfo'):
        if decode(native['party']['raw_messages'][route], getattr(pb, route+'Response')) != baselines[route]:
            raise ValueError('原Boss拒绝前完整角色或装备库存已变化。')
    for path in root.rglob('*'):
        if path.is_file():
            raw(path)
    descriptor = dict(schema=1, source=SOURCE, original_evidence=str(root), boss_evidence=str(boss),
        failed_attempt=str(attempt), submission=str(submission), context=context, parameters=params,
        accepted_encounters=4, acknowledged_boss_rounds=3, rejected_boss_round=4,
        http_status=200, packet_code=14, error_type=2, typed_rejected_response_present=False,
        request_sha256=signature(rejected_request), source_sha256=hashes)
    return dict(root=root, boss=boss, plan=plan, saved=saved, descriptor=descriptor, baselines=baselines)


def register_castle_boss_rejection(case, submission):
    from assistant_permanent_combat import _save_once
    bundle = _bundle(case, submission)
    descriptor = bundle['descriptor']
    path = _journal(bundle['root'], descriptor['context'])/'binding.private.json'
    if path.exists():
        if json.loads(path.read_text('utf8')) != descriptor:
            raise ValueError('原Boss拒绝绑定已变化。')
    else:
        _save_once(path, descriptor)
    return dict(binding=str(path), **descriptor)


def castle_boss_rejection(case):
    root = Path(case.get('permanent_evidence', case.get('evidence', ''))).resolve()
    if root.name.startswith('event-battle-'):
        root = root.parent
    context = {k: case.get(k) for k in ('account', 'data_version')}
    journal = _journal(root, context)
    recorded = json.loads((journal/'binding.private.json').read_text('utf8'))
    bundle = _bundle(case, recorded.get('submission', ''))
    if recorded != bundle['descriptor']:
        raise ValueError('原Boss拒绝绑定原件已变化。')
    bundle['journal'] = journal
    return bundle


def castle_boss_cancel_status(case):
    bundle = castle_boss_rejection(case)
    journal = bundle['journal']
    claimed = [(journal/('cancel-'+phase+'-claim.private.json')).exists()
        for phase in ('move-lobby', 'give-up')]
    received = [(journal/('cancel-'+phase+'-response.private.pb')).exists()
        for phase in ('move-lobby', 'give-up')]
    unknown = any(c and not r for c, r in zip(claimed, received))
    complete = all(received)
    return dict(can_resume=False, can_cancel=not unknown and not complete, cancellation_only=True,
        boss_start_explicitly_rejected=True, cancellation_already_claimed=any(claimed),
        reason='原Boss第四次Start已被明确拒绝，绝不重发或伪造结算；前四场保留真实成功记录。',
        cancel_reason='按原客户端先返回安全区，再放弃原层；两步各发一次，不计通关。' if not unknown
            else '取消包已发送但没有完整回执，保留锁，只允许核对。',
        evidence=str(bundle['boss']), cancellation_evidence=str(journal))


def _observe(service, bundle, inventory=None):
    """Do not select/reload a physical pack during abandonment checks."""
    from assistant_permanent_recovery import _castle_progress_unchanged
    if not arena_idle(service.read('BattleVerifyState')):
        raise ValueError('当前存在未绑定活动战斗，保留原Boss。')
    current = {name: service.read(name) for name in (*STABLE, 'ItemInfo')}
    progress = service.read('EvilCastleInfo', pack_id=bundle['plan'].pack_id)
    checks = {name: current[name] == bundle['baselines'][name] for name in STABLE}
    checks['floor_progress_unchanged'] = _castle_progress_unchanged(bundle['baselines']['EvilCastleInfo'], progress)
    checks['inventory_unchanged'] = inventory is None or current['ItemInfo'] == inventory
    checks['idle_verifier'] = arena_idle(service.read('BattleVerifyState'))
    if not all(checks.values()):
        raise ValueError('原Boss取消库存、配队或楼层进度核对不一致：'+','.join(k for k,v in checks.items() if not v))
    return current, checks


def recover_castle_boss_rejection(service, case, *, cancel=False):
    """Each original cancellation packet is single-send and needs its receipt."""
    from assistant_permanent_combat import _save_once
    bundle = castle_boss_rejection(case)
    context, root, journal = bundle['saved']['context'], bundle['root'], bundle['journal']
    if dict(getattr(service.api.client, 'state_context', {}) or {}) != context:
        raise ValueError('原Boss取消账号或数据版本已变化。')
    target = Path(service.api.client.directory).resolve()
    if target == root or target.is_relative_to(root) or target.parent != root.parent:
        raise ValueError('原Boss取消必须使用独立的同级证据目录。')
    baseline_path = journal/'cancel-inventory-before.private.pb'
    inventory = pb.ItemInfoResponse.FromString(baseline_path.read_bytes()) if baseline_path.exists() else None
    current, checks = _observe(service, bundle, inventory)
    steps = [('move-lobby', 'EvilCastleEnter', pb.EvilCastleEnterRequest(pack_id=bundle['plan'].pack_id, stage_index=0, is_retry=False)),
             ('give-up', 'EvilCastleGiveUp', pb.EvilCastleGiveUpRequest())]
    claims = []
    for phase, route, request in steps:
        descriptor = dict(schema=1, source=SOURCE, original_evidence=str(root), context=context,
            parameters=bundle['saved']['data']['parameters'], route=route,
            request_sha256=signature(request), source_sha256=bundle['descriptor']['source_sha256'])
        claim, payload, receipt = [journal/('cancel-'+phase+suffix) for suffix in
            ('-claim.private.json', '-request.private.pb', '-response.private.pb')]
        if claim.exists() and (json.loads(claim.read_text('utf8')) != descriptor
                or not payload.is_file() or payload.read_bytes() != request.SerializeToString(deterministic=True)
                or not baseline_path.is_file()):
            raise ValueError('原Boss取消单发claim、请求或前置库存已变化。')
        if receipt.exists() and not claim.exists():
            raise ValueError('原Boss取消回执没有单发claim。')
        if receipt.exists():
            response = getattr(pb, route+'Response').FromString(receipt.read_bytes())
            if route == 'EvilCastleEnter':
                _validate_lobby_response(response, bundle)
        claims.append((phase, route, request, descriptor, claim, payload, receipt))
    if claims[1][4].exists() and not claims[0][6].exists():
        raise ValueError('原Boss取消顺序不符合原客户端。')
    sent = 0
    for phase, route, request, descriptor, claim, payload, receipt in claims:
        if receipt.exists():
            continue
        if claim.exists() or not cancel:
            return dict(resolved=False, can_resume=False, can_cancel=not claim.exists(), cancellation_only=True,
                cancellation_already_claimed=claim.exists(), typed_cancel_receipt=False,
                cancellation_evidence=str(journal), original_evidence=str(root),
                mutation_requests_sent=sent, stage_completed=False, battle_completed=False,
                reason='取消包结果未确认，保留原锁；只能核对，绝不重发。' if claim.exists() else '尚未完整执行原客户端两步放弃。', checks=checks)
        if callable(getattr(service, 'stopped', None)) and service.stopped():
            raise ValueError('原Boss取消已在尚未发送步骤前停止。')
        if not baseline_path.exists():
            _save_once(baseline_path, current['ItemInfo'].SerializeToString(deterministic=True), binary=True)
            inventory = current['ItemInfo']
        _save_once(claim, descriptor)
        _save_once(payload, request.SerializeToString(deterministic=True), binary=True)
        response = service.mutation(route, request=request)
        if not isinstance(response, getattr(pb, route+'Response')):
            raise ValueError('原Boss取消缺少精确typed回执，保留原锁。')
        _save_once(receipt, response.SerializeToString(deterministic=True), binary=True)
        sent += 1
        if route == 'EvilCastleEnter':
            _validate_lobby_response(response, bundle)
        current, checks = _observe(service, bundle, inventory)
    checks.update(source_two_packet_cancel_receipts=True, original_four_encounters_preserved=True,
        original_boss_three_starts_preserved=True, original_fourth_start_explicitly_rejected=True,
        all_original_files_unchanged=bundle['descriptor'] == _bundle(case, bundle['descriptor']['submission'])['descriptor'])
    if not all(checks.values()):
        raise ValueError('原Boss取消后原始证据已变化。')
    result = dict(resolved=True, cancelled=True, status='cancelled_rejected_boss', stage_completed=False,
        battle_completed=False, battle_result=None, accepted_encounters=4, acknowledged_boss_rounds=3,
        remaining_not_resumed=True, can_resume=False, can_cancel=False, typed_cancel_receipt=True,
        original_evidence=str(root), cancellation_evidence=str(journal), mutation_requests_sent=sent, checks=checks)
    _save_once(target/'permanent-castle-cancellation.private.json', dict(schema=1, context=context, **result))
    return service.verified('castle_cancel', service.export(result), list(checks)) if cancel else result


def _validate_lobby_response(response, bundle):
    if response.monster_info:
        raise ValueError('原stage0返回了战斗怪物，不能继续GiveUp。')
    for rows, expected in ((response.char_info, bundle['baselines']['CharInfo'].char_info),
                           (response.deck_info, bundle['baselines']['DeckInfo'].deck_info)):
        if any(row not in expected for row in rows):
            raise ValueError('原stage0回执改变了角色或配队，不能继续GiveUp。')
