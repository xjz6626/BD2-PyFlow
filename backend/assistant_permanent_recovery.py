"""Receipt-bound permanent-content recovery. Queries never resend mutations."""
import json
from pathlib import Path
import re

import protos_pb2 as pb
from google.protobuf.message import DecodeError
from arena_rules import arena_idle
from battle_engine.inputs import clone
from permanent_combat_rules import (signature,colosseum_postcheck,paid_balance,COLOSSEUM_FREE,
    totalwar_contents_equal,totalwar_deck_equal)
from battle_engine.permanent import FieldPlan,NativeFieldDriver,EXPLORATION_MODES
from battle_engine.native_pve import decode,encoded,state_matches_snapshot
from event_combat import EventCombatFlow,fingerprint


def permanent_recovery_case(case):
    """Resolve one permanent operation's own field child; never exploration."""
    if case.get('name')not in ('castle_battle','tower_battle','roguelike_battle'):
        raise ValueError('此常驻操作没有普通战斗子会话。')
    parent=Path(case.get('permanent_evidence',case.get('evidence',''))).resolve()
    if (parent/'permanent-field-context.private.json').is_file():return dict(case,evidence=str(parent),permanent_evidence=str(parent))
    saved=json.loads((parent/'permanent-context.private.json').read_text('utf8'))
    if saved.get('operation')!=case.get('name')or saved.get('data',{}).get('parameters')!=case.get('parameters'):
        raise ValueError('常驻挑战父操作与恢复参数不一致。')
    if any(saved.get('context',{}).get(k)!=case.get(k)for k in ('account','data_version')):
        raise ValueError('常驻挑战父操作账号或数据版本未匹配。')
    children=[]
    for path in parent.glob('event-battle-*'):
        if not re.fullmatch(r'event-battle-[0-9]{4}',path.name)or not path.is_dir():continue
        if (path/'permanent-field-context.private.json').is_file():children.append(path.resolve())
    if not children:raise ValueError('尚无常驻挑战原战斗子记录。')
    children.sort(key=lambda p:p.name)
    expected=[f'event-battle-{i:04d}'for i in range(1,len(children)+1)]
    if [p.name for p in children]!=expected:raise ValueError('常驻挑战子战斗编号不连续。')
    for path in children[:-1]:field_terminal_proof(path)
    child=children[-1]
    _,field,_,_,_=_field_session(child)
    if field.get('context')!=saved.get('context'):raise ValueError('常驻挑战子战斗账号或数据版本不一致。')
    if case.get('permanent_evidence')and Path(case.get('evidence','')).resolve()!=child:
        raise ValueError('常驻挑战已有新的子战斗，请使用当前原操作。')
    return dict(case,evidence=str(child),permanent_evidence=str(parent))


def permanent_recovery_status(case):
    try:
        from assistant_roguelike_cancellation import roguelike_cancel_candidate,roguelike_cancel_status
        if roguelike_cancel_candidate(case):return roguelike_cancel_status(case)
        from assistant_castle_cancellation import castle_cancel_candidate,castle_boss_cancel_status
        if castle_cancel_candidate(case):return castle_boss_cancel_status(case)
        if _tower_start_rejected(case):
            from assistant_field_rejection import tower_start_rejection
            bound=tower_start_rejection(case['evidence'],{k:case.get(k)for k in('account','data_version')})
            plan=bound['plan']
            if case.get('parameters')!=dict(mode=plan.mode,stage_index=plan.stage_index):
                raise ValueError('三塔原拒绝参数不一致。')
            return dict(can_resume=True,reason='原Enter已成功，首Start因卡带上下文被明确拒绝；只能核对或取消原入场，不会重发Enter／Start。',
                battle_start_rejected=True,cancellation_only=True,evidence=str(bound['root']))
        from assistant_field_cancellation import watchdog_candidate,tower_watchdog_bundle
        if watchdog_candidate(case):
            bound=tower_watchdog_bundle(case['evidence'],{k:case.get(k)for k in('account','data_version')})
            if case.get('parameters')!=dict(mode=bound['plan'].mode,stage_index=bound['plan'].stage_index):
                raise ValueError('三塔原200回合参数不一致。')
            return dict(can_resume=False,can_cancel=True,evidence=str(bound['root']),watchdog_nonterminal=True,
                reason='原场200回合均收到真实回执，但未计算出胜负；已在本机监控上限停止，不会无限续跑。',
                cancel_reason='可明确放弃这个未结束的原场；只发送一次原客户端取消Exit，不算通关或战败。')
        if case.get('name')in('colosseum_battle','totalwar_battle'):
            root,saved,actions=_load(None,case)
            if not actions or any(a['response']is None for a in actions):raise ValueError('已发送步骤缺少完整回执，不能重发。')
            if case['name']=='totalwar_battle':
                _,_,expected=_totalwar_context(root,saved)
                if (len(actions)>len(expected) or any(a['route']!=expected[i] for i,a in enumerate(actions))):
                    raise ValueError('末日之书不是当前客户端的直接Start链；不能重发旧入场。')
            return dict(can_resume=True,reason='原操作各已发送阶段均有 typed 回执，可继续原局尚未发送部分。',evidence=str(root))
        if case.get('name')=='castle_battle':
            parent,saved,actions=_load(None,case)
            from assistant_castle_ping_rejection import castle_parent_actions
            castle_parent_actions(case,parent,saved,actions)
            if not any(parent.glob('event-battle-*/permanent-field-context.private.json')):
                if len(actions)!=1 or actions[0]['route']!='EvilCastleEnter'or actions[0]['response']is None:raise ValueError('傲慢之塔原进入回执不完整。')
                return dict(can_resume=True,reason='本层已进入，尚未发送首场战斗；可继续原楼层。',evidence=str(parent))
        if case.get('name')=='roguelike_select':
            root,saved,actions=_load(None,case)
            from assistant_roguelike_loss import original_lost_initial_selection
            try:original_lost_initial_selection(root,saved,actions)
            except(ValueError,KeyError,OSError,TypeError,DecodeError):
                return dict(can_resume=False,can_check=True,evidence=str(root),
                    reason='原选择只能按已发送回执和当前状态核对，不会重发选择或自动补发建队。')
            return dict(can_resume=False,can_check=True,evidence=str(root),run_missing=True,
                reason='原选择已成功，但初始轮次在后查中消失；可只读核对为本地未完成，不算通关，也不会重选或重新进入。')
        canonical=permanent_recovery_case(case)
        return dict(field_recovery_status(canonical['evidence']),evidence=canonical['evidence'])
    except (ValueError,KeyError,OSError,TypeError,DecodeError)as exc:return dict(can_resume=False,reason=str(exc))


def cancel_permanent(service,case):
    """Explicit user-selected cancellation; never overload ordinary resume."""
    if case.get('name')=='roguelike_battle':
        from assistant_roguelike_cancellation import cancel_pending_roguelike_battle
        return cancel_pending_roguelike_battle(service,case)
    if case.get('name')=='castle_battle':
        from assistant_castle_cancellation import recover_castle_boss_rejection
        return recover_castle_boss_rejection(service,case,cancel=True)
    from assistant_field_cancellation import cancel_tower_watchdog
    return cancel_tower_watchdog(service,case)


def _tower_start_rejected(case):
    root=Path(case.get('evidence',''))
    if case.get('name')!='tower_battle'or not(root/'combat-send-turn-1.private.json').is_file():return False
    if not(root/'combat-received-turn-1.private.pb').is_file():return True
    # Conflicting success files must not turn a raw business rejection into
    # an acknowledged round eligible for the ordinary native replay path.
    try:rows=json.loads((root/'ledger.private.json').read_text('utf8'))
    except(OSError,ValueError):return False
    return isinstance(rows,list)and any(r.get('path')=='/BattleStart'and(r.get('transport')or{}).get('error_type',0)!=0 for r in rows)


def _field_session(directory,context=None):
    root=Path(directory)
    saved=json.loads((root/'permanent-field-context.private.json').read_text('utf8'))
    if saved['plan'].get('mode')in(21,27):
        from battle_engine.roguelike import RoguePlan
        plan=RoguePlan(**saved['plan'])
    else:plan=FieldPlan(**saved['plan'])
    data=json.loads((root/'native-input.private.json').read_text('utf8'))
    if signature(data)!=saved['native_input_sha256']:raise ValueError('原普通战斗输入指纹不一致。')
    if context is not None and saved.get('context')!=context:raise ValueError('原普通战斗会话上下文不一致。')
    if plan.mode in(21,27):
        from battle_engine.roguelike import validate_pending_state
        before=decode(saved['before'],pb.EvilCastleRogueLikeInfoResponse)
        validate_pending_state(plan,before)
        runtime=data.get('runtime',{})
        native=decode(runtime.get('roguelike'),pb.EvilCastleRogueLikeInfoResponse)
        if (runtime.get('mode')!=plan.mode or runtime.get('battle_index')!=plan.stage_index
                or signature(native)!=signature(before)):
            raise ValueError('救赎之塔原输入、本轮阶段、楼层或模式不一致。')
    claims={}
    for path in root.glob('combat-send-*.private.json'):
        claim=json.loads(path.read_text('utf8'));phase=claim.get('phase','')
        if not re.fullmatch(r'enter|turn-[1-9][0-9]*|end|exit',phase)or path.name!='combat-send-'+phase+'.private.json'or claim.get('plan')!=plan.__dict__ or claim.get('context')!=saved.get('context'):
            raise ValueError('原普通战斗阶段或上下文不一致。')
        request=root/('combat-request-'+phase+'.private.pb');received=root/('combat-received-'+phase+'.private.pb')
        if not request.is_file()or not received.is_file():raise ValueError('原普通战斗有未确认的已发送步骤，不能重发。')
        import hashlib
        if hashlib.sha256(request.read_bytes()).hexdigest()!=claim.get('request_sha256'):raise ValueError('原普通战斗请求指纹不一致。')
        claims[phase]=claim
    turns=sorted(int(p[5:])for p in claims if p.startswith('turn-'))
    if turns and turns!=list(range(1,turns[-1]+1))or 'exit'in claims and 'end'not in claims:
        raise ValueError('原普通战斗回合或结束阶段不连续。')
    if claims and 'enter'not in claims:raise ValueError('原普通战斗缺少进入回执。')
    if 'enter'in claims:
        request=pb.BattleEnterRequest.FromString((root/'combat-request-enter.private.pb').read_bytes())
        received=pb.BattleEnterResponse.FromString((root/'combat-received-enter.private.pb').read_bytes())
        if any(getattr(request,k)!=v for k,v in plan.enter_parameters().items())or received.battle_deck!=plan.battle_deck or received.engine_type!=pb.BATTLE_ENGINE_V2:
            raise ValueError('原普通战斗进入关卡或引擎与计划不一致。')
    if plan.mode in(21,27):
        for turn in turns:
            request=pb.BattleStartRequest.FromString((root/('combat-request-turn-'+str(turn)+'.private.pb')).read_bytes())
            if request.battle_index!=plan.battle_deck:
                raise ValueError('救赎之塔原网络回合索引不是当前房间的战斗配置。')
    return root,saved,plan,data,claims


def field_recovery_status(directory):
    try:
        _,_,_,_,claims=_field_session(directory)
        return dict(can_resume=True,reason='原普通战斗已发送阶段均有回执，可以同局重算并继续未发送阶段。')
    except (ValueError,KeyError,OSError,TypeError)as exc:return dict(can_resume=False,reason=str(exc))


def field_terminal_proof(directory):
    """Reconstruct only an exact original settled battle's real dead enemies."""
    root,saved,plan,data,claims=_field_session(directory)
    if not {'enter','end','exit'}<=set(claims)or not any(p.startswith('turn-')for p in claims):
        raise ValueError('原普通战斗尚未完成全部回合、结束与退出。')
    end=pb.BattleEndRequest.FromString((root/'combat-request-end.private.pb').read_bytes())
    receipt=pb.BattleEndResponse.FromString((root/'combat-received-end.private.pb').read_bytes())
    from battle_engine.permanent import(field_terminal_boundary,source_terminal_state_matches,
        source_boundary_matches,SOURCE_TERMINAL_MODES)
    boundary_root,boundary=field_terminal_boundary(root)
    turns=sorted(int(p[5:])for p in claims if p.startswith('turn-'));phase='turn-'+str(turns[-1])
    start=pb.BattleStartRequest.FromString((root/('combat-request-'+phase+'.private.pb')).read_bytes())
    response=pb.BattleStartResponse.FromString((root/('combat-received-'+phase+'.private.pb')).read_bytes())
    state=pb.BattleVerifyStateResponse.FromString((boundary_root/'permanent-final-verified.private.pb').read_bytes())
    snapshot=boundary.get('snapshot')
    if plan.mode in SOURCE_TERMINAL_MODES and not(state.blue_char_info or state.red_char_info):
        entered=pb.BattleEnterResponse.FromString((root/'combat-received-enter.private.pb').read_bytes())
        if not source_boundary_matches(boundary,entered,plan):
            raise ValueError('普通战斗空阵容终局缺少原Enter和世界增益绑定的源码策略。')
    if (boundary.get('request_sha256')!=fingerprint(start)or boundary.get('response_sha256')!=fingerprint(response)
            or not(source_terminal_state_matches(state,snapshot)if plan.mode in SOURCE_TERMINAL_MODES else state_matches_snapshot(state,snapshot))or end.pack_id!=plan.pack_id or end.battle_result!=receipt.battle_result
            or end.battle_result not in(1,2)or snapshot.get('result')not in(1,2,3)
            or (end.battle_result==1)!=(snapshot.get('result')==1)):
        raise ValueError('原普通战斗终局、服务器精确HP或单发结算回执不一致。')
    units=snapshot.get('teams',{}).get('red',{}).get('units',[])
    death_proof={}
    if plan.mode in EXPLORATION_MODES:
        from battle_engine.permanent import verified_death_events
        death_proof=verified_death_events(root,claims,boundary)
    return dict(field_plan=plan.__dict__,defeated_chars=death_proof.get('defeated_chars',[u['char']for u in units if u.get('hp',1)<=0]),
        death_events=death_proof.get('events'),death_trace_sha256=death_proof.get('trace_sha256'),
        terminal_snapshot=snapshot,battle_result=receipt.battle_result,end_response=receipt)


def _field_postcheck(service,plan,before,ended,*,characters=None):
    if plan.mode in(21,27):
        from assistant_permanent_combat import roguelike_receipt_checks
        after=service.read('EvilCastleRogueLikeInfo');checks=roguelike_receipt_checks(before,ended,after)
        checks['battle_state_received']=ended.HasField('evile_castle_rogue_like_state_info')
        checks['idle']=arena_idle(service.read('BattleVerifyState'))
    elif plan.mode in EXPLORATION_MODES:
        after=service.read('TodayQuestInfo');checks=dict(current_quest_state=isinstance(after,pb.TodayQuestInfoResponse))
    elif plan.mode==7:
        from assistant_permanent_combat import castle_battle_postcheck
        return castle_battle_postcheck(service,plan,before,ended,characters=characters)
    else:
        after=service.read('EvilCastleTowerInfo')
        old={(r.battle_mode,r.id)for r in before.info};new={(r.battle_mode,r.id)for r in after.info}
        checks=dict(previous_preserved=old<=new,current_clear=ended.battle_result!=1 or(plan.mode,plan.stage_index)in new)
    return dict(verified=all(checks.values()),checks=checks,progress=service.export(after))


def _castle_progress_unchanged(before,after):
    """Leaderboard rank changes do not mutate the active castle's progress."""
    if not isinstance(before,pb.EvilCastleInfoResponse)or not isinstance(after,pb.EvilCastleInfoResponse):return False
    left,right=clone(before),clone(after)
    for value in(left,right):
        for row in value.evil_castle_info:row.ClearField('rank')
        if value.HasField('evil_castle_total_info'):value.evil_castle_total_info.ClearField('rank')
    return left==right


def _castle_original_resume(service,root,saved,plan,data):
    """Replay a journaled local castle, not the pack's resume-popup state.

    1947A only stores HasActiveBattle in19169 for the resume UI.19125/6F8
    continue the accepted local seed/turn directly without that field.
    """
    from assistant_castle_ping_rejection import castle_parent_actions
    parent=root.parent
    context=json.loads((parent/'permanent-context.private.json').read_text('utf8'))
    case=dict(name='castle_battle',parameters=context['data']['parameters'],evidence=str(parent),**saved['context'])
    _,context,actions=_load(service,case)
    castle_parent_actions(case,parent,context,actions)
    row=service.tables.get('EvilCastleTable',plan.stage_index)
    expected=list(row.monsterId)+[row.bossId]
    children=sorted(p for p in parent.glob('event-battle-*')if p.is_dir())
    if (not children or children[-1].resolve()!=root.resolve()or len(children)>len(expected)
            or [p.name for p in children]!=[f'event-battle-{i:04d}'for i in range(1,len(children)+1)]):return False
    monsters={r.monster_id:r for r in actions[0]['response'].monster_info}
    if len(monsters)!=len(expected)or set(monsters)!=set(expected):return False
    for i,path in enumerate(children):
        child_plan=_field_session(path,saved['context'])[2]
        monster=monsters[expected[i]]
        if(child_plan.mode!=7 or child_plan.monster_id!=expected[i]or child_plan.pack_id!=plan.pack_id
                or child_plan.stage_index!=plan.stage_index or child_plan.battle_deck!=monster.battle_deck
                or child_plan.group_id!=monster.group_id):return False
        if path!=root and field_terminal_proof(path)['battle_result']!=1:return False
    # The managed history bounds this local continuation: after the job that
    # accepted the last original Start, only recorded read-only checks exist.
    history_path=Path(__file__).resolve().parents[1]/'local-validation/webui-history.private.json'
    history=json.loads(history_path.read_text('utf8'))
    ledger=json.loads((root/'ledger.private.json').read_text('utf8'))
    last=ledger[-1];seq=(last.get('transport')or{}).get('request_seq')
    owners=[i for i,j in enumerate(history)if any(r.get('path')=='/BattleStart'and r.get('request_seq')==seq
        and str(r.get('prefix','')).endswith(root.name+'/'+last['prefix'])for r in j.get('requests',[]))]
    if len(owners)!=1 or last.get('path')!='/BattleStart':return False
    allowed={'BattleVerifyState','PackInfo','PackInGameInfo','EvilCastleInfo','CharInfo',
        'CostumeInfo','EquipInfo','CharAwakeInfo','DeckInfo','DeckCostumeSettingInfo'}
    for job in history[owners[0]+1:]:
        if job.get('mutation_requests_sent')!=0:return False
        if any(r.get('path','').lstrip('/')not in allowed for r in job.get('requests',[])):return False
    messages={}
    for name in('CharInfo','CostumeInfo','EquipInfo','CharAwakeInfo'):
        original=decode(data['party']['raw_messages'][name],getattr(pb,name+'Response'))
        messages[name]=service.read(name)
        if messages[name]!=original:return False
    teams=[decode(v,pb.MonsterHuntDeckDBInfo)for v in data['runtime']['teams']]
    if len(teams)!=1 or teams[0].team!=1:return False
    deck=service.read('DeckInfo')
    if [r for r in deck.deck_info if r.position>=0]!=list(teams[0].deck_info):return False
    queue_files=list(root.glob('*-DeckCostumeSettingInfo.response.private.pb'))
    if len(queue_files)!=1 or service.read('DeckCostumeSettingInfo')!=pb.DeckCostumeSettingInfoResponse.FromString(queue_files[0].read_bytes()):return False
    return True


def resume_field(service,directory):
    context=dict(getattr(service.api.client,'state_context',{})or{})
    root,saved,plan,data,claims=_field_session(directory,context)
    typ=pb.EvilCastleRogueLikeInfoResponse if plan.mode in(21,27)else pb.TodayQuestInfoResponse if plan.mode in EXPLORATION_MODES else pb.EvilCastleInfoResponse if plan.mode==7 else pb.EvilCastleTowerInfoResponse
    before=decode(saved['before'],typ)
    if plan.mode in(21,27):
        from battle_engine.roguelike import NativeRogueDriver
        driver=NativeRogueDriver(plan,data,service.api.client.directory)
    else:driver=NativeFieldDriver(plan,data,service.api.client.directory)
    from battle_engine.permanent import SOURCE_TERMINAL_MODES,source_boundary_matches
    if plan.mode in SOURCE_TERMINAL_MODES:
        # Original input, claims, accepted Start and even the old unverified
        # derived boundary remain intact. Recompute from the actual Enter in
        # this recovery's native directory; link only a verified terminal.
        driver.boundary_directory=Path(service.api.client.directory)
        driver.source_original_directory=root
        if plan.mode in EXPLORATION_MODES:driver.source_selection_directory=root
    else:driver.boundary_directory=root
    def guard():
        state=service.read('BattleVerifyState')
        if 'end'in claims and arena_idle(state):return True
        turns=[p for p in claims if p.startswith('turn-')]
        if not turns:return arena_idle(state)
        boundary=json.loads((driver.boundary_directory/'native-boundary.private.json').read_text('utf8'))
        phase=max(turns,key=lambda p:int(p[5:]))
        request=pb.BattleStartRequest.FromString((root/('combat-request-'+phase+'.private.pb')).read_bytes())
        response=pb.BattleStartResponse.FromString((root/('combat-received-'+phase+'.private.pb')).read_bytes())
        if boundary.get('request_sha256')!=fingerprint(request)or boundary.get('response_sha256')!=fingerprint(response):return False
        if plan.mode in SOURCE_TERMINAL_MODES and arena_idle(state):
            # An ongoing source round has no server HP verifier. Require
            # byte-identical replay, its mode-specific original-session proof
            # and unchanged progress. This proves continuation, never a clear.
            if not source_boundary_matches(boundary,pb.BattleEnterResponse.FromString((root/'combat-received-enter.private.pb').read_bytes()),plan):return False
            if plan.mode==7:
                # 19125/6F8 continue the original accepted local round.
                # Neither PackInfo nor PackInGameInfo belongs between those
                # turns; selecting a pack can rebuild server context.
                if not _castle_original_resume(service,root,saved,plan,data):return False
            else:
                packs=service.read('PackInfo');owned=[r for r in packs.pack_info if r.id==plan.pack_id]
                if len(owned)!=1 or owned[0].is_retry:return False
                if not service.read('PackInGameInfo',pack_id=plan.pack_id).has_active_battle:return False
            if plan.mode in EXPLORATION_MODES:
                from assistant_exploration import _board_before
                unchanged=_board_before(before,service.read('TodayQuestInfo'))
            elif plan.mode==7:unchanged=_castle_progress_unchanged(before,service.read('EvilCastleInfo',pack_id=plan.pack_id))
            elif plan.mode in(21,27):unchanged=service.read('EvilCastleRogueLikeInfo')==before
            else:unchanged=service.read('EvilCastleTowerInfo')==before
            if not unchanged:return False
            return arena_idle(service.read('BattleVerifyState'))
        return state_matches_snapshot(state,boundary.get('snapshot'))
    flow=EventCombatFlow(service.api,plan,driver,stopped=service.stopped,before_mutation=service.begin,
        restore_directory=root,restore_guard=guard)
    characters=decode(data['party']['raw_messages']['CharInfo'],pb.CharInfoResponse)if plan.mode==7 else None
    result=flow.run(lambda ended:_field_postcheck(service,plan,before,ended,characters=characters))
    result.update(field_plan=plan.__dict__,resumed=True,original_evidence=str(root))
    result['terminal']=driver.action.get('state',{})
    result['defeated_chars']=[u['char']for u in result['terminal'].get('teams',{}).get('red',{}).get('units',[])if u.get('hp',1)<=0]
    if plan.mode in EXPLORATION_MODES:
        from battle_engine.permanent import confirmed_deaths
        result['defeated_chars']=confirmed_deaths(driver.action.get('death_events'))
    return service.verified('field_battle',service.export(result),list(result['postcheck']['checks']))


def _load(service,case):
    root=Path(case.get('permanent_evidence',case.get('evidence','')))
    saved=json.loads((root/'permanent-context.private.json').read_text('utf8'))
    current=getattr(service.api.client,'state_context',{})if service is not None else{k:case.get(k)for k in('account','data_version')}
    if any(not current.get(k)or saved.get('context',{}).get(k)!=current[k]or case.get(k)!=current[k]for k in ('account','data_version')):
        raise ValueError('常驻原操作账号或数据版本未匹配。')
    if saved.get('operation')!=case.get('name')or saved.get('data',{}).get('parameters')!=case.get('parameters'):
        raise ValueError('常驻原操作参数或类型不一致。')
    actions=[]
    for path in sorted(root.glob('permanent-*-claim.private.json')):
        matched=re.fullmatch(r'permanent-([0-9]{3})-([A-Za-z0-9]+)-claim.private.json',path.name)
        if not matched:raise ValueError('原发送记录名称不正确。')
        if int(matched[1])!=len(actions)+1:raise ValueError('常驻原操作的发送步骤编号不连续，不能重发。')
        claim=json.loads(path.read_text('utf8'));route=matched[2]
        if claim.get('operation')!=saved['operation']or claim.get('context')!=saved['context']or claim.get('route')!=route:
            raise ValueError('原发送记录上下文不一致。')
        stem=path.name[:-len('-claim.private.json')]
        raw=(root/(stem+'-request.private.pb')).read_bytes()
        request=getattr(pb,route+'Request').FromString(raw)
        if signature(request)!=claim.get('request_sha256'):raise ValueError('原请求指纹不一致。')
        result=root/(stem+'-response.private.pb')
        response=getattr(pb,route+'Response').FromString(result.read_bytes())if result.is_file()else None
        actions.append(dict(route=route,request=request,response=response))
    return root,saved,actions


def _observed(root,label,cls):
    return cls.FromString((root/('permanent-observed-'+label+'.private.pb')).read_bytes())


def _colosseum_prestart(service,before,cost):
    """Matching itself must not have started/spent a different battle."""
    current=service.read('ColosseumUserInfo')
    remaining=service.read('ChargeCostInfo',element_type=[COLOSSEUM_FREE])
    if (signature(current)!=signature(before)or
            paid_balance(remaining,COLOSSEUM_FREE)!=paid_balance(cost,COLOSSEUM_FREE)or
            not arena_idle(service.read('BattleVerifyState'))):
        raise ValueError('黄金竞技场原匹配后的赛季、VP、胜负、免费券或空闲状态已变化，不能继续发送原开始。')


def reconcile_permanent(service,case):
    from assistant_roguelike_cancellation import roguelike_cancel_claimed,cancel_pending_roguelike_battle
    if roguelike_cancel_claimed(case):return cancel_pending_roguelike_battle(service,case,allow_send=False)
    from assistant_castle_cancellation import castle_cancel_candidate,recover_castle_boss_rejection
    if castle_cancel_candidate(case):return recover_castle_boss_rejection(service,case)
    if _tower_start_rejected(case):
        from assistant_field_rejection import recover_tower_start_rejection
        return recover_tower_start_rejection(service,case)
    if case.get('name')in('castle_battle','tower_battle','roguelike_battle'):
        if case.get('name')=='castle_battle':
            parent,saved,actions=_load(service,case)
            from assistant_castle_ping_rejection import castle_parent_actions
            castle_parent_actions(case,parent,saved,actions)
            if not any(parent.glob('event-battle-*/permanent-field-context.private.json')):return dict(resolved=False,**permanent_recovery_status(case))
        canonical=permanent_recovery_case(case)
        root,saved,plan,data,claims=_field_session(canonical['evidence'],dict(getattr(service.api.client,'state_context',{})or{}))
        if not {'end','exit'}<=set(claims):return dict(resolved=False,**permanent_recovery_status(case))
        proof=field_terminal_proof(root)
        castle_pending=False
        if case['name']=='castle_battle':
            parent,_,_=_load(service,canonical)
            expected=list(service.tables.get('EvilCastleTable',plan.stage_index).monsterId)
            castle_pending=proof['battle_result']==1 and len(list(parent.glob('event-battle-*')))<len(expected)+1
        typ=pb.EvilCastleRogueLikeInfoResponse if plan.mode in(21,27)else pb.EvilCastleInfoResponse if plan.mode==7 else pb.EvilCastleTowerInfoResponse
        characters=decode(data['party']['raw_messages']['CharInfo'],pb.CharInfoResponse)if plan.mode==7 else None
        result=_field_postcheck(service,plan,decode(saved['before'],typ),proof['end_response'],characters=characters)
        if not result['verified']:raise ValueError('常驻原战斗后查尚未一致。')
        if castle_pending:return dict(resolved=False,checks=result['checks'],mutation_requests_sent=0,**permanent_recovery_status(case))
        return dict(resolved=True,checks=result['checks'],mutation_requests_sent=0)
    root,saved,actions=_load(service,case)
    if not actions:return dict(resolved=True,not_started=True,incomplete=True,mutation_requests_sent=0)
    name=saved['operation'];last=actions[-1]
    if (name=='totalwar_battle' and len(actions)==1 and last['route']=='BattleEnter'
            and last['response'] is None):
        from assistant_totalwar_rejection import reconcile_totalwar_entry_rejection
        return reconcile_totalwar_entry_rejection(service,root,saved,actions)
    if (name=='totalwar_battle' and len(actions)==2 and last['route']=='TotalWarBattleStart'
            and last['response'] is None):
        from assistant_totalwar_rejection import reconcile_totalwar_start_rejection
        return reconcile_totalwar_start_rejection(service,root,saved,actions)
    # A response is authoritative for a completed send. An absent response is
    # never converted into permission to resend that mutation.
    if any(a['response']is None for a in actions):
        raise ValueError('原常驻操作有未收到回执的发送步骤；不会重发，请继续原局核对。')
    result=last['response'];request=last['request']
    if name=='colosseum_battle':
        ends=[a for a in actions if a['route']=='ColosseumBattleEnd']
        starts=[a for a in actions if a['route']=='ColosseumBattleStart']
        if not ends or len(ends)!=len(starts)or last['route']!='BattleExit':
            if last['route']=='ColosseumBattleMatching':
                from assistant_permanent_combat import _colosseum_match_target
                index=len(starts)
                before=_observed(root,f'colosseum-{index}-before',pb.ColosseumUserInfoResponse)
                cost=_observed(root,f'colosseum-{index}-costs',pb.ChargeCostInfoResponse)
                _colosseum_match_target(service.tables,before.season,last['response'])
                _colosseum_prestart(service,before,cost)
            return dict(resolved=False,**permanent_recovery_status(case))
        index=len(starts)-1
        before=_observed(root,'colosseum-'+str(index)+'-before',pb.ColosseumUserInfoResponse)
        cost=_observed(root,'colosseum-'+str(index)+'-costs',pb.ChargeCostInfoResponse)
        after=service.read('ColosseumUserInfo')
        remaining=paid_balance(service.read('ChargeCostInfo',element_type=[COLOSSEUM_FREE]),COLOSSEUM_FREE)
        floor=next(iter(service.tables.rows('ColosseumDefaultTable').values())).VP_Min
        checks=colosseum_postcheck(before,after,ends[-1]['response'],paid_balance(cost,COLOSSEUM_FREE),remaining,floor)['checks']
        checks['idle']=arena_idle(service.read('BattleVerifyState'))
        if len(starts)<saved['data']['parameters']['count']and remaining>0:return dict(resolved=False,**permanent_recovery_status(case))
    elif name=='totalwar_battle':
        ends=[a for a in actions if a['route']=='TotalWarBattleEnd']
        if len(ends)!=1 or last['route']!='BattleExit':return dict(resolved=False,**permanent_recovery_status(case))
        from assistant_permanent_combat import totalwar_postcheck
        result=totalwar_postcheck(service,_observed(root,'totalwar-before',pb.TotalWarInfoResponse),ends[0]['response'])
        checks=result['checks']
    elif name in ('totalwar_team','totalwar_equipment','colosseum_team','colosseum_bless','roguelike_team'):
        expected_route={'totalwar_team':'TotalWarDeckSave','totalwar_equipment':'TotalWarEquipSave',
            'colosseum_team':'ColosseumDeckSave','colosseum_bless':'ColosseumBlessSave',
            'roguelike_team':'EvilCastleRogueLikeDeckSave'}[name]
        if len(actions)!=1 or last['route']!=expected_route:
            raise ValueError('原配置操作不属于对应的单次保存步骤。')
        route='TotalWarDeckInfo'if name.startswith('totalwar_')else 'ColosseumBlessInfo'if name=='colosseum_bless'else 'EvilCastleRogueLikeInfo'if name=='roguelike_team'else 'ColosseumDeckInfo'
        after=service.read(route)
        if name=='totalwar_equipment':
            expected={r.char_inven_index:signature(r.equip_info)for r in request.total_war_item_info}
            observed={r.char_inven_index:signature(r.equip_info)for r in after.contents_item_info}
            checks=dict(equipment=all(observed.get(k)==v for k,v in expected.items()))
        elif name=='colosseum_bless':
            groups={r.deck_type:list(r.id)for r in request.bless_info}
            checks=dict(attack=list(after.attack_id)==groups[0],defense=list(after.defense_id)==groups[1])
        else:
            from permanent_combat_rules import roguelike_deck_equal
            checks=dict(deck=roguelike_deck_equal(request.deck_info,after.deck_info)if name=='roguelike_team'
                else list(after.deck_info)==list(request.deck_info))
            if name=='totalwar_team':
                checks['equipment']=totalwar_contents_equal(request.contents_item_info,after.contents_item_info)
            elif name=='colosseum_team' and request.contents_item_info:
                # 6D51 only sends DeckInfo/BattlePower. Historical WebUI
                # requests incorrectly promised legacy ContentsItemInfo too.
                # Resolve the acknowledged deck atom without inventing that
                # the ignored equipment/connection goal was accomplished.
                # A missing receipt or a different deck still fails closed.
                if not checks['deck']:raise ValueError('黄金竞技场原战队保存尚未与服务器一致。')
                expected={r.char_inven_index:r for r in request.contents_item_info}
                observed={r.char_inven_index:r for r in after.deck_item_info}
                incomplete=[]
                if any(k not in observed or list(r.equip_info)!=list(observed[k].equip_info)for k,r in expected.items()):
                    incomplete.append('independent_equipment')
                if any(k not in observed or r.connect_potential_costume!=observed[k].connect_potential_costume for k,r in expected.items()):
                    incomplete.append('connect_potential')
                if incomplete:
                    return dict(resolved=True,partial=True,goals_incomplete=incomplete,checks=checks,
                        completed_goals=['deck'],mutation_requests_sent=0,operation=name,original_evidence=str(root),
                        validation='原战队保存已有单发成功回执且当前战队完全一致；原请求附带的独立装备／连接潜能目标未生效，保留为未完成目标。当前客户端战队接口不保存这些字段；本次核对没有重发保存。')
    elif name.startswith('roguelike_'):
        from assistant_permanent_combat import roguelike_receipt_checks,roguelike_source_default_deck
        routes={'roguelike_enter':'Enter','roguelike_room':'RoomEnter','roguelike_select':'SelectReward',
            'roguelike_event':'EventSelect','roguelike_choice':'EventChoice','roguelike_shop':'ShopBuy',
            'roguelike_exit_shop':'ShopExit','roguelike_reroll':'RewardReRoll','roguelike_quick':'QuickBattle',
            'roguelike_reward':'SeasonReward'}
        selected=actions[0]if actions else None
        final_deck=None
        if name=='roguelike_select'and selected and selected['route']=='EvilCastleRogueLikeSelectReward':
            before=_observed(root,'roguelike-before',pb.EvilCastleRogueLikeInfoResponse)
            final_deck=roguelike_source_default_deck(getattr(service,'tables',None),before,selected['response'])
        expected_routes=['EvilCastleRogueLike'+routes[name]]if name in routes else[]
        if final_deck is not None and len(actions)==2:expected_routes.append('EvilCastleRogueLikeDeckSave')
        if name not in routes or [a['route']for a in actions]!=expected_routes:
            raise ValueError('救赎之塔原操作不是对应的唯一单次动作。')
        result=selected['response'];request=selected['request']
        expected=getattr(pb,selected['route']+'Request')(**saved['data']['parameters'])
        comparable=clone(request);comparable.ClearField('seq')
        if signature(comparable)!=signature(expected):raise ValueError('救赎之塔原请求与保存的选择参数不一致。')
        before=_observed(root,'roguelike-before',pb.EvilCastleRogueLikeInfoResponse)
        after=service.read('EvilCastleRogueLikeInfo')
        if name=='roguelike_select'and final_deck is not None and len(actions)==1:
            from assistant_roguelike_loss import lost_initial_selection_candidate,reconcile_lost_initial_selection
            if lost_initial_selection_candidate(root,before,result,after):
                return reconcile_lost_initial_selection(service,case,root,saved,actions,after)
            raise ValueError('原最终选择尚未保存原客户端默认战队；本次核对不会补发选择或建队。')
        checks=roguelike_receipt_checks(before,result,after)
        if final_deck is not None:
            from permanent_combat_rules import roguelike_deck_equal
            sent=clone(last['request']);sent.ClearField('seq')
            checks.update(source_default_deck_request=sent==pb.EvilCastleRogueLikeDeckSaveRequest(deck_info=final_deck),
                source_default_deck_receipt=roguelike_deck_equal(final_deck,last['response'].deck_info),
                source_default_deck=roguelike_deck_equal(final_deck,after.deck_info))
        checks['receipt_present']=bool(result.ListFields())
        if name=='roguelike_select':
            checks['original_choice']=(before.state_info.state in(1,2,8) and request.type==before.choice_info.type
                and (not before.choice_info.id or request.id in before.choice_info.id))
            checks['state_progressed']=signature(before)!=signature(after)
            if request.type==1:
                checks['selected_costume']=result.HasField('costume_info') and result.costume_info.id==request.id
            elif request.type==2:
                checks['selected_relic']=result.HasField('relic_info') and result.relic_info.id==request.id
        if name=='roguelike_reward':checks['reward_cleared']=not after.season_reward
    elif name=='colosseum_reward':
        checks=dict(reward_cleared=not service.read('ColosseumUserInfo').is_season_reward)
    elif name=='castle_reward':
        after=service.read('EvilCastleInfo',pack_id=request.pack_id)
        checks=dict(rewarded=any(r.stage_index==request.stage_index and r.is_rewarded for r in after.evil_castle_info))
    else:raise ValueError('该常驻挑战需继续原战斗回合核对。')
    if not checks or not all(checks.values()):raise ValueError('原常驻动作后查尚未一致：'+','.join(k for k,v in checks.items()if not v))
    if name=='roguelike_select':
        return service.verified(name,service.export(dict(resolved=True,checks=checks,mutation_requests_sent=0,
            operation=name,original_evidence=str(root),receipt_binding=dict(route=selected['route'],
                request_sha256=signature(request),response_sha256=signature(result),
                before_sha256=signature(before),after_sha256=signature(after)),
            validation='已按原 typed 请求、单发回执和当前服务器状态核对，未重发任何变更。')),list(checks))
    return dict(resolved=True,checks=checks,mutation_requests_sent=0,
        validation='已按原 typed 请求、单发回执和当前服务器状态核对，未重发任何变更。')


def resume_permanent(service,case):
    """Continue only acknowledged original stages, including the entire floor."""
    if _tower_start_rejected(case):
        from assistant_field_rejection import recover_tower_start_rejection
        return recover_tower_start_rejection(service,case,cancel=True)
    name=case.get('name')
    if name=='colosseum_battle':return _resume_colosseum(service,case)
    if name=='totalwar_battle':return _resume_totalwar(service,case)
    no_child=False
    if name=='castle_battle':
        parent,saved,actions=_load(service,case)
        from assistant_castle_ping_rejection import castle_parent_actions
        castle_parent_actions(case,parent,saved,actions)
        no_child=not any(parent.glob('event-battle-*/permanent-field-context.private.json'))
    canonical=case if no_child else permanent_recovery_case(case)
    if not no_child:
        root,saved,plan,data,claims=_field_session(canonical['evidence'],dict(getattr(service.api.client,'state_context',{})or{}))
        if not {'end','exit'}<=set(claims):resume_field(service,root)
        proof=field_terminal_proof(root)
    if name!='castle_battle':
        typ=pb.EvilCastleRogueLikeInfoResponse if plan.mode in(21,27)else pb.EvilCastleTowerInfoResponse
        result=_field_postcheck(service,plan,decode(saved['before'],typ),proof['end_response'])
        if not result['verified']:raise ValueError('常驻原战斗后查尚未一致。')
        return service.verified(name,service.export(dict(result,resumed=True,original_evidence=str(root))),list(result['checks']))
    from assistant_permanent_combat import ModeLedger,continue_castle,castle_battle_postcheck
    parent,context,actions=_load(service,canonical)
    from assistant_castle_ping_rejection import castle_parent_actions
    rejections=castle_parent_actions(canonical,parent,context,actions)
    enters=[a for a in actions if a['route']=='EvilCastleEnter']
    params=context['data']['parameters'];pack=service.tables.get('PackTable',params['pack_id']);row=service.tables.get('EvilCastleTable',params['stage_index'])
    before=_observed(parent,'castle-before',pb.EvilCastleInfoResponse)
    children=sorted(parent.glob('event-battle-[0-9][0-9][0-9][0-9]'))
    completed=[field_terminal_proof(path)for path in children]
    expected=list(row.monsterId)+[row.bossId]
    if len(completed)>len(expected)or any(p['field_plan'].get('mode')!=7
        or p['field_plan'].get('monster_id')!=expected[i]
        or p['field_plan'].get('pack_id')!=pack.id
        or p['field_plan'].get('stage_index')!=row.id
        or i<len(completed)-1 and p['battle_result']!=1 for i,p in enumerate(completed)):
        raise ValueError('傲慢之塔原子战斗并非本层连续的真实遭遇，未继续计分或战斗。')
    if completed:
        # A settled legacy 078C End is immutable. Its original terminal and
        # accepted End/Exit prove that encounter; never replay it through the
        # repaired ACA builder. Check max-HP ownership afresh before a later
        # encounter can be sent. A rejected legacy Ping is never retried.
        characters=decode(data['party']['raw_messages']['CharInfo'],pb.CharInfoResponse)
        checked=castle_battle_postcheck(service,plan,before,completed[-1]['end_response'],characters=characters)
        if not checked['verified']:raise ValueError('傲慢之塔已结算原遭遇的赛季、角色或楼层后查尚未一致。')
    ledger=ModeLedger(service,name,directory=parent,resume=True)
    pings=[a for a in actions if a['route']=='EvilCastlePing']
    required=min(sum(p['battle_result']==1 for p in completed),len(row.monsterId))
    if len(pings)>required or any(a['request'].stage_index!=row.id for a in pings):raise ValueError('傲慢之塔计分阶段数量或楼层异常。')
    if rejections:
        from assistant_permanent_combat import _save_once
        target=Path(service.api.client.directory).resolve()
        if target==parent.resolve()or target.is_relative_to(parent.resolve()):
            raise ValueError('旧Ping404恢复必须使用原证据之外的新目录。')
        _save_once(target/'permanent-castle-ping-recovery.private.json',dict(
            schema=1,original_evidence=str(parent.resolve()),context=context['context'],
            status='legacy_route_explicitly_rejected',typed_response_fabricated=False,
            ping_retried=False,rejections=rejections,fresh_checks=checked['checks']))
    result=continue_castle(service,ledger,pack,row,before,enters[0]['response'],completed=completed)
    if isinstance(result,dict):
        result.update(resumed=True,original_evidence=str(parent))
        if rejections:result['legacy_ping_rejections']=rejections
    return result


def _resume_colosseum(service,case):
    from assistant_permanent_combat import (ModeLedger,_owned_pair,_stopped,_check,run_colosseum,
        _colosseum_match_target,_colosseum_started_opponent)
    from permanent_combat_rules import verified_colosseum
    import time
    root,saved,actions=_load(service,case)
    if any(a['response']is None for a in actions):raise ValueError('黄金竞技场原步骤缺少回执，不能重发。')
    expected=['ColosseumBattleMatching','ColosseumBattleStart','ColosseumBattleEnd','BattleExit']
    if any(a['route']!=expected[i%4]for i,a in enumerate(actions)):raise ValueError('黄金竞技场原阶段不连续。')
    if not actions:raise ValueError('尚无待继续的黄金竞技场原匹配。')
    count=(len(actions)+3)//4;chunk=actions[(count-1)*4:];index=count-1
    value=saved['data']['parameters']
    if count>value['count']:raise ValueError('黄金竞技场原局数量超出请求。')
    ledger=ModeLedger(service,'colosseum_battle',directory=root,resume=True)
    before=_observed(root,f'colosseum-{index}-before',pb.ColosseumUserInfoResponse)
    deck=_observed(root,f'colosseum-{index}-deck',pb.ColosseumDeckInfoResponse)
    chars=_observed(root,f'colosseum-{index}-characters',pb.CharInfoResponse)
    costumes=_observed(root,f'colosseum-{index}-costumes',pb.CostumeInfoResponse)
    cost=_observed(root,f'colosseum-{index}-costs',pb.ChargeCostInfoResponse)
    blue=_owned_pair(service.tables,deck.deck_info,chars.char_info,costumes.costume_info)
    owner,selected=_colosseum_match_target(service.tables,before.season,chunk[0]['response'])
    if len(chunk)<2:
        _colosseum_prestart(service,before,cost)
        started=ledger.send('ColosseumBattleStart',enemy_owner_index=owner)
    else:
        if chunk[1]['request'].enemy_owner_index!=owner:raise ValueError('原匹配类型、候选和开始对手不一致。')
        started=chunk[1]['response']
    red=_colosseum_started_opponent(started,owner,selected)
    if len(chunk)<3:
        for _ in range(120):
            state=service.read('BattleVerifyState')
            if verified_colosseum(state,blue,red):break
            if _stopped(service):raise ValueError('已在原黄金竞技场核算边界停止。')
            time.sleep(.25)
        else:raise ValueError('原黄金竞技场核算尚未完整匹配。')
        path=root/f'permanent-observed-colosseum-{index}-verified.private.pb'
        if path.exists():
            if path.read_bytes()!=state.SerializeToString(deterministic=True):raise ValueError('原黄金竞技场核算证据已变化。')
        else:ledger.observe(f'colosseum-{index}-verified',state)
        if signature(service.read('BattleVerifyState'))!=signature(state):raise ValueError('原黄金竞技场终局已变化。')
        ended=ledger.send('ColosseumBattleEnd',battle_result=state.team_type)
    else:
        state=_observed(root,f'colosseum-{index}-verified',pb.BattleVerifyStateResponse)
        if not verified_colosseum(state,blue,red):raise ValueError('原黄金竞技场终局身份不一致。')
        ended=chunk[2]['response']
    if ended.battle_result!=state.team_type:raise ValueError('原黄金竞技场结算胜负不一致。')
    if len(chunk)<4:ledger.send('BattleExit')
    after=service.read('ColosseumUserInfo');remaining=paid_balance(service.read('ChargeCostInfo',element_type=[COLOSSEUM_FREE]),COLOSSEUM_FREE)
    floor=next(iter(service.tables.rows('ColosseumDefaultTable').values())).VP_Min
    checks=colosseum_postcheck(before,after,ended,paid_balance(cost,COLOSSEUM_FREE),remaining,floor)['checks']
    checks['idle']=arena_idle(service.read('BattleVerifyState'));_check(checks,'Resumed golden arena original match')
    result=run_colosseum(service,value,ledger=ledger,start_attempt=count)if count<value['count']else{}
    return service.verified('colosseum_battle',service.export(dict(result,resumed=True,original_evidence=str(root),recovered_match=index+1)),list(checks))


def _resume_totalwar(service,case):
    from assistant_permanent_combat import ModeLedger,totalwar_postcheck,_stopped
    from battle_engine.totalwar import NativeTotalWarDriver,verified_terminal,MODE,DECK
    import time
    root,saved,actions=_load(service,case)
    if (not actions or any(a['route']not in ('TotalWarDeckSave','AllCharRefresh','TotalWarBattleStart','TotalWarBattleEnd','BattleExit')
                           or a['response']is None for a in actions)):
        raise ValueError('末日之书原阶段不合法或缺少回执，不能重发。')
    context,data,expected=_totalwar_context(root,saved)
    if not actions or len(actions)>len(expected) or any(a['route']!=expected[i]or a['response']is None for i,a in enumerate(actions)):
        raise ValueError('末日之书原阶段不连续或有缺失回执，不能重发。')
    if context.get('deck_sync_required'):
        plan=json.loads((root/'permanent-totalwar-deck-plan.private.json').read_text('utf8'))
        if actions[0]['request']!=decode(plan['request'],pb.TotalWarDeckSaveRequest):
            raise ValueError('末日之书原自动补齐Save请求与完整原生计划不一致。')
        actions=actions[1:]
    ledger=ModeLedger(service,'totalwar_battle',directory=root,resume=True)
    before=_observed(root,'totalwar-before',pb.TotalWarInfoResponse)
    driver=NativeTotalWarDriver(data,service.api.client.directory)
    try:
        driver.preflight()
        if actions:collection=actions[0]['response']
        else:
            _totalwar_prestart(service,root,data,before)
            if _stopped(service):raise ValueError('已在原末日之书首次收藏刷新前停止。')
            collection=ledger.send('AllCharRefresh')
        driver.begin(collection);start=driver.start_request()
        if len(actions)>1:
            if signature(start)!=signature(actions[1]['request']):raise ValueError('末日之书原开始请求重算不一致，未重发。')
            started=actions[1]['response']
        else:
            _totalwar_prestart(service,root,data,before)
            if _stopped(service):raise ValueError('已在原末日之书真实Start前停止。')
            started=ledger.send('TotalWarBattleStart',**{f.name:v for f,v in start.ListFields()if f.name!='seq'})
        driver.accept_start(started)
        if len(actions)>2:state=_observed(root,'totalwar-verified',pb.BattleVerifyStateResponse)
        else:
            for _ in range(240):
                state=service.read('BattleVerifyState')
                if verified_terminal(start,state):break
                if _stopped(service):raise ValueError('已在原末日之书核算边界停止。')
                time.sleep(.25)
            else:raise ValueError('原末日之书服务器核算尚未完整。')
            path=root/'permanent-observed-totalwar-verified.private.pb'
            if path.exists():
                if path.read_bytes()!=state.SerializeToString(deterministic=True):raise ValueError('末日之书原终局证据已变化。')
            else:ledger.observe('totalwar-verified',state)
            if signature(service.read('BattleVerifyState'))!=signature(state):raise ValueError('末日之书终局在结算前发生变化。')
        end=driver.settlement(state)
        if len(actions)>2:
            if signature(end)!=signature(actions[2]['request']):raise ValueError('末日之书原结束请求重算不一致。')
            ended=actions[2]['response']
        else:ended=ledger.send('TotalWarBattleEnd',**{f.name:v for f,v in end.ListFields()if f.name!='seq'})
        if len(actions)<4:ledger.send('BattleExit')
        result=totalwar_postcheck(service,before,ended);result.update(resumed=True,original_evidence=str(root),official_verified_skip=True)
        return service.verified('totalwar_battle',service.export(result),list(result['checks']))
    finally:driver.close()


def _totalwar_context(root,saved):
    """Bind optional original-client roster Save, never a generic retry path."""
    from battle_engine.totalwar import validate_deck_plan
    from battle_engine.native_pve import encoded
    context=json.loads((root/'permanent-totalwar-context.private.json').read_text('utf8'))
    data=json.loads((root/'native-input.private.json').read_text('utf8'))
    if context.get('context')!=saved['context']or signature(data)!=context.get('native_input_sha256'):
        raise ValueError('末日之书原输入指纹或账号不一致。')
    expected=['AllCharRefresh','TotalWarBattleStart','TotalWarBattleEnd','BattleExit']
    if context.get('entry_kind')=='totalwar_direct_start':return context,data,expected
    if context.get('entry_kind')!='totalwar_synced_direct_start'or type(context.get('deck_sync_required'))is not bool:
        raise ValueError('末日之书不是当前客户端的合法名单同步／直接Start链。')
    plan=json.loads((root/'permanent-totalwar-deck-plan.private.json').read_text('utf8'))
    source=json.loads((root/'totalwar-deck-preflight'/'native-input.private.json').read_text('utf8'))
    captured=json.loads((root/'totalwar-deck-preflight'/'deck-plan.private.json').read_text('utf8'))
    verified=validate_deck_plan(source,captured)
    if (signature(plan)!=context.get('deck_plan_sha256')or signature(source)!=plan.get('source_input_sha256')
            or plan.get('source')!=captured.get('source')or plan.get('needed')!=verified['needed']
            or plan.get('needed')!=context['deck_sync_required']or plan.get('added_costumes')!=verified['added_costumes']
            or decode(plan['desired'],pb.TotalWarDeckInfoResponse)!=verified['desired']
            or plan.get('request')!=(encoded(verified['request'])if verified['request']is not None else None)):
        raise ValueError('末日之书原始名单同步计划、typed请求或指纹不一致。')
    source['runtime']['totalwar_deck']=encoded(verified['desired'])
    if source!=data:raise ValueError('末日之书原名单同步改变了出战以外的当前输入。')
    if context['deck_sync_required']:expected.insert(0,'TotalWarDeckSave')
    return context,data,expected


def _totalwar_prestart(service,root,data,before):
    """A refreshed collection receipt does not authorize a changed later team."""
    from battle_engine.totalwar import PACK
    packs=service.read('PackInfo')
    owned=[r for r in packs.pack_info if r.id==PACK]
    if len(owned)!=1 or owned[0].is_retry or service.read('PackInGameInfo',pack_id=PACK).has_active_battle:
        raise ValueError('原末日之书开始前的真实卡带资格或空闲状态已变化。')
    current=service.read('TotalWarInfo');stable=clone(before);current=clone(current)
    for field in ('top_percent','top_ranker_score'):stable.ClearField(field);current.ClearField(field)
    if stable!=current or not totalwar_deck_equal(decode(data['runtime']['totalwar_deck'],pb.TotalWarDeckInfoResponse),service.read('TotalWarDeckInfo')):
        raise ValueError('原末日之书收藏刷新后的个人分数、引擎或独立战队已变化。')
    for name in ('CharInfo','CostumeInfo','EquipInfo','CharAwakeInfo'):
        if service.read(name)!=decode(data['party']['raw_messages'][name],getattr(pb,name+'Response')):
            raise ValueError('原末日之书收藏刷新后的完整角色／服装／装备／觉醒已变化。')
    now=service.read('ServerNowTime').server_time;schedules=service.read('EventScheduleInfo')
    world=next((r for r in schedules.event_schedule_info if r.event_type==pb.EVENT_WORLD_BUFF
        and r.event_sub_id==PACK and r.is_active and r.start_date<=now<r.end_date),None)
    previous=data['runtime'].get('world_buff')
    if (world is None)!=(previous is None) or world is not None and world!=decode(previous,pb.EventScheduleDBInfo):
        raise ValueError('原末日之书当前卡带的世界加成已变化。')
    if not arena_idle(service.read('BattleVerifyState')):raise ValueError('原末日之书开始前服务器不再空闲。')
