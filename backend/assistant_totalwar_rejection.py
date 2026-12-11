"""Read-only proof for the legacy, explicitly rejected TotalWar BattleEnter.

The current client starts TotalWar through TotalWarBattleStart directly.
Packet52/error3 (IntroText105203) rejects an abnormal entry route before the
battle starts. This helper never retries it or mutates its original evidence.
"""
import hashlib
import json
from pathlib import Path
import re

import protos_pb2 as pb
from arena_rules import arena_idle
from battle_engine.native_pve import decode
from permanent_combat_rules import signature


DIRECT_READS = ('BattleVerifyState', 'PackInfo', 'PackInGameInfo', 'TotalWarInfo',
                'TotalWarDeckInfo', 'CharInfo', 'CostumeInfo', 'EquipInfo',
                'CharAwakeInfo', 'ServerNowTime', 'EventScheduleInfo')


def reconcile_totalwar_start_rejection(service, root, saved, actions):
    """Resolve only the exact acknowledged-refresh/explicit roster rejection.

    AllCharRefresh has already completed: this is partial completion, never a
    zero-effect whole workflow and never authorization to resend either step.
    Native failure diagnostics are derived outputs and deliberately not proof
    inputs; the original wire, typed snapshots, claims and context bind it.
    """
    root = Path(root).resolve()
    target = Path(service.api.client.directory).resolve()
    if target == root:
        raise ValueError('末日之书拒绝核对必须写入独立证据目录。')
    if (saved.get('operation') != 'totalwar_battle' or saved.get('data', {}).get('parameters') != {}
            or len(actions) != 2 or [a['route'] for a in actions] != ['AllCharRefresh', 'TotalWarBattleStart']
            or actions[0]['request'] != pb.AllCharRefreshRequest()
            or not isinstance(actions[0]['response'], pb.AllCharRefreshResponse)
            or actions[1]['response'] is not None):
        raise ValueError('不是收藏刷新已完成、真实Start被明确拒绝的末日之书部分操作。')
    rows = json.loads((root/'ledger.private.json').read_text('utf8'))
    names = (*DIRECT_READS, 'AllCharRefresh', 'TotalWarBattleStart')
    if not isinstance(rows, list) or len(rows) != len(names):
        raise ValueError('末日之书直接Start原始完整请求链不一致。')
    hashes, baselines, sequences = {}, {}, set()
    for index, (name, row) in enumerate(zip(names, rows), 1):
        reject = name == 'TotalWarBattleStart'
        prefix = f'{index:03d}-{name}'
        transport = row.get('transport') or {}
        seq = transport.get('request_seq')
        if (row.get('path') != '/'+name or row.get('prefix') != prefix or row.get('status') != 'returned'
                or row.get('decoded') is not (not reject) or transport.get('path') != '/'+name
                or transport.get('http_status') != 200 or transport.get('error_type') != (-8 if reject else 0)
                or type(seq) is not int or seq <= 0 or seq in sequences):
            raise ValueError('末日之书原HTTP、序号或业务拒绝证据不一致。')
        sequences.add(seq)
        path = root/(prefix+'.request.private.pb')
        raw = path.read_bytes(); hashes[path.name] = hashlib.sha256(raw).hexdigest()
        request = getattr(pb, name+'Request').FromString(raw)
        if request.seq != seq:
            raise ValueError('末日之书原typed请求与传输序号不一致。')
        request.ClearField('seq')
        expected = (actions[1]['request'] if reject else pb.PackInGameInfoRequest(pack_id=3005)
                    if name == 'PackInGameInfo' else getattr(pb, name+'Request')())
        if request != expected:
            raise ValueError('末日之书原typed请求与完整输入或单发claim不一致。')
        path = root/(prefix+'.response.private.pb')
        if reject:
            if path.exists() or transport.get('packet_code') != 243:
                raise ValueError('末日之书原拒绝存在冲突成功回执。')
            wire_path = root/(prefix+'.wire-response.private.txt')
            raw = wire_path.read_bytes(); hashes[wire_path.name] = hashlib.sha256(raw).hexdigest()
            wire = json.loads(raw)
            error = wire.get('errorMessage', '')
            counts = re.fullmatch(r'Not match cheer char list length\. \(client = ([0-9]+), server\(not in attack list\) = ([0-9]+)\)', error)
            if (wire.get('packetCode') != 243 or wire.get('errorType') != -8 or not counts
                    or wire.get('length') != 0 or wire.get('data') != '' or wire.get('notify') is not None
                    or wire.get('serverNowTime') != transport.get('server_now_time')
                    or transport.get('error_message') != error):
                raise ValueError('原始Start不是明确的应援数量拒绝，不能结清。')
            client_count, server_count = map(int, counts.groups())
        else:
            raw = path.read_bytes(); hashes[path.name] = hashlib.sha256(raw).hexdigest()
            if type(transport.get('response_bytes')) is not int or transport['response_bytes'] < 0:
                raise ValueError('末日之书原读取或收藏刷新没有完整解码记录。')
            baselines[name] = getattr(pb, name+'Response').FromString(raw)
    if baselines['AllCharRefresh'] != actions[0]['response']:
        raise ValueError('末日之书原收藏刷新成功回执与单发记录不一致。')
    context = json.loads((root/'permanent-totalwar-context.private.json').read_text('utf8'))
    data = json.loads((root/'native-input.private.json').read_text('utf8'))
    if (context.get('entry_kind') != 'totalwar_direct_start' or context.get('context') != saved.get('context')
            or signature(data) != context.get('native_input_sha256') or data.get('runtime', {}).get('mode') != 18
            or data['runtime'].get('pack_id') != 3005
            or decode(data['runtime'].get('totalwar_deck'), pb.TotalWarDeckInfoResponse) != baselines['TotalWarDeckInfo']
            or decode(data['runtime'].get('totalwar_info'), pb.TotalWarInfoResponse) != baselines['TotalWarInfo']):
        raise ValueError('原末日之书直接Start上下文、完整输入或战队指纹不一致。')
    for name in ('CharInfo', 'CostumeInfo', 'EquipInfo', 'CharAwakeInfo'):
        if decode(data['party']['raw_messages'][name], getattr(pb, name+'Response')) != baselines[name]:
            raise ValueError('原末日之书完整库存输入与真实typed读取不一致。')
    start = actions[1]['request']
    active = [r for r in start.blue_char_info if r.total_war_play_type == 0]
    cheer = [r for r in start.blue_char_info if r.total_war_play_type == 1]
    owned = {r.inven_index for r in baselines['CostumeInfo'].costume_info}
    selected = {r.costume_inven_index for r in start.blue_char_info}
    deck = {r.inven_index:r for r in baselines['TotalWarDeckInfo'].deck_info}
    contents = {r.char_inven_index:r for r in baselines['TotalWarDeckInfo'].contents_item_info}
    roster_bound = (len(deck) == len(baselines['TotalWarDeckInfo'].deck_info) and selected == set(deck))
    for row in start.blue_char_info:
        previous = deck.get(row.costume_inven_index)
        gear = contents.get(row.inven_index)
        roster_bound = roster_bound and previous is not None and gear is not None
        if previous is not None and gear is not None:
            roster_bound = (roster_bound and (row.inven_index,row.total_war_play_type) ==
                (previous.char_inven_index,previous.play_type) and list(row.equip_index) ==
                [r.equip_inven_index for r in gear.equip_info if r.equip_inven_index] and
                row.connect_potential_costume == gear.connect_potential_costume)
    owned_packs = [r for r in baselines['PackInfo'].pack_info if r.id == 3005]
    if (start.battle_index != 1 or len(selected) != len(start.blue_char_info) or not selected <= owned
            or not 1 <= len(active) <= 20 or len(active)+len(cheer) != len(start.blue_char_info)
            or len(cheer) != client_count or len(owned)-len(active) != server_count
            or server_count <= client_count or not arena_idle(baselines['BattleVerifyState'])
            or baselines['PackInGameInfo'].has_active_battle or not roster_bound
            or len(owned_packs) != 1 or owned_packs[0].is_retry
            or baselines['TotalWarInfo'].engine_type != pb.BATTLE_ENGINE_V2
            or len(start.red_char_info) != 1 or start.red_char_info[0].id != 96000
            or start.red_char_info[0].inven_index != 0):
        raise ValueError('原应援拒绝数量、真实持有／出战名单或原空闲状态不一致。')
    checks = dict(original_collection_refresh_acknowledged=True, original_start_explicitly_rejected=True,
                  original_complete_typed_chain=True, original_native_inputs_bound=True,
                  original_roster_rejection_counts_match=True)
    ranking = None
    reputation = None
    for name in ('PackInfo', 'PackInGameInfo', 'TotalWarInfo', 'TotalWarDeckInfo', 'CharInfo',
                 'CostumeInfo', 'EquipInfo', 'CharAwakeInfo', 'BattleVerifyState'):
        current = service.read(name, **({'pack_id':3005} if name == 'PackInGameInfo' else {}))
        previous = baselines[name]
        if name == 'PackInGameInfo':
            from assistant_field_talents import _observed_time, _verify_reputation
            old_time = _observed_time(rows, root, name, previous)
            new_time = _observed_time(getattr(service.api.client, 'rows', None), target, name, current)
            _verify_reputation(previous, pb.TalentSkillUseResponse(), current,
                before_time=old_time, after_time=new_time)
            old_stable = pb.PackInGameInfoResponse(); old_stable.CopyFrom(previous)
            new_stable = pb.PackInGameInfoResponse(); new_stable.CopyFrom(current)
            old_stable.ClearField('reputation_info'); new_stable.ClearField('reputation_info')
            checks['unchanged_'+name] = old_stable == new_stable
            checks['reputation_passive_elapsed_within_server_interval'] = True
            reputation = dict(before_time=old_time, after_time=new_time,
                before=[dict(group_id=r.group_id,elapsed_seconds=r.elapsed_seconds)for r in previous.reputation_info],
                after=[dict(group_id=r.group_id,elapsed_seconds=r.elapsed_seconds)for r in current.reputation_info])
        elif name == 'TotalWarInfo':
            old_stable = pb.TotalWarInfoResponse(); old_stable.CopyFrom(previous)
            new_stable = pb.TotalWarInfoResponse(); new_stable.CopyFrom(current)
            ranking = dict(before=dict(top_percent=previous.top_percent, top_ranker_score=previous.top_ranker_score),
                           after=dict(top_percent=current.top_percent, top_ranker_score=current.top_ranker_score))
            checks['external_ranking_valid'] = all(0 <= r['top_percent'] <= 100 and r['top_ranker_score'] >= 0
                                                   for r in (ranking['before'], ranking['after']))
            for field in ('top_percent', 'top_ranker_score'):
                old_stable.ClearField(field); new_stable.ClearField(field)
            checks['unchanged_'+name] = old_stable == new_stable
        else:
            checks['unchanged_'+name] = isinstance(current, getattr(pb, name+'Response')) and current == previous
        if name == 'PackInGameInfo': checks['pack_no_active_battle'] = not current.has_active_battle
        if name == 'BattleVerifyState': checks['idle_verifier'] = arena_idle(current)
    if not all(checks.values()):
        raise ValueError('原末日之书部分操作拒绝后状态已变化：'+','.join(k for k,v in checks.items() if not v))
    # Bind original immutable raw evidence, not derived native diagnostics.
    for pattern in ('permanent-*-claim.private.json', 'permanent-*-request.private.pb',
                    'permanent-*-response.private.pb', '*context.private.json', 'native-input.private.json',
                    'ledger.private.json'):
        for path in root.glob(pattern): hashes[path.name] = hashlib.sha256(path.read_bytes()).hexdigest()
    from assistant_permanent_combat import _save_once
    result = dict(status='partial_completed_rejected', collection_refresh_completed=True,
        battle_start_rejected=True, battle_not_started=True, original_successful_mutations=1,
        original_rejected_mutations=1, mutation_requests_sent=0, remaining_not_resumed=True, can_resume=False)
    proof = dict(schema=1, operation='totalwar_battle', context=saved['context'], original_evidence=str(root),
        packet_code=243, error_type=-8, client_cheer=client_count, expected_cheer=server_count,
        missing_costumes=server_count-client_count, source_sha256=hashes, checks=checks,
        external_ranking=ranking, passive_reputation=reputation,
        excluded_derived_files=['totalwar-failure.private.json'], **result)
    _save_once(target/'permanent-totalwar-start-rejection-recovery.private.json', proof)
    return dict(resolved=True, checks=checks, original_evidence=str(root), **result,
        validation='收藏刷新已成功；Start因应援名单数量不足被明确拒绝，当前库存、配置、个人分数与空闲状态已独立核对。保留部分完成，不重发或续跑原链。')


READS = ('BattleVerifyState', 'TotalWarInfo', 'TotalWarDeckInfo',
         'CharInfo', 'CostumeInfo', 'EquipInfo', 'CharAwakeInfo')


def reconcile_totalwar_entry_rejection(service, root, saved, actions):
    """Require exact original rejection plus unchanged complete effect surface."""
    root = Path(root).resolve()
    target = Path(service.api.client.directory).resolve()
    if target == root:
        raise ValueError('末日之书拒绝核对必须写入独立证据目录。')
    if (saved.get('operation') != 'totalwar_battle' or
            saved.get('data', {}).get('parameters') != {} or len(actions) != 1 or
            actions[0]['route'] != 'BattleEnter' or actions[0]['response'] is not None):
        raise ValueError('不是末日之书唯一入场步骤的明确拒绝。')
    expected = pb.BattleEnterRequest(battle_mode=18, battle_deck=1)
    if actions[0]['request'] != expected:
        raise ValueError('原末日之书拒绝请求不是完整的mode18/deck1入场。')
    rows = json.loads((root/'ledger.private.json').read_text('utf8'))
    names = (*READS, 'BattleEnter')
    if (not isinstance(rows, list) or len(rows) != len(names) or
            any(not isinstance(row, dict) or row.get('path') != '/'+name
                for row, name in zip(rows, names))):
        raise ValueError('原末日之书完整读取／唯一入场变更链不一致。')
    baselines = {}
    hashes = {}
    for index, (row, name) in enumerate(zip(rows, names), 1):
        prefix = f'{index:03d}-{name}'
        transport = row.get('transport') or {}
        rejected = name == 'BattleEnter'
        if (row.get('prefix') != prefix or row.get('status') != 'returned' or
                row.get('decoded') is not (not rejected) or transport.get('path') != '/'+name or
                transport.get('http_status') != 200 or
                (rejected and transport.get('packet_code') != 52) or
                transport.get('error_type') != (3 if rejected else 0) or
                type(transport.get('request_seq')) is not int or transport['request_seq'] <= 0):
            raise ValueError('原末日之书HTTP／业务拒绝或前序读取证据不完整。')
        path = root/(prefix+'.request.private.pb')
        raw = path.read_bytes()
        hashes[path.name] = hashlib.sha256(raw).hexdigest()
        request = getattr(pb, name+'Request').FromString(raw)
        if request.seq != transport['request_seq']:
            raise ValueError('原末日之书传输序号未与typed请求绑定。')
        request.ClearField('seq')
        if request != (expected if rejected else getattr(pb, name+'Request')()):
            raise ValueError('原末日之书typed读取参数或拒绝参数不一致。')
        response_path = root/(prefix+'.response.private.pb')
        if rejected:
            if response_path.exists():
                raise ValueError('明确拒绝旁存在成功回执，继续保留锁。')
            wire_path = root/(prefix+'.wire-response.private.txt')
            wire_raw = wire_path.read_bytes()
            wire = json.loads(wire_raw)
            if (wire.get('packetCode') != 52 or wire.get('errorType') != 3 or
                    wire.get('errorMessage') != '' or wire.get('length') != 0 or
                    wire.get('data') != '' or wire.get('notify') is not None or
                    wire.get('serverNowTime') != transport.get('server_now_time')):
                raise ValueError('原始packet52/error3空响应与账本不一致。')
            hashes[wire_path.name] = hashlib.sha256(wire_raw).hexdigest()
        else:
            raw_response = response_path.read_bytes()
            hashes[response_path.name] = hashlib.sha256(raw_response).hexdigest()
            # The API length describes the decrypted wire bytes, whereas the
            # evidence journal stores protobuf reserialization. Explicit
            # default fields can make those lengths differ legitimately.
            if type(transport.get('response_bytes')) is not int or transport['response_bytes'] < 0:
                raise ValueError('原末日之书成功读取没有解码长度记录。')
            baselines[name] = getattr(pb, name+'Response').FromString(raw_response)
    if not arena_idle(baselines['BattleVerifyState']):
        raise ValueError('原末日之书入场前不是空闲状态。')
    for label, name in (('totalwar-before', 'TotalWarInfo'), ('totalwar-deck', 'TotalWarDeckInfo')):
        observed = getattr(pb, name+'Response').FromString(
            (root/('permanent-observed-'+label+'.private.pb')).read_bytes())
        if observed != baselines[name]:
            raise ValueError('原末日之书冻结观察与真实typed读取不一致。')
    context = json.loads((root/'permanent-totalwar-context.private.json').read_text('utf8'))
    data = json.loads((root/'native-input.private.json').read_text('utf8'))
    if (context.get('context') != saved.get('context') or
            signature(data) != context.get('native_input_sha256') or
            data.get('runtime', {}).get('mode') != 18 or data['runtime'].get('pack_id') != 3005 or
            decode(data['runtime'].get('totalwar_deck'), pb.TotalWarDeckInfoResponse) != baselines['TotalWarDeckInfo']):
        raise ValueError('原末日之书宿主输入／卡带／战队指纹不一致。')
    for name in READS[3:]:
        if decode(data['party']['raw_messages'][name], getattr(pb, name+'Response')) != baselines[name]:
            raise ValueError('原末日之书宿主角色／服装／装备／觉醒输入与原始读取不一致。')
    checks = dict(original_single_explicit_abnormal_route_rejection=True,
                  original_complete_typed_request_chain=True,
                  original_native_inputs_bound=True)
    ranking = None
    for name in READS[1:]:
        current = service.read(name)
        if name == 'TotalWarInfo' and isinstance(current, pb.TotalWarInfoResponse):
            old_stable = pb.TotalWarInfoResponse(); old_stable.CopyFrom(baselines[name])
            new_stable = pb.TotalWarInfoResponse(); new_stable.CopyFrom(current)
            ranking = dict(before=dict(top_percent=old_stable.top_percent, top_ranker_score=old_stable.top_ranker_score),
                           after=dict(top_percent=new_stable.top_percent, top_ranker_score=new_stable.top_ranker_score),
                           external_fields=['top_percent', 'top_ranker_score'])
            checks['external_ranking_valid'] = all(0 <= r['top_percent'] <= 100 and r['top_ranker_score'] >= 0
                                                  for r in (ranking['before'], ranking['after']))
            for field in ranking['external_fields']:
                old_stable.ClearField(field); new_stable.ClearField(field)
            checks['unchanged_'+name] = old_stable == new_stable
        else:
            checks['unchanged_'+name] = isinstance(current, getattr(pb, name+'Response')) and current == baselines[name]
    current_state = service.read('BattleVerifyState')
    checks['unchanged_idle_verifier'] = current_state == baselines['BattleVerifyState'] and arena_idle(current_state)
    if not all(checks.values()):
        raise ValueError('原末日之书拒绝后存在状态变化：'+','.join(k for k, v in checks.items() if not v))
    # A separate, immutable recovery proof is the only write performed here.
    from assistant_permanent_combat import _save_once
    proof = dict(schema=1, status='rejected_no_effect', operation='totalwar_battle',
        context=saved['context'], original_evidence=str(root), packet_code=52, error_type=3,
        intro_text_id=105203, mutation_requests_sent=0, battle_not_started=True,
        source_sha256=hashes, external_ranking=ranking, checks=checks)
    _save_once(target/'permanent-totalwar-entry-recovery.private.json', proof)
    return dict(resolved=True, status='rejected_no_effect', battle_not_started=True,
        remaining_not_resumed=True, can_resume=False, checks=checks, mutation_requests_sent=0,
        original_evidence=str(root),
        validation='原末日之书入场被服务器明确拒绝；原请求、完整库存、独立战队、历史分数与空闲状态均已核对为零影响。没有重新入场、开始战斗或修改原账本。')
