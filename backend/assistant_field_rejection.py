"""Exact legacy tower first-Start rejection, without replaying Enter or Start.

Only the complete original packet14/-9 wrong-physical-pack chain is accepted.
Cancellation uses the original resume popup's 06008FB0 -> 0601912F(true).
Original evidence is read-only; a sibling single-send claim survives retries.
"""
import hashlib
import json
from pathlib import Path
import re

import protos_pb2 as pb
from arena_rules import arena_idle
from battle_engine.native_pve import decode
from battle_engine.permanent import FieldPlan, TOWER_MODES
from permanent_combat_rules import signature


CHAIN = ('BattleVerifyState', 'EvilCastleTowerInfo', 'CharInfo', 'CostumeInfo',
         'EquipInfo', 'CharAwakeInfo', 'DeckInfo', 'DeckCostumeSettingInfo',
         'EvilCastleTowerInfo', 'BattleVerifyState', 'BattleEnter',
         'SupporterBattleInfo', 'BattleStart')
STABLE = ('CharInfo', 'CostumeInfo', 'EquipInfo', 'CharAwakeInfo',
          'DeckInfo', 'DeckCostumeSettingInfo', 'EvilCastleTowerInfo')


def tower_start_rejection(directory, context=None):
    """Validate immutable evidence offline; derived native logs are not proof."""
    root = Path(directory).resolve()
    hashes = {}

    def raw(name):
        value = (root/name).read_bytes()
        hashes[name] = hashlib.sha256(value).hexdigest()
        return value

    saved = json.loads(raw('permanent-field-context.private.json'))
    plan = FieldPlan(**saved['plan'])
    if plan.mode not in TOWER_MODES or plan.group_id or plan.monster_id:
        raise ValueError('不是三塔的首Start卡带上下文拒绝。')
    if context is not None and saved.get('context') != context:
        raise ValueError('三塔原场账号或数据版本不一致。')
    if not all(saved.get('context', {}).get(k) for k in ('account', 'data_version')):
        raise ValueError('三塔原场缺少账号或数据版本。')
    data = json.loads(raw('native-input.private.json'))
    if (signature(data) != saved.get('native_input_sha256')
            or data.get('runtime', {}).get('mode') != plan.mode
            or data['runtime'].get('battle_enter_stage_id') != plan.stage_index):
        raise ValueError('三塔原输入指纹、模式或楼层不一致。')
    expected_files = {'combat-send-enter.private.json', 'combat-send-turn-1.private.json'}
    if {p.name for p in root.glob('combat-send-*.private.json')} != expected_files:
        raise ValueError('原三塔不是仅Enter和首Start的单发记录。')
    requests = {}
    for phase, route in (('enter', 'BattleEnter'), ('turn-1', 'BattleStart')):
        claim = json.loads(raw('combat-send-'+phase+'.private.json'))
        payload = raw('combat-request-'+phase+'.private.pb')
        request = getattr(pb, route+'Request').FromString(payload)
        if (claim.get('phase') != phase or claim.get('plan') != plan.__dict__
                or claim.get('context') != saved['context'] or request.seq
                or hashlib.sha256(payload).hexdigest() != claim.get('request_sha256')):
            raise ValueError('三塔原单发记录、请求或上下文不一致。')
        requests[route] = request
    if requests['BattleEnter'] != pb.BattleEnterRequest(**plan.enter_parameters()):
        raise ValueError('三塔原Enter不是所选真实楼层。')
    if requests['BattleStart'].battle_index != plan.battle_deck:
        raise ValueError('三塔原Start不是原deck索引。')
    if (root/'combat-received-turn-1.private.pb').exists():
        raise ValueError('原首Start存在成功回执，不能按拒绝取消。')
    entered = pb.BattleEnterResponse.FromString(raw('combat-received-enter.private.pb'))
    if entered.battle_deck != plan.battle_deck or entered.engine_type != pb.BATTLE_ENGINE_V2:
        raise ValueError('三塔原Enter成功回执不匹配。')
    rows = json.loads(raw('ledger.private.json'))
    if not isinstance(rows, list) or len(rows) != len(CHAIN):
        raise ValueError('原三塔完整请求链不一致。')
    baselines, sequences = {}, set()
    wrong_pack = None
    for index, (name, row) in enumerate(zip(CHAIN, rows), 1):
        prefix = f'{index:03d}-{name}'
        rejected = name == 'BattleStart'
        transport = row.get('transport') or {}
        seq = transport.get('request_seq')
        if (row.get('path') != '/'+name or row.get('prefix') != prefix
                or row.get('status') != 'returned' or row.get('decoded') is not (not rejected)
                or transport.get('path') != '/'+name or transport.get('http_status') != 200
                or transport.get('error_type') != (-9 if rejected else 0)
                or type(seq) is not int or seq <= 0 or seq in sequences):
            raise ValueError('原三塔HTTP、业务码或完整序号不一致。')
        sequences.add(seq)
        request = getattr(pb, name+'Request').FromString(raw(prefix+'.request.private.pb'))
        if request.seq != seq:
            raise ValueError('原三塔typed请求与传输序号不一致。')
        request.ClearField('seq')
        expected = requests.get(name, pb.SupporterBattleInfoRequest(battle_mode=plan.mode)
                                if name == 'SupporterBattleInfo' else getattr(pb, name+'Request')())
        if request != expected:
            raise ValueError('原三塔typed请求与单发记录不一致。')
        if rejected:
            if (root/(prefix+'.response.private.pb')).exists() or transport.get('packet_code') != 14:
                raise ValueError('原首Start拒绝存在冲突成功回执或错误包号。')
            wire = json.loads(raw(prefix+'.wire-response.private.txt'))
            error = wire.get('errorMessage', '')
            # Captured error uses a literal backslash-n; tolerate an actual
            # newline as emitted by the same server serializer, nothing else.
            match = re.fullmatch(r'Not Found Table Id (?:\\n|\n)(\{[^\n]+\})', error)
            details = json.loads(match[1]) if match else {}
            table = re.fullmatch(r'BattleDeckTable([0-9]+)', details.get('tableName', ''))
            if (wire.get('errorType') != -9 or wire.get('packetCode') != 14
                    or wire.get('length') != 0 or wire.get('data') != '' or wire.get('notify') is not None
                    or wire.get('serverNowTime') != transport.get('server_now_time')
                    or error != transport.get('error_message') or not table
                    or details.get('tableId') != plan.battle_deck
                    or details.get('callFunction') != 'getDesignData' or int(table[1]) == plan.pack_id):
                raise ValueError('原首Start不是明确的另一物理卡带查表拒绝。')
            wrong_pack = int(table[1])
        else:
            response = getattr(pb, name+'Response').FromString(raw(prefix+'.response.private.pb'))
            if name == 'BattleVerifyState' and not arena_idle(response):
                raise ValueError('原三塔进入前并非真实空闲状态。')
            if name == 'BattleEnter' and response != entered:
                raise ValueError('原Enter业务回执与单发回执不一致。')
            if name in baselines and response != baselines[name]:
                raise ValueError('原三塔前置快照不稳定。')
            baselines[name] = response
    if decode(saved['before'], pb.EvilCastleTowerInfoResponse) != baselines['EvilCastleTowerInfo']:
        raise ValueError('三塔原层进度与输入上下文不一致。')
    for name in ('CharInfo', 'CostumeInfo', 'EquipInfo', 'CharAwakeInfo'):
        if decode(data['party']['raw_messages'][name], getattr(pb, name+'Response')) != baselines[name]:
            raise ValueError('三塔原生输入库存与真实typed快照不一致。')
    return dict(root=root, saved=saved, plan=plan, baselines=baselines,
                wrong_pack=wrong_pack, hashes=hashes)


def _bound(service, case):
    if case.get('name') != 'tower_battle':
        raise ValueError('不是三塔原场。')
    current = dict(getattr(service.api.client, 'state_context', {}) or {})
    if any(case.get(k) != current.get(k) or not current.get(k) for k in ('account', 'data_version')):
        raise ValueError('三塔核对账号或数据版本不一致。')
    bundle = tower_start_rejection(case['evidence'], current)
    plan = bundle['plan']
    if case.get('parameters') != dict(mode=plan.mode, stage_index=plan.stage_index):
        raise ValueError('三塔原场参数不一致。')
    target = Path(service.api.client.directory).resolve()
    if target == bundle['root'] or target.is_relative_to(bundle['root']):
        raise ValueError('三塔拒绝恢复必须使用原证据之外的独立目录。')
    return bundle, target


def _observe(service, bundle):
    if not arena_idle(service.read('BattleVerifyState')):
        raise ValueError('当前已有活动战斗结果，不能取消或结清旧三塔入场。')
    packs = service.read('PackInfo')
    pack_ids = [bundle['wrong_pack'], bundle['plan'].pack_id]
    for pack_id in pack_ids:
        owned = [r for r in packs.pack_info if r.id == pack_id]
        if len(owned) != 1 or owned[0].is_retry:
            raise ValueError('原场两张物理卡带的持有状态不明确。')
    active = {pack_id: service.read('PackInGameInfo', pack_id=pack_id).has_active_battle for pack_id in pack_ids}
    checks = {name: service.read(name) == bundle['baselines'][name] for name in STABLE}
    checks['idle_verifier'] = arena_idle(service.read('BattleVerifyState'))
    if not all(checks.values()):
        raise ValueError('三塔拒绝后原库存、配队或层进度已变化：'+','.join(k for k,v in checks.items() if not v))
    return active, checks


def recover_tower_start_rejection(service, case, *, cancel=False):
    """Read-only check or single source cancellation; never retry either Start."""
    from assistant_permanent_combat import _save_once
    bundle, target = _bound(service, case)
    root, plan = bundle['root'], bundle['plan']
    key = signature(dict(root=str(root), context=bundle['saved']['context'], hashes=bundle['hashes']))[:24]
    journal = root.parent/('tower-start-cancel-'+key)
    request = pb.BattleExitRequest(is_resume_cancel=True)
    descriptor = dict(schema=1, original_evidence=str(root), context=bundle['saved']['context'],
                      route='BattleExit', request_sha256=signature(request), source_sha256=bundle['hashes'])
    claim = journal/'cancel-claim.private.json'
    receipt = journal/'cancel-response.private.pb'
    if claim.exists() and json.loads(claim.read_text('utf8')) != descriptor:
        raise ValueError('三塔原场取消单发记录不一致。')
    if receipt.exists() and not claim.exists():
        raise ValueError('三塔取消回执缺少原单发记录。')
    if receipt.exists():
        pb.BattleExitResponse.FromString(receipt.read_bytes())
    active, checks = _observe(service, bundle)
    sent = 0
    if any(active.values()):
        if not cancel or claim.exists():
            return dict(resolved=False, can_resume=not claim.exists(), cancellation_required=True,
                        cancellation_already_claimed=claim.exists(), original_evidence=str(root),
                        cancellation_evidence=str(journal), mutation_requests_sent=0, checks=checks)
        if callable(getattr(service, 'stopped', None)) and service.stopped():
            raise ValueError('三塔原场取消前已停止，未发送。')
        _save_once(claim, descriptor)
        _save_once(journal/'cancel-request.private.pb', request.SerializeToString(deterministic=True), binary=True)
        # The immutable sibling claim precedes the sole mutation. A lost
        # response is checked through fresh state, never by sending it again.
        response = service.mutation('BattleExit', request=request)
        if not isinstance(response, pb.BattleExitResponse):
            raise ValueError('三塔原场取消缺少typed回执，保留单发记录。')
        _save_once(receipt, response.SerializeToString(deterministic=True), binary=True)
        sent = 1
        active, checks = _observe(service, bundle)
        if any(active.values()):
            raise ValueError('三塔取消后仍有活动战斗，保留单发记录，不会重发。')
    checks.update(original_enter_acknowledged=True, original_start_explicitly_rejected=True,
                  both_packs_no_active_battle=not any(active.values()), progress_unchanged=True)
    result = dict(resolved=True, status='cancelled_not_started' if claim.exists() else 'rejected_no_effect',
                  battle_not_started=True, stage_completed=False, original_enter_completed=True,
                  original_start_rejected=True, remaining_not_resumed=True, can_resume=False,
                  mutation_requests_sent=sent, checks=checks, original_evidence=str(root),
                  cancellation_evidence=str(journal) if claim.exists() else None)
    _save_once(target/'permanent-tower-start-recovery.private.json', dict(
        schema=1, context=bundle['saved']['context'], source_sha256=bundle['hashes'], **result))
    return service.verified('tower_battle', service.export(result), list(checks)) if cancel else result
