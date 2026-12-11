"""Resume only a fully acknowledged original PvE session, without resends."""
import hashlib
import json
from pathlib import Path
import re
from google.protobuf.message import DecodeError

import protos_pb2 as pb
from event_combat import CombatPlan, EventCombatFlow, EVENT_MODE
from game_workflows import WorkflowFailure, require, arena_idle
from assistant_recovery import RecoveryCondition
from .native_pve import NativePveDriver, decode, state_matches_snapshot
from .source_terminal import valid_terminal_action


PHASE = re.compile(r'enter|turn-[1-9][0-9]*|team-[1-9][0-9]*|end|exit')


def event_entry_recovery(case):
    """Select a source-bound zero-AP cleanup, never a replay of a sent Start."""
    from assistant_event_start_rejection import event_start_rejection_candidate,recover_event_start_rejection
    from assistant_event_round_cancellation import event_round_cancellation_candidate,recover_event_round_cancellation
    from assistant_event_round_cancellation import event_network_recovery_candidate,recover_event_network_recovery
    from assistant_event_round_cancellation import event_worker_recovery_candidate,recover_event_worker_recovery
    if event_network_recovery_candidate(case):return recover_event_network_recovery
    if event_worker_recovery_candidate(case):return recover_event_worker_recovery
    if event_start_rejection_candidate(case):return recover_event_start_rejection
    if event_round_cancellation_candidate(case):return recover_event_round_cancellation
    return None


def saved_session(directory, context=None):
    directory=Path(directory)
    from assistant_event_presets import RECORD, load_preparation, matches
    preparation=load_preparation(directory,context=context,verified=True) if (directory/RECORD).is_file() else None
    saved=json.loads((directory/'combat-context.private.json').read_text(encoding='utf-8'))
    raw=(directory/'native-input.private.json').read_bytes()
    if hashlib.sha256(raw).hexdigest()!=saved['input_sha256']:
        raise RecoveryCondition('原局输入文件指纹不一致，不能恢复。')
    plan=CombatPlan(**saved['plan'])
    data=json.loads(raw)
    if preparation:
        teams=[decode(row,pb.MonsterHuntDeckDBInfo) for row in data['runtime']['teams']]
        messages=data['party']['raw_messages']
        if (saved['plan']!=preparation['record']['plan'] or len(teams)!=1 or teams[0].team!=1
                or not matches(preparation['state'],pb.DeckInfoResponse(deck_info=teams[0].deck_info),
                    decode(messages['CharInfo'],pb.CharInfoResponse),decode(messages['EquipInfo'],pb.EquipInfoResponse))):
            raise RecoveryCondition('原战斗输入与已经确认的活动预设配置不一致，不能恢复。')
    claims={}
    for path in directory.glob('combat-send-*.private.json'):
        claim=json.loads(path.read_text(encoding='utf-8'))
        phase=claim.get('phase','')
        if (not PHASE.fullmatch(phase) or path.name!='combat-send-'+phase+'.private.json'
                or phase in claims or claim.get('plan')!=plan.__dict__):
            raise RecoveryCondition('原局发送阶段或关卡信息不一致，保留记录。')
        if context is not None and claim.get('context')!=context:
            raise RecoveryCondition('原局账号或数据版本与当前会话不一致。')
        request=directory/('combat-request-'+phase+'.private.pb')
        receipt=directory/('combat-received-'+phase+'.private.pb')
        if not request.is_file() or not receipt.is_file():
            raise RecoveryCondition('原局有已保留发送记录但缺少成功回执的步骤；不能重发。')
        if hashlib.sha256(request.read_bytes()).hexdigest()!=claim.get('request_sha256'):
            raise RecoveryCondition('原局请求证据指纹不一致。')
        claims[phase]=claim
    if 'enter' not in claims or not any(p.startswith('turn-') for p in claims):
        raise RecoveryCondition('尚无完整的原回合回执，当前不能自动继续；保留原局。')
    turns = sorted(int(p[5:]) for p in claims if p.startswith('turn-'))
    if turns != list(range(1, turns[-1]+1)) or ('exit' in claims and 'end' not in claims):
        raise RecoveryCondition('原局回合或结算阶段不连续，不能自动继续。')
    return saved,plan,data,claims


def recovery_status(directory):
    try:
        from assistant_event_round_cancellation import event_network_recovery_status
        interrupted=event_network_recovery_status(dict(name='event_battle',evidence=str(directory)))
        if interrupted is not None:return interrupted
        from assistant_event_round_cancellation import event_worker_recovery_status
        interrupted=event_worker_recovery_status(dict(name='event_battle',evidence=str(directory)))
        if interrupted is not None:return interrupted
        from assistant_event_start_rejection import event_start_rejection_status
        rejected=event_start_rejection_status(dict(name='event_battle',evidence=str(directory)))
        if rejected is not None:
            return rejected
        from assistant_event_round_cancellation import event_round_cancellation_status
        interrupted=event_round_cancellation_status(dict(name='event_battle',evidence=str(directory)))
        if interrupted is not None:
            return interrupted
        saved_session(directory)
        return dict(can_resume=True,reason='原局各已发送步骤均有回执；可重新计算同局并继续未发送部分。')
    except (OSError,ValueError,KeyError,TypeError,DecodeError,RecoveryCondition) as exc:
        return dict(can_resume=False,reason=str(exc) if isinstance(exc,RecoveryCondition) else '原局的输入或回执证据不完整，不能自动重发。')


def boundary_matches(api,directory,claims):
    state=require(api.call('BattleVerifyState'),'PvE resume BattleVerifyState')
    directory=Path(directory)
    if 'end' in claims and arena_idle(state):return True
    turns=sorted(int(p[5:]) for p in claims if p.startswith('turn-'))
    phase='turn-'+str(turns[-1])
    try:
        proof=json.loads((directory/'native-boundary.private.json').read_text(encoding='utf-8'))
    except (OSError,ValueError) as exc:
        raise RecoveryCondition('原回合计算检查点尚未保存完整；保留锁，可继续同局重算，不能新开战斗。') from exc
    request=(directory/('combat-request-'+phase+'.private.pb')).read_bytes()
    response=(directory/('combat-received-'+phase+'.private.pb')).read_bytes()
    if (proof.get('request_sha256')!=hashlib.sha256(request).hexdigest()
            or proof.get('response_sha256')!=hashlib.sha256(response).hexdigest()):return False
    if proof.get('source_terminal') is not None:
        if not valid_terminal_action(dict(kind='terminal', state=proof.get('snapshot'),
                source_terminal=proof['source_terminal'], machine_state=proof.get('machine_snapshot')),
                mode=pb.PACK_EVENT_BATTLE):
            return False
    return state_matches_snapshot(state,proof.get('snapshot'))


def resume_pve(service,directory):
    from assistant_event_combat import combat_postcheck
    context=dict(getattr(service.api.client,'state_context',{}) or {})
    saved,plan,data,claims=saved_session(directory,context)
    before=decode(saved['before'],pb.PackEventBattleInfoResponse if plan.mode==EVENT_MODE else pb.MonsterHuntUserDBInfo)
    wallet=saved['wallet']
    # Native calculations use the original input and seeds. Saved mutation
    # receipts are fed back locally, while newly built requests must have the
    # identical original hashes. Only absent phases reach the real transport.
    driver=NativePveDriver(plan,data,service.api.client.directory)
    driver.boundary_directory=Path(directory)
    flow=EventCombatFlow(service.api,plan,driver,stopped=service.stopped,before_mutation=service.begin,
                         restore_directory=directory,restore_guard=lambda:boundary_matches(service.api,directory,claims))
    result=flow.run(lambda ended:combat_postcheck(service,plan,before,wallet,ended,
                         expected_achievements=driver.settlement().achieve_index))
    return service.verified('event_battle' if plan.mode==EVENT_MODE else 'monster_hunt',
        service.export(dict(result,resumed=True,original_evidence=str(directory))),checks=list(result['postcheck']['checks']))
