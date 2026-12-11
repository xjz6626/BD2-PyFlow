"""Source-bound recovery of the explorer's isolated original field battle."""
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path

import protos_pb2 as pb
from arena_rules import arena_idle
from asset_plan_common import identity,save
from assistant_exploration import (JOURNAL,BATTLE_READS,BATTLE_WRITES,_battle_binding,
    _current,_dec,_pending,_period,_remaining,_manual_binding,OPERATIONS)
from exploration_rules import quest_pack_id


def exploration_battle_case(case):
    from assistant_daily import load_daily_checkpoint
    root=Path(case.get('exploration_root',case.get('evidence',''))).resolve()
    name=case.get('name')
    if name not in('daily_run','daily_resume','daily_explore','exploration_quest','exploration_battle'):
        raise ValueError('不是探索子战斗恢复。')
    journal=json.loads((root/JOURNAL).read_text('utf8'));state=journal.get('battle')
    if journal.get('schema')!=1 or journal.get('operation')not in OPERATIONS or journal.get('current') or not isinstance(state,dict):
        raise ValueError('当前探索没有唯一待核对的子战斗，或应先核对任务单发。')
    if(name in('daily_run','daily_resume','daily_explore')and journal['operation']!='daily_explore'
        or name=='exploration_quest'and journal['operation']!='exploration_quest'):
        raise ValueError('原探索父操作与检查点类型不一致。')
    if name in('daily_run','daily_resume'):
        checkpoint=load_daily_checkpoint(root)
        if Path(checkpoint['_checkpoint_path']).parent.resolve()!=root:raise ValueError('请核对最新的日常探索记录。')
        steps=[s for s in checkpoint['steps']if s.get('status')in('running','uncertain')]
        if(len(steps)!=1 or steps[0]['name']!='daily_explore'
            or steps[0].get('exploration_battle')!=state):raise ValueError('日常探索子战斗与检查点不一致。')
    child=Path(state.get('evidence','')).resolve()
    if child.parent!=root or child.name!='exploration-battle-'+str(state.get('index')).zfill(4):
        raise ValueError('探索原局不在原始步骤的独立子目录。')
    return dict(case,name='exploration_battle',evidence=str(child),exploration_root=str(root),exploration_state=state)


def _rows(directory):
    path=Path(directory)/'ledger.private.json'
    if not path.is_file():return []
    result=json.loads(path.read_text('utf8'))
    if not isinstance(result,list):raise ValueError('探索子战斗账本无效。')
    return result


def _receipts(child,new_directory=None,new_rows=(),*,attempts=()):
    """Every original/new mutation must bind exactly one immutable field claim."""
    from assistant_daily import _protobuf,_certain,_digest
    root=Path(child).resolve();pairs=[];sources=[(root,_rows(root))];seen={root}
    current=Path(new_directory).resolve()if new_directory is not None else None
    for attempt in attempts:
        if Path(attempt.get('battle_evidence','')).resolve()!=root:continue
        directory=Path(attempt.get('evidence','')).resolve()
        if directory==current:continue
        if directory in seen or directory.is_relative_to(root):raise ValueError('原探索战斗恢复尝试目录重复或嵌入原子战斗。')
        seen.add(directory);rows=_rows(directory);start,end=attempt.get('start'),attempt.get('end',len(rows))
        if(type(start)is not int or type(end)is not int or not 0<=start<=end<=len(rows)or
            'end'in attempt and attempt.get('ledger_hash')!=_digest(rows[start:end])):
            raise ValueError('原探索战斗恢复尝试账本已变化。')
        sources.append((directory,rows[start:end]))
    if current is not None:
        if current in seen:raise ValueError('探索战斗恢复不能覆盖原始证据目录。')
        sources.append((current,new_rows))
    for directory,rows in sources:
        for row in rows:
            route=row.get('path','').lstrip('/')
            if route in BATTLE_READS:
                if route=='SupporterBattleInfo':
                    from battle_engine.permanent import FieldPlan,EXPLORATION_MODES
                    saved=json.loads((root/'permanent-field-context.private.json').read_text('utf8'))
                    plan=FieldPlan(**saved['plan'])
                    request=_protobuf(directory,row,request=True);request.ClearField('seq')
                    if plan.mode not in EXPLORATION_MODES or request!=pb.SupporterBattleInfoRequest(battle_mode=plan.mode):
                        raise ValueError('原探索支援角色只读请求与原战斗模式不一致。')
                    if _certain(row):
                        observed=root/'combat-observed-supporter.private.pb'
                        if not observed.is_file()or _protobuf(directory,row)!=pb.SupporterBattleInfoResponse.FromString(observed.read_bytes()):
                            raise ValueError('原探索支援角色回执没有绑定原计算器观察。')
                # A failed read is safe to refresh. Only successful raw reads
                # can satisfy source/terminal proofs; mutation claims below
                # must still have their exact successful typed receipt.
                continue
            if route not in BATTLE_WRITES or not _certain(row):raise ValueError('探索原局包含其他变更或未知战斗回执。')
            request=_protobuf(directory,row,request=True);request.ClearField('seq')
            pairs.append((route,request,_protobuf(directory,row)))
    claims=[]
    for path in root.glob('combat-send-*.private.json'):
        value=json.loads(path.read_text('utf8'));phase=value.get('phase','')
        route='BattleEnter'if phase=='enter'else'BattleStart'if phase.startswith('turn-')else'BattleEnd'if phase=='end'else'BattleExit'if phase=='exit'else None
        if route is None:raise ValueError('探索原局的战斗阶段无效。')
        request=getattr(pb,route+'Request').FromString((root/('combat-request-'+phase+'.private.pb')).read_bytes())
        received=root/('combat-received-'+phase+'.private.pb')
        if not received.is_file():raise ValueError('探索原局有已发送但没有回执的阶段，不能重复发送。')
        response=getattr(pb,route+'Response').FromString(received.read_bytes())
        order=(0,0)if phase=='enter'else(1,int(phase[5:]))if phase.startswith('turn-')and phase[5:].isdigit()else(2,0)if phase=='end'else(3,0)
        claims.append((order,(route,request,response)))
    if len(claims)!=len(pairs):raise ValueError('探索原局的发送声明与真实网络账本数量不一致。')
    if pairs!=[value for _,value in sorted(claims,key=lambda c:c[0])]:
        raise ValueError('探索原局阶段没有同序的 typed 请求及成功回执。')
    return len(claims)


def _bound(service,case):
    canonical=exploration_battle_case(case);root=Path(canonical['exploration_root'])
    journal=json.loads((root/JOURNAL).read_text('utf8'));identity(service,journal,canonical)
    _manual_binding(service,journal,dict(canonical,evidence=str(root)),_rows(root))
    state=canonical['exploration_state'];_battle_binding(service,state,terminal=False)
    return canonical,journal,state


def _current_result(service,journal,state,*,mode,mutations):
    child=Path(state['evidence']);rows=_rows(child)
    writes=[r for r in rows if r.get('path','').lstrip('/')not in BATTLE_READS]
    not_started=not writes and not list(child.glob('combat-send-*.private.json'))
    proof=None if not_started else _battle_binding(service,state)
    battle=service.read('BattleVerifyState')
    if not arena_idle(battle):raise ValueError('原探索战斗尚未结束并退出，请继续原局。')
    current=service.read('TodayQuestInfo');missions=service.read('MissionInfo')
    before=_dec(state['before_quests'],'TodayQuestInfoResponse');original=_dec(state['quest'],'QuestDBInfo')
    row=service.tables.rows('TodayQuestTable').get(original.id)
    original_pack=quest_pack_id(original,row)
    quest=_current(current,original.id)
    if(_period(missions)!=journal['period']or not 0<current.today_end_time<=before.today_end_time
        or quest is not None and(quest_pack_id(quest,row)!=original_pack or quest.value<original.value)
        or quest is None and original.id not in current.clear_quest_ids):raise ValueError('原探索战斗当前任务或周期已变化。')
    remaining=_remaining(service,journal,current,missions)
    defeated=[]if proof is None else proof['defeated_chars']
    expected=original.value+min(sum(i in row.magicValue for i in defeated),max(0,row.conditionCount-original.value))
    return dict(resolved=True,name=journal['operation'],exploration_battle=True,mode=mode,not_started=not_started,
        incomplete=bool(remaining),remaining=remaining,mutation_requests_sent=mutations,expected_value=expected,
        original_value=original.value,current_value=quest.value if quest is not None else None,
        battle_result=proof['battle_result']if proof is not None else None,
        validation='原探索遭遇、真实回合回执、终局HP和当前任务已核对；继续日常将先补原局实际进度。')


def reconcile_exploration_battle(service,case):
    from assistant_exploration_clock_rejection import clock_rejection_candidate,recover_clock_rejection
    if clock_rejection_candidate(case):return recover_clock_rejection(service,case)
    canonical,journal,state=_bound(service,case)
    _receipts(state['evidence'],attempts=journal.get('battle_recoveries',[]))
    result=_current_result(service,journal,state,mode='checked',mutations=0)
    return service.verified('exploration_battle_recovery',result,['original_field_receipts','authored_encounter_bound','current_idle_and_quest','no_mutation_resend'])


def resume_exploration_battle(service,case):
    from assistant_exploration_clock_rejection import clock_rejection_candidate
    if clock_rejection_candidate(case):
        raise ValueError('原首Start已被明确拒绝，只能核对或取消原入场，不能重发Start或继续旧局。')
    from assistant_permanent_recovery import resume_field
    canonical,journal,state=_bound(service,case)
    rows=getattr(service.api.client,'rows',None)
    if not isinstance(rows,list):raise ValueError('探索续战缺少独立网络账本。')
    from assistant_daily import _digest
    attempts=journal.setdefault('battle_recoveries',[])
    _receipts(state['evidence'],attempts=attempts)
    directory=Path(service.api.client.directory).resolve();root=Path(canonical['exploration_root']).resolve()
    if directory==root or directory==Path(state['evidence']).resolve()or any(Path(a.get('evidence','')).resolve()==directory for a in attempts):
        raise ValueError('探索原局继续必须使用独立的新恢复目录。')
    start=len(rows);attempt=dict(evidence=str(directory),battle_evidence=state['evidence'],start=start,status='running')
    attempts.append(attempt);save(service,journal,JOURNAL,root/JOURNAL);complete=False
    try:
        resume_field(service,state['evidence'])
        sent=sum(r.get('path','').lstrip('/')in BATTLE_WRITES for r in rows[start:])
        _receipts(state['evidence'],directory,rows[start:],attempts=attempts)
        result=_current_result(service,journal,state,mode='resumed',mutations=sent);complete=True
        return service.verified('exploration_battle_recovery',result,['original_phases_recomputed','only_unsent_phases_sent','terminal_exact_hp','current_idle_and_quest'])
    finally:
        attempt.update(end=len(rows),ledger_hash=_digest(rows[start:]),status='completed'if complete else'incomplete')
        save(service,journal,JOURNAL,root/JOURNAL)


def exploration_battle_recovery_status(case):
    from assistant_exploration_clock_rejection import clock_rejection_candidate,clock_rejection_status
    if clock_rejection_candidate(case):return clock_rejection_status(case)
    from assistant_permanent_recovery import field_recovery_status
    canonical=exploration_battle_case(case)
    return field_recovery_status(canonical['evidence'])


def cancel_exploration_battle(service,case):
    from assistant_exploration_clock_rejection import recover_clock_rejection
    return recover_clock_rejection(service,case,cancel=True)


def resolve_exploration_battle_step(checkpoint,*,evidence,outcome,result):
    """Verify raw source, each phase and fresh poststate before pausing safely."""
    from types import SimpleNamespace as NS
    from game_catalog import NameCatalog
    from assistant_daily import (DailyPlanError,_step_proof,_digest,_protobuf,_certain,_save,_now,summarize_daily)
    if(outcome!='completed'or not isinstance(result,dict)or result.get('resolved')is not True
        or result.get('exploration_battle')is not True or result.get('mode')not in('checked','resumed')):
        raise DailyPlanError('探索原局需要成功核对或继续完成，不能直接跳过。')
    pending=[s for s in checkpoint['steps']if s.get('status')in('running','uncertain')]
    if len(pending)!=1 or pending[0]['name']!='daily_explore':raise DailyPlanError('没有唯一的探索中断步骤。')
    step=pending[0];source=Path(checkpoint['_checkpoint_path']);before=source.read_bytes()
    original=source.parent.resolve();recovery=Path(evidence).resolve()
    if original==recovery or recovery.is_relative_to(original):raise DailyPlanError('探索原局恢复必须使用独立的新证据目录。')
    case=dict(name='daily_run',evidence=str(original),**{k:checkpoint[k]for k in('account','data_version')})
    canonical=exploration_battle_case(case);state=canonical['exploration_state'];rows=_rows(original);new=_rows(recovery)
    if len(new)<3:raise DailyPlanError('探索原局恢复缺少当前状态后查。')
    if step.get('proof'):_step_proof(step)
    start=(step.get('proof')or{}).get('start',step.get('ledger_start'));end=(step.get('proof')or{}).get('end',len(rows))
    if type(start)is not int or type(end)is not int or not 0<=start<=end<=len(rows):raise DailyPlanError('探索原步骤范围不完整。')
    for row in new:
        route=row.get('path','').lstrip('/')
        if not _certain(row)or route not in BATTLE_WRITES|{'BattleVerifyState','TodayQuestInfo','MissionInfo'}:
            raise DailyPlanError('探索原局恢复含其他变更或未知回执。')
        if route not in BATTLE_WRITES:
            request=_protobuf(recovery,row,request=True);request.ClearField('seq')
            if request!=getattr(pb,route+'Request')():raise DailyPlanError('探索当前核对查询包含其他参数。')
    mutations=sum(r.get('path','').lstrip('/')in BATTLE_WRITES for r in new)
    if result.get('mutation_requests_sent')!=mutations or result['mode']=='checked'and mutations:
        raise DailyPlanError('探索原局恢复的实际发送数量不一致。')
    cursor=len(new)-3
    def read(name,**params):
        nonlocal cursor
        if cursor>=len(new)or new[cursor].get('path')!='/'+name or params:raise ValueError('探索当前后查顺序不一致。')
        value=_protobuf(recovery,new[cursor]);cursor+=1;return value
    service=NS(tables=NameCatalog().tables,read=read,api=NS(client=NS(state_context={k:checkpoint[k]for k in('account','data_version')})))
    try:
        _,journal,_=_bound(service,case)
        _receipts(state['evidence'],recovery,new,attempts=journal.get('battle_recoveries',[]))
        journal=json.loads((original/JOURNAL).read_text('utf8'))
        verified=_current_result(service,journal,state,mode=result['mode'],mutations=mutations)
    except Exception as exc:raise DailyPlanError('探索遭遇、终局原回执或当前后查未通过独立核对。')from exc
    keys=('resolved','name','exploration_battle','mode','not_started','incomplete','remaining','mutation_requests_sent','expected_value','original_value','current_value','battle_result')
    if cursor!=len(new)or any(result.get(k)!=verified.get(k)for k in keys):raise DailyPlanError('探索恢复结果与原始 protobuf 不一致。')
    checks=dict(original_step_bound=True,authored_current_encounter=True,original_phase_receipts=True,
        exact_server_terminal_hp=True,current_quest_and_period=True,no_duplicate_phase_sent=True)
    proof=dict(evidence=str(original),start=start,end=end,ledger_hash=_digest(rows[start:end]))
    newproof=dict(evidence=str(recovery),start=0,end=len(new),ledger_hash=_digest(new))
    resolution=dict(operation='exploration_battle',outcome='completed',checks=checks,proof=newproof,resolved_at=_now(),
        original_state={k:deepcopy(step.get(k))for k in('status','result','result_hash','proof','mutation_count')})
    claim=dict(source=str(source),evidence=str(recovery),outcome='completed',original_checkpoint_hash=hashlib.sha256(before).hexdigest())
    claim_path=original/'daily-resolution-daily_explore.private.json'
    try:
        with claim_path.open('x',encoding='utf8')as handle:json.dump(claim,handle,ensure_ascii=False,indent=2);handle.flush();os.fsync(handle.fileno())
    except FileExistsError:
        if json.loads(claim_path.read_text('utf8'))!=claim:raise DailyPlanError('探索步骤已有其他恢复记录。')
    if source.read_bytes()!=before:raise DailyPlanError('探索日常检查点已变化，未覆盖新状态。')
    incomplete=verified['incomplete'];saved=deepcopy(state);saved.update(status='reconciled',recovery_proof=newproof)
    if verified['not_started']or not incomplete:journal['battle']=None;step['exploration_battle']=None
    else:journal['battle']=saved;step['exploration_battle']=saved
    save(NS(api=NS(client=NS(directory=original))),journal,JOURNAL)
    step.update(status='partial'if incomplete else'completed',proof=proof,resolution=resolution,operation_start=end,
        mutation_count=sum(r.get('path','').lstrip('/')not in BATTLE_READS for r in rows[start:end]),finished_at=_now(),
        reason='探索原局已核对；续跑将先补实际击杀进度。',result=dict(recovery=result,checks=checks,incomplete=incomplete))
    step['result_hash']=_digest(step['result']);checkpoint.setdefault('resolutions',[]).append(resolution)
    checkpoint.update(status='paused',reason='探索原局已核对，可以继续剩余日周常任务。');_save(checkpoint)
    return dict(operation='exploration_battle',outcome='completed',step='daily_explore',incomplete=incomplete,
        remaining=verified['remaining'],checks=checks,summary=summarize_daily(checkpoint),checkpoint=str(source))
