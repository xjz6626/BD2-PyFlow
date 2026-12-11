"""Current-event daily progression and minigames, with one journal per action.

The shared free-AP budget is frozen by assistant_daily. Every action uses the
existing single-send adapter; an unconfirmed child is never opened a second time.
"""
from copy import deepcopy
from contextlib import contextmanager
from pathlib import Path
import json

import protos_pb2 as pb
from arena_batch import arena_match_scope
from assistant_daily import (_current_step, _rows, _mutations, _certain, _digest,
    _save, _now, _record_resource, DailyPlanError)
from assistant_event_combat import CombatAdapter
from assistant_events import EventAdapter, MINI, active
from assistant_resources import free_balances
from game_workflows import WorkflowFailure


EVENT_STEPS=('daily_event_battle','daily_event_mini')


def event_snapshot(service):
    info=service.read('EventScheduleInfo');now=service.read('ServerNowTime').server_time
    if now<=0:raise DailyPlanError('活动服务器时间未确认。')
    hubs=service.read('EventHubInfo')
    uids=[r.id for r in info.event_schedule_info if r.event_type==pb.EVENT_BATTLE and active(r,now)]
    progress=service.read('PackEventBattleInfo',event_uid=uids) if uids else pb.PackEventBattleInfoResponse()
    cards=CombatAdapter(service).stages(info,hubs,progress,now)
    return [r for r in cards if r['uid'] in uids and r['slot'] in (1,2)]


def choose_stage(cards):
    """Normal then challenge via hub slots, never a stage-ID difficulty guess."""
    deadlines={}
    for row in cards:deadlines[row['hub_uid']]=min(deadlines.get(row['hub_uid'],int(row['end_time'])),int(row['end_time']))
    ordered=sorted(cards,key=lambda r:(deadlines[r['hub_uid']],r['hub_uid'],r['slot'],r['id']))
    unfinished=[r for r in ordered if not r['complete']]
    if unfinished:
        return next((dict(r,operation='event_battle') for r in unfinished if r['available']),None)
    eligible=[r for r in ordered if r['sweepable']]
    if eligible:
        # Earliest-ending hub first; highest available difficulty/checkpoint in it.
        hub=eligible[0]['hub_uid']
        return dict(max((r for r in eligible if r['hub_uid']==hub),key=lambda r:(r['slot'],r['id'])),operation='event_sweep')
    # A cleared checkpoint may still need its challenge goals for sweep unlock.
    candidates=[r for r in ordered if r['available'] and r['sweep_supported']]
    return dict(max(candidates,key=lambda r:(r['slot'],r['id'])),operation='event_battle',unlock_sweep=True) if candidates else None


def choose_fallback_sweep(cards,target):
    """Pick the highest already-sweepable stage before a defeated stage in the same hub."""
    eligible=[r for r in cards if r['hub_uid']==target['hub_uid'] and r['sweepable']
        and (r['slot'],r['id'])<(target['slot'],target['id'])]
    if not eligible:return None
    return dict(max(eligible,key=lambda r:(r['slot'],r['id'])),operation='event_sweep',fallback_after_defeat=True)


@contextmanager
def _action_scope(service,step,index,prefix):
    try:
        with arena_match_scope(service.api,index,prefix=prefix) as evidence:
            yield evidence
    finally:
        # A local error after a verified commit must not make earlier actions
        # look like an unconfirmed send in the parent journal.
        if not step['event_state'].get('current'):
            rows=_rows(service);step['operation_start']=len(rows) if rows is not None else None
            _save(service.daily_checkpoint)


def _action(service,step,name,params,*,cost=0,mini_payment=None):
    checkpoint=service.daily_checkpoint;state=step['event_state']
    if state.get('current'):raise DailyPlanError('活动有未核对的原操作，不能重新发送。')
    index=state.get('next_index',1);state['next_index']=index+1
    rows=_rows(service);step['operation_start']=len(rows) if rows is not None else None
    prefix='event-battle' if step['name']=='daily_event_battle' else 'event-mini'
    with _action_scope(service,step,index,prefix) as evidence:
        state['current']=dict(index=index,evidence=str(evidence) if evidence else None,name=name,
            parameters=deepcopy(params),cost=cost,mini_payment=mini_payment,root_ledger_start=step['operation_start'])
        _save(checkpoint)
        try:
            callback=getattr(service.api.client,'event_action_started',None)
            if callable(callback):callback(step['name'],deepcopy(state['current']))
            value=service.run(name,params)
            rows=_rows(service)
            if rows is not None and any(not _certain(r) for r in _mutations(rows)):
                raise WorkflowFailure('Daily event action receipt',reconciliation_required=True)
            spent=0
            if name in ('event_battle','event_sweep'):
                post=value.get('postcheck',{})
                change=next((r for r in post.get('resource_changes',[]) if r.get('type')==30),None)
                won=name=='event_sweep' or value.get('response',{}).get('battle_result')==1
                expected=cost if won else 0
                if post.get('verified') is not True or (cost and (change is None or change.get('delta')!=-expected)):
                    raise WorkflowFailure('Daily event free payment receipt',reconciliation_required=True)
                spent=expected
            proof=dict(evidence=str(evidence),start=0,end=len(rows),ledger_hash=_digest(rows)) if rows is not None and evidence else None
            record=dict(state['current'],result_hash=_digest(value),proof=proof,spent=spent)
            if name in ('event_battle','event_sweep'):
                _record_resource(checkpoint,step,'free_event_ap_spent','free_event_ap_limit','event_ap_spent',spent)
            state['completed'].append(record)
            if mini_payment:
                budget=state['mini_budgets'][mini_payment['key']]
                budget['spent']+=mini_payment['tokens'];budget['free_spent']+=mini_payment['free']
            state['current']=None;_save(checkpoint)
            callback=getattr(service.api.client,'event_action_verified',None)
            if callable(callback):callback()
        except Exception:
            rows=_rows(service)
            if rows is not None and not [r for r in _mutations(rows) if r.get('path')!='/LoginUser']:
                save=getattr(service.api.client,'save',None)
                if callable(save):save()
                if evidence:
                    step.setdefault('unstarted_child_resets',[]).append(dict(index=index,evidence=str(evidence),reset_at=_now(),
                        proof=dict(evidence=str(evidence),start=0,end=len(rows),ledger_hash=_digest(rows))))
                state['current']=None
                # A failed session refresh has no game mutation to reconcile.
                service.pending=False
                _save(checkpoint)
            raise
    return value


def _battles(service,step):
    cp=service.daily_checkpoint;state=step['event_state']
    cards=event_snapshot(service)
    if 'bindings' not in state:
        state['bindings']=sorted({(r['uid'],r['group_id'],r['hub_uid']) for r in cards})
        state['bindings']=[list(r) for r in state['bindings']];_save(cp)
    bindings={tuple(r) for r in state['bindings']}
    while cp['budget']['free_event_ap_spent']<cp['budget']['free_event_ap_limit']:
        if service.stopped():return dict(partial=True,reason='已在核实的活动操作之间停止。')
        cards=[r for r in cards if (r['uid'],r['group_id'],r['hub_uid']) in bindings]
        defeated=state.get('defeated_stage')
        if defeated is not None:
            target=choose_fallback_sweep(cards,defeated)
            if target is None:
                return dict(reason='本场活动挑战未获胜，已停止继续挑战；未扣免费次数，剩余次数保留。',stopped_on_defeat=True)
        else:
            target=choose_stage(cards)
        if target is None:return dict(reason='当前没有可推进或可扫荡的活动关卡；剩余免费次数保留。')
        remaining=cp['budget']['free_event_ap_limit']-cp['budget']['free_event_ap_spent']
        free=free_balances(service.read('ChargeCostInfo',element_type=[30])).get(30)
        if type(free) is not int or free<0:raise DailyPlanError('当前免费活动次数未确认。')
        unit=target['cost']
        if unit<0:raise DailyPlanError('活动关卡费用无效。')
        if unit and min(remaining,free)<unit:return dict(reason='免费活动次数已不足一次；不使用累积次数或购买。')
        count=min(100,min(remaining,free)//unit) if unit and target['operation']=='event_sweep' else 1
        params=dict(uid=target['uid'],id=target['id'])
        if target['operation']=='event_sweep':params['count']=count
        result=_action(service,step,target['operation'],params,cost=unit*count)
        if target['operation']=='event_battle' and result.get('response',{}).get('battle_result')!=1:
            cards=event_snapshot(service)
            bound_cards=[r for r in cards if (r['uid'],r['group_id'],r['hub_uid']) in bindings]
            fallback=choose_fallback_sweep(bound_cards,target)
            if fallback is None:
                return dict(reason='本场活动挑战未获胜，已停止继续挑战；未扣免费次数，剩余次数保留。',stopped_on_defeat=True)
            state['defeated_stage']=dict(hub_uid=target['hub_uid'],slot=target['slot'],id=target['id'],uid=target['uid'],name=target.get('name',''))
            state['fallback_sweep']=dict(uid=fallback['uid'],id=fallback['id'],name=fallback.get('name',''))
            _save(cp)
            continue
        cards=event_snapshot(service)
        if target.get('unlock_sweep') and not any(r['uid']==target['uid'] and r['id']==target['id'] and r['sweepable'] for r in cards):
            return dict(reason='已通关，但扫荡所需挑战条件尚未全部完成；保留剩余次数，请调整游戏内队伍。')
        if len(state['completed'])>=10000:raise DailyPlanError('活动单次计划动作上限已达到，请查看剩余进度。')
    if state.get('fallback_sweep'):
        fb=state['fallback_sweep']
        label=fb.get('name') or f"关卡 {fb['id']}"
        return dict(reason=f'本场活动挑战未获胜，已回退扫荡上一个可扫荡关卡（{label}）并用完本次计划的免费活动次数。',
            fallback_sweep=deepcopy(fb),defeated_stage=deepcopy(state.get('defeated_stage')))
    return dict(reason='已用完本次计划的免费活动次数。')


def _minis(service,step):
    state=step['event_state'];cp=service.daily_checkpoint;adapter=EventAdapter(service)
    info,now=adapter.schedules()
    if 'bindings' not in state:
        state['bindings']=[dict(uid=r.id,id=r.event_id,type=r.event_type) for r in info.event_schedule_info if r.event_type in MINI and active(r,now)]
        _save(cp)
    state.setdefault('notes',[])
    if 'unsupported' not in state:
        from assistant_events import unsupported_minigames
        state['unsupported']=unsupported_minigames(info,now)
        state['notes'].extend(dict(uid=r['uid'],reason=r['reason']) for r in state['unsupported'])
        _save(cp)
    for bound in state['bindings']:
        # New schema3 plans run this as an activity, before every claim. Freeze
        # only the free uses/tokens already present on entry; later claimed
        # tokens wait for a new plan. A resumed schema2 keeps its recorded
        # rewards-first graph and the original frozen budgets unchanged.
        key=str(bound['uid']);budgets=state.setdefault('mini_budgets',{})
        while True:
            if service.stopped():return dict(partial=True,reason='已在核实的小游戏操作之间停止。')
            info,now=adapter.schedules()
            schedule=next((r for r in info.event_schedule_info if (r.id,r.event_id,r.event_type)==(bound['uid'],bound['id'],bound['type']) and active(r,now)),None)
            if schedule is None:
                state['notes'].append(dict(uid=bound['uid'],reason='本期日程已结束或更换，未改用新日程。'));break
            card=adapter.mini_card(schedule,adapter.mini_state(schedule),service.read('ItemInfo'),now)
            if key not in budgets:
                if not card.get('cost') or card['cost']['type'] not in (8,19) or card['cost']['count']<=0:
                    raise DailyPlanError('本期小游戏费用不属于已核实的活动道具，未自动支付。')
                if not card.get('state'):raise DailyPlanError('当前小游戏状态缺失，未当作零次数跳过。')
                budgets[key]=dict(tokens=card['stock'],free=card.get('free',0),spent=0,free_spent=0)
                _save(cp)
            budget=budgets[key];left=budget['tokens']-budget['spent'];free=budget['free']-budget['free_spent']
            unit=card['cost']['count'];action=None;count=1;cell=0
            if card['kind']=='roulette' and min(free,card.get('free',0))>0:action='free'
            elif card.get('max_count',0)>0 and left>=unit:
                action='paid';count=min(100,card['max_count'],left//unit)
                if card['kind']=='puzzle':
                    unopened=[c['id'] for c in card['cells'] if not c['opened']]
                    if count<len(unopened):cell=min(unopened);count=1
            elif card['kind']=='puzzle' and card.get('can_renew') and left>=unit:action='renew'
            if action is None:
                state['notes'].append(dict(uid=schedule.id,reason=card.get('reason') or '本次可用免费次数和活动道具已处理完；剩余不足一次或本期棋盘已完成。'))
                _save(cp);break
            _action(service,step,'event_mini',dict(uid=schedule.id,mini_action=action,count=count,cell=cell),
                mini_payment=dict(key=key,tokens=unit*count if action=='paid' else 0,free=1 if action=='free' else 0))
            if len(state['completed'])>=10000:raise DailyPlanError('小游戏单次计划动作上限已达到。')
    reason=('已处理当前活动开始时已有的免费次数和活动道具；累计／拼图奖励随结算发放，末尾领取新增的活动道具留待下次日常。'
        if cp['schema']>=3 else '已按原检查点处理当前活动的免费转盘和可用活动道具；累计／拼图奖励由服务器随结算发放。')
    if state['unsupported']:
        reason+=' 以下玩法尚未适配、未执行：'+'、'.join(r['name'] for r in state['unsupported'])+'。'
    return dict(reason=reason,unsupported=deepcopy(state['unsupported']))


def run_event_daily(service,name):
    step=_current_step(service,name)
    state=step.setdefault('event_state',dict(completed=[],current=None,next_index=1))
    if state.get('current'):raise DailyPlanError('活动存在未核对操作，必须先恢复原操作。')
    value=(_battles if name=='daily_event_battle' else _minis)(service,step)
    return dict(value,skipped=not state['completed'],event_state=deepcopy(state),actual_free_event_ap=step.get('event_ap_spent',0))


def canonical_event_case(case):
    """Recover by durable step identity even if the UI parent pointer is stale."""
    if case.get('name') not in ('daily_run','daily_resume'):return case
    from assistant_daily import load_daily_checkpoint
    parent=Path(case.get('daily_evidence',case.get('evidence',''))).resolve()
    if not (parent/'daily-checkpoint.private.json').is_file():return case
    cp=load_daily_checkpoint(parent)
    steps=[s for s in cp['steps'] if s['status'] in ('running','uncertain')]
    if len(steps)!=1 or steps[0]['name'] not in EVENT_STEPS:return case
    step=steps[0];current=(step.get('event_state') or {}).get('current')
    return dict(case,daily_evidence=str(parent),daily_step=step['name'],
        daily_action=current['name'] if current else 'accounted',evidence=current['evidence'] if current else str(parent))


def bound_daily_action(case,*,allow_accounted=False):
    """Resolve the exact pending child from the parent checkpoint, read-only."""
    from assistant_daily import load_daily_checkpoint
    from assistant_recovery import RecoveryCondition
    parent=Path(case.get('daily_evidence',case.get('evidence',''))).resolve()
    cp=load_daily_checkpoint(parent)
    if Path(cp['_checkpoint_path']).parent.resolve()!=parent:
        raise RecoveryCondition('活动已有更新的日常续跑记录，请查看最新操作。')
    steps=[s for s in cp['steps'] if s['status'] in ('running','uncertain') and s['name'] in EVENT_STEPS]
    if len(steps)!=1:raise RecoveryCondition('没有唯一的日常活动中断步骤。')
    current=(steps[0].get('event_state') or {}).get('current')
    if not current and allow_accounted:return cp,steps[0],None
    if not current or not current.get('evidence'):raise RecoveryCondition('日常活动缺少当前原操作证据。')
    child=Path(current['evidence']).resolve()
    if not child.is_relative_to(parent) or case.get('daily_evidence') and Path(case['evidence']).resolve()!=child:
        raise RecoveryCondition('日常活动原操作与当前子账本不一致。')
    return cp,steps[0],current


def validate_event_state(step):
    from assistant_daily import _proof_integrity
    state=step['event_state'];records=state.get('completed',[])
    indices=[r['index'] for r in records]
    if len(set(indices))!=len(indices) or indices!=sorted(indices):raise DailyPlanError('活动动作序号不连续或重复。')
    from assistant_event_start_rejection import verify_event_start_rejection
    from assistant_event_round_cancellation import verify_event_round_cancellation
    from assistant_event_round_cancellation import verify_event_network_recovery,verify_event_worker_recovery
    from assistant_event_presets import verify_preparation_recovery
    for field,outcome,verify in (('rejected_children','rejected',verify_event_start_rejection),
                                 ('cancelled_children','cancelled',verify_event_round_cancellation),
                                 ('refreshed_children','refreshed',verify_event_network_recovery),
                                 ('worker_refreshed_children','worker_refreshed',verify_event_worker_recovery),
                                 ('prepared_children','prepared',verify_preparation_recovery)):
        abandoned=state.get(field,[]);abandoned_indices=[r['index'] for r in abandoned]
        if (abandoned_indices!=sorted(abandoned_indices) or
                len(set(indices+abandoned_indices))!=len(indices+abandoned_indices)):
            raise DailyPlanError('活动拒绝／取消记录与已完成动作序号重复。')
        indices+=abandoned_indices
        for record in abandoned:
            _proof_integrity(record.get('proof'));_proof_integrity(record.get('recovery_proof'))
            if record.get('outcome')!=outcome or record.get('spent')!=0 or record.get('name')!='event_battle':
                raise DailyPlanError('活动拒绝／取消记录不能当作完成或消耗。')
            checked=verify(record['evidence'],record['recovered_by'])
            if (checked.get('checks')!=record.get('checks') or checked.get('resolved') is not True
                    or checked.get('free_event_ap_spent')!=0 or checked.get('battle_completed') is not False):
                raise DailyPlanError('活动拒绝／取消的独立恢复证明不一致。')
    for record in records:
        _proof_integrity(record.get('proof'))
        if record.get('recovery_proof'):_proof_integrity(record['recovery_proof'])
    if sum(r.get('spent',0) for r in records)!=step.get('event_ap_spent',0):
        raise DailyPlanError('活动逐场消耗与日常预算不一致。')
    for key,budget in state.get('mini_budgets',{}).items():
        payments=[r['mini_payment'] for r in records if r.get('mini_payment',{} ) and r['mini_payment']['key']==key]
        if (budget['spent']!=sum(p['tokens'] for p in payments) or budget['free_spent']!=sum(p['free'] for p in payments)
                or not 0<=budget['spent']<=budget['tokens'] or not 0<=budget['free_spent']<=budget['free']):
            raise DailyPlanError('小游戏的道具／免费次数预算与已核实动作不一致。')


def _proof_service(directory,rows,catalog):
    from types import SimpleNamespace as NS
    from assistant_daily import _latest_message
    def read(name,**params):
        # The operation-specific postcheck must have a matching fresh query.
        from assistant_daily import _protobuf
        candidates=[r for r in rows if r.get('path')=='/'+name and _certain(r)]
        for row in reversed(candidates):
            request=_protobuf(directory,row,request=True)
            expected=getattr(pb,name+'Request')(**params)
            request.ClearField('seq')
            if request.SerializeToString(deterministic=True)==expected.SerializeToString(deterministic=True):
                return _protobuf(directory,row)
        raise DailyPlanError('活动恢复缺少相同参数的当前后查。')
    def wallet(phase):
        response=_latest_message(directory,rows,'LoginUser')
        if not response.HasField('user_info'):raise DailyPlanError('活动恢复缺少当前钱包消息。')
        return response.user_info
    return NS(tables=catalog.tables,read=read,export=lambda x:None,
              api=NS(client=NS(event_refresh_wallet=wallet)))


def verify_sweep_recovery(original,rows,recovery,recovered,catalog):
    from battle_engine.native_pve import decode
    from event_combat import CombatPlan
    from assistant_event_combat import sweep_postcheck
    from assistant_daily import _protobuf
    context=json.loads((original/'event-sweep-context.private.json').read_text(encoding='utf-8'))
    mutations=[r for r in _mutations(rows) if r.get('path')!='/LoginUser']
    if len(mutations)!=1 or mutations[0]['path']!='/QuickBattle' or not _certain(mutations[0]):
        raise DailyPlanError('活动扫荡缺少唯一的成功回执，不能重发。')
    request=_protobuf(original,mutations[0],request=True);request.ClearField('seq')
    if request!=pb.QuickBattleRequest(**context['request']):raise DailyPlanError('扫荡请求与原支付计划不一致。')
    if any(r.get('path')!='/LoginUser' for r in _mutations(recovered)):
        raise DailyPlanError('活动扫荡核对中出现额外变更。')
    plan=CombatPlan(**context['plan'])
    post=sweep_postcheck(_proof_service(recovery,recovered,catalog),plan,
        decode(context['before'],pb.PackEventBattleInfoResponse),decode(context['items'],pb.ItemInfoResponse),
        context['wallet'],request.battle_count,_protobuf(original,mutations[0]))
    if post['verified'] is not True:raise DailyPlanError('扫荡原回执与当前次数／库存不一致。')
    return post


def reconcile_sweep(api,case,catalog):
    """Acknowledge a received sweep only; never send QuickBattle again."""
    from assistant_recovery import read_rows
    from battle_engine.native_pve import decode
    from event_combat import CombatPlan
    from assistant_event_combat import sweep_postcheck
    from assistant_daily import _protobuf
    original=Path(case['evidence']);rows=read_rows(case)
    context=json.loads((original/'event-sweep-context.private.json').read_text(encoding='utf-8'))
    mutations=[r for r in _mutations(rows) if r.get('path')!='/LoginUser']
    if len(mutations)!=1 or mutations[0]['path']!='/QuickBattle' or not _certain(mutations[0]):
        raise DailyPlanError('扫荡缺少成功回执，不能重发或猜测结果。')
    request=_protobuf(original,mutations[0],request=True);request.ClearField('seq')
    if request!=pb.QuickBattleRequest(**context['request']):raise DailyPlanError('扫荡请求证据不一致。')
    from assistant_service import AssistantService
    service=AssistantService(api,catalog);plan=CombatPlan(**context['plan'])
    post=sweep_postcheck(service,plan,decode(context['before'],pb.PackEventBattleInfoResponse),
        decode(context['items'],pb.ItemInfoResponse),context['wallet'],request.battle_count,_protobuf(original,mutations[0]))
    if not post['verified']:raise DailyPlanError('当前活动次数或奖励库存未能核对，保留原记录。')
    return dict(resolved=True,postcheck=post,mutation_requests_sent=0,validation='原扫荡回执、当前进度、次数和奖励库存一致；未重发扫荡。')


def resolve_event_step(cp,*,evidence,outcome,result,battle_source=None):
    """Independently validate child receipts before advancing the daily cursor."""
    from assistant_daily import summarize_daily
    from game_catalog import NameCatalog
    from assistant_daily import _protobuf
    if outcome!='completed':raise DailyPlanError('活动子操作必须核对实际结果，不能直接跳过。')
    parent=Path(cp['_checkpoint_path']).parent.resolve()
    case=dict(name='daily_run',evidence=battle_source or str(parent),daily_evidence=str(parent))
    _,step,current=bound_daily_action(case,allow_accounted=True)
    if current is None:
        step=next(s for s in cp['steps'] if s['name']==step['name'])
        verify_accounted_step(cp,step)
        return _resolve_accounted(cp,step,evidence,result)
    # Use the same loaded checkpoint object for the atomic accounting update.
    step=next(s for s in cp['steps'] if s['name']==step['name']);state=step['event_state'];current=state['current']
    original=Path(current['evidence']);recovery=Path(evidence).resolve()
    if recovery==original or recovery==parent:raise DailyPlanError('活动核对需要独立的新证据目录。')
    rows=json.loads((original/'ledger.private.json').read_text(encoding='utf-8'))
    recovered=json.loads((recovery/'ledger.private.json').read_text(encoding='utf-8'))
    mutations=[r for r in _mutations(rows) if r.get('path')!='/LoginUser']
    spent=0;checks={};catalog=NameCatalog();entry_outcome=None;settled_result=None
    if not mutations:
        if any(r.get('path')!='/LoginUser' for r in _mutations(recovered)):
            raise DailyPlanError('未开始的活动子操作不能包含新的变更。')
        checks=dict(no_game_mutations_sent=True)
    elif current['name']=='event_mini':
        from assistant_event_recovery import verify_collection_proof
        checks=verify_collection_proof(original,rows,recovery,recovered,'event_mini',parameters=current['parameters'])
    elif current['name']=='event_sweep':
        post=verify_sweep_recovery(original,rows,recovery,recovered,catalog)
        checks=post['checks'];spent=-post['resource_changes'][0]['delta']
    elif current['name']=='event_battle':
        from assistant_event_start_rejection import load_event_start_rejection,verify_event_start_rejection
        from assistant_event_round_cancellation import load_event_round_cancellation,verify_event_round_cancellation
        from assistant_event_round_cancellation import load_event_network_recovery,verify_event_network_recovery
        from assistant_event_round_cancellation import WORKER_PROOF,load_event_worker_recovery,verify_event_worker_recovery
        candidates=[(kind,load,verify) for filename,kind,load,verify in (
            ('event-start-rejection-proof.private.json','rejected',load_event_start_rejection,verify_event_start_rejection),
            ('event-round-cancellation-proof.private.json','cancelled',load_event_round_cancellation,verify_event_round_cancellation),
            ('event-network-refresh-proof.private.json','refreshed',load_event_network_recovery,verify_event_network_recovery),
            (WORKER_PROOF,'worker_refreshed',load_event_worker_recovery,verify_event_worker_recovery))
            if (recovery/filename).is_file()]
        from assistant_event_presets import RECOVERY,load_preparation,verify_preparation_recovery
        if (recovery/RECOVERY).is_file():
            def load_prepared(path,context=None):
                from event_combat import CombatPlan
                value=load_preparation(path,context=context)
                return dict(plan=CombatPlan(**value['record']['plan']))
            candidates.append(('prepared',load_prepared,verify_preparation_recovery))
        if len(candidates)>1:raise DailyPlanError('活动原入场存在冲突的恢复证明。')
        if candidates:
            entry_outcome,load,verify=candidates[0]
            bundle=load(original,context={k:cp[k] for k in ('account','data_version')})
            plan=bundle['plan']
            if (plan.event_uid,plan.stage_id)!=(current['parameters']['uid'],current['parameters']['id']):
                raise DailyPlanError('活动拒绝／取消的原关卡与日常当前动作不一致。')
            checked=verify(original,recovery,context={k:cp[k] for k in ('account','data_version')})
            checks=checked['checks']
            if (checked.get('resolved') is not True or checked.get('free_event_ap_spent')!=0
                    or checked.get('battle_completed') is not False):
                raise DailyPlanError('活动拒绝／取消尚未证明零次数影响。')
        else:
            checks,spent,settled_result=_verify_settled_event(original,recovery,recovered,current,catalog)
    else:raise DailyPlanError('活动原操作类型未核实。')
    if not checks or not all(v is True for v in checks.values()):raise DailyPlanError('活动业务后查未全部通过。')
    proof=dict(evidence=str(original),start=0,end=len(rows),ledger_hash=_digest(rows))
    recovery_proof=dict(evidence=str(recovery),start=0,end=len(recovered),ledger_hash=_digest(recovered))
    if entry_outcome:
        state.setdefault(entry_outcome+'_children',[]).append(dict(current,outcome=entry_outcome,spent=0,
            original_status=step['status'],original_result=deepcopy(step.get('result')),
            proof=proof,recovery_proof=recovery_proof,checks=checks,recovered_by=str(recovery)))
    elif mutations:
        if current['name'] in ('event_battle','event_sweep'):
            _record_resource(cp,step,'free_event_ap_spent','free_event_ap_limit','event_ap_spent',spent)
        payment=current.get('mini_payment')
        if payment:
            budget=state['mini_budgets'][payment['key']];budget['spent']+=payment['tokens'];budget['free_spent']+=payment['free']
        state['completed'].append(dict(current,spent=spent,proof=proof,recovery_proof=recovery_proof,checks=checks,recovered_by=str(recovery)))
    else:step.setdefault('unstarted_child_resets',[]).append(dict(proof=proof,index=current['index']))
    state['current']=None
    parent_rows=json.loads((parent/'ledger.private.json').read_text(encoding='utf-8'))
    start=step.get('ledger_start')
    if type(start) is not int or not 0<=start<=len(parent_rows):raise DailyPlanError('活动日常父账本范围不完整。')
    resolution=dict(checks=checks,proof=recovery_proof,operation=current['name'],resolved_at=_now())
    step_result=dict(recovery=result)
    if settled_result==2:
        # The normal _battles path ends this daily activity on a real loss.
        # Recovery must preserve that decision even though its AP cost is zero;
        # leaving the activity partial would reopen the same unbeaten stage.
        step_result.update(stopped_on_defeat=True,
            reason='本场活动挑战未获胜，已停止继续挑战；未扣免费次数，剩余次数保留。')
        step.update(reason=step_result['reason'],finished_at=resolution['resolved_at'])
    step.update(status='completed' if settled_result==2 else 'partial',resolution=resolution,result=step_result,operation_start=len(parent_rows),
        proof=dict(evidence=str(parent),start=start,end=len(parent_rows),ledger_hash=_digest(parent_rows[start:])))
    step['result_hash']=_digest(step['result']);step['mutation_count']=len(_mutations(parent_rows[start:]))
    validate_event_state(step)
    cp.setdefault('resolutions',[]).append(resolution);cp.update(status='paused',reason='当前活动原操作已核实，可继续剩余步骤。')
    _save(cp)
    return dict(operation=current['name'],outcome=entry_outcome or 'completed',step=step['name'],checks=checks,summary=summarize_daily(cp),checkpoint=cp['_checkpoint_path'])


def _verify_settled_event(original,recovery,recovered,current,catalog):
    """Keep acknowledged victory/loss recovery separate from a refused Start."""
    from assistant_daily import _protobuf
    from battle_engine.pve_resume import saved_session
    from battle_engine.native_pve import decode
    from assistant_event_combat import combat_postcheck
    from game_workflows import arena_idle
    from assistant_daily import _latest_message
    saved,plan,_,claims=saved_session(original)
    if not {'end','exit'}<=set(claims) or not arena_idle(_latest_message(recovery,recovered,'BattleVerifyState')):
        raise DailyPlanError('活动原局尚未结算退出，不能继续下一关。')
    if (plan.event_uid,plan.stage_id)!=(current['parameters']['uid'],current['parameters']['id']):
        raise DailyPlanError('原局与日常当前关卡不一致。')
    ended=pb.BattleEndResponse.FromString((original/'combat-received-end.private.pb').read_bytes())
    submitted=pb.BattleEndRequest.FromString((original/'combat-request-end.private.pb').read_bytes())
    if ended.battle_result not in (1,2) or submitted.battle_result!=ended.battle_result:
        raise DailyPlanError('活动原结算胜负未确认或与原提交不一致，保留原记录。')
    post=combat_postcheck(_proof_service(recovery,recovered,catalog),plan,
        decode(saved['before'],pb.PackEventBattleInfoResponse),saved['wallet'],ended,expected_achievements=submitted.achieve_index)
    checks=post['checks'];spent=-post['resource_changes'][0]['delta'] if post['resource_changes'] else 0
    for row in _mutations(recovered):
        if row['path']=='/LoginUser':continue
        if row['path'] not in ('/BattleStart','/BattleEnd','/BattleExit') or not _certain(row):
            raise DailyPlanError('原局恢复含未确认或无关的额外变更。')
        request=_protobuf(recovery,row,request=True);request.ClearField('seq')
        phases=[p for p in claims if p.startswith('turn-')] if row['path']=='/BattleStart' else ['end' if row['path']=='/BattleEnd' else 'exit']
        matched=False
        for phase in phases:
            saved_request=type(request).FromString((original/('combat-request-'+phase+'.private.pb')).read_bytes());saved_request.ClearField('seq')
            if request==saved_request:matched=True;break
        if not matched:raise DailyPlanError('恢复变更与原局发送凭证不一致。')
    return checks,spent,ended.battle_result


def verify_accounted_step(cp,step):
    """Only a zero-send remainder can be resumed after a bookkeeping crash."""
    validate_event_state(step)
    parent=Path(cp['_checkpoint_path']).parent
    rows=json.loads((parent/'ledger.private.json').read_text(encoding='utf-8'))
    boundary=step.get('operation_start')
    if type(boundary) is not int or not 0<=boundary<=len(rows):raise DailyPlanError('活动缺少已核实动作的账本边界。')
    if any(r.get('path')!='/LoginUser' for r in _mutations(rows[boundary:])):
        raise DailyPlanError('已核实动作之后仍有未确认变更，不能按记账中断处理。')


def _resolve_accounted(cp,step,evidence,result):
    from assistant_daily import summarize_daily
    parent=Path(cp['_checkpoint_path']).parent;recovery=Path(evidence).resolve()
    if recovery==parent:raise DailyPlanError('活动核对需要独立目录。')
    recovered=json.loads((recovery/'ledger.private.json').read_text(encoding='utf-8'))
    if _mutations(recovered):raise DailyPlanError('记账恢复不能发送游戏变更。')
    rows=json.loads((parent/'ledger.private.json').read_text(encoding='utf-8'))
    start=step.get('ledger_start')
    if type(start) is not int or not 0<=start<=len(rows):raise DailyPlanError('活动步骤账本范围无效。')
    checks=dict(completed_children_verified=True,no_unconfirmed_remainder=True)
    proof=dict(evidence=str(recovery),start=0,end=len(recovered),ledger_hash=_digest(recovered))
    step.update(status='partial',result=dict(recovery=result),proof=dict(evidence=str(parent),start=start,end=len(rows),ledger_hash=_digest(rows[start:])),
                resolution=dict(checks=checks,proof=proof),mutation_count=len(_mutations(rows[start:])))
    step['result_hash']=_digest(step['result']);cp.update(status='paused',reason='活动已核实动作保留，可继续尚未执行的部分。');_save(cp)
    return dict(operation='event_daily',outcome='completed',step=step['name'],checks=checks,summary=summarize_daily(cp),checkpoint=cp['_checkpoint_path'])
