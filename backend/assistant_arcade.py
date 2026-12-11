"""Hub Sichuan: original board Start/play/End, followed by server condition343.

The first normal level needs no preceding clear. Other arcade families remain
explicitly separate; this adapter never substitutes menu reports or zero-score
exits for playing. No MissionUpdate is sent for a real game.
"""
import base64
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path

from Crypto.Cipher import AES
from Crypto.Util.Padding import unpad
import protos_pb2 as pb

from asset_plan_common import identity, save, checked
from mission_rules import mission_index
from native_arcade import NativeSichuan

JOURNAL='arcade-sichuan.private.json'
READS=frozenset(('MissionInfo','ServerNowTime','EventScheduleInfo','MiniGameHubInfo','MiniGameSichuanInfo'))


def _ledger_start(service):
    rows=getattr(service.api.client,'rows',None)
    if not isinstance(rows,list):raise ValueError('街机缺少持久原请求账本，未开始游戏。')
    start=len(rows)
    checkpoint=getattr(service,'daily_checkpoint',None)
    if isinstance(checkpoint,dict):
        active=[s for s in checkpoint.get('steps',()) if s.get('status')=='running']
        if len(active)==1 and active[0]['name']=='daily_arcade':
            active[0]['operation_start']=start
            from assistant_daily import _save
            _save(checkpoint)
    return start


def _send(service,journal,name,params):
    request=getattr(pb,name+'Request')(**params)
    record=dict(route=name,parameters=params,ledger_index=len(service.api.client.rows),
        request_sha256=hashlib.sha256(request.SerializeToString(deterministic=True)).hexdigest(),status='sending')
    journal.setdefault('actions',[]).append(record);save(service,journal,JOURNAL)
    response=service.mutation(name,**params)
    record.update(status='received',response=response.SerializeToString(deterministic=True).hex())
    save(service,journal,JOURNAL)
    return response


def normalize_arcade(value,integer):
    if value=={}:return {}
    if not isinstance(value,dict)or set(value)!={'uid'}:raise ValueError('街机只接受当前服务器活动编号。')
    return dict(uid=integer(value['uid'],1,2**31-1))


def board_input(tables):
    event=tables.rows('SichuanEventTable').get((1,1))
    if event is None:raise ValueError('当前设计表没有温泉连连看普通第一关。')
    stage=tables.get('SichuanStageTable',event.stageId);default=tables.get('SichuanDefaultTable',1)
    try:
        raw=unpad(AES.new(b'12345678901234567890123456789012',AES.MODE_ECB).decrypt(base64.b64decode(stage.stageLayoutData,validate=True)),16)
        blocks=[int(x)for x in raw.decode('utf-8').split(',')]
    except (ValueError,UnicodeError)as exc:raise ValueError('当前温泉连连看布局格式已变化，需要重新适配。')from exc
    width,height=default.puzzleWidth+2,default.puzzleHeight+2
    if (len(blocks)!=width*height or set(blocks)-{0,1}or blocks.count(1)<=0 or blocks.count(1)%2
        or stage.clearTime<=0 or default.comboTimer<=0 or default.timerBonus<0
        or any(blocks[i]for i in range(len(blocks))if i%width in (0,width-1)or i//width in (0,height-1))):
        raise ValueError('当前普通第一关含未审计的新方块或布局，未开始游戏。')
    groups=list(stage.randomBlockGroupID)
    if not len(groups)==len(stage.randomBlockTypeCount)==len(stage.randomBlockLimit)or any(g not in (1,2)for g in groups):
        raise ValueError('温泉连连看随机块配置已变化，未开始游戏。')
    return dict(stage=stage.id,width=width,height=height,blocks=blocks,clear_time=stage.clearTime,
        combo=default.comboTimer/100,timer_bonus=default.timerBonus/100,
        types=[dict(group=g,count=n)for g,n in zip(groups,stage.randomBlockTypeCount)],
        limits=[dict(group=g,count=n)for g,n in zip(groups,stage.randomBlockLimit)])


def _pending_missions(service,info):
    index=mission_index(service.tables);result=[]
    for mission in info.mission_info:
        row=index.get((mission.group_type,mission.group_id,mission.id))
        if (mission.group_type in (0,1)and row is not None and row.conditionType==343
            and not row.conditionSubType and not row.unlockPackId and not row.unlockQuestId
            and not mission.is_complete and mission.value<row.conditionValue):
            result.append(dict(group_type=mission.group_type,group_id=mission.group_id,id=mission.id,
                value=mission.value,target=row.conditionValue))
    return result


def arcade_options(service):
    now=service.read('ServerNowTime').server_time
    schedules=service.read('EventScheduleInfo');hub=service.read('MiniGameHubInfo')
    present={r.event_uid for r in hub.mini_game_hub_info}
    choices=[]
    for schedule in schedules.event_schedule_info:
        row=service.tables.rows('PackEventMiniGameTable').get(schedule.event_id)
        if (schedule.id not in present or schedule.event_type!=11 or not schedule.is_active
            or not schedule.start_date<=now<schedule.end_date or row is None or row.eventClearType!=6 or not row.minigameHubBanner):continue
        info=service.read('MiniGameSichuanInfo',event_schedule_id=[schedule.id])
        selected=next((r for r in info.info if r.event_schedule_id==schedule.id),None)
        choices.append(dict(uid=schedule.id,name=service.catalog.text('LocalTextTable',row.eventNameLocalTextId)[0]or'温泉连连看',
            group_id=1,id=1,available=selected is not None and not selected.is_block,
            reason='普通第一关：原客户端随机棋盘、真实逐对操作及耗时结算。',
            end_time=str(schedule.end_date),info=selected.SerializeToString().hex()if selected is not None else None))
    return dict(games=[{k:v for k,v in r.items()if k!='info'}for r in choices],_choices=choices,
        note='按当前街机菜单和活动日程选择温泉连连看普通第一关；完成一局后读取服务器玩街机任务进度。')


def _postcheck(service,journal):
    uid=journal['target']['uid'];post=service.read('MiniGameSichuanInfo',event_schedule_id=[uid])
    current=next((r for r in post.info if r.event_schedule_id==uid),None)
    checked(current is not None and not current.is_block,'Sichuan current same schedule and server block state')
    cleared=next((r for r in current.info if(r.group_id,r.id)==(1,1)),None)
    checked(cleared is not None and bool(cleared.challenge_index),'Sichuan server recorded first-level clear')
    mission=service.read('MissionInfo')
    checked([mission.daily_mission_reset_time,mission.weekly_mission_reset_time]==journal['period'],'Arcade same mission period')
    indexed={(r.group_type,r.group_id,r.id):r for r in mission.mission_info}
    gains=[]
    for old in journal['missions']:
        actual=indexed.get((old['group_type'],old['group_id'],old['id']))
        checked(actual is not None and actual.value>=min(old['target'],old['value']+1),'Arcade real server condition343 increment')
        gains.append(dict(id=old['id'],before=old['value'],after=actual.value,target=old['target']))
    remaining=max((max(0,r['target']-indexed[(r['group_type'],r['group_id'],r['id'])].value)for r in journal['missions']),default=0)
    return dict(uid=uid,cleared=True,score=journal['play']['score'],turns=len(journal['play']['turns']),mission_progress=gains,
        incomplete=bool(remaining),remaining=remaining,
        response=service.export(pb.MiniGameSichuanEndResponse.FromString(bytes.fromhex(journal['end_response']))))


def run_arcade(service,params,*,daily=False,driver_factory=NativeSichuan):
    ident=identity(service);start=_ledger_start(service)
    missions=service.read('MissionInfo');pending=_pending_missions(service,missions)
    if daily and not pending:return dict(skipped=True,reason='当前日／周玩街机任务已达标或不存在。')
    choices=arcade_options(service)['_choices']
    selected=next((r for r in choices if r['available']and(not params or r['uid']==params['uid'])),None)
    if selected is None:return dict(skipped=True,incomplete=bool(pending),reason='当前菜单没有可用的温泉连连看街机日程。')
    board=board_input(service.tables)
    journal=dict(schema=1,operation='daily_arcade'if daily else'arcade_play',**ident,parameters=params,
        status='preparing',target={k:selected[k]for k in ('uid','group_id','id')},before=selected['info'],missions=pending,
        period=[missions.daily_mission_reset_time,missions.weekly_mission_reset_time],ledger_start=start,actions=[],
        mission_before=missions.SerializeToString(deterministic=True).hex())
    save(service,journal,JOURNAL)
    driver=driver_factory(board,service.api.client.directory)
    try:
        journal['prepared']=driver.prepare();save(service,journal,JOURNAL)
        if service.stopped():return dict(stopped=True,mutation_requests_sent=0)
        # Preparing native rules must not carry an expired schedule into Start.
        now=service.read('ServerNowTime').server_time
        if now+board['clear_time']*1000>=int(selected['end_time']):raise ValueError('街机日程即将结束，本次没有开始。')
        journal['status']='start_sending';save(service,journal,JOURNAL)
        response=_send(service,journal,'MiniGameSichuanStart',dict(event_schedule_id=selected['uid'],group_id=1,id=1,block_info=journal['prepared']['blocks']))
        journal.update(status='playing',start_response=response.SerializeToString().hex());save(service,journal,JOURNAL)
        def progress(value):journal['progress']=value;save(service,journal,JOURNAL)
        journal['play']=driver.play(service,progress);journal['status']='played';save(service,journal,JOURNAL)
        play=journal['play'];score=play['score']
        journal['status']='end_sending';save(service,journal,JOURNAL)
        response=_send(service,journal,'MiniGameSichuanEnd',dict(is_force_end=False,game_id=score*13+7,score=score%11,turn_info=play['turns'],is_block=False))
        journal.update(status='end_received',end_response=response.SerializeToString().hex());save(service,journal,JOURNAL)
        checked(not response.is_block,'Sichuan accepted real gameplay')
        result=_postcheck(service,journal);journal['status']='verified';save(service,journal,JOURNAL)
        return service.verified('arcade_play',result,['original_native_rules','real_elapsed_touches','server_stage_clear','server_condition343','single_send'])
    finally:driver.close()


def arcade_case(case):
    """Select this whole Start/play/End interval, never only its final write."""
    from assistant_recovery import read_rows
    directory=Path(case.get('evidence','')).resolve();rows=read_rows(case)
    if case.get('name') not in ('daily_run','daily_resume'):
        if case.get('name') not in (None,'arcade_play','daily_arcade'):raise ValueError('当前原操作不是街机。')
        return dict(case,evidence=str(directory)),rows,None
    from assistant_daily import load_daily_checkpoint
    cp=load_daily_checkpoint(directory)
    if Path(cp['_checkpoint_path']).parent.resolve()!=directory:raise ValueError('已有更新的日常继续记录，请核对最新街机步骤。')
    pending=[s for s in cp['steps'] if s['status']in('running','uncertain')]
    if len(pending)!=1 or pending[0]['name']!='daily_arcade':raise ValueError('没有唯一的日常街机中断步骤。')
    step=pending[0];start=step.get('operation_start',step.get('ledger_start'))
    end=(step.get('proof')or{}).get('end',len(rows))
    if type(start)is not int or type(end)is not int or not 0<=start<=end<=len(rows):raise ValueError('原街机步骤账本边界无效。')
    return dict(case,name='daily_arcade',parameters={},evidence=str(directory)),rows[start:end],start


def _original_check(case,journal,rows,boundary):
    """Bind journal preconditions, both typed sends, and receipts to raw files."""
    from assistant_daily import _protobuf,_certain
    directory=Path(case['evidence']);start=journal.get('ledger_start')
    if type(start)is not int or start<0 or boundary is not None and start!=boundary:
        raise ValueError('原街机与当前日常步骤边界不一致。')
    if boundary is None:
        if start>len(rows):raise ValueError('原街机账本起点缺失。')
        rows=rows[start:]
    mutations=[r for r in rows if r.get('path','').lstrip('/')not in READS]
    if not mutations:return False
    if [r.get('path')for r in mutations]!=['/MiniGameSichuanStart','/MiniGameSichuanEnd']:
        raise ValueError('原街机缺少唯一开始和结束记录，不能用旧通关替代本局。')
    actions=journal.get('actions')or[]
    if len(actions)!=2 or any(not _certain(r)for r in mutations):raise ValueError('原街机没有完整的成功结束回执，继续保留原操作。')
    for row,record in zip(mutations,actions):
        route=row['path'].lstrip('/');absolute=start+rows.index(row)
        if record.get('route')!=route or record.get('ledger_index')!=absolute or 'response'not in record:
            raise ValueError('原街机单发与账本位置不一致。')
        actual=_protobuf(directory,row,request=True);actual.ClearField('seq')
        expected=getattr(pb,route+'Request')(**record['parameters'])
        if (actual!=expected or hashlib.sha256(actual.SerializeToString(deterministic=True)).hexdigest()!=record.get('request_sha256')
            or _protobuf(directory,row).SerializeToString(deterministic=True).hex()!=record['response']):
            raise ValueError('原街机请求或响应与本局持久记录不一致。')
    first=rows.index(mutations[0]);prior=rows[:first]
    mission=pb.MissionInfoResponse.FromString(bytes.fromhex(journal['mission_before']))
    baseline=pb.MiniGameSichuanScheduleInfo.FromString(bytes.fromhex(journal['before']))
    mission_rows=[r for r in prior if r.get('path')=='/MissionInfo'and _certain(r)]
    sichuan_rows=[r for r in prior if r.get('path')=='/MiniGameSichuanInfo'and _certain(r)]
    if not any(_protobuf(directory,r)==mission for r in mission_rows)or not any(
        baseline in _protobuf(directory,r).info and list(_protobuf(directory,r,request=True).event_schedule_id)==[journal['target']['uid']]
        for r in sichuan_rows):raise ValueError('原街机任务／关卡前查缺少对应服务器回执。')
    if [mission.daily_mission_reset_time,mission.weekly_mission_reset_time]!=journal['period']:
        raise ValueError('原街机任务周期记录不一致。')
    begin=pb.MiniGameSichuanStartRequest(**actions[0]['parameters'])
    play=journal.get('play')or{};score=play.get('score')
    if type(score)is not int or score<0 or not play.get('cleared')or not play.get('turns'):raise ValueError('原街机缺少真实棋盘逐对操作记录。')
    end=pb.MiniGameSichuanEndRequest(**actions[1]['parameters'])
    expected_end=pb.MiniGameSichuanEndRequest(is_force_end=False,game_id=score*13+7,score=score%11,turn_info=play['turns'],is_block=False)
    expected_begin=pb.MiniGameSichuanStartRequest(event_schedule_id=journal['target']['uid'],group_id=1,id=1,block_info=journal['prepared']['blocks'])
    if (begin!=expected_begin or end!=expected_end or actions[0]['response']!=journal.get('start_response')
        or actions[1]['response']!=journal.get('end_response')or baseline.event_schedule_id!=journal['target']['uid']):
        raise ValueError('原街机开局、逐对操作和结束目标不一致。')
    return True


def reconcile_arcade(service,case):
    case,rows,boundary=arcade_case(case)
    path=Path(case.get('evidence',''))/JOURNAL
    journal=json.loads(path.read_text('utf-8'));identity(service,journal,case)
    if journal.get('schema')!=1 or journal.get('operation')not in ('arcade_play','daily_arcade'):raise ValueError('缺少可信的原街机操作记录。')
    if journal.get('operation')=='arcade_play'and journal.get('parameters')!=case.get('parameters'):raise ValueError('原街机目标不匹配。')
    if journal.get('actions')and 'end_response'not in journal:raise ValueError('原街机没有完整结束回执，保留原操作，不能凭旧通关状态判断这局成功。')
    if journal.get('missions')!=_pending_missions(service,pb.MissionInfoResponse.FromString(bytes.fromhex(journal['mission_before']))):
        raise ValueError('原街机待办任务与服务器原前查不一致。')
    if not _original_check(case,journal,rows,boundary):return dict(resolved=True,not_started=True,incomplete=True,remaining=None,mutation_requests_sent=0)
    if 'end_response'not in journal:raise ValueError('原街机没有完整结束回执，保留原操作，不能凭旧通关状态判断这局成功。')
    response=pb.MiniGameSichuanEndResponse.FromString(bytes.fromhex(journal['end_response']))
    checked(not response.is_block,'Original Sichuan accepted play')
    result=_postcheck(service,journal);journal['status']='verified';save(service,journal,JOURNAL,path)
    return dict(resolved=True,result=result,incomplete=result['incomplete'],remaining=result['remaining'],mutation_requests_sent=0,validation='已核对原街机开始／结束单发回执、当前关卡和任务进度，没有重发开始或结算。')


def resolve_arcade_step(checkpoint,*,evidence,outcome,result):
    """Re-run the original two-write reconciliation against read-only proof."""
    from types import SimpleNamespace as NS
    from game_catalog import NameCatalog
    from assistant_daily import DailyPlanError,_step_proof,_digest,_now,_save,summarize_daily,_protobuf,_certain
    if outcome!='completed'or not isinstance(result,dict)or result.get('resolved')is not True or result.get('mutation_requests_sent')!=0:
        raise DailyPlanError('日常街机必须核对原操作成功，不能直接跳过或重发。')
    pending=[s for s in checkpoint['steps']if s['status']in('running','uncertain')]
    if len(pending)!=1 or pending[0]['name']!='daily_arcade':raise DailyPlanError('没有唯一的日常街机中断步骤。')
    step=pending[0];source=Path(checkpoint['_checkpoint_path']);original=source.parent.resolve();recovery=Path(evidence).resolve()
    before=source.read_bytes()
    if original==recovery:raise DailyPlanError('街机核对必须使用独立证据目录。')
    original_rows=json.loads((original/'ledger.private.json').read_text('utf8'))
    recovered=json.loads((recovery/'ledger.private.json').read_text('utf8'))
    if any(r.get('path','').lstrip('/')not in READS or not _certain(r)for r in recovered):raise DailyPlanError('街机核对含变更或未确认查询。')
    start=(step.get('proof')or{}).get('start',step.get('ledger_start'));end=(step.get('proof')or{}).get('end',len(original_rows))
    if type(start)is not int or type(end)is not int or not 0<=start<=end<=len(original_rows):raise DailyPlanError('街机原步骤范围无效。')
    if step.get('proof'):_step_proof(step)
    boundary=step.get('operation_start',start)
    if type(boundary)is not int or not start<=boundary<=end:raise DailyPlanError('街机原子局起点无效。')
    cursor=0
    def read(name,**params):
        nonlocal cursor
        if cursor>=len(recovered)or recovered[cursor].get('path')!='/'+name:raise ValueError('街机核对缺少同序当前后查。')
        row=recovered[cursor];request=_protobuf(recovery,row,request=True);request.ClearField('seq')
        if request!=getattr(pb,name+'Request')(**params):raise ValueError('街机核对当前参数不一致。')
        cursor+=1;return _protobuf(recovery,row)
    service=NS(tables=NameCatalog().tables,read=read,export=lambda v:None,
        api=NS(client=NS(state_context={k:checkpoint[k]for k in('account','data_version')})))
    case=dict(name='daily_run',evidence=str(original),**{k:checkpoint[k]for k in('account','data_version')})
    try:verified=reconcile_arcade(service,case)
    except(Exception)as exc:raise DailyPlanError('街机原开始／结束回执与当前任务未通过独立核对。')from exc
    if cursor!=len(recovered)or any(result.get(k)!=verified.get(k)for k in('resolved','not_started','incomplete','remaining')):
        raise DailyPlanError('街机恢复结果与原始 protobuf 后查不一致。')
    checks=dict(original_two_send_receipts_bound=True,original_step_proof_integrity=True,same_account_and_version=True,
        current_stage_and_mission_verified=True,no_mutation_resend=True)
    proof=dict(evidence=str(original),start=start,end=end,ledger_hash=_digest(original_rows[start:end]))
    recovery_proof=dict(evidence=str(recovery),start=0,end=len(recovered),ledger_hash=_digest(recovered))
    resolution=dict(operation='arcade',outcome='completed',checks=checks,proof=recovery_proof,
        original_state={k:deepcopy(step.get(k))for k in('status','result','result_hash','proof','mutation_count')},resolved_at=_now())
    claim=dict(source=str(source),evidence=str(recovery),outcome='completed',original_checkpoint_hash=hashlib.sha256(before).hexdigest())
    claim_path=original/'daily-resolution-daily_arcade.private.json'
    try:
        with claim_path.open('x',encoding='utf8')as handle:json.dump(claim,handle,ensure_ascii=False,indent=2);handle.flush();os.fsync(handle.fileno())
    except FileExistsError:
        if json.loads(claim_path.read_text('utf8'))!=claim:raise DailyPlanError('该街机步骤已有其他恢复记录。')
    if source.read_bytes()!=before:raise DailyPlanError('日常检查点已变化，未覆盖新记录。')
    incomplete=bool(verified.get('not_started')or verified.get('incomplete'))
    step.update(status='partial'if incomplete else'completed',proof=proof,resolution=resolution,operation_start=end,
        mutation_count=sum(r.get('path','').lstrip('/')not in READS for r in original_rows[start:end]),finished_at=_now(),
        reason='原街机已核对，可以继续剩余任务。',result=dict(recovery=result,checks=checks,incomplete=incomplete))
    step['result_hash']=_digest(step['result']);checkpoint.setdefault('resolutions',[]).append(resolution)
    checkpoint.update(status='paused',reason='原街机已只读核对，可继续原日常计划。');_save(checkpoint)
    return dict(operation='arcade',outcome='completed',step='daily_arcade',incomplete=incomplete,remaining=verified.get('remaining'),
        checks=checks,summary=summarize_daily(checkpoint),checkpoint=str(source))
