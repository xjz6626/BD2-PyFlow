"""Exact manual-hunting first-Start clock rejection; never resend the Start.

This narrow adapter binds the original 53-row mode5 receipt chain.  It may
cancel an unstarted Enter through 06008FB0 -> 0601912F(true), or establish
zero effect if no Enter remains.  Original evidence is always read-only.
"""
import hashlib
import json
from datetime import datetime
from pathlib import Path
import re
from types import SimpleNamespace as NS

import protos_pb2 as pb
from arena_rules import arena_idle
from battle_engine.native_pve import decode
from battle_engine.permanent import FieldPlan
from permanent_combat_rules import signature


CLOCKS = (15, 21, 30, 32, 35, 41, 55, 71)
SOURCE = '06008FB0_0601912F_true'
ROOT_CHAIN = ('MissionInfo', 'TodayQuestInfo', 'PackInfo', 'MissionInfo',
    'PackPreviewInfo', 'DeckInfo', 'FieldObjectInfo', 'FieldTrapInfo',
    'PackInGameInfo', 'MonsterInfo', 'TodayQuestInfo', 'WaypointInfo',
    'FieldDeckInfo', 'HuntingGroundInfo', 'ServerNowTime', 'BattleVerifyState',
    'LoginUser', 'PackInfo', 'PackInGameInfo', 'ChargeCostInfo', 'SaveUserPosition',
    'PackInGameInfo', 'MissionInfo', 'PackInGameInfo', 'SaveUserPosition',
    'PackInGameInfo', 'MissionInfo', 'PackInGameInfo', 'SaveUserPosition',
    'PackInGameInfo', 'MissionInfo', 'BattleVerifyState', 'LoginUser', 'PackInfo',
    'PackInGameInfo', 'ChargeCostInfo', 'HuntingGroundInfo', 'ServerNowTime', 'TodayQuestInfo')
CHILD_CHAIN = ('BattleVerifyState', 'PackInfo', 'PackInGameInfo', 'CharInfo',
    'CostumeInfo', 'EquipInfo', 'CharAwakeInfo', 'DeckInfo', 'DeckCostumeSettingInfo',
    'TodayQuestInfo', 'BattleVerifyState', 'BattleEnter', 'SupporterBattleInfo', 'BattleStart')
STABLE = ('CharInfo', 'CostumeInfo', 'EquipInfo', 'CharAwakeInfo', 'DeckInfo', 'DeckCostumeSettingInfo')
ERROR = re.compile(r"User's charge cost time has not yet been reset\. \(elementType: 30, lastChargeTime: [0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2}\)")


def _managed_login(root, rows, index, owner):
    from assistant_daily import _protobuf
    row = rows[index]; prefix = row.get('prefix', '')
    if re.fullmatch(r'wallet-refresh-[0-9]{4}/login', prefix) is None or index+1 >= len(rows):
        raise ValueError('猎场钱包不属于独立受管登录证据。')
    folder = (root/prefix).parent.resolve()
    if folder.parent != root:
        raise ValueError('猎场钱包登录目录越界。')
    result = json.loads((folder/'login-result.private.json').read_text('utf8'))
    session = json.loads((folder/'session-before.private.json').read_text('utf8'))
    login = _protobuf(root, row); seq = result.get('request_seq')
    lower = int(datetime.fromisoformat(row['time']).timestamp())
    upper = int(datetime.fromisoformat(rows[index+1]['time']).timestamp())
    if (result != row.get('transport') or result.get('path') != '/LoginUser'
            or result.get('credential_source') != 'game_client' or type(seq) is not int
            or not lower <= seq <= upper or not login.HasField('user_info')
            or login.user_info.owner_index <= 0 or str(login.user_info.owner_index) != str(owner)
            or str(session.get('owner_index')) != str(owner)
            or pb.LoginUserResponse.FromString((folder/'login-response.private.pb').read_bytes()) != login):
        raise ValueError('猎场受管Login原结果、账号、时间窗口或双响应不一致。')


def clock_rejection_candidate(case):
    if case.get('name') != 'exploration_quest':
        return False
    try:
        from assistant_exploration import JOURNAL
        root = Path(case.get('evidence', ''))
        journal = json.loads((root/JOURNAL).read_text('utf8'))
        state = journal.get('battle') or {}
        rows = json.loads((Path(state['evidence'])/'ledger.private.json').read_text('utf8'))
        return bool(rows and rows[-1].get('path') == '/BattleStart'
                    and (rows[-1].get('transport') or {}).get('error_type') == -18)
    except (ValueError, KeyError, TypeError, OSError):
        return False


def original_clock_rejection(case, tables=None):
    """Bind every original raw row, source interaction, wallet and sole claim."""
    from assistant_daily import _certain, _protobuf
    from assistant_exploration import JOURNAL, _wallet_bound, _dec
    from exploration_battle_recovery import _bound
    from game_catalog import default_tables
    if not clock_rejection_candidate(case):
        raise ValueError('不是手动猎场首Start的明确恢复时钟拒绝。')
    context = {k: case.get(k) for k in ('account', 'data_version')}
    service = NS(tables=tables or default_tables(), api=NS(client=NS(state_context=context)))
    canonical, journal, state = _bound(service, case)
    root = Path(canonical['exploration_root']).resolve()
    child = Path(state['evidence']).resolve()
    saved = json.loads((child/'permanent-field-context.private.json').read_text('utf8'))
    plan = FieldPlan(**saved['plan'])
    if (journal.get('operation') != 'exploration_quest' or journal.get('continuation')
            or journal.get('battles') or journal.get('current') or state.get('index') != 1
            or state.get('root_ledger_start') != 39 or state['source'].get('kind') != 'hunting'
            or plan != FieldPlan(mode=5, pack_id=1, battle_deck=204, group_id=0, monster_id=204)
            or saved.get('context') != context or state.get('hunting_settlement') is not None
            or [r.get('route') for r in journal.get('actions', [])] != ['SaveUserPosition']*3):
        raise ValueError('原拒绝不是完整的首场手动猎场53请求链。')
    root_rows = json.loads((root/'ledger.private.json').read_text('utf8'))
    child_rows = json.loads((child/'ledger.private.json').read_text('utf8'))
    if (len(root_rows) != 53 or len(child_rows) != 14
            or [r.get('path') for r in root_rows] != ['/'+n for n in ROOT_CHAIN+CHILD_CHAIN]):
        raise ValueError('原探索完整53请求或独立子场14请求不一致。')
    for parent, local in zip(root_rows[39:], child_rows):
        if parent != dict(local, prefix=child.name+'/'+local.get('prefix', ''), event_action_index=1):
            raise ValueError('原探索父账本与子场原始传输记录不一致。')
    baselines = {}
    previous_seq = 0
    for index, (name, row) in enumerate(zip(ROOT_CHAIN+CHILD_CHAIN, root_rows), 1):
        rejected = index == 53
        transport = row.get('transport') or {}
        if (row.get('status') != 'returned' or row.get('decoded') is not (not rejected)
                or transport.get('path') != '/'+name or transport.get('http_status') != 200
                or transport.get('error_type') != (-18 if rejected else 0)):
            raise ValueError('原探索HTTP或业务回执不完整，保留原锁。')
        prefix = row.get('prefix', '')
        if name == 'LoginUser':
            expected = 'wallet-refresh-0001/login' if index == 17 else 'wallet-refresh-0002/login'
            if prefix != expected or not _certain(row):
                raise ValueError('原探索完整钱包刷新记录不一致。')
            _managed_login(root, root_rows, index-1, state['source']['rice_wallet']['owner_index'])
        else:
            expected = (f'{index:03d}-{name}' if index <= 39 else
                        child.name+f'/{index-39:03d}-{name}')
            request = _protobuf(root, row, request=True)
            seq = transport.get('request_seq')
            if prefix != expected or type(seq) is not int or seq <= previous_seq or request.seq != seq:
                raise ValueError('原探索typed请求、序号或目录不一致。')
            previous_seq = seq
        if rejected:
            wire = json.loads((root/(prefix+'.wire-response.private.txt')).read_text('utf8'))
            error = transport.get('error_message')
            if (not isinstance(error, str) or ERROR.fullmatch(error) is None
                    or transport.get('packet_code') != 14 or wire.get('errorType') != -18
                    or wire.get('packetCode') != 14 or wire.get('errorMessage') != error
                    or wire.get('serverNowTime') != transport.get('server_now_time')
                    or wire.get('length') != 0 or wire.get('data') != '' or wire.get('notify') is not None
                    or (root/(prefix+'.response.private.pb')).exists()):
                raise ValueError('原首Start不是唯一明确的type30时钟拒绝。')
        else:
            response = _protobuf(root, row)
            if index >= 40:
                if name == 'BattleVerifyState' and not arena_idle(response):
                    raise ValueError('原猎场入场前并非明确空闲。')
                baselines[name] = response
    expected_claims = {'combat-send-enter.private.json', 'combat-send-turn-1.private.json'}
    if ({p.name for p in child.glob('combat-send-*.private.json')} != expected_claims
            or any((child/n).exists() for n in ('combat-received-turn-1.private.pb',
                'native-boundary.private.json', 'permanent-final-verified.private.pb',
                'permanent-terminal-source-link.private.json'))):
        raise ValueError('原猎场含成功Start、种子、终局或额外变更，不能按未开始取消。')
    for phase, name in (('enter', 'BattleEnter'), ('turn-1', 'BattleStart')):
        payload = (child/('combat-request-'+phase+'.private.pb')).read_bytes()
        request = getattr(pb, name+'Request').FromString(payload)
        claim = json.loads((child/('combat-send-'+phase+'.private.json')).read_text('utf8'))
        raw_request = _protobuf(child, child_rows[11 if phase == 'enter' else 13], request=True)
        raw_request.ClearField('seq')
        if (claim.get('phase') != phase or claim.get('plan') != plan.__dict__
                or claim.get('context') != context or request.seq or raw_request != request
                or hashlib.sha256(payload).hexdigest() != claim.get('request_sha256')):
            raise ValueError('原猎场单发claim、原生请求与真实wire不一致。')
        if phase == 'enter' and request != pb.BattleEnterRequest(**plan.enter_parameters()):
            raise ValueError('原猎场入场目标与实际遭遇不一致。')
        if phase == 'turn-1' and request.battle_index != plan.battle_deck:
            raise ValueError('原猎场首Start不是原deck。')
    entered = pb.BattleEnterResponse.FromString((child/'combat-received-enter.private.pb').read_bytes())
    if (entered != baselines['BattleEnter'] or entered.battle_deck != plan.battle_deck
            or entered.engine_type != pb.BATTLE_ENGINE_V2):
        raise ValueError('原猎场Enter成功回执不一致。')
    wallet = _wallet_bound(state['source']['rice_wallet'])
    if state['source'].get('rice_payment') != dict(free=0, stacked=1, total=1) or wallet['21'] != 0:
        raise ValueError('原猎场免费和持久米饭前余额或支付计划不一致。')
    hashes = {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
              for p in sorted(root.rglob('*')) if p.is_file()}
    return dict(root=root, child=child, saved=saved, plan=plan, journal=journal, state=state,
                context=context, baselines=baselines, wallet=wallet, hashes=hashes,
                hunting=_dec(state['source']['hunting'], 'HuntingGroundInfoResponse'))


def clock_rejection_status(case):
    try:
        bundle = original_clock_rejection(case)
        return dict(can_resume=False, can_cancel=True, original_start_rejected=True,
            cancellation_only=True, reason='原Enter成功，首Start因免费活动次数时钟未重置被明确拒绝；没有成功回合或种子。',
            cancel_reason='先核对任务、怪物及免费／持久米饭零消耗；仅在原入场仍活动时单发取消Exit，绝不重发Start。',
            evidence=str(bundle['child']))
    except (ValueError, KeyError, OSError, TypeError) as exc:
        return dict(can_resume=False, can_cancel=False, original_start_rejected=True, reason=str(exc))


def _observe(service, bundle):
    from assistant_daily import _digest
    from assistant_exploration import _wallet_observation, _wallet_bound, _position, _period, _dec
    start = len(service.api.client.rows)
    if not arena_idle(service.read('BattleVerifyState')):
        raise ValueError('当前验证器不是空闲，未登录或取消原入场。')
    pack = bundle['plan'].pack_id
    packs = service.read('PackInfo')
    owned = [r for r in packs.pack_info if r.id == pack]
    if len(owned) != 1 or owned[0].is_retry:
        raise ValueError('原猎场物理卡带持有状态不一致。')
    state = service.read('PackInGameInfo', pack_id=pack)
    quests = service.read('TodayQuestInfo')
    missions = service.read('MissionInfo')
    hunting = service.read('HuntingGroundInfo', pack_id=pack)
    before = bundle['baselines']['TodayQuestInfo']
    current = pb.TodayQuestInfoResponse(); current.CopyFrom(quests)
    current.today_end_time = before.today_end_time
    if (not 0 < quests.today_end_time <= before.today_end_time or current != before
            or _period(missions) != bundle['journal']['period'] or hunting != bundle['hunting']
            or _position(state.position) != bundle['state']['source']['position']):
        raise ValueError('原猎场任务、周期、怪物或真实地图位置发生变化。')
    for route in STABLE:
        if service.read(route) != bundle['baselines'][route]:
            raise ValueError('原猎场角色、装备或配队发生变化：'+route)
    clocks = service.read('ChargeCostInfo', element_type=list(CLOCKS))
    values = {}
    for row in clocks.cost_time_info:
        kind, amount = row.cost_item_info.type, row.cost_item_info.item_count
        if kind <= 0 or row.cost_item_info.item_id or amount < 0:
            raise ValueError('原猎场恢复时钟当前响应无效。')
        # 1A96F -> 1A97A initializes every returned type. Duplicate types are
        # overwritten by the later row; no missing type is invented as zero.
        values[kind] = amount
    proof = _wallet_observation(service, 'exploration_clock_rejection_check')
    wallet = _wallet_bound(proof)
    for key, value in bundle['wallet'].items():
        kind = int(key)
        if kind in CLOCKS and kind != 21:
            if wallet[key] < value or wallet[key] != values.get(kind, value):
                raise ValueError('免费资源变化不是当前恢复时钟确认的自然补充。')
        elif wallet[key] != value:
            raise ValueError('原猎场米饭已扣费或其它钱包货币已变化，不能按零影响取消。')
    if values.get(21) != wallet['21']:
        raise ValueError('原猎场免费米饭当前余额未得到独立时钟确认。')
    # Login changes selected pack, so select the same owned pack again while
    # retaining the unstarted Enter's active flag; _restore_rice_pack forbids it.
    restored = [r for r in service.read('PackInfo').pack_info if r.id == pack]
    after = service.read('PackInGameInfo', pack_id=pack)
    if (len(restored) != 1 or restored[0].is_retry or after.has_active_battle != state.has_active_battle
            or _position(after.position) != bundle['state']['source']['position']
            or not arena_idle(service.read('BattleVerifyState'))):
        raise ValueError('钱包后原猎场入场或空闲状态发生变化。')
    end = len(service.api.client.rows)
    _managed_login(Path(service.api.client.directory).resolve(), service.api.client.rows,
                   proof['end']-1, bundle['state']['source']['rice_wallet']['owner_index'])
    return dict(evidence=str(Path(service.api.client.directory).resolve()), start=start, end=end,
        ledger_hash=_digest(service.api.client.rows[start:end]), wallet=proof,
        clock_values={str(k): v for k, v in values.items()}, active=state.has_active_battle,
        actual_free_rice=0, actual_stacked_rice=0,
        natural_clock_gains={str(k): wallet[str(k)]-bundle['wallet'][str(k)] for k in CLOCKS
                             if str(k) in wallet and wallet[str(k)] != bundle['wallet'][str(k)]})


def _cancel_receipt(journal, descriptor):
    from assistant_daily import _digest, _certain, _protobuf
    proof = json.loads((journal/'cancel-proof.private.json').read_text('utf8'))
    root = Path(proof['evidence']).resolve()
    rows = json.loads((root/'ledger.private.json').read_text('utf8'))
    start, end = proof.get('start'), proof.get('end')
    if (type(start) is not int or end != start+1 or not 0 <= start < end <= len(rows)
            or _digest(rows[start:end]) != proof.get('ledger_hash')):
        raise ValueError('原猎场取消原始账本已变化。')
    row = rows[start]
    request = _protobuf(root, row, request=True); request.ClearField('seq')
    raw = (journal/'cancel-response.private.pb').read_bytes()
    if (row.get('path') != '/BattleExit' or not _certain(row)
            or request != pb.BattleExitRequest(is_resume_cancel=True)
            or signature(request) != descriptor['request_sha256']
            or _protobuf(root, row) != pb.BattleExitResponse.FromString(raw)
            or hashlib.sha256(raw).hexdigest() != proof.get('response_sha256')):
        raise ValueError('原猎场取消没有唯一成功的原客户端Exit回执。')


def recover_clock_rejection(service, case, *, cancel=False):
    from assistant_daily import _digest
    from assistant_permanent_combat import _save_once
    context = dict(getattr(service.api.client, 'state_context', {}) or {})
    if any(not context.get(k) or case.get(k) != context[k] for k in ('account', 'data_version')):
        raise ValueError('原猎场拒绝恢复账号或数据版本不一致。')
    bundle = original_clock_rejection(case, service.tables)
    root = bundle['root']; target = Path(service.api.client.directory).resolve()
    if target == root or target.is_relative_to(root) or target.parent != root.parent:
        raise ValueError('猎场取消核对必须使用独立的同级证据目录。')
    key = signature(dict(original=str(root), context=context, source_sha256=bundle['hashes']))[:24]
    journal = root.parent/('exploration-clock-cancel-'+key)
    request = pb.BattleExitRequest(is_resume_cancel=True)
    descriptor = dict(schema=1, original_evidence=str(root), context=context, plan=bundle['plan'].__dict__,
        route='BattleExit', request_sha256=signature(request), source_sha256=bundle['hashes'], source=SOURCE)
    claim = journal/'cancel-claim.private.json'
    receipt = journal/'cancel-response.private.pb'
    if claim.exists() and json.loads(claim.read_text('utf8')) != descriptor:
        raise ValueError('原猎场取消单发声明发生变化。')
    if receipt.exists() and not claim.exists():
        raise ValueError('原猎场取消回执缺少单发声明。')
    if claim.exists():
        if not receipt.exists() or not (journal/'cancel-proof.private.json').is_file():
            raise ValueError('原猎场取消已声明但回执未确认，保留锁且绝不重发。')
        _cancel_receipt(journal, descriptor)
    before = _observe(service, bundle); sent = 0
    if before['active']:
        if claim.exists():
            raise ValueError('原取消已有成功回执但卡带仍活动，保留锁且绝不重发。')
        if not cancel:
            return dict(resolved=False, can_resume=False, can_cancel=True, original_start_rejected=True,
                        cancellation_required=True, mutation_requests_sent=0, checks=dict(zero_rice_cost=True))
        if callable(getattr(service, 'stopped', None)) and service.stopped():
            raise ValueError('原猎场取消在唯一发送前停止。')
        _save_once(claim, descriptor)
        _save_once(journal/'before.private.json', before)
        _save_once(journal/'cancel-request.private.pb', request.SerializeToString(deterministic=True), binary=True)
        start = len(service.api.client.rows)
        response = service.mutation('BattleExit', request=request)
        if not isinstance(response, pb.BattleExitResponse):
            raise ValueError('原猎场取消无typed回执，保留单发声明。')
        raw = response.SerializeToString(deterministic=True)
        _save_once(receipt, raw, binary=True)
        _save_once(journal/'cancel-proof.private.json', dict(evidence=str(target), start=start,
            end=len(service.api.client.rows), ledger_hash=_digest(service.api.client.rows[start:]),
            response_sha256=hashlib.sha256(raw).hexdigest()))
        _cancel_receipt(journal, descriptor); sent = 1
        after = _observe(service, bundle)
        if after['active']:
            raise ValueError('原猎场取消后仍有活动入场，保留锁且不重发。')
    else:
        after = before
    checks = dict(original_full_53_rows_bound=True, original_enter_acknowledged=True,
        original_first_start_explicitly_rejected=True, original_start_has_no_seed=True,
        original_quest_and_monsters_unchanged=True, character_costume_equipment_awake_decks_unchanged=True,
        free_rice_unchanged=True, stacked_rice_unchanged=True, correct_pack_no_active_battle=True,
        idle_verifier=True, no_enter_or_start_resent=True)
    result = dict(resolved=True, exploration_battle=True, original_start_rejected=True,
        status='cancelled_not_started' if claim.exists() else 'rejected_no_effect',
        cancelled=claim.exists(), not_started=True, incomplete=True, battle_completed=False,
        stage_completed=False, battle_result=None, remaining_not_resumed=True, can_resume=False,
        can_cancel=False, mutation_requests_sent=sent, actual_free_rice=0, actual_stacked_rice=0,
        checks=checks, original_evidence=str(root), cancellation_evidence=str(journal) if claim.exists() else None,
        validation='原首Start明确拒绝且无种子；任务、怪物与免费／持久米饭零影响已核对。未重发Enter或Start，也未继续旧探索链。')
    _save_once(target/'exploration-clock-recovery.private.json', dict(schema=1, context=context,
        source_sha256=bundle['hashes'], before=before, after=after, **result))
    audit_clock_recovery(target, tables=service.tables)
    return service.verified('exploration_clock_recovery', service.export(result), list(checks))


def audit_clock_recovery(directory, *, tables=None):
    """Recompute the zero-effect proof from raw PBs, without network or writes."""
    from assistant_daily import _protobuf, _certain
    from assistant_exploration import JOURNAL
    target = Path(directory).resolve()
    proof_path = target/'exploration-clock-recovery.private.json'
    proof = json.loads(proof_path.read_text('utf8'))
    root = Path(proof['original_evidence']).resolve()
    source = json.loads((root/JOURNAL).read_text('utf8'))
    case = dict(name='exploration_quest', evidence=str(root), parameters=source['parameters'],
                **{k: source[k] for k in ('account', 'data_version')})
    bundle = original_clock_rejection(case, tables)
    if (target == root or target.is_relative_to(root) or target.parent != root.parent
            or proof.get('context') != bundle['context'] or proof.get('source_sha256') != bundle['hashes']):
        raise ValueError('原猎场零影响证明的原始证据、账号或目录已变化。')
    rows = json.loads((target/'ledger.private.json').read_text('utf8'))
    allowed = {'BattleVerifyState', 'PackInfo', 'PackInGameInfo', 'TodayQuestInfo', 'MissionInfo',
               'HuntingGroundInfo', 'ChargeCostInfo', 'LoginUser', *STABLE}
    previous = 0
    for row in rows:
        route = row.get('path', '').lstrip('/')
        seq = (row.get('transport') or {}).get('request_seq')
        if route not in allowed|{'BattleExit'} or not _certain(row):
            raise ValueError('原猎场取消核对含其他变更或未确认响应。')
        if route != 'LoginUser':
            if type(seq) is not int or seq <= previous or _protobuf(target, row, request=True).seq != seq:
                raise ValueError('原猎场取消核对普通请求序号不一致。')
            previous = seq

    def replay(observation):
        start, end = observation.get('start'), observation.get('end')
        if type(start) is not int or type(end) is not int or not 0 <= start < end <= len(rows):
            raise ValueError('原猎场取消后查范围无效。')
        client = NS(directory=target, rows=list(rows[:start]), owner_index=bundle['state']['source']['rice_wallet']['owner_index'])
        cursor = start
        def read(name, **params):
            nonlocal cursor
            if cursor >= end or rows[cursor].get('path') != '/'+name:
                raise ValueError('原猎场取消后查请求顺序不一致。')
            row = rows[cursor]; request = _protobuf(target, row, request=True); request.ClearField('seq')
            if request != getattr(pb, name+'Request')(**params):
                raise ValueError('原猎场取消后查原始参数不一致。')
            cursor += 1; client.rows.append(row)
            return _protobuf(target, row)
        def wallet(phase):
            nonlocal cursor
            if cursor >= end or rows[cursor].get('path') != '/LoginUser':
                raise ValueError('原猎场取消缺少唯一完整钱包后查。')
            row = rows[cursor]; cursor += 1; client.rows.append(row)
            return _protobuf(target, row).user_info
        client.managed_refresh_wallet = wallet
        service = NS(read=read, api=NS(client=client))
        calculated = _observe(service, bundle)
        if cursor != end or calculated != observation:
            raise ValueError('原猎场取消后查计算与raw protobuf不一致。')
        return calculated
    before = replay(proof['before'])
    after = before if proof['after'] == proof['before'] else replay(proof['after'])
    writes = [(i, row) for i, row in enumerate(rows) if row.get('path') == '/BattleExit']
    key = signature(dict(original=str(root), context=bundle['context'], source_sha256=bundle['hashes']))[:24]
    journal = root.parent/('exploration-clock-cancel-'+key)
    claim = journal/'cancel-claim.private.json'
    if claim.exists():
        descriptor = json.loads(claim.read_text('utf8'))
        expected = dict(schema=1, original_evidence=str(root), context=bundle['context'], plan=bundle['plan'].__dict__,
            route='BattleExit', request_sha256=signature(pb.BattleExitRequest(is_resume_cancel=True)),
            source_sha256=bundle['hashes'], source=SOURCE)
        if descriptor != expected or proof.get('cancellation_evidence') != str(journal):
            raise ValueError('原猎场取消声明与原53请求证据不一致。')
        _cancel_receipt(journal, descriptor)
    if before['start'] != 0 or after['end'] != len(rows) or after['active']:
        raise ValueError('原猎场取消核对不是完整当前账本或未确认空闲。')
    if before['active']:
        if (len(writes) != 1 or writes[0][0] != before['end'] or after['start'] != before['end']+1
                or not claim.exists()):
            raise ValueError('原猎场取消并非核对之间的唯一原客户端Exit。')
    elif writes or after != before:
        raise ValueError('无活动入场的核对含额外变更或不一致后查。')
    if (proof.get('resolved') is not True or proof.get('original_start_rejected') is not True
            or proof.get('not_started') is not True or proof.get('remaining_not_resumed') is not True
            or proof.get('battle_completed') is not False or proof.get('stage_completed') is not False
            or proof.get('battle_result', 'missing') is not None or proof.get('can_resume') is not False
            or proof.get('actual_free_rice') != 0 or proof.get('actual_stacked_rice') != 0
            or proof.get('mutation_requests_sent') != len(writes)
            or proof.get('cancelled') is not claim.exists()
            or proof.get('status') != ('cancelled_not_started' if claim.exists() else 'rejected_no_effect')
            or not isinstance(proof.get('checks'), dict) or not proof['checks']
            or any(v is not True for v in proof['checks'].values())):
        raise ValueError('原猎场取消证明不是严格的零影响、未开始分类。')
    return dict(verified=True, validation_passed=True, checks=proof['checks'],
        original_start_rejected=True, battle_not_started=True, not_started=True,
        battle_completed=False, stage_completed=False, no_battle_seed=True,
        actual_free_rice=0, actual_stacked_rice=0, zero_rice_consumption_proven=True,
        original_evidence=str(root), cancellation_evidence=str(journal) if claim.exists() else None,
        recovery_evidence=str(target), mutation_requests_sent=len(writes),
        source_sha256=bundle['hashes'], recovery_proof_sha256=hashlib.sha256(proof_path.read_bytes()).hexdigest())
