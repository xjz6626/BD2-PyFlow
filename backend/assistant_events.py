"""Version-data-driven, non-combat event workflows.

Schedules identify content; hub slots only group it. No captured event IDs,
prices, rewards or balances authorize an operation. Every mutation is sent once.
"""
from datetime import datetime

import protos_pb2 as pb
from game_workflows import WorkflowFailure
from assistant_daily_rewards import checked
from assistant_metadata import event_mission_gate


MINI = {19: ('roulette', 'MiniGameRouletteTable'), 13: ('bingo', 'MiniGameBingoTable'),
        17: ('puzzle', 'MiniGamePuzzleEventTable')}


def active(schedule, now):
    return bool(now > 0 and schedule.is_active and schedule.start_date <= now < schedule.end_date)


def unsupported_minigames(info, now):
    # Tactics bingo has decks and real battles. It is not the random-cell
    # MiniGameBingo adapter, and must not disappear as "no current minigame".
    return [dict(uid=r.id, id=r.event_id, event_type=r.event_type,
                 name='塔罗战术宾果', end_time=str(r.end_date), supported=False,
                 reason='本期小游戏包含战斗，塔罗战术宾果流程尚未适配；暂不执行该玩法。')
            for r in info.event_schedule_info
            if r.id and r.event_type == pb.EVENT_TACTICS_BINGO and active(r, now)]


def item_stacks(items, kind, ident, now):
    return sorted((i for i in items.item_info if i.type == kind and i.item_id == ident
                   and not i.keep_flag and i.item_count > 0 and (i.expiry_time <= 0 or i.expiry_time > now)),
                  key=lambda i: (i.expiry_time if i.expiry_time>0 else 2**63-1, i.item_unique_id))


def balance(items, kind, ident, now):
    return sum(i.item_count for i in item_stacks(items, kind, ident, now))


def payment(items, kind, ident, amount, now):
    if kind not in (8, 19) or amount < 1:
        raise ValueError('小游戏／兑换需要当前设计表中的可查询道具费用。')
    remaining, selection = amount, []
    for item in item_stacks(items, kind, ident, now):
        take = min(item.item_count, remaining)
        selected = pb.ItemDBInfo(item_unique_id=item.item_unique_id,item_id=item.item_id,
                                 type=item.type,item_count=take)
        selection.append(selected)
        remaining -= take
        if remaining == 0:
            return selection
    raise ValueError('当前可用道具不足；已保护或过期道具不会用于支付。')


def reward_items(bundle, kind, ident):
    return sum(i.item_count for i in bundle.item_info if (i.type, i.item_id) == (kind, ident))


class EventAdapter:
    def __init__(self, service):
        self.s = service
        self.tables = service.tables
        self.catalog = service.catalog

    def text(self, table, ident, fallback):
        return self.catalog.text(table, ident)[0] or fallback

    def event_title(self, ident, fallback):
        # Event-name IDs belong to NameTextTable. Numeric IDs overlap with
        # LocalTextTable dialogue; looking there first can show unrelated text.
        return self.text('NameTextTable', ident, self.text('LocalTextTable', ident, fallback))

    def unreported_missions(self, info, now, reported, mission_rows):
        """Show current design tasks even before the server creates progress rows."""
        seen={(r.event_id,r.group_id,r.id) for r in reported.event_mission_info}
        result=[]
        for schedule in info.event_schedule_info:
            if schedule.event_type not in (4,5) or not active(schedule,now):
                continue
            group=self.tables.rows('EventMissionGroupTable').get(schedule.event_id)
            if group is None:continue
            for (kind,group_id,ident),row in mission_rows.items():
                key=(schedule.event_id,group_id,ident)
                if kind!=2 or group_id not in group.missionGroupId or key in seen:continue
                seen.add(key)
                result.append(dict(event_id=str(schedule.event_id),group_id=group_id,id=ident,
                    event_name=self.event_title(group.eventNameTextId,f'活动任务 {schedule.event_id}'),
                    name=self.text('LocalTextTable',row.titleLocalTextId,f'任务 {ident}'),
                    value=None,target=row.conditionValue,complete=False,claimable=False,progress_confirmed=False,
                    reason='服务器尚未返回该任务进度；完成对应内容后刷新，领取资格以服务器回包为准。'))
        return result

    def schedules(self):
        info = self.s.read('EventScheduleInfo')
        now = self.s.read('ServerNowTime').server_time
        if now <= 0:
            raise ValueError('当前服务器时间未确认。')
        return info, now

    def selected(self, uid, types):
        info, now = self.schedules()
        row = next((r for r in info.event_schedule_info if r.id == uid and r.event_type in types), None)
        if row is None or not active(row, now):
            raise ValueError('所选活动未开放、已结束或已被新日程替换；请刷新活动状态。')
        return row, now, info

    def mini_state(self, schedule):
        if schedule.event_type == 19:
            response = self.s.read('MiniGameRouletteInfo', event_schedule_id=[schedule.id])
            return next((r for r in response.roulette_info if r.event_schedule_id == schedule.id), None)
        if schedule.event_type == 13:
            response = self.s.read('MiniGameBingoInfo', event_schedule_id=[schedule.id])
            # MiniGameBingoUI explicitly treats an absent record as
            # a fresh board. It is distinct from a failed/missing query response.
            return next((r for r in response.mini_game_bingo_info if r.event_schedule_id == schedule.id),
                        pb.MiniGameBingoDBInfo(event_schedule_id=schedule.id))
        response = self.s.read('MiniPuzzleInfo', event_schedule_id=[schedule.id])
        return next((r for r in response.mini_puzzle_info if r.event_schedule_id == schedule.id), None)

    def board_state(self, uid):
        response = self.s.read('MiniGameBoardInfo', event_schedule_id=[uid])
        return next((r for r in response.mini_game_board_info if r.event_schedule_id == uid), None)

    def board_card(self, schedule, board, items, now):
        row = self.tables.rows('MiniGameBoardTable').get(schedule.event_id)
        enough = bool(row and row.itemCount > 0 and row.itemType in (8, 19)
                      and balance(items, row.itemType, row.itemId, now) >= row.itemCount)
        return dict(uid=schedule.id, name=self.text('LocalTextTable', row.miniGameTitleLocalTextId,
                         f'活动棋盘 {schedule.event_id}') if row else f'活动棋盘 {schedule.event_id}',
                    position=board.scaffold_id if board else None, laps=board.complete_count if board else 0,
                    cost=row.itemCount if row else 0, cost_type=row.itemType if row else 0,
                    cost_id=row.itemId if row else 0,
                    token=self.catalog.item(row.itemType, row.itemId)['display_name'] if row else '',
                    available=enough, reason='' if enough else '当前活动道具不足或本期配置缺失。')

    def play_board(self, params):
        schedule, now, _ = self.selected(params['uid'], (pb.EVENT_MINI_GAME_BOARD,))
        before = self.board_state(schedule.id)
        items = self.s.read('ItemInfo')
        card = self.board_card(schedule, before, items, now)
        if not card['available'] or any(card[k] != params[k] for k in ('cost', 'cost_type', 'cost_id')):
            raise ValueError('活动时间、道具或单次费用已变化，请刷新。')
        kind, ident, cost = (card[k] for k in ('cost_type', 'cost_id', 'cost'))
        selected = payment(items, kind, ident, cost, now)
        receipt = self.s.mutation('MiniGameBoardPlay', event_schedule_id=schedule.id, consume_item=selected)
        after = self.board_state(schedule.id)
        post_items = self.s.read('ItemInfo')
        gained = sum(reward_items(bundle, kind, ident) for bundle in (receipt.complete_reward, receipt.scaffold_reward))
        checked(after is not None and after == receipt.mini_game_board_info and bool(receipt.mini_game_controller_info)
                and (before is None or after.complete_count >= before.complete_count), '活动棋盘走格后查')
        checked(balance(post_items, kind, ident, now) == balance(items, kind, ident, now)-cost+gained,
                '活动棋盘消耗与奖励道具后查')
        return self.s.verified('event_board_play', self.s.export(dict(response=receipt, position=after.scaffold_id,
                               laps=after.complete_count, spent=cost)), ['board_progress_and_token_delta_confirmed'])

    def mini_card(self, schedule, state, items, now):
        kind, table = MINI[schedule.event_type]
        row = self.tables.rows(table).get(schedule.event_id)
        card = dict(uid=schedule.id, id=schedule.event_id, kind=kind, end_time=str(schedule.end_date),
                    available=False, reason='', max_count=0, state=self.s.export(state) if state is not None else {}, cells=[])
        if row is None:
            return dict(card, reason='本地设计数据缺少本期小游戏，请更新设计数据后刷新。')
        stock = balance(items, row.itemType, row.itemId, now)
        card.update(cost=dict(type=row.itemType, id=row.itemId, count=row.itemCount,
                              name=self.catalog.item(row.itemType, row.itemId)['display_name']), stock=stock)
        if state is None:
            return dict(card, reason='服务器没有返回该小游戏状态，未假定为初始状态。')
        if kind == 'roulette':
            card.update(free=state.free_ap_count, tries=state.try_count, pity=row.pityCounter,
                        special_received=state.is_reward_special_item,
                        max_count=min(row.itemMaxConsume, stock // row.itemCount) if row.itemCount > 0 else 0,
                        rewards=[dict(id=r.id, name=self.catalog.item(r.rewardType, r.rewardId)['display_name'],
                                      count=r.rewardCount, probability=r.probability2 if state.is_reward_special_item else r.probability, slot_type=r.slotType)
                                 for r in self.tables.rows('RouletteRewardGroupTable').values()
                                 if r.groupId == row.rouletteRewardGroupId and
                                 (r.probability2 if state.is_reward_special_item else r.probability)>0],
                        milestones=[dict(required=r.accumulatedCount,count=r.rewardCount,
                            name=self.catalog.item(r.rewardType,r.rewardId)['display_name'],
                            reached=state.try_count>=r.accumulatedCount)
                            for r in self.tables.rows('RouletteAccumulatedRewardTable').values()
                            if r.groupId==row.rouletteAccumulatedRewardGroupId])
            card['available'] = card['free'] > 0 or card['max_count'] > 0
        else:
            opened = set(state.open_bingo_board_index if kind == 'bingo' else state.puzzle_open)
            values = list(state.bingo_board if kind == 'bingo' else state.puzzle)
            if kind == 'bingo' and not values:
                values = ['?'] * (row.columnCount * row.columnCount)
            card.update(clear_count=state.clear_count, columns=row.columnCount)
            if kind == 'bingo':
                card['cells'] = [dict(id=i, value=value, opened=i in opened) for i, value in enumerate(values)]
                group = [r for r in self.tables.rows('BingoRewardGroupTable').values() if r.groupId == row.bingoRewardGroupId]
                maximum = max((r.clearCount for r in group), default=-1)
                finished = state.clear_count > maximum
            else:
                group = [r for r in self.tables.rows('PuzzleRewardGroupTable').values() if r.groupId == row.puzzleRewardGroupId]
                maximum = max((r.clearCount for r in group), default=-1)
                round_id = min(max(0, state.clear_count), maximum)
                entries = {r.id: r for r in group if r.clearCount == round_id}
                words = self.tables.rows('PuzzleIndexTable')
                for value in values:
                    r = entries.get(value)
                    word = words.get(r.sellType) if r else None
                    card['cells'].append(dict(id=value, value=word.Word if word else str(value), opened=value in opened,
                        reward=self.catalog.item(r.rewardType, r.rewardId)['display_name'] + ' × ' + str(r.rewardCount) if r and r.rewardType else '拼图碎片'))
                finished = state.clear_count > maximum
                complete = [r for r in self.tables.rows('PuzzleCompleteRewardGroupTable').values()
                            if r.groupId == row.puzzleCompleteRewardGroupId and r.clearCount == round_id]
                required = set(x for r in complete for x in r.puzzleRewardgroupId)
                # MiniGamePuzzleUI 06011A8C/06011A8D forbids renewal on the last board.
                card['can_renew'] = bool(required and required <= opened and state.clear_count < maximum)
            remaining = max(0, len(values) - len(opened))
            card['max_count'] = min(stock // row.itemCount, remaining) if row.itemCount > 0 and not finished else 0
            card['available'] = card['max_count'] > 0
            card['finished'] = finished
        if not card['available']:
            card['reason'] = '本期奖励已完成' if card.get('finished') else '当前免费次数或可用活动道具不足'
        return card

    def pack_story_info(self, schedules, now):
        uids = list(dict.fromkeys(r.id for r in schedules.event_schedule_info
                                  if r.event_type == pb.EVENT_STORY and r.id and r.end_date > now))
        return self.s.read('PackEventStoryInfo', event_uid=uids) if uids else pb.PackEventStoryInfoResponse()

    def pack_story_panel(self, now):
        if now <= 0:
            raise ValueError('当前服务器时间未确认。')
        schedules = self.s.read('EventScheduleInfo')
        return self.stories(schedules, self.pack_story_info(schedules, now), None, now)

    def stories(self, info, pack, special, now):
        cleared = {(r.event_uid, r.group_id, r.id) for r in pack.info}
        specials = {(r.group_id, r.id) for r in special.info} if special is not None else set()
        kinds = (pb.EVENT_STORY,) if special is None else (pb.EVENT_STORY, pb.EVENT_FRIENDSHIP_SPECIAL_EPISODE)
        entries = []
        for schedule in info.event_schedule_info:
            if schedule.event_type not in kinds or not schedule.id or schedule.end_date <= now:
                continue
            group, ident = schedule.event_id, schedule.event_sub_id
            is_special = schedule.event_type == pb.EVENT_FRIENDSHIP_SPECIAL_EPISODE
            row = self.tables.rows('FriendshipSpecialEpisodeTable' if is_special else 'PackEventStoryTable').get((group, ident))
            done = (group, ident) in specials if is_special else (schedule.id, group, ident) in cleared
            previous = [r for r in info.event_schedule_info if r.event_type == schedule.event_type
                        and r.event_id == group and r.event_sub_id < ident and r.end_date > now]
            previous_done = all((r.event_id, r.event_sub_id) in specials if is_special else
                                (r.id, r.event_id, r.event_sub_id) in cleared for r in previous)
            available = active(schedule, now) and row is not None and not done and previous_done
            title_field = 'episodeTitleQuestTextId' if is_special else 'questNameQuestTextId'
            title_id = getattr(row, title_field, 0) if row else 0
            title = self.text('QuestTextTable', title_id, f'剧情 {group} · {ident}')
            entries.append(dict(uid=schedule.id, group_id=group, id=ident, kind='special' if is_special else 'pack',
                name=title, complete=done, available=available, start_time=str(schedule.start_date),
                end_time=str(schedule.end_date), reason='已完成' if done else '本地设计数据缺失' if row is None else
                '尚未开放' if not active(schedule, now) else '请先完成前置剧情' if not previous_done else '',
                rewards=[dict(type=t, id=i, count=n, name=self.catalog.item(t, i)['display_name'])
                         for t, i, n in list(zip(getattr(row, 'rewardType', []), getattr(row, 'rewardId', []), getattr(row, 'rewardCount', [])))+
                             (list(zip(row.eventRewardType,row.eventRewardId,row.eventRewardCount)) if is_special and row else [])]
                        if row is not None else []))
        return sorted(entries, key=lambda r: (r['group_id'], r['id'], r['uid']))

    def shops(self, info, products, counts, items, now):
        result = []
        purchased = {(r.group_id, r.id, r.sale_group): r.count for r in counts.purchase_count_info}
        offered = {(r.group_id, r.id, r.sale_group): r for r in products.product_info}
        for schedule in info.event_schedule_info:
            if schedule.event_type != 15 or not active(schedule, now):
                continue
            shop = self.tables.rows('EventShopTable').get(schedule.event_id)
            if shop is None:
                result.append(dict(uid=schedule.id, name='活动商店', products=[], reason='缺少本期商店设计数据'))
                continue
            rows = []
            for r in sorted(self.tables.rows('CashProductTable').values(), key=lambda r: (r.priority, r.id)):
                if r.groupId != shop.productGroupId:
                    continue
                key = r.groupId, r.id, r.saleGroup
                offer = offered.get(key)
                # Permanent table products are not repeated in CashShopInfo.
                # 06006C46: only TimeLimitType > 0 needs a server offer window.
                current = r.timeLimitType <= 0 or (offer is not None and
                    offer.start_time <= now < offer.end_time + offer.end_delay_minutes * 60000)
                limit = max(0, r.purchaseLimitCount - purchased.get(key, 0)) if r.purchaseLimitCount > 0 else None
                stock = balance(items, r.priceType, r.priceId, now) if r.priceType in (8, 19) else None
                supported = r.priceType in (2, 3, 4, 8, 19) and r.priceCount > 0
                rows.append(dict(group_id=r.groupId, id=r.id, sale_group=r.saleGroup,
                    name=self.text('LocalTextTable', r.productLocalTextId, f'活动商品 {r.id}'),
                    price=dict(type=r.priceType, id=r.priceId, count=r.priceCount,
                               name=self.catalog.item(r.priceType, r.priceId)['display_name']),
                    stock=stock, bought=purchased.get(key, 0), remaining=limit, limit_type=r.purchaseLimitType,
                    max_count=min(100 if r.bulkOrderAvailability else 1, limit if limit is not None else 100,
                                  stock // r.priceCount if stock is not None and r.priceCount > 0 else 100),
                    available=current and supported and limit != 0 and (stock is None or stock >= r.priceCount),
                    reason='商品不在服务器当前销售列表或已过期' if not current else '本期限购已用完' if limit == 0 else
                           '暂不支持现金商品' if not supported else '活动道具不足' if stock is not None and stock < r.priceCount else '',
                    box_id=r.randomboxId))
            result.append(dict(uid=schedule.id, name=self.text('LocalTextTable', shop.eventTextId, '活动商店'),
                               end_time=str(schedule.end_date), products=rows))
        return result

    def panel(self):
        info, now = self.schedules()
        responses = dict(EventScheduleInfo=info)
        for name in ('EventHubInfo', 'MiniEventHubInfo', 'EventMissionInfo', 'EventRewardHistory', 'AttendanceInfo',
                     'ItemInfo', 'CashShopInfo', 'CashShopPurchaseCountInfo', 'FriendshipSpecialEpisodeInfo'):
            responses[name] = self.s.read(name)
        responses['PackEventStoryInfo'] = self.pack_story_info(info, now)
        hubs = []
        for h in responses['EventHubInfo'].event_hub_info:
            if not h.start_time <= now < h.end_time:
                continue
            row = self.tables.rows('PackEventHubTable').get(h.hub_id)
            hubs.append(dict(uid=h.uid, id=h.hub_id, name=self.event_title(row.eventNameTextId, f'活动 {h.hub_id}') if row else f'活动 {h.hub_id}',
                playing=now < h.play_end_time, play_end_time=str(h.play_end_time), end_time=str(h.end_time),
                slots=[dict(slot=x.slot, type=x.hub_content_type, uids=list(x.event_uid)) for x in h.setting_info]))
        from mission_rules import mission_index
        mission_rows = mission_index(self.tables)
        missions = []
        for m in responses['EventMissionInfo'].event_mission_info:
            row = mission_rows.get((2, m.group_id, m.id))
            valid, reason = event_mission_gate(m.event_id, m.group_id, dict(EventScheduleInfo=info,
                ServerNowTime=pb.ServerNowTimeResponse(server_time=now)), self.catalog, getattr(self.s.api.client, 'login_context', {}))
            if not valid and m.event_id not in {r.event_id for r in info.event_schedule_info if r.event_type == 4 and r.end_date > now}:
                continue
            group = self.tables.rows('EventMissionGroupTable').get(m.event_id)
            missions.append(dict(event_id=str(m.event_id), group_id=m.group_id, id=m.id,
                event_name=self.event_title(group.eventNameTextId, f'活动任务 {m.event_id}') if group else f'活动任务 {m.event_id}',
                name=self.text('LocalTextTable', row.titleLocalTextId, f'任务 {m.id}') if row else f'任务 {m.id}',
                value=m.value, target=row.conditionValue if row else None, complete=m.is_complete,
                claimable=bool(valid and row and not m.is_complete and m.value >= row.conditionValue), reason=reason))
        missions.extend(self.unreported_missions(info,now,responses['EventMissionInfo'],mission_rows))
        minis = []
        for r in info.event_schedule_info:
            if r.event_type in MINI and active(r, now) and r.id:
                minis.append(self.mini_card(r, self.mini_state(r), responses['ItemInfo'], now))
        boards = [self.board_card(r, self.board_state(r.id), responses['ItemInfo'], now)
                  for r in info.event_schedule_info if r.id and r.event_type == pb.EVENT_MINI_GAME_BOARD and active(r, now)]
        rewards=[]
        claimed={(h.event_schedule_id,h.event_group_id,i) for h in responses['EventRewardHistory'].history_info for i in h.reward_id}
        for schedule in info.event_schedule_info:
            if schedule.event_type!=0 or not active(schedule,now):continue
            attendance=self.tables.rows('AttendanceAlwaysTable').get(schedule.event_id)
            if attendance is None:continue
            groups={r.id for r in self.tables.rows('AttendanceAlwaysGroupTable').values() if r.groupId==attendance.alwaysGroupId}
            for r in self.tables.rows('AttendanceAlwaysRewardTable').values():
                if r.groupId in groups:
                    rewards.append(dict(uid=schedule.id,group_id=r.groupId,id=r.id,day=r.attendanceCount,
                        name=self.event_title(attendance.titleLocalTextId,f'签到活动 {schedule.event_id}'),
                        reward=self.catalog.item(r.rewardType,r.rewardId)['display_name'],count=r.rewardCount,
                        claimed=(schedule.id,r.groupId,r.id) in claimed))
        from assistant_event_combat import CombatAdapter
        combat=CombatAdapter(self.s).panel(info,responses['EventHubInfo'],now)
        return dict(feature='activities', queried_at=datetime.now().astimezone().isoformat(), server_time=str(now),
            hubs=hubs, missions=missions, stories=self.stories(info, responses['PackEventStoryInfo'], responses['FriendshipSpecialEpisodeInfo'], now),
            shops=self.shops(info, responses['CashShopInfo'], responses['CashShopPurchaseCountInfo'], responses['ItemInfo'], now),
            minigames=minis, boards=boards, unsupported_minigames=unsupported_minigames(info, now),
            rewards=rewards, reward_history=self.s.export(responses['EventRewardHistory']).get('history_info', []),
            attendance=self.s.export(responses['AttendanceInfo']), responses={}, facts=dict(self.s.facts),
            combat=combat)

    def story(self, v):
        kinds = (pb.EVENT_STORY,) if 'id' in v else (pb.EVENT_STORY, pb.EVENT_FRIENDSHIP_SPECIAL_EPISODE)
        schedule, now, info = self.selected(v['uid'], kinds)
        if 'id' in v and (schedule.event_id, schedule.event_sub_id) != (v['group_id'], v['id']):
            raise ValueError('所选活动章节已变化，请刷新卡带剧情。')
        is_special = schedule.event_type == pb.EVENT_FRIENDSHIP_SPECIAL_EPISODE
        pack = pb.PackEventStoryInfoResponse() if is_special else self.pack_story_info(info, now)
        special = self.s.read('FriendshipSpecialEpisodeInfo') if is_special else None
        card = next((r for r in self.stories(info, pack, special, now) if r['uid'] == schedule.id), None)
        if card is None or not card['available']:
            raise ValueError(card['reason'] if card else '当前剧情数据缺失')
        if is_special:
            result = self.s.mutation('FriendshipSpecialEpisodeClear', group_id=card['group_id'], id=card['id'])
            post = self.s.read('FriendshipSpecialEpisodeInfo')
            checked((result.clear_info.group_id, result.clear_info.id) == (card['group_id'], card['id']) and
                    any((r.group_id, r.id) == (card['group_id'], card['id']) for r in post.info), 'Event special story postcheck')
        else:
            result = self.s.mutation('PackEventStoryClear', event_uid=schedule.id, group_id=card['group_id'], id=card['id'])
            post = self.s.read('PackEventStoryInfo', event_uid=[schedule.id])
            checked((result.clear_info.event_uid, result.clear_info.group_id, result.clear_info.id) ==
                    (schedule.id, card['group_id'], card['id']) and any((r.event_uid, r.group_id, r.id) ==
                    (schedule.id, card['group_id'], card['id']) for r in post.info), 'Event story postcheck')
        return self.s.verified('event_story', self.s.export(dict(response=result, post=post)), ['selected_story_cleared'])

    def mini(self, v):
        schedule, now, _ = self.selected(v['uid'], tuple(MINI))
        state = self.mini_state(schedule)
        items = self.s.read('ItemInfo')
        card = self.mini_card(schedule, state, items, now)
        kind, table = MINI[schedule.event_type]
        row = self.tables.rows(table).get(schedule.event_id)
        action, count = v['mini_action'], v['count']
        if row is None or state is None:
            raise ValueError(card['reason'])
        expected, selection = 0, []
        if action == 'renew':
            if kind != 'puzzle' or not card.get('can_renew') or count != 1:
                raise ValueError('当前拼图未满足换板条件。')
            route, params = 'MiniPuzzleRenew', dict(event_schedule_id=schedule.id)
        else:
            if action == 'free':
                if kind != 'roulette' or card.get('free', 0) < 1 or count != 1:
                    raise ValueError('当前没有可用的免费转盘次数。')
            elif action == 'paid':
                if not 1 <= count <= card.get('max_count', 0):
                    raise ValueError('所选次数超出当前道具、单次上限或剩余格数。')
                expected = row.itemCount * count
                selection = payment(items, row.itemType, row.itemId, expected, now)
            else:
                raise ValueError('不支持的小游戏操作。')
            params = dict(event_schedule_id=schedule.id, consume_item=selection)
            if kind == 'roulette':
                route = 'MiniGameRouletteDraw'
                params.update(draw_count=count, draw_type=0 if action == 'free' else 1)
            elif kind == 'bingo':
                route = 'MiniGameBingoPlay'
                params['play_count'] = count
            else:
                if v['cell'] == 0:
                    remaining=sum(not c['opened'] for c in card['cells'])
                    if count != remaining:
                        raise ValueError('一键揭开需要支付当前全部未开启格数；道具不足时请选择单格。')
                    route = 'MiniPuzzleAllOpen'
                else:
                    if count != 1 or not any(c['id'] == v['cell'] and not c['opened'] for c in card['cells']):
                        raise ValueError('所选拼图格已开启、不在当前棋盘或次数不为一。')
                    route = 'MiniPuzzleOpen'
                    params['puzzle_reward_id'] = v['cell']
        result = self.s.mutation(route, **params)
        post = self.mini_state(schedule)
        checked(post is not None, route + ' post-state present')
        if kind == 'roulette':
            checked(post.SerializeToString() == result.roulette_info.SerializeToString() and
                    post.try_count == state.try_count + count and
                    post.free_ap_count == state.free_ap_count - (1 if action == 'free' else 0), route + ' progress')
        elif kind == 'bingo':
            checked(post.SerializeToString() == result.mini_game_bingo_info.SerializeToString(), route + ' state receipt')
            checked(len(result.open_bingo_index) == count and len(set(result.open_bingo_index)) == count,
                    route + ' opened cells')
            checked(post.clear_count > state.clear_count or len(post.open_bingo_board_index) == len(state.open_bingo_board_index) + count,
                    route + ' progress')
        else:
            checked(post.SerializeToString() == result.mini_puzzle_info.SerializeToString(), route + ' state receipt')
            checked((post.clear_count > state.clear_count or list(post.puzzle) != list(state.puzzle)) if action == 'renew'
                    else (post.clear_count > state.clear_count or
                          len(set(post.puzzle_open) - set(state.puzzle_open)) == count and
                          (v['cell'] == 0 or v['cell'] in post.puzzle_open)), route + ' progress')
        if expected:
            after = self.s.read('ItemInfo')
            bundles = {'roulette': ('roulette_reward', 'roulette_accumulated_reward'),
                       'bingo': ('space_reward', 'line_reward', 'complete_reward'),
                       'puzzle': ('open_reward', 'word_complete_reward')}[kind]
            gained = sum(reward_items(getattr(result, n), row.itemType, row.itemId) for n in bundles)
            checked(balance(after, row.itemType, row.itemId, now) == card['stock'] - expected + gained, route + ' payment postcheck')
        return self.s.verified('event_mini', self.s.export(dict(response=result, post=post, paid=expected)), ['progress_matches_receipt', 'payment_matches_current_inventory'])

    def buy(self, v):
        schedule, now, info = self.selected(v['uid'], (15,))
        products = self.s.read('CashShopInfo')
        counts = self.s.read('CashShopPurchaseCountInfo')
        items = self.s.read('ItemInfo')
        shops = self.shops(info, products, counts, items, now)
        card = next((r for shop in shops if shop['uid'] == schedule.id for r in shop['products']
                     if (r['group_id'], r['id'], r['sale_group']) == (v['group_id'], v['id'], v['sale_group'])), None)
        if card is None or not card['available'] or not 1 <= v['count'] <= card['max_count']:
            raise ValueError(card['reason'] if card else '商品已不在本期商店，或数量超出当前限购／余额。')
        price = card['price']
        kind, ident, cost = price['type'], price['id'], price['count'] * v['count']
        wallet = None
        if kind in (8, 19):
            selection = payment(items, kind, ident, cost, now)
            before = balance(items, kind, ident, now)
        else:
            refresh = getattr(self.s.api.client, 'event_refresh_wallet', None)
            if not callable(refresh):
                raise ValueError('当前缺少可核实的钱包查询，请刷新登录后再操作。')
            wallet = refresh('event_shop_precheck')
            field = {2: 'jewelry', 3: 'free_jewelry', 4: 'gold'}[kind]
            before = int(getattr(wallet, field))
            if before < cost:
                raise ValueError('当前所选货币不足；不会替换为其他钻石或货币。')
            selection = [pb.ItemDBInfo(type=kind, item_id=ident, item_count=cost)]
            # The login refreshed the session; confirm schedule/offer again.
            self.selected(v['uid'], (15,))
        result = self.s.mutation('CashShopBuy', group_id=v['group_id'], event_schedule_id=schedule.id,
            buy_info=[dict(product_id=v['id'], sale_group=v['sale_group'], buy_count=v['count'])],
            use_item_info=selection, env_info=dict(is_live=True, use_sdk=False),
            billing_info=dict(pay_id=str(v['id']), purchase_receipt=str(v['id']),
                              price_info=dict(price_currency_code='NONE', price=0)))
        after_counts = self.s.read('CashShopPurchaseCountInfo')
        total = next((r.count for r in after_counts.purchase_count_info if
                      (r.group_id, r.id, r.sale_group) == (v['group_id'], v['id'], v['sale_group'])), 0)
        checked(total == card['bought'] + v['count'], 'Event shop purchase count')
        gained = reward_items(result.reward_info_bundle, kind, ident)
        if wallet is None:
            remaining = balance(self.s.read('ItemInfo'), kind, ident, now)
        else:
            remaining = int(getattr(refresh('event_shop_postcheck'), field))
        checked(remaining == before - cost + gained, 'Event shop payment')
        return self.s.verified('event_shop_buy', self.s.export(dict(response=result, bought=total, cost=cost, remaining=remaining)),
                               ['purchase_count_advanced_exactly', 'selected_currency_decreased_exactly'])
