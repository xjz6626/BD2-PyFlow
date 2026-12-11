"""Finite daily relationships; blocking dating gifts are claimed to continue.

Wallet-only AP and decoration coins are read from a new LoginUser response.
No purchase can fall back from the selected decoration-coin option to diamonds.
"""
from collections.abc import Mapping
from copy import deepcopy

import protos_pb2 as pb
from game_workflows import WorkflowFailure
from relationship_module import RelationshipService, RelationshipCondition, clone, one


def relationship_daily_options(tables):
    rows=tables.rows('DatingDefaultTable')
    row=next(iter(rows.values()),None) if isinstance(rows,Mapping) else None
    prices=[]
    if row is not None:
        for index,(kind,identifier,count) in enumerate(zip(row.PurchasePriceType,row.PurchasePriceId,row.PurchasePriceCount)):
            if kind==44 and count>0:
                prices.append(dict(price_index=index,type=44,id=int(identifier),count=int(count)))
    return dict(dating_buy_deco_available=bool(prices),dating_purchase_limit=int(row.DailyPurchaseLimit) if row is not None else 0,
                dating_deco_price=prices[0]['count'] if prices else None,dating_deco_prices=prices,
                friendship_buy_deco_available=False,friendship_buy_deco_reason='当前客户端未提供好感度次数购买接口。',
                source='DatingDefaultTable + DatingCountBuyPopupUI 0x0600D044/0x0600D048；DatingApBuy 0x06007069/0x0600706A')


def _failure(phase):
    return WorkflowFailure(phase,reconciliation_required=True)


def _refresh_wallet(assistant,relationship,phase):
    refresh=getattr(assistant.api.client,'relationship_refresh_wallet',None)
    if not callable(refresh):
        raise RelationshipCondition('消耗全部约会／好感度次数需要本次真实登录钱包，当前服务未提供刷新。')
    wallet=refresh(phase)
    if not isinstance(wallet,pb.UserDBInfo):
        raise RelationshipCondition('缺少本次登录的真实约会／好感度钱包。')
    relationship.user=clone(wallet)
    relationship.wallet_current=True
    if relationship.state is None:
        relationship.refresh()
    else:
        relationship.state.balances.update({42:wallet.dating_ap_stack,72:wallet.friendship_ap_stack,
                                           44:wallet.my_room_deco_coin})
        relationship._prepare('DatingInfo','FriendshipInfo')
    return wallet


def _make_relationship(assistant):
    relationship=RelationshipService(assistant.api,assistant.tables)
    def before_mutation():
        _operation_boundary(assistant)
        assistant.begin()
    relationship.before_mutation=before_mutation
    return relationship


def _active_step(assistant):
    checkpoint=getattr(assistant,'daily_checkpoint',None)
    if not isinstance(checkpoint,dict):return None
    active=[step for step in checkpoint.get('steps',[]) if step.get('status')=='running']
    return active[0] if len(active)==1 else None


def _operation_boundary(assistant,relationship_state=None):
    """Bind a composite step's uncertainty only to its current atomic send."""
    checkpoint=getattr(assistant,'daily_checkpoint',None)
    rows=getattr(assistant.api.client,'rows',None)
    active=_active_step(assistant)
    if active is None:return
    if relationship_state is not None:
        active['relationship_state']=deepcopy(relationship_state)
    if isinstance(rows,list):active['operation_start']=len(rows)
    from assistant_daily import _save
    _save(checkpoint)


def _confirmed_action(assistant,relationship_state=None):
    try:
        _operation_boundary(assistant,relationship_state)
    except Exception as exc:
        # The game action is verified, but a failed durable checkpoint must
        # never turn into an apparently untouched, automatically retried step.
        raise _failure('Relationship daily durable checkpoint') from exc
    assistant.pending=False


def _restore_relationship_state(assistant,kind,buy_deco):
    active=_active_step(assistant)
    state=active.get('relationship_state') if active else None
    if state is None:return None
    keys=('initial_free','initial_stacked','actual_free_dating','actual_stacked_dating',
          'actual_free_friendship','actual_stacked_friendship','deco_spent','purchased_ap','completed_actions')
    if (not isinstance(state,dict) or state.get('version')!=1 or state.get('kind')!=kind
            or state.get('buy_deco') is not buy_deco
            or any(type(state.get(key)) is not int or state[key]<0 for key in keys)
            or not isinstance(state.get('remaining_budget'),dict)
            or any(type(state['remaining_budget'].get(key)) is not int or state['remaining_budget'][key]<0
                   for key in ('free','stacked','purchases'))
            or not isinstance(state.get('events'),list) or len(state['events'])!=state['completed_actions']):
        raise RelationshipCondition('约会／好感度断点状态无效，未重新消耗次数。')
    return deepcopy(state)


def _owned_dating_rows(relationship):
    owned={c.id for c in relationship.state.costumes.costume_info}
    return sorted((r for r in relationship.tables.rows('DatingCostumeTable').values() if r.costumeId in owned),
                  key=lambda r:(r.episodeGroupId,r.id))


def _spendable(relationship,free,stacked,budget):
    if relationship.state.balances[free]>0:return budget['free']>0
    return relationship.wallet_current and relationship.state.balances.get(stacked,0)>0 and budget['stacked']>0


def _counsel_candidate(relationship,free,stacked,budget,blocked):
    if not _spendable(relationship,free,stacked,budget):return None
    owned={c.id for c in relationship.state.costumes.costume_info}
    for key,row in sorted(relationship.tables.rows('FriendshipCostumeTable').items()):
        if row.costumeId not in owned:continue
        try:
            info=one(relationship.state.friendship.friendship_info,lambda v:v.friendship_costume_id==key)
            if info is not None and info.level>=relationship.max_friendship_level(key):
                blocked[str(key)]='已达到当前好感度上限'
                continue
            for quick in (True,False):
                try:
                    return key,relationship.counseling_plan(key,quick=quick)
                except RelationshipCondition as exc:
                    blocked[str(key)]=str(exc)
        except RelationshipCondition as exc:
            blocked[str(key)]=str(exc)
    return None


def _dating_progress_action(relationship,group):
    """Keep other gifts deferred; claim only the current progression blocker."""
    action=relationship.dating_next(group,claim_rewards=False)
    if action.name!='blocked':return action
    state=relationship._dating_state(group)
    if state is None:return action
    reward=one(relationship.dating_rewards(group),lambda value:
        (value.parameters['group_id'],value.parameters['id'])==
        (state.last_message_group_id,state.last_message_id))
    if reward is None:return action
    probe=RelationshipService(relationship.api,relationship.tables)
    probe.state=deepcopy(relationship.state);probe.wallet_current=relationship.wallet_current
    probe.state.dating.reward_info.add(**reward.parameters)
    following=probe.dating_next(group,claim_rewards=False)
    return reward if following.name not in ('done','blocked') else action


def _dating_path_to_ap(relationship,group):
    """Plan only as far as the next AP-consuming chapter, without requests."""
    probe=RelationshipService(relationship.api,relationship.tables)
    probe.state=deepcopy(relationship.state);probe.wallet_current=relationship.wallet_current
    episodes=[r for r in relationship.tables.rows('DatingEpisodeTable').values() if r.groupId==group]
    messages={mid for row in episodes for mid in (row.datingMessage1,row.datingMessage2) if mid}
    limit=2*sum(len(probe._messages(mid)) for mid in messages)+len(episodes)+1
    actions=[];seen=set()
    for _ in range(limit):
        state=probe._dating_state(group)
        signature=((state.last_clear_id,state.last_message_group_id,state.last_message_id) if state else None,
                   len(probe.state.dating.reward_info))
        if signature in seen:return None
        seen.add(signature)
        action=_dating_progress_action(probe,group)
        if action.name in ('done','blocked'):return None
        actions.append(action)
        if action.name=='DatingEpisodeClear':
            if action.parameters['id']>1:return actions
            probe.state.dating.episode_info.add(group_id=group,last_clear_id=1)
        elif action.name=='DatingMessageUpdate':
            state.last_message_group_id=action.parameters['group_id'];state.last_message_id=action.parameters['id']
        elif action.name=='DatingMessageReward':
            probe.state.dating.reward_info.add(**action.parameters)
        else:return None
    return None


def _dating_candidate(relationship,budget,blocked,plan):
    # A daily AP drain must not become a tour of every owned story/post-chat.
    if not _spendable(relationship,41,42,budget):
        plan.clear();return None
    if plan.get('actions'):
        group=plan['group']
        action=_dating_progress_action(relationship,group)
        if action==plan['actions'][0]:return group,action
        plan.clear()
    candidates=[]
    for row in _owned_dating_rows(relationship):
        try:
            path=_dating_path_to_ap(relationship,row.episodeGroupId)
            if path:candidates.append((len(path),row.episodeGroupId,path))
            else:blocked[str(row.episodeGroupId)]='当前剧情无法消耗本次可用的约会次数'
        except RelationshipCondition as exc:
            blocked[str(row.episodeGroupId)]=str(exc)
    if not candidates:return None
    _,group,actions=min(candidates,key=lambda value:(value[0],value[1]))
    plan.update(group=group,actions=actions)
    return group,actions[0]


def _purchasable_target(relationship):
    """Prove a stacked AP can be spent after any required blocking gifts.

    This is a read-only replay of the same client-derived state machine, not a
    game request. Each virtual gift is recorded as claimed before continuing;
    an unfinished but otherwise locked chapter must not authorize a purchase.
    """
    for row in _owned_dating_rows(relationship):
        if row.glutalkNewCostume==1:continue
        try:
            probe=RelationshipService(relationship.api,relationship.tables)
            probe.state=deepcopy(relationship.state);probe.wallet_current=True
            probe.state.balances.update({41:0,42:1})
            if _dating_path_to_ap(probe,row.episodeGroupId):return True
        except (RelationshipCondition,ValueError,KeyError):
            continue
    return False


def _verify_ap(assistant,relationship,kind,before_free,before_stack,phase):
    free,stacked=(41,42) if kind=='dating' else (71,72)
    if before_free>0:
        if relationship.state.balances[free]!=before_free-1:
            raise _failure(phase+' free AP delta')
        paid_free,paid_stack=1,0
    else:
        _refresh_wallet(assistant,relationship,phase+'-stack-postcheck')
        if relationship.state.balances[free]!=0 or relationship.state.balances[stacked]!=before_stack-1:
            raise _failure(phase+' stacked AP delta')
        paid_free,paid_stack=0,1
    return paid_free,paid_stack


def run_daily_relationships(assistant,kind='dating',buy_deco=False,stopped=None,*,budget_remaining=None):
    """Use only bounded existing AP plus explicit decoration-coin purchases."""
    if kind not in ('dating','friendship') or type(buy_deco) is not bool:
        raise ValueError('Unknown relationship daily mode')
    if kind=='friendship' and buy_deco:
        raise RelationshipCondition('当前客户端未提供好感度次数购买接口。')
    restored=_restore_relationship_state(assistant,kind,buy_deco)
    relationship=_make_relationship(assistant)
    _refresh_wallet(assistant,relationship,'daily-'+kind+'-before')
    free,stacked=(41,42) if kind=='dating' else (71,72)
    current_free=int(relationship.state.balances[free]);current_stack=int(relationship.state.balances[stacked])
    initial_free=restored['initial_free'] if restored else current_free
    initial_stack=restored['initial_stacked'] if restored else current_stack
    budget=dict(free=current_free,stacked=current_stack)
    options=relationship_daily_options(assistant.tables)
    remaining_purchases=max(0,options['dating_purchase_limit']-relationship.state.dating.daily_purchase_count) if buy_deco else 0
    if restored:
        for key in ('free','stacked'):budget[key]=min(budget[key],restored['remaining_budget'][key])
        remaining_purchases=min(remaining_purchases,restored['remaining_budget']['purchases'])
    if budget_remaining is not None:
        if not isinstance(budget_remaining,dict) or any(type(budget_remaining.get(k)) is not int or budget_remaining[k]<0 for k in ('free','stacked','purchases')):
            raise ValueError('Invalid remaining relationship budget')
        budget['free']=min(budget['free'],budget_remaining['free'])
        budget['stacked']=min(budget['stacked'],budget_remaining['stacked'])
        remaining_purchases=min(remaining_purchases,budget_remaining['purchases'])
    should_stop=stopped or getattr(assistant,'stopped',lambda:False)
    events=restored['events'] if restored else [];blocked={};stopped_early=False
    spent_free=restored['actual_free_'+kind] if restored else 0
    spent_stack=restored['actual_stacked_'+kind] if restored else 0
    deco_spent=restored['deco_spent'] if restored else 0
    purchased=restored['purchased_ap'] if restored else 0
    def checkpoint_state():
        return dict(version=1,kind=kind,buy_deco=buy_deco,initial_free=initial_free,initial_stacked=initial_stack,
            remaining_budget=dict(budget,purchases=remaining_purchases),
            actual_free_dating=spent_free if kind=='dating' else 0,actual_stacked_dating=spent_stack if kind=='dating' else 0,
            actual_free_friendship=spent_free if kind=='friendship' else 0,actual_stacked_friendship=spent_stack if kind=='friendship' else 0,
            deco_spent=deco_spent,purchased_ap=purchased,completed_actions=len(events),events=events)
    def report_progress(force=False):
        checkpoint=getattr(assistant,'daily_checkpoint',None);active=_active_step(assistant)
        callback=getattr(assistant,'progress',None)
        if not isinstance(checkpoint,dict) or active is None or not callable(callback):return
        if not force and len(events)%10:return
        label='消耗约会次数' if kind=='dating' else '消耗好感度咨询次数'
        label+=' · 已消耗 '+str(spent_free+spent_stack)+' 次 · 剩余 '+str(budget['free']+budget['stacked'])+' 次'
        if kind=='dating' and remaining_purchases:label+=' · 可购 '+str(remaining_purchases)+' 次'
        if kind=='dating':label+=' · 已推进 '+str(sum(e.get('action')=='DatingMessageUpdate' for e in events))+' 条对话'
        callback(checkpoint['steps'].index(active),len(checkpoint['steps']),label,'running')
    _operation_boundary(assistant,checkpoint_state())
    report_progress(True)
    reason='';watchdog=20000;dating_plan={}
    while len(events)<watchdog:
        if should_stop():stopped_early=True;reason='已在核实完成的动作之间停止';break
        if not relationship.wallet_current and (budget['stacked']>0 or remaining_purchases>0):
            _refresh_wallet(assistant,relationship,'daily-'+kind+'-wallet-refresh')
        relationship._prepare('DatingInfo' if kind=='dating' else 'FriendshipInfo')
        if kind=='friendship':
            candidate=_counsel_candidate(relationship,free,stacked,budget,blocked)
        else:
            candidate=_dating_candidate(relationship,budget,blocked,dating_plan)
        if candidate is None:
            if (kind=='dating' and buy_deco and remaining_purchases>0 and not budget['free'] and not budget['stacked']
                    and _purchasable_target(relationship)):
                if not options['dating_deco_prices']:
                    reason='当前设计表没有装饰币购买约会次数的支付选项';break
                _refresh_wallet(assistant,relationship,'daily-dating-buy-before')
                current_limit=max(0,options['dating_purchase_limit']-relationship.state.dating.daily_purchase_count)
                if current_limit<=0:reason='已达到今日约会次数购买上限';break
                price=options['dating_deco_prices'][0]
                before_coin=int(relationship.state.balances[44]);before_stack=int(relationship.state.balances[42]);before_free=int(relationship.state.balances[41])
                if before_coin<price['count']:reason='装饰币不足，未改用钻石';break
                event=relationship.buy_dating_ap(1,price_index=price['price_index'])
                _refresh_wallet(assistant,relationship,'daily-dating-buy-after')
                if (relationship.state.balances[44]!=before_coin-price['count'] or relationship.state.balances[42]!=before_stack+1
                        or relationship.state.balances[41]!=before_free):
                    raise _failure('DatingApBuy actual wallet delta')
                budget['stacked']+=1;purchased+=1;remaining_purchases-=1;deco_spent+=price['count']
                events.append(dict(action='DatingApBuy',**event))
                _confirmed_action(assistant,checkpoint_state());dating_plan.clear();report_progress(True);continue
            reason=('次数已耗尽' if budget['free']+budget['stacked']==0 else
                    '所有当前可用目标均已完成、达到上限或不可继续，剩余次数未消耗')
            break
        target,action=candidate
        before_free=int(relationship.state.balances[free]);before_stack=int(relationship.state.balances.get(stacked,0))
        consumes=kind=='friendship' or action.name=='DatingEpisodeClear' and action.parameters['id']>1
        if kind=='friendship':
            event=relationship.counsel(target,quick=action.parameters['is_quick'],session_id=action.parameters['session_id'],select_index=action.parameters['select_index'])
            event=dict(action='FriendshipCounseling',**event)
        else:
            previous=relationship.state.dating.SerializeToString(deterministic=True)
            event=relationship._execute_dating(target,action)
            if previous==relationship.state.dating.SerializeToString(deterministic=True):raise _failure('Dating daily progress did not advance')
            if action.name=='DatingMessageReward':relationship.wallet_current=False
        if consumes:
            paid_free,paid_stack=_verify_ap(assistant,relationship,kind,before_free,before_stack,'daily-'+kind)
            budget['free']-=paid_free;budget['stacked']-=paid_stack
            spent_free+=paid_free;spent_stack+=paid_stack
        events.append(event)
        _confirmed_action(assistant,checkpoint_state())
        if kind=='dating':
            if dating_plan.get('actions') and dating_plan['actions'][0]==action:dating_plan['actions'].pop(0)
            if consumes:dating_plan.clear()
        report_progress(consumes or kind=='dating' and action.name=='DatingMessageReward')
    else:
        raise _failure('Relationship daily progress watchdog exceeded')
    _refresh_wallet(assistant,relationship,'daily-'+kind+'-final')
    remaining_free=int(relationship.state.balances[free]);remaining_stack=int(relationship.state.balances[stacked])
    blocking_gifts=sum(event.get('action')=='DatingMessageReward' for event in events)
    summary=dict(exhausted=remaining_free+remaining_stack==0,remaining_free=remaining_free,remaining_stacked=remaining_stack,
                 completed_actions=len(events),purchased_ap=purchased,stop_reason=reason,stopped=stopped_early,
                 remaining_budget=dict(budget,purchases=remaining_purchases),blocking_gifts_claimed=blocking_gifts)
    result=dict(kind=kind,actual_free_dating=spent_free if kind=='dating' else 0,actual_stacked_dating=spent_stack if kind=='dating' else 0,
                actual_free_friendship=spent_free if kind=='friendship' else 0,actual_stacked_friendship=spent_stack if kind=='friendship' else 0,
                deco_spent=deco_spent,summary=summary,events=events,blocked_targets=blocked,
                initial_free=initial_free,initial_stacked=initial_stack,claims_deferred=blocking_gifts==0,
                other_claims_deferred=True,claim_policy='blocking_gifts_immediate_other_claims_last',
                inline_rewards='约会遇到阻塞剧情的聊天礼物时先领取并继续；其他独立领取仍在日常末尾执行。')
    if not events:result.update(skipped=True,reason=reason)
    return assistant.verified('daily_'+kind,result,checks=['current_ap_baseline','per_action_progress_verified','free_then_stacked_ap','explicit_deco_currency_only','only_blocking_gifts_claimed_early'])


def claim_daily_relationship_rewards(assistant,stopped=None):
    """Claim only already-read dating gifts; never advance a story or consume AP."""
    relationship=_make_relationship(assistant)
    relationship.refresh()
    candidates=[];seen=set();blocked={}
    for row in _owned_dating_rows(relationship):
        try:
            for action in relationship.dating_rewards(row.episodeGroupId):
                key=(action.parameters['group_id'],action.parameters['id'])
                if key not in seen:candidates.append((row.episodeGroupId,action));seen.add(key)
        except RelationshipCondition as exc:blocked[str(row.episodeGroupId)]=str(exc)
    events=[];should_stop=stopped or getattr(assistant,'stopped',lambda:False);stopped_early=False
    for group,action in candidates:
        if should_stop():stopped_early=True;break
        relationship._prepare('DatingInfo')
        if action not in relationship.dating_rewards(group):continue
        events.append(relationship._execute_dating(group,action))
        _confirmed_action(assistant)
    result=dict(claimed_count=len(events),events=events,blocked_targets=blocked,
                summary=dict(completed_actions=len(events),stopped=stopped_early,stop_reason='已停止' if stopped_early else '已领取当前已读聊天礼物'),
                claims_only=True)
    if not events:result.update(skipped=True,reason='当前没有已读且未领取的聊天礼物')
    return assistant.verified('relationship_claim',result,checks=['read_message_rewards_only','no_ap_consumption','no_story_progress'])
