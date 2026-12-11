"""Evidence-bound recovery for a rejected sweep, including legacy pending."""
import hashlib
import json
from pathlib import Path
import re

import protos_pb2 as pb
from assistant_resources import hunt_currency, free_balances
from game_workflows import require


class RecoveryCondition(ValueError):
    pass


def arena_match_verified(state, engine_type):
    from arena_rules import arena_verified_match
    return (arena_verified_match(state) or
            engine_type == pb.BATTLE_ENGINE_V2 and
            state.SerializeToString(deterministic=True) == pb.BattleVerifyStateResponse(state=3).SerializeToString())


def arena_finish(provider, matched, state, *, client_verified_skip):
    from arena_rules import arena_verified_match
    return (provider.client_skip(matched, state)
            if client_verified_skip and arena_verified_match(state) else provider(matched, state))


def read_rows(case):
    path=Path(case.get('evidence',''))/'ledger.private.json'
    return json.loads(path.read_text(encoding='utf-8')) if path.is_file() else []


def arena_not_started(case,readonly):
    """A durable empty/read-only journal proves no arena mutation was attempted."""
    if not case or case.get('name') not in ('arena','arena_batch'):
        return False
    ledger=Path(case.get('evidence',''))/'ledger.private.json'
    if not ledger.is_file():return False
    rows=json.loads(ledger.read_text(encoding='utf-8'))
    return isinstance(rows,list) and all(isinstance(row,dict) and
        (row.get('path','').lstrip('/') in readonly or row.get('path')=='/LoginUser') for row in rows)


def operation_rows(case, operation):
    """Limit a composite failure to its durably identified interrupted step."""
    rows=read_rows(case)
    directory=Path(case.get('daily_evidence',case.get('evidence','')))
    if case.get('name') not in ('daily_run','daily_resume') or not (directory/'daily-checkpoint.private.json').is_file():
        return rows
    from assistant_daily import load_daily_checkpoint,DailyPlanError
    try:
        checkpoint=load_daily_checkpoint(directory)
        if Path(checkpoint['_checkpoint_path']).parent.resolve()!=directory.resolve():
            raise DailyPlanError('已有更新的日常续跑记录，请核对最新步骤。')
        steps=[s for s in checkpoint['steps'] if s['status'] in ('running','uncertain')]
        if len(steps)!=1:raise DailyPlanError('缺少唯一的日常中断步骤。')
        step=steps[0]
        actual='arena' if step['name']=='arena' else 'hunt' if step['name'] in ('daily_hunt','daily_torch') else 'missions' if step['name'] in ('daily','weekly','events','passes','daily_event_rewards') else 'event_collection' if step['name'] in ('cafeteria','statue','tower','attendance','fishing_claim') else None
        if actual!=operation:raise DailyPlanError('日常中断步骤与核对操作不一致。')
        if case.get('daily_evidence'):
            child=Path(case.get('evidence','')).resolve()
            current=(step.get('arena_state') or {}).get('current') or {}
            if operation!='arena' or not child.is_relative_to(directory.resolve()) or str(child)!=str(Path(current.get('evidence','')).resolve()):
                raise DailyPlanError('日常子对局与当前检查点不一致。')
            return rows
        proof=step.get('proof') or {}
        start=step.get('operation_start',proof.get('start',step.get('ledger_start')))
        end=proof.get('end',len(rows))
        if type(start) is not int or type(end) is not int or not 0<=start<=end<=len(rows):
            raise DailyPlanError('缺少可信的日常步骤账本范围。')
        return rows[start:end]
    except (DailyPlanError,ValueError,OSError,KeyError,TypeError) as exc:
        raise RecoveryCondition('日常步骤账本范围未确认，继续保留锁。') from exc


def recovery_descriptor(case, readonly):
    if not case:
        return None
    from assistant_permanent_combat import OPERATIONS as PERMANENT_OPERATIONS
    if case.get('name') in PERMANENT_OPERATIONS:
        from assistant_permanent_recovery import permanent_recovery_status
        return dict(operation='permanent',label='核对常驻周期挑战原操作',action='permanent_check',
                    resume_action='permanent_resume',resume_label='继续常驻挑战原操作',
                    cancel_action='permanent_cancel',cancel_label='放弃原场（不结算胜利）',
                    **permanent_recovery_status(case))
    if case.get('name')=='dispatch_manage':
        return dict(operation='field',label='核对原派遣领取与重新派遣',action='field_check',can_resume=False)
    if case.get('name') in ('field_talent','field_research','field_reward','field_research_talent'):
        return dict(operation='field_talent',label='核对原地图天赋、调查与宝箱',action='field_talent_check',can_resume=False)
    if case.get('name')=='crafting_plan':
        return dict(operation='crafting_plan',label='核对原制作与炼金计划',action='crafting_plan_check',can_resume=False)
    if case.get('name') in ('arcade_play','daily_arcade'):
        return dict(operation='arcade',label='核对原街机结束与任务进度',action='arcade_check',can_resume=False)
    if case.get('name') in ('growth_plan','inventory_loadout'):
        name=case['name']
        return dict(operation=name,label='核对原养成／配装计划',action=name+'_check',can_resume=False)
    if case.get('name')=='equip_main_option':
        return dict(operation='equip_main',label='核对专武首条主属性切换',action='equip_main_check',can_resume=False)
    if case.get('name')=='equipment_economy':
        return dict(operation='equipment_economy',label='核对经济强化与分解原操作',action='equipment_economy_check',can_resume=False)
    if case.get('name')=='shop_buy':
        return dict(operation='shop',label='核对原商店兑换结果',action='shop_check',can_resume=False)
    if case.get('name') in ('equip_refine','equip_refine_auto','equip_refine_confirm'):
        return dict(operation='refinement',label='核对属性精炼与候选结果',action='refine_check',can_resume=False)
    if case.get('name')=='smelt':
        return dict(operation='smelting',label='核对强化级别精炼原结果与消耗',action='smelt_check',can_resume=False)
    try:
        from assistant_exploration import exploration_battle_case
        canonical=exploration_battle_case(case)
        from exploration_battle_recovery import exploration_battle_recovery_status
        return dict(operation='exploration_battle',label='核对每周探索原战斗',action='exploration_battle_check',
                    resume_action='exploration_battle_resume',resume_label='继续每周探索原战斗',
                    cancel_action='exploration_battle_cancel',cancel_label='核对并取消未开始的探索原场',
                    source_evidence=canonical.get('exploration_root'),
                    quest_id=(case.get('parameters')or{}).get('quest_id')if case.get('name')=='exploration_quest'else None,
                    pack_id=(case.get('parameters')or{}).get('pack_id')if case.get('name')=='exploration_quest'else None,
                    **exploration_battle_recovery_status(case))
    except (ValueError,OSError,KeyError,TypeError):
        pass
    from assistant_routine_tasks import ACTIONS as ROUTINE_ACTIONS, routine_case
    if case.get('name') in {*ROUTINE_ACTIONS,'exploration_quest'}:
        manual=case.get('name')=='exploration_quest'
        return dict(operation='routine_tasks',label='核对手动探索原动作'if manual else'核对日周常原动作',action='routine_check',
            can_resume=manual,resume_action='exploration_quest_resume',resume_label='核对后继续所选探索链',
            **(dict(source_evidence=case.get('evidence'),quest_id=(case.get('parameters')or{}).get('quest_id'),
                pack_id=(case.get('parameters')or{}).get('pack_id'))if manual else{}))
    if case.get('name') in ('daily_run','daily_resume'):
        try:
            from assistant_arcade import arcade_case
            arcade_case(case)
            return dict(operation='arcade',label='核对日常街机原局与任务进度',action='arcade_check',can_resume=False)
        except (RecoveryCondition,ValueError,OSError,KeyError,TypeError):
            pass
        try:
            routine_case(case)
            return dict(operation='routine_tasks',label='核对中断的日周常原动作',action='routine_check',can_resume=False)
        except (RecoveryCondition,ValueError,OSError,KeyError,TypeError):
            pass
    if case.get('name') in ('daily_run','daily_resume'):
        try:
            from assistant_daily_events import canonical_event_case
            case=canonical_event_case(case)
        except (ValueError,OSError,KeyError,TypeError):pass
    mutations=[r for r in read_rows(case) if r.get('path','').lstrip('/') not in readonly and r.get('path')!='/LoginUser']
    path=mutations[-1].get('path') if mutations else None
    if case.get('daily_step') in ('daily_event_battle','daily_event_mini'):
        try:
            from assistant_daily_events import bound_daily_action
            _,_,current=bound_daily_action(case,allow_accounted=True)
            if current is None:
                return dict(operation='event_collection',label='核对日常活动记账进度',action='events_check',can_resume=False)
            child_rows=read_rows(dict(evidence=current['evidence']))
            from assistant_event_presets import preparation_only
            if current['name']=='event_battle' and preparation_only(current['evidence'],child_rows,readonly):
                return dict(operation='event_collection',label='核对活动预设换队状态',action='events_check',can_resume=False)
            if not [r for r in child_rows if r.get('path','').lstrip('/') not in readonly and r.get('path')!='/LoginUser']:
                return dict(operation='event_collection',label='核对尚未开始的日常活动操作',action='events_check',can_resume=False)
            if current['name']=='event_battle':
                from battle_engine.pve_resume import recovery_status
                return dict(operation='event_combat',label='核对日常活动原局',action='combat_check',
                    resume_action='combat_resume',resume_label='继续日常活动原局',**recovery_status(current['evidence']))
            return dict(operation='event_collection',label='核对日常活动扫荡／小游戏',action='events_check',can_resume=False)
        except (ValueError,OSError,KeyError,TypeError):
            return dict(operation='event_daily',label='日常活动原操作证据不完整，请查看操作记录',action=None,can_resume=False)
    if case.get('name') in ('event_battle','monster_hunt'):
        from assistant_event_presets import preparation_only
        if case['name']=='event_battle' and preparation_only(case['evidence'],read_rows(case),readonly):
            return dict(operation='event_collection',label='核对活动预设换队状态',action='events_check',can_resume=False)
        from battle_engine.pve_resume import recovery_status
        return dict(operation='event_combat',label='核对活动挑战／魔兽原局',action='combat_check',
                    resume_action='combat_resume',resume_label='继续原活动／魔兽战斗',
                    **recovery_status(case.get('evidence','')))
    if case.get('name') in ('event_story','event_shop_buy','event_mini','event_sweep','cafeteria','statue','tower','attendance','fishing_claim'):
        return dict(operation='event_collection',label='核对活动／收菜操作结果',action='events_check',can_resume=False)
    from assistant_event_recovery import CAPTURE_ACTIONS
    if case.get('name') in CAPTURE_ACTIONS:
        return dict(operation='event_collection', label='核对原操作回执和当前状态', action='events_check', can_resume=False)
    if case.get('name') in ('daily_run','daily_resume'):
        from assistant_daily_equipment import pending_equipment_step
        try:
            if pending_equipment_step(case):
                return dict(operation='daily_equipment',label='核对中断的日常装备操作',action='events_check',can_resume=False)
        except (ValueError,OSError,KeyError,TypeError):
            pass
        try:
            from assistant_event_recovery import collection_case
            collection_case(case)
            return dict(operation='event_collection',label='核对中断的日常收菜结果',action='events_check',can_resume=False)
        except (RecoveryCondition,ValueError,OSError,KeyError,TypeError):
            pass
    if path=='/HuntDispatch' or case.get('name')=='hunt':
        return dict(operation='hunt',label='核对副本扫荡状态',action='hunt_check',can_resume=False)
    if path in ('/MissionClear','/PassReward'):
        return dict(operation='missions',label='核对任务拒绝状态',action='missions_check',can_resume=False)
    if (path in ('/PvpBattleMatching','/PvpBattleEnd','/BattleExit') or case.get('name') in ('arena','arena_batch')
            or case.get('daily_step')=='arena' and case.get('daily_evidence')):
        from battle_engine.resume import recovery_status
        status=recovery_status(case.get('evidence',''))
        return dict(operation='arena',label='核对竞技场状态',action='arena_check',**status)
    return dict(operation=case.get('name','unknown'),label='此操作尚无满足证据条件的自动核对流程；请查看步骤与私有证据',action=None,can_resume=False)


def reconcile_hunt(api, case, history, catalog, readonly):
    rows=operation_rows(case,'hunt')
    mutations=[r for r in rows if r.get('path','').lstrip('/') not in readonly and r.get('path')!='/LoginUser']
    if len(mutations)!=1 or mutations[0].get('path')!='/HuntDispatch':
        raise RecoveryCondition('扫荡账本包含其他变更或缺少单发记录，不能自动解锁。')
    row=mutations[0];t=row.get('transport',{})
    if row.get('status')!='returned' or t.get('http_status')!=200 or t.get('error_type')!=-18:
        raise RecoveryCondition('没有已确认的扫荡恢复时钟拒绝；结果不明时继续保留锁，不会重发。')
    match=re.fullmatch(r"User's charge cost time has not yet been reset\.\s*\(elementType: (21|32), lastChargeTime: ([\d :\-]+)\)",t.get('error_message',''))
    if not match:
        raise RecoveryCondition('本次业务码缺少对应的原始扫荡诊断，不能按其他请求的 -18 解释或解锁。')
    directory=Path(case['evidence'])
    request=pb.HuntDispatchRequest.FromString((directory/(row['prefix']+'.request.private.pb')).read_bytes())
    design=catalog.tables.rows('HuntDispatchTable').get((request.hunt_dispatch_group_id,request.hunt_dispatch_id))
    if design is None or hunt_currency(design,catalog.tables)!=int(match[1]):
        raise RecoveryCondition('扫荡参数与诊断资源类型不一致，继续保留锁。')
    prior=next((r for r in reversed(rows[:rows.index(row)]) if r.get('path')=='/HuntDispatchInfo' and r.get('decoded')),None)
    if prior is None:
        raise RecoveryCondition('缺少扫荡前状态，不能自动解除锁。')
    before=pb.HuntDispatchInfoResponse.FromString((directory/(prior['prefix']+'.response.private.pb')).read_bytes())
    # Legacy job had no inventory preflight. Reuse the user's actual immediately
    # preceding current-page read, never a captured account fixture.
    candidates=[j for j in history if j.get('state')=='succeeded' and j.get('started_at','')<case.get('started_at','')]
    candidates.sort(key=lambda j:j.get('started_at',''),reverse=True)
    item_before=None;source=None
    local=next((r for r in reversed(rows[:rows.index(row)]) if r.get('path')=='/ItemInfo' and r.get('decoded')),None)
    if local:
        item_before=pb.ItemInfoResponse.FromString((directory/(local['prefix']+'.response.private.pb')).read_bytes())
        source=str(directory)
    else:
        for job in candidates:
            if job.get('name')=='login':break
            candidate=Path(job.get('evidence',''))
            for r in reversed(read_rows(dict(evidence=str(candidate)))):
                if r.get('path')=='/ItemInfo' and r.get('decoded'):
                    item_before=pb.ItemInfoResponse.FromString((candidate/(r['prefix']+'.response.private.pb')).read_bytes())
                    source=str(candidate);break
            if item_before is not None:break
    if item_before is None:
        raise RecoveryCondition('缺少同一次显式登录后、失败前的库存证据；不会仅凭业务码解除锁。')
    current=require(api.call('HuntDispatchInfo'),'HuntDispatchInfo reconciliation')
    items=require(api.call('ItemInfo'),'ItemInfo reconciliation')
    clock=require(api.call('ChargeCostInfo',element_type=[int(match[1])]),'ChargeCostInfo reconciliation')
    equal=lambda a,b:a.SerializeToString(deterministic=True)==b.SerializeToString(deterministic=True)
    if not equal(before,current) or not equal(item_before,items):
        raise RecoveryCondition('当前扫荡或库存与失败前证据不一致，继续保留锁；不会重发扫荡。')
    balances=free_balances(clock)
    if int(match[1]) not in balances:
        raise RecoveryCondition('当前资源恢复状态尚未确认，继续保留锁。')
    checks=dict(original_evidence=str(directory),inventory_before_evidence=source,
                request_sha256=hashlib.sha256(request.SerializeToString()).hexdigest(),business_code=-18,
                currency=int(match[1]),hunt_state_unchanged=True,inventory_unchanged=True,
                current_free=balances[int(match[1])],mutation_requests_sent=0,
                decision='明确的原始时钟拒绝 + 相同扫荡状态 + 同次登录前查库存一致；只读恢复时钟后解除锁')
    (Path(api.client.directory)/'hunt-reconciliation.private.json').write_text(json.dumps(checks,ensure_ascii=False,indent=2),encoding='utf-8')
    return dict(message='已核对这次扫荡的原始时钟拒绝，当前扫荡状态与失败前库存一致；恢复时钟已刷新，安全解除锁。未重发扫荡。',checks=checks)
