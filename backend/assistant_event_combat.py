"""Current-schedule event challenge and monster-hunt execution adapters."""
from pathlib import Path
import hashlib
import json

import protos_pb2 as pb
from battle_engine.inputs import clone
from battle_engine.native_pve import NativePveDriver, runtime_input, selected_queues, validate_host, encoded
from event_combat import (EVENT_MODE, PRACTICE_MODE, EventCombatFlow, event_plan,
                          hunt_plan, validate_hunt_teams)
from game_workflows import WorkflowFailure, WorkflowPrecondition, BattleTeamPrecondition
from battle_charge import initialize_battle_charge_costs


def stage_key(row):return row.event_uid, row.group_id, row.id


def event_pack_context(service, plan):
    """Restore the owned hidden pack after the managed wallet login.

    EventBattleUI D2B7 enters the hub's hidden pack before BattleEnter.
    PackManager 2036/2037 loads an already-owned pack; Common EnterPack 192AA
    reads objects, traps and in-game state before entering its first battle.
    Sweeps use D2B8 and do not take this entry path.
    """
    packs=service.read('PackInfo')
    owned=[r for r in packs.pack_info if r.id==plan.pack_id]
    if len(owned)!=1 or owned[0].is_retry:
        raise WorkflowPrecondition('当前活动隐藏卡带的唯一持有状态未确认，未进入战斗。')
    objects=service.read('FieldObjectInfo',pack_id=plan.pack_id)
    traps=service.read('FieldTrapInfo',pack_id=plan.pack_id,map_id=0)
    state=service.read('PackInGameInfo',pack_id=plan.pack_id)
    if state.has_active_battle:
        raise WorkflowPrecondition('活动隐藏卡带仍有未处理的原战斗，请先核对原局。')
    return dict(pack_id=plan.pack_id,pack_info=encoded(packs),field_objects=encoded(objects),
                field_traps=encoded(traps),pack_state=encoded(state))


def combat_postcheck(service, plan, before, wallet, ended, *, expected_achievements=None):
    if plan.mode == EVENT_MODE:
        row=service.tables.get('PackEventBattleTable',(plan.group_id,plan.stage_id))
        after=service.read('PackEventBattleInfo',event_uid=[plan.event_uid])
        current=next((r for r in after.info if stage_key(r)==(plan.event_uid,plan.group_id,plan.stage_id)),None)
        receipt=ended.pack_event_battle_info
        checks=dict(stage_identity=ended.battle_result!=1 or stage_key(receipt)==(plan.event_uid,plan.group_id,plan.stage_id),
            stage_progress=ended.battle_result!=1 or current is not None and set(receipt.battle_challenge_index)<=set(current.battle_challenge_index))
        observed={stage_key(r):r for r in after.info}
        checks['previous_progress_preserved']=all(stage_key(r) in observed and
            set(r.battle_challenge_index)<=set(observed[stage_key(r)].battle_challenge_index) for r in before.info)
        if expected_achievements is not None:
            checks['computed_achievements_confirmed']=ended.battle_result!=1 or set(expected_achievements)<=set(receipt.battle_challenge_index)
        resource=None
        if wallet is not None:
            refresh=getattr(service.api.client,'event_refresh_wallet',None)
            current_wallet=refresh('combat-after') if callable(refresh) else None
            if not isinstance(current_wallet,pb.UserDBInfo):raise WorkflowFailure('活动次数结算后钱包未取得。',reconciliation_required=True)
            spent=wallet['free']-current_wallet.event_ap_free
            # Original 1912B only consumes EventApCount on a blue victory.
            checks['free_payment_exact']=spent==(row.eventApCount if ended.battle_result==1 else 0)
            checks['stacked_ap_untouched']=current_wallet.event_ap_stack==wallet['stack']
            resource=dict(type=30,name='免费活动次数',before=wallet['free'],after=current_wallet.event_ap_free,delta=-spent)
        return dict(verified=all(checks.values()),checks=checks,resource_changes=[resource] if resource else [],progress=service.export(after))
    after=service.read('MonsterHuntUserInfo').monster_hunt_user_info
    checks=dict(season=after.season==plan.season and after.monster_hunt_id==plan.monster_hunt_id)
    if plan.mode==PRACTICE_MODE:
        checks['practice_progress_unchanged']=after.SerializeToString(deterministic=True)==before.SerializeToString(deterministic=True)
    else:
        receipt=ended.monster_hunt_user_info
        checks['settlement_identity']=receipt.season==plan.season and receipt.monster_hunt_id==plan.monster_hunt_id
        checks['progress_matches_receipt']=all(getattr(after,k)==getattr(receipt,k) for k in ('level','start_hp','current_level_highest_damage','daily_highest_damage'))
        checks['level_not_decreased']=after.level>=before.level
    return dict(verified=all(checks.values()),checks=checks,progress=service.export(after))


def normal_team(tables, deck, characters, costumes):
    chars = {r.inven_index: r for r in characters.char_info}
    outfits = {r.inven_index: r for r in costumes.costume_info}
    active = [r for r in deck.deck_info if r.position >= 0]
    if not 1 <= len(active) <= 5 or len({r.position for r in active}) != len(active):
        raise BattleTeamPrecondition('formation')
    if len({r.sequence for r in active}) != len(active) or any(r.sequence < 1 for r in active):
        raise BattleTeamPrecondition('sequence')
    seen = set()
    for entry in active:
        char = chars.get(entry.char_inven_index)
        if char is None or entry.position not in range(12):
            raise BattleTeamPrecondition('character')
        char_table = tables.get('CharTable', char.id)
        unique = char_table.uniqueCharId
        costume = outfits.get(char.use_costume)
        if unique in seen:
            raise BattleTeamPrecondition('duplicate')
        if costume is None:
            temporary = (char.expiry_time > 0 or getattr(char_table,'type',0) == 1
                         or getattr(char_table,'usePackTemporary',0) > 0)
            raise BattleTeamPrecondition('temporary' if temporary else 'costume')
        if tables.get('CostumeTable', costume.id).useUniqueCharId != unique:
            raise BattleTeamPrecondition('ownership')
        # Event battles use hidden packs. Original manager 6B9/PackManager2068
        # initialize at max HP, including characters down in the story pack.
        seen.add(unique)
    return (pb.MonsterHuntDeckDBInfo(team=1, deck_info=active),)


class CombatAdapter:
    def __init__(self, service):
        self.s, self.tables, self.catalog = service, service.tables, service.catalog

    def text(self, table, ident, fallback):return self.catalog.text(table, ident)[0] or fallback

    def challenge_goals(self, deck):
        goals=[]
        for i,ident in enumerate(deck.bonusPointLocalTextId):
            text=self.text('LocalTextTable',ident,f'挑战 {i+1}')
            first=deck.bonusPointValue1[i] if i<len(deck.bonusPointValue1) else None
            second=deck.bonusPointValue2[i] if i<len(deck.bonusPointValue2) else None
            for number,value in enumerate((first,second)):
                if value is not None:text=text.replace('{'+str(number)+'}',str(value))
            goals.append(text)
        return goals

    def stages(self, info, hubs, progress, now):
        from assistant_event_presets import enemy_elements, ELEMENTS, BEATS
        cleared = {stage_key(r): r for r in progress.info}
        entries = []
        for schedule in info.event_schedule_info:
            if schedule.event_type != pb.EVENT_BATTLE or schedule.end_date <= now:
                continue
            linked = [h for h in hubs.event_hub_info if any(schedule.id in s.event_uid for s in h.setting_info)]
            if len(linked) != 1:
                continue
            group = self.tables.rows('PackEventBattleGroupTable').get(schedule.event_id)
            title = self.text('LocalTextTable', group.eventNameLocalTextId, f'战斗组 {schedule.event_id}') if group else f'战斗组 {schedule.event_id}'
            rows = sorted((r for r in self.tables.rows('PackEventBattleTable').values() if r.groupId == schedule.event_id), key=lambda r: r.id)
            for index, row in enumerate(rows):
                key = schedule.id, row.groupId, row.id
                done = cleared.get(key)
                reason, deck = '', None
                try:
                    _, _, deck = event_plan(self.tables, schedule, row.id, linked[0], now=now)
                    # Original EventBattleUI unlocks the next saved stage;
                    # never infer difficulty from a stage-number threshold.
                    if index and done is None and (schedule.id, row.groupId, rows[index-1].id) not in cleared:
                        reason = '请先通关本组前一关'
                except (ValueError, KeyError, WorkflowPrecondition) as exc:
                    reason = str(exc)
                challenges = list(done.battle_challenge_index) if done is not None else []
                settings = [s for s in linked[0].setting_info if schedule.id in s.event_uid]
                sweepable = bool(not reason and done is not None and row.quickBattlePossible == 1 and
                    deck is not None and set(challenges) == set(range(len(deck.bonusRewardId))))
                attributes,attribute_reason={},''
                if deck is not None:
                    try:attributes=enemy_elements(self.tables,deck)
                    except (WorkflowPrecondition,KeyError,ValueError):
                        attribute_reason='当前关卡敌方属性无法确认，请更新匹配的设计数据后挑战；扫荡资格独立核对。'
                entries.append(dict(uid=schedule.id, group_id=row.groupId, id=row.id,
                    hub_uid=linked[0].uid, slot=settings[0].slot if len(settings)==1 else -1,
                    name=f'{title} · {row.id}', group_name=title, power=row.battlePower,
                    cost=row.eventApCount, available=not reason, reason=reason,
                    complete=done is not None, challenges=challenges,
                    challenge_count=len(deck.bonusPointType) if deck is not None else None,
                    challenge_goals=self.challenge_goals(deck) if deck is not None else [],
                    sweepable=sweepable, sweep_supported=row.quickBattlePossible == 1,
                    sweep_reason='' if sweepable else '本关未开放扫荡或挑战奖励尚未全部完成',
                    enemy_elements=[dict(id=k,name=ELEMENTS[k],count=v) for k,v in sorted(attributes.items())],
                    counter_elements=[ELEMENTS[BEATS[k]] if k>=3 else ELEMENTS[next(n for n in range(3) if BEATS[n]==k)]
                                      for k in sorted(attributes)],
                    attribute_reason=attribute_reason,
                    end_time=str(schedule.end_date)))
        return entries

    def panel(self, info, hubs, now):
        errors = []
        try:
            validate_host()
            ready = True
        except WorkflowPrecondition as exc:
            ready = False; errors.append(str(exc))
        stages, hunts = [], []
        uids = [r.id for r in info.event_schedule_info if r.event_type == pb.EVENT_BATTLE and r.id and r.end_date > now]
        if uids:
            try:
                progress = self.s.read('PackEventBattleInfo', event_uid=uids)
                stages = self.stages(info, hubs, progress, now)
            except (WorkflowFailure, KeyError, ValueError):
                errors.append('活动挑战进度读取失败，请刷新后重试；其他活动内容仍可使用。')
        try:
            schedules = self.s.read('MonsterHuntScheduleInfo')
            current = [r for r in schedules.monster_hunt_schedule_info if not r.error_flag and r.seasonInfo.start_time <= now < r.seasonInfo.end_time]
            if current:
                user = self.s.read('MonsterHuntUserInfo').monster_hunt_user_info
                decks = self.s.read('MonsterHuntDeckInfo')
                for schedule in current:
                    reason = ''
                    try:
                        plan, hunt, deck = hunt_plan(self.tables, schedule, user, now=now)
                    except (ValueError, KeyError, WorkflowPrecondition) as exc:
                        reason = str(exc); hunt = self.tables.rows('MonsterHuntTable').get(schedule.monster_hunt_id)
                    hunt_deck=self.tables.pack_row('BattleDeckTable',hunt.battleDeckId,pack_id='common') if hunt else None
                    hunts.append(dict(season=schedule.seasonInfo.season, id=schedule.monster_hunt_id,
                        name=self.text('NameTextTable', self.tables.get('CharTable', hunt_deck.charId[0]).charNameTextId, f'魔兽 {schedule.monster_hunt_id}') if hunt_deck else f'魔兽 {schedule.monster_hunt_id}',
                        level=user.level if user.monster_hunt_id == schedule.monster_hunt_id else None,
                        highest_damage=str(user.current_level_highest_damage), daily_damage=str(user.daily_highest_damage),
                        available=not reason and ready, reason=reason,
                        teams=[dict(team=t.team,count=sum(r.position >= 0 for r in t.deck_info),power=t.battle_power) for t in decks.monster_hunt_deck_info],
                        costume_ban=list(schedule.costume_ban_id), burst_ban=list(schedule.burst_ban_id),
                        end_time=str(schedule.seasonInfo.end_time)))
        except (WorkflowFailure, KeyError, ValueError):
            errors.append('魔兽日程或队伍读取失败，请刷新；未影响其他活动操作。')
        if stages:
            from assistant_event_presets import select_preset, EventPresetPrecondition
            try:
                presets=self.s.read('PresetInfo')
                characters=self.s.read('CharInfo');costumes=self.s.read('CostumeInfo');equipment=self.s.read('EquipInfo')
                for card in stages:
                    try:
                        stage=self.tables.get('PackEventBattleTable',(card['group_id'],card['id']))
                        enemy=self.tables.pack_row('BattleDeckTable',stage.battleDeckId,pack_id='common')
                        _,_,card['team_selection']=select_preset(self.tables,enemy,presets,characters,costumes,equipment)
                        card['team_available']=True
                    except EventPresetPrecondition as exc:
                        card.update(team_available=False,team_reason=exc.public_message)
                    except (KeyError,ValueError):
                        card.update(team_available=False,team_reason='当前关卡或预设缺少匹配的设计数据，请检查版本后重试。')
            except WorkflowFailure:
                errors.append('普通预设队伍暂未同步，挑战时将重新读取并核对；不会使用过期推荐。')
        return dict(supported=ready, stages=stages, hunts=hunts, errors=errors,
                    reason='活动挑战按敌方属性自动选择有净克制优势的有效普通预设，套用后核对队伍、服装与装备；无合适预设时停止。扫荡不换队，魔兽沿用独立保存队伍。只使用免费活动次数。')

    def _messages(self):
        return {name: self.s.read(name) for name in ('CharInfo','CostumeInfo','EquipInfo','CharAwakeInfo')}

    def run(self, name, value):
        if name == 'event_sweep':
            return self.sweep(value)
        validate_host()
        charge_initialized=initialize_battle_charge_costs(self.s.read)
        info = self.s.read('EventScheduleInfo')
        now = self.s.read('ServerNowTime').server_time
        schedule = None
        wallet = None
        team_selection = None
        if name == 'event_battle':
            schedule = next((r for r in info.event_schedule_info if r.id == value['uid'] and r.event_type == pb.EVENT_BATTLE), None)
            if schedule is None:raise WorkflowPrecondition('活动日程已更换，请刷新关卡。')
            hubs = self.s.read('EventHubInfo')
            hub = next((h for h in hubs.event_hub_info if any(schedule.id in x.event_uid for x in h.setting_info)), None)
            if hub is None:raise WorkflowPrecondition('当前活动中心没有所选战斗。')
            plan, row, deck = event_plan(self.tables, schedule, value['id'], hub, now=now)
            before = self.s.read('PackEventBattleInfo', event_uid=[schedule.id])
            card = next((r for r in self.stages(info, hubs, before, now) if r['uid'] == schedule.id and r['id'] == row.id), None)
            if card is None or not card['available']:raise WorkflowPrecondition(card['reason'] if card else '所选关卡不存在。')
            if row.eventApCount < 0:raise WorkflowPrecondition('本关费用无效。')
            refresh = getattr(self.s.api.client, 'event_refresh_wallet', None)
            if row.eventApCount:
                if not callable(refresh):raise WorkflowPrecondition('当前服务缺少活动次数实时钱包读取，未进入战斗。')
                wallet=refresh('combat-before')
                if not isinstance(wallet,pb.UserDBInfo) or wallet.event_ap_free < row.eventApCount:
                    raise WorkflowPrecondition('当前免费活动次数不足；不会使用累积次数或购买。')
                wallet=dict(free=wallet.event_ap_free,stack=wallet.event_ap_stack)
            from assistant_event_presets import prepare_team
            team_selection=prepare_team(self.s,plan,deck)
            # PresetUse changes costumes/equipment too. The native input must
            # contain freshly observed post-selection snapshots, not projections.
            messages=self._messages()
            teams = normal_team(self.tables, self.s.read('DeckInfo'), messages['CharInfo'], messages['CostumeInfo'])
            settings = self.s.read('DeckCostumeSettingInfo')
            queues = selected_queues(self.tables, plan, settings, messages['CharInfo'], messages['CostumeInfo'])
            level = 0
        else:
            schedules = self.s.read('MonsterHuntScheduleInfo')
            schedule = next((r for r in schedules.monster_hunt_schedule_info if r.monster_hunt_id == value['id'] and r.seasonInfo.season == value['season']), None)
            if schedule is None:raise WorkflowPrecondition('魔兽赛季已更换，请刷新后选择。')
            before = self.s.read('MonsterHuntUserInfo').monster_hunt_user_info
            plan, row, deck = hunt_plan(self.tables, schedule, before, now=now, practice=value['practice'])
            if before.level > row.monsterHuntChallengeableLevel:raise WorkflowPrecondition('当前魔兽等级超出本期可挑战等级。')
            messages=self._messages()
            settings = self.s.read('MonsterHuntDeckInfo')
            teams = validate_hunt_teams(settings, messages['CharInfo'], messages['CostumeInfo'], schedule, row, before.level, tables=self.tables)
            queues = selected_queues(self.tables, plan, settings, messages['CharInfo'], messages['CostumeInfo'], schedule)
            level = before.level
        world_buff = next((r for r in info.event_schedule_info if r.event_type == pb.EVENT_WORLD_BUFF and r.event_sub_id == plan.pack_id
                           and r.is_active and r.start_date <= now < r.end_date), None)
        pack_context=event_pack_context(self.s,plan) if plan.mode==EVENT_MODE else None
        data = runtime_input(self.tables, plan, deck, messages, teams, queues, level=level,
                             schedule=schedule if plan.mode != EVENT_MODE else None, world_buff=world_buff)
        directory = getattr(self.s.api.client, 'directory', None)
        if not isinstance(directory, (str, Path)):raise WorkflowPrecondition('缺少原局持久账本目录，未进入战斗。')
        directory=Path(directory)
        directory.mkdir(parents=True,exist_ok=True)
        context=dict(plan=plan.__dict__,before=encoded(before),wallet=wallet,charge_initialized=encoded(charge_initialized),
                     pack_context=pack_context,team_selection=team_selection,
                     input_sha256=hashlib.sha256(json.dumps(data,separators=(',',':')).encode('utf-8')).hexdigest())
        with (directory/'combat-context.private.json').open('x',encoding='utf-8') as stream:
            json.dump(context,stream,separators=(',',':'))
            stream.flush()
            import os
            os.fsync(stream.fileno())
        driver = NativePveDriver(plan, data, directory)
        flow = EventCombatFlow(self.s.api, plan, driver, stopped=self.s.stopped, before_mutation=self.s.begin)
        result = flow.run(lambda ended:combat_postcheck(self.s,plan,before,wallet,ended,
                          expected_achievements=driver.settlement().achieve_index))
        return self.s.verified(name, self.s.export(dict(result,plan=plan.__dict__,team_selection=team_selection)), checks=list(result['postcheck']['checks']))

    def sweep(self, value):
        """Client D2A5/19140: full challenges, current stage and chunks <=100."""
        from assistant_daily_rewards import checked
        charge_initialized=initialize_battle_charge_costs(self.s.read)
        info=self.s.read('EventScheduleInfo'); now=self.s.read('ServerNowTime').server_time
        hubs=self.s.read('EventHubInfo')
        before=self.s.read('PackEventBattleInfo',event_uid=[value['uid']])
        card=next((r for r in self.stages(info,hubs,before,now)
                   if r['uid']==value['uid'] and r['id']==value['id']),None)
        if card is None or not card['sweepable']:
            raise WorkflowPrecondition(card['sweep_reason'] if card else '当前活动关卡不存在或已结束。')
        schedule=next(r for r in info.event_schedule_info if r.id==value['uid'])
        hub=next(h for h in hubs.event_hub_info if h.uid==card['hub_uid'])
        plan,row,_=event_plan(self.tables,schedule,value['id'],hub,now=now)
        count=value['count']
        if type(count) is not int or not 1<=count<=100 or row.eventApCount<=0:
            raise WorkflowPrecondition('活动扫荡次数或当前关卡费用无效。')
        refresh=getattr(self.s.api.client,'event_refresh_wallet',None)
        wallet=refresh('event-sweep-before') if callable(refresh) else None
        cost=row.eventApCount*count
        if not isinstance(wallet,pb.UserDBInfo) or wallet.event_ap_free<cost:
            raise WorkflowPrecondition('当前免费活动次数不足；不会使用累积次数或购买。')
        wallet=dict(free=wallet.event_ap_free,stack=wallet.event_ap_stack)
        items=self.s.read('ItemInfo')
        request=dict(battle_mode=EVENT_MODE,battle_index=plan.battle_deck,
                     stage_magic_group_id=plan.group_id,stage_magic_id=plan.stage_id,battle_count=count)
        directory=Path(self.s.api.client.directory)
        with (directory/'event-sweep-context.private.json').open('x',encoding='utf-8') as stream:
            json.dump(dict(plan=plan.__dict__,before=encoded(before),items=encoded(items),wallet=wallet,
                           charge_initialized=encoded(charge_initialized),
                           request=request),stream,separators=(',',':'))
            stream.flush()
            import os
            os.fsync(stream.fileno())
        result=self.s.mutation('QuickBattle',**request)
        post=sweep_postcheck(self.s,plan,before,items,wallet,count,result)
        checked(post['verified'],'Event sweep postcheck')
        return self.s.verified('event_sweep',self.s.export(dict(response=result,postcheck=post,plan=plan.__dict__,count=count)),list(post['checks']))


def sweep_postcheck(service,plan,before,items,wallet,count,receipt):
    after=service.read('PackEventBattleInfo',event_uid=[plan.event_uid])
    inventory=service.read('ItemInfo')
    refresh=getattr(service.api.client,'event_refresh_wallet',None)
    current=refresh('event-sweep-after') if callable(refresh) else None
    if not isinstance(current,pb.UserDBInfo):
        raise WorkflowFailure('活动扫荡后钱包未取得。',reconciliation_required=True)
    row=service.tables.get('PackEventBattleTable',(plan.group_id,plan.stage_id))
    cost=row.eventApCount*count
    progress={stage_key(r):set(r.battle_challenge_index) for r in after.info}
    checks=dict(free_payment_exact=wallet['free']-current.event_ap_free==cost,
                stacked_ap_untouched=wallet['stack']==current.event_ap_stack,
                reward_receipt_present=receipt.HasField('reward_bundle') and bool(receipt.reward_bundle.ListFields()),
                previous_progress_preserved=all(stage_key(r) in progress and set(r.battle_challenge_index)<=progress[stage_key(r)] for r in before.info))
    def stocks(message):
        result={}
        for item in message.item_info:
            key=item.type,item.item_id;result[key]=result.get(key,0)+item.item_count
        return result
    first,last,gains=stocks(items),stocks(inventory),stocks(receipt.reward_bundle)
    checks['reward_inventory_matches']=all(last.get(k,0)-first.get(k,0)==v for k,v in gains.items())
    return dict(verified=all(checks.values()),checks=checks,resource_changes=[dict(type=30,name='免费活动次数',
                before=wallet['free'],after=current.event_ap_free,delta=-cost)],progress=service.export(after))
