"""Bind a legacy, unused castle Ping's explicit HTTP rejection offline.

The original client has no callers of 0600716D/0600716F.  A 404 is not a
typed success and is never retried.  Only a complete, separately recorded
resume attempt can explain an old missing Ping receipt; isolated 404 files,
timeouts and other errors leave the original operation locked.
"""
import hashlib
import json
from pathlib import Path
import re

import protos_pb2 as pb
from arena_rules import arena_idle
from battle_engine.native_pve import decode
from permanent_combat_rules import signature


CHAIN = ('EvilCastleInfo', 'CharInfo', 'BattleVerifyState', 'EvilCastlePing')


def _journal(root, saved, index, action):
    key = signature(dict(original_evidence=str(root.resolve()), context=saved['context'],
                         index=index, request_sha256=signature(action['request'])))[:24]
    return root.parent / ('castle-ping-route-rejection-' + key)


def _bundle(case, submission):
    """Validate the historical resume context, original claim and raw 404."""
    from assistant_permanent_recovery import (_load, _field_session,
        field_terminal_proof)
    root, saved, actions = _load(None, case)
    root = root.resolve()
    missing = [(i, a) for i, a in enumerate(actions, 1) if a['response'] is None]
    if (case.get('name') != 'castle_battle' or len(missing) != 1
            or missing[0][0] != len(actions) or missing[0][1]['route'] != 'EvilCastlePing'
            or not actions or actions[0]['route'] != 'EvilCastleEnter'
            or actions[0]['response'] is None
            or any(a['route'] != 'EvilCastlePing' for a in actions[1:])):
        raise ValueError('不是傲慢之塔末尾唯一的旧Ping缺失回执。')
    index, action = missing[0]
    params = saved['data']['parameters']
    if (actions[0]['request'] != pb.EvilCastleEnterRequest(**params, is_retry=False)
            or any(a['request'] != pb.EvilCastlePingRequest(stage_index=params['stage_index'])
                   for a in actions[1:])):
        raise ValueError('旧Ping或原进入不是同一楼层。')
    children = sorted(p for p in root.glob('event-battle-*') if p.is_dir())
    if (not children or [p.name for p in children] !=
            [f'event-battle-{i:04d}' for i in range(1, len(children) + 1)]):
        raise ValueError('旧Ping缺少连续的原战斗子记录。')
    hashes = {}
    def raw(path):
        path = Path(path).resolve()
        value = path.read_bytes()
        hashes[str(path)] = hashlib.sha256(value).hexdigest()
        return value
    def read(path):
        return json.loads(raw(path))

    submission = Path(submission).resolve()
    suffix = '-submission.private.json'
    if not submission.name.endswith(suffix):
        raise ValueError('旧Ping恢复来源不是完整提交记录。')
    label = submission.name[:-len(suffix)]
    metadata = {kind: submission.with_name(label + '-' + kind + '.private.json')
                for kind in ('summary', 'job', 'before-state', 'before-meta')}
    sent = read(submission)
    summary, job, before_state, before_meta = (read(metadata[k])
        for k in ('summary', 'job', 'before-state', 'before-meta'))
    job_id = sent.get('job_id')
    if (not isinstance(job_id, str) or not re.fullmatch('[0-9a-f]{16}', job_id)
            or any(d.get('name') != 'permanent_resume' for d in (sent, summary, job))
            or sent.get('parameters') != {} or sent.get('status') != 'finished'
            or summary.get('job_id') != job_id or job.get('id') != job_id
            or summary.get('state') != 'failed' or job.get('state') != 'failed'
            or before_meta.get('data_version') != saved['context']['data_version']):
        raise ValueError('旧Ping恢复提交、任务身份或数据版本不一致。')
    workspace = Path(__file__).resolve().parents[1]
    attempt = (workspace / job.get('evidence', '')).resolve()
    if (attempt == root or attempt.is_relative_to(root)
            or attempt != (workspace / summary.get('evidence', '')).resolve()
            or not attempt.name.endswith('-' + job_id)):
        raise ValueError('旧Ping失败目录与原恢复任务不一致。')
    recovery = before_state.get('recovery') or {}
    bound_child = Path(recovery.get('evidence', '')).resolve()
    if (recovery.get('operation') != 'permanent' or recovery.get('can_resume') is not True
            or recovery.get('action') != 'permanent_check'
            or recovery.get('resume_action') != 'permanent_resume'
            or bound_child not in [p.resolve() for p in children]
            or before_state.get('reconciliation_required') is not True):
        raise ValueError('旧Ping的原恢复入口未绑定这个原战斗。')
    children = [p for p in children if p.name <= bound_child.name]
    proofs = [field_terminal_proof(p) for p in children]
    if (any(p['battle_result'] != 1 or p['field_plan']['mode'] != 7
            or p['field_plan']['pack_id'] != params['pack_id']
            or p['field_plan']['stage_index'] != params['stage_index'] for p in proofs)
            or len(actions) - 1 > len(children)):
        raise ValueError('旧Ping之前的原遭遇尚未真实结算或场次不符。')
    old_jobs = [j for j in before_state.get('jobs', [])
                if j.get('name') == 'castle_battle'
                and (workspace / j.get('evidence', '')).resolve() == root]
    if len(old_jobs) != 1 or not root.name.endswith('-' + str(old_jobs[0].get('id', ''))):
        raise ValueError('旧Ping恢复前状态没有唯一的原傲慢之塔任务。')
    failed = [dict(path='/EvilCastlePing', http=404, code=None)]
    if (summary.get('failed_requests') != failed or summary.get('requests') != 4
            or summary.get('mutation_requests') != 1 or summary.get('recovery') is not True
            or summary.get('reconciliation_required') is not True):
        raise ValueError('旧Ping恢复摘要不是唯一一次明确404。')
    result = read(attempt / 'web-result.private.json')
    if (result.get('state') != 'failed' or result.get('error_type') != 'WorkflowFailure'
            or result.get('failure_category') != 'network_unknown'
            or result.get('reconciliation_required') is not True
            or result.get('network_requests_sent') != 4
            or result.get('mutation_requests_sent') != 1
            or result.get('completed_mutations') != []
            or (workspace / result.get('evidence', '')).resolve() != attempt):
        raise ValueError('旧Ping原失败结果存在冲突。')
    rows = read(attempt / 'ledger.private.json')
    if not isinstance(rows, list) or len(rows) != 4:
        raise ValueError('旧Ping恢复原请求链不完整。')
    records = {}
    sequences = []
    for number, (route, row) in enumerate(zip(CHAIN, rows), 1):
        prefix = f'{number:03d}-{route}'
        rejected = number == 4
        transport = row.get('transport') or {}
        seq = transport.get('request_seq')
        if (row.get('path') != '/' + route or row.get('prefix') != prefix
                or row.get('status') != 'returned' or row.get('decoded') is not (not rejected)
                or transport.get('path') != '/' + route
                or type(seq) is not int or seq <= 0
                or transport.get('http_status') != (404 if rejected else 200)
                or (transport.get('error_type') is not None if rejected
                    else transport.get('error_type') != 0)):
            raise ValueError('旧Ping恢复传输路径、HTTP或序号不一致。')
        sequences.append(seq)
        request = getattr(pb, route + 'Request').FromString(raw(attempt / (prefix + '.request.private.pb')))
        if request.seq != seq:
            raise ValueError('旧Ping真实typed请求与传输序号不一致。')
        request.ClearField('seq')
        expected = (action['request'] if rejected else pb.EvilCastleInfoRequest(pack_id=params['pack_id'])
                    if number == 1 else getattr(pb, route + 'Request')())
        if request != expected:
            raise ValueError('旧Ping真实typed请求与原单发claim不一致。')
        if rejected:
            if (transport.get('transport_error') != 'HTTPError'
                    or transport.get('packet_code') is not None
                    or (attempt / (prefix + '.response.private.pb')).exists()
                    or raw(attempt / (prefix + '.wire-response.private.txt')) != b'404 Not found'):
                raise ValueError('旧Ping不是明确路由404，或存在冲突typed成功回执。')
        else:
            records[route] = getattr(pb, route + 'Response').FromString(
                raw(attempt / (prefix + '.response.private.pb')))
        for external in (job.get('requests'), result.get('requests')):
            if not isinstance(external, list) or len(external) != 4:
                raise ValueError('旧Ping任务请求链缺失。')
            observed = external[number - 1]
            if any(observed.get(k) != v for k, v in dict(path='/' + route, prefix=prefix,
                    decoded=not rejected, http_status=404 if rejected else 200,
                    request_seq=seq).items()):
                raise ValueError('旧Ping任务请求链与原始传输不一致。')
    if sequences != sorted(set(sequences)):
        raise ValueError('旧Ping请求序号重复或乱序。')
    _, field, _, native, _ = _field_session(children[-1], saved['context'])
    characters = decode(native['party']['raw_messages']['CharInfo'], pb.CharInfoResponse)
    before = decode(field['before'], pb.EvilCastleInfoResponse)
    progress = records['EvilCastleInfo']
    if (not characters.char_info or records['CharInfo'] != characters
            or not arena_idle(records['BattleVerifyState']) or progress.season != before.season
            or not all(any(n.stage_index == old.stage_index and n.point == old.point
                and n.season_highest_point >= old.season_highest_point
                for n in progress.evil_castle_info) for old in before.evil_castle_info)):
        raise ValueError('旧Ping恢复前原角色、赛季、楼层或空闲后查不一致。')
    # Freeze every original file used before this failed optional send.
    for path in root.glob('permanent-*.private.*'):
        raw(path)
    for child in children:
        for path in child.rglob('*'):
            if path.is_file():
                raw(path)
    descriptor = dict(schema=1, status='explicit_http_route_rejection',
        original_evidence=str(root), failed_attempt=str(attempt),
        submission=str(submission), context=saved['context'], parameters=params,
        action_index=index, route='EvilCastlePing', request_sha256=signature(action['request']),
        http_status=404, typed_response_present=False, retried=False,
        source_sha256=hashes)
    return _journal(root, saved, index, action), descriptor


def register_castle_ping_rejection(case, submission):
    """Create a derived sibling journal; original files and pending stay intact."""
    from assistant_permanent_combat import _save_once
    journal, descriptor = _bundle(case, submission)
    path = journal / 'binding.private.json'
    if path.exists():
        if json.loads(path.read_text('utf8')) != descriptor:
            raise ValueError('旧Ping404绑定记录与原件不一致。')
    else:
        _save_once(path, descriptor)
    return dict(descriptor, binding=str(path))


def castle_parent_actions(case, root, saved, actions):
    """Accept acknowledged legacy calls, or this exact bound route rejection."""
    if (not actions or actions[0]['route'] != 'EvilCastleEnter'
            or actions[0]['response'] is None
            or any(a['route'] != 'EvilCastlePing' for a in actions[1:])):
        raise ValueError('傲慢之塔原进入回执或父动作链不完整。')
    params = saved['data']['parameters']
    if (actions[0]['request'] != pb.EvilCastleEnterRequest(**params, is_retry=False)
            or any(a['request'] != pb.EvilCastlePingRequest(stage_index=params['stage_index'])
                   for a in actions[1:])):
        raise ValueError('傲慢之塔原父动作楼层不一致。')
    bindings = []
    for index, action in enumerate(actions, 1):
        if action['response'] is not None:
            continue
        if index != len(actions) or action['route'] != 'EvilCastlePing':
            raise ValueError('傲慢之塔原操作存在未确认发送，不能继续。')
        path = _journal(root, saved, index, action) / 'binding.private.json'
        if not path.is_file():
            raise ValueError('旧Ping缺少原恢复上下文与明确404的完整绑定，保留原操作。')
        recorded = json.loads(path.read_text('utf8'))
        _, actual = _bundle(case, recorded.get('submission', ''))
        # Later children may be created by a valid resume. Historical proof
        # freezes only files present in its original attempt, never new ones.
        original_hashes = recorded.get('source_sha256', {})
        if (not original_hashes or any(actual['source_sha256'].get(k) != v
                for k, v in original_hashes.items())
                or {k: v for k, v in actual.items() if k != 'source_sha256'} !=
                   {k: v for k, v in recorded.items() if k != 'source_sha256'}):
            raise ValueError('旧Ping404绑定原件已变化，保留原操作。')
        bindings.append(dict(route='EvilCastlePing', http_status=404,
            typed_response_present=False, retried=False, binding=str(path),
            binding_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
            failed_attempt=actual['failed_attempt'], action_index=index))
    return bindings
