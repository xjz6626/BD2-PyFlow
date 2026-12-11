"""State-driven friendship, dating and legacy partner workflows for 2.38.11.

Inputs come from current protobuf responses and extracted design tables. Every
mutation is sent once and verified with a subsequent query. Story presentation
is skipped, just as the original client's skip-to-completion path does; message
choices and episode completion conditions still have to be satisfied.
"""
from dataclasses import dataclass, field
import time
from google.protobuf.json_format import MessageToDict
from google.protobuf.message import Message

import protos_pb2 as pb
from game_workflows import WorkflowFailure, require


class RelationshipCondition(ValueError):
    """A current business precondition prevents an operation; nothing sent."""
    def __init__(self, message):
        messages={
            'The friendship costume is not owned':'当前未持有该好感服装',
            'Quick counseling is locked or friendship is at its current cap':'快速咨询尚未解锁，或已达当前好感上限',
            'This costume has already been counseled today':'今天已咨询过该服装',
            'No counseling session exists':'当前没有可继续的咨询',
            'Session is not available for this counseling mode':'当前咨询状态不适用于此模式',
            'Client quick counseling uses SelectIndex=1':'快速咨询只支持客户端确认的选项 1',
            'Friendship is at its current cap':'已达当前好感上限',
            'No friendship experience remains before the current cap':'当前好感上限前已无可增加经验',
            'Gift is invalid, protected, expired or insufficient':'所选礼物无效、已保护、已过期或数量不足',
            'Gift has no supported positive experience value':'当前礼物经验规则尚未支持',
            'Gift selection contains extra units after reaching the current cap':'所选礼物超出当前好感上限所需数量',
            'Special story is locked or already cleared':'特殊剧情未解锁或已经完成',
            'Unknown dating costume':'当前设计表没有此约会服装',
            'Unknown dating group':'当前设计表没有此约会组',
            'Unsupported dating episode type':'尚未支持此约会章节类型',
            'Dating costume is not owned':'当前未持有该约会服装',
            'Server episode is absent from current tables':'当前设计表缺少服务器返回的约会章节',
            'Current message group is not in this dating storyline':'当前聊天组不属于此约会剧情',
            'Dating purchase count exceeds daily allowance':'超出今日可购买次数',
            'Fresh login wallet is required for this payment':'支付钱包未实时确认，未发送购买请求',
            'Insufficient selected currency; no fallback purchase':'所选货币余额不足，不会改用其他货币',
            'Partner reward is not currently available':'当前伙伴奖励尚不可领取',
        }
        for prefix,translation in [('Unsupported gift type ','尚未支持礼物类型 '),
            ('Unsupported dating message type ','尚未支持约会消息类型 '),('Unsupported dating trigger type ','尚未支持约会触发类型 ')]:
            if message.startswith(prefix):message=translation+message[len(prefix):];break
        super().__init__(messages.get(message,message))


def clone(value):
    return type(value).FromString(value.SerializeToString())


def one(items, predicate):
    return next((item for item in items if predicate(item)), None)


def json_parameters(parameters):
    """Keep receipts serializable without including transport credentials."""
    if isinstance(parameters, Message):
        return MessageToDict(parameters, preserving_proto_field_name=True)
    if isinstance(parameters, dict):
        return {str(k): json_parameters(v) for k, v in parameters.items()}
    if isinstance(parameters, (list, tuple)):
        return [json_parameters(v) for v in parameters]
    return parameters


@dataclass
class RelationshipSnapshot:
    friendship: object
    dating: object
    special: object
    costumes: object
    characters: object
    awakening: object
    items: object
    partners: object
    now_ms: int
    balances: dict = field(default_factory=dict)


@dataclass(frozen=True)
class RelationshipAction:
    name: str
    parameters: dict
    reason: str = ''


class RelationshipService:
    def __init__(self, api, tables, user=None):
        self.api, self.tables = api, tables
        self.user = clone(user) if user is not None else None
        self.state = None
        self.completed = []
        self.reconciliation_required = False
        self.wallet_current = user is not None
        self.before_mutation = None

    def _query(self, name, **parameters):
        # Only this closed set of read-only routes may retry transient transport
        # failures. Business errors, schema failures and all mutations stop.
        readonly = {'ServerNowTime','ChargeCostInfo','FriendshipInfo','DatingInfo',
                    'FriendshipSpecialEpisodeInfo','CostumeInfo','CharInfo',
                    'CharAwakeInfo','ItemInfo','CharPartnerInfo'}
        if name not in readonly:
            raise ValueError('Not a relationship query: '+name)
        for attempt in range(3):
            response = self.api.call(name, **parameters)
            if response is not None:
                return response
            transport = getattr(getattr(self.api,'client',None),'last_result',{})
            if attempt == 2 or not (transport.get('transport_error') or (transport.get('http_status') or 0)>=500):
                return require(response,name)
            time.sleep(0.5*(attempt+1))

    def _costs(self):
        # ChargeCostInfo only accepts recharge types, not arbitrary currencies.
        response = self._query('ChargeCostInfo', element_type=[41, 71])
        values = {v.cost_item_info.type: v.cost_item_info.item_count for v in response.cost_time_info}
        if not {41, 71}.issubset(values):
            raise WorkflowFailure('ChargeCostInfo missing requested AP types')
        return values

    def refresh(self):
        now = self._query('ServerNowTime').server_time
        if now <= 0:
            raise WorkflowFailure('Current server timestamp')
        balances = self._costs()
        if self.user is not None and self.wallet_current:
            balances.update({42: self.user.dating_ap_stack, 72: self.user.friendship_ap_stack})
            if self.wallet_current:
                balances.update({2: self.user.jewelry, 3: self.user.free_jewelry,
                                 4: self.user.gold, 44: self.user.my_room_deco_coin})
        responses = {n:self._query(n) for n in ('FriendshipInfo','DatingInfo',
            'FriendshipSpecialEpisodeInfo','CostumeInfo','CharInfo','CharAwakeInfo','ItemInfo','CharPartnerInfo')}
        self.state = RelationshipSnapshot(responses['FriendshipInfo'],responses['DatingInfo'],
            responses['FriendshipSpecialEpisodeInfo'],responses['CostumeInfo'],responses['CharInfo'],
            responses['CharAwakeInfo'],responses['ItemInfo'],responses['CharPartnerInfo'],now,balances)
        return self.state

    def _ready(self):
        return self.state if self.state is not None else self.refresh()

    def _prepare(self, *names):
        if self.reconciliation_required:
            raise WorkflowFailure('Previous mutation requires reconciliation', reconciliation_required=True)
        if self.state is None:
            return self.refresh()
        self.state.now_ms = self._query('ServerNowTime').server_time
        if self.state.now_ms<=0:
            raise WorkflowFailure('Current server timestamp')
        self.state.balances.update(self._costs())
        if not self.wallet_current:
            for kind in (42,72):self.state.balances.pop(kind,None)
        fields = {'FriendshipInfo':'friendship', 'DatingInfo':'dating',
                  'FriendshipSpecialEpisodeInfo':'special', 'CostumeInfo':'costumes',
                  'CharInfo':'characters', 'CharAwakeInfo':'awakening',
                  'ItemInfo':'items', 'CharPartnerInfo':'partners'}
        for name in names:
            setattr(self.state, fields[name], self._query(name))
        return self.state

    def _consume_ap(self, free, stacked, before_free):
        # Original callbacks 7073/7430 consume free AP first, then stacked AP.
        if before_free <= 0 and stacked in self.state.balances:
            self.state.balances[stacked] -= 1
            if self.user is not None:
                attr = {42:'dating_ap_stack',72:'friendship_ap_stack'}[stacked]
                setattr(self.user, attr, self.state.balances[stacked])

    def _mutate(self, name, parameters, reader, verify):
        """Never convert an uncertain mutation into a retry."""
        if self.reconciliation_required:
            raise WorkflowFailure('Previous mutation requires reconciliation', reconciliation_required=True)
        response = None
        problem = None
        if self.before_mutation is not None:
            self.before_mutation()
        try:
            response = self.api.call(name, **parameters)
        except Exception as exc:
            problem = exc
        try:
            observed = reader()
        except Exception as exc:
            self.reconciliation_required = True
            raise WorkflowFailure(name + ' post-state query', reconciliation_required=True) from exc
        if response is None:
            self.reconciliation_required = True
            raise WorkflowFailure(name, reconciliation_required=True, observation=observed) from problem
        try:
            matches = verify(response, observed)
        except Exception as exc:
            self.reconciliation_required = True
            raise WorkflowFailure(name + ' post-state verification', reconciliation_required=True,
                                  observation=observed) from exc
        if not matches:
            self.reconciliation_required = True
            raise WorkflowFailure(name + ' post-state mismatch', reconciliation_required=True, observation=observed)
        event={'name':name, 'parameters':json_parameters(parameters), 'verified':True}
        self.completed.append(event)
        journal=getattr(getattr(self.api,'client',None),'record_verified',None)
        if callable(journal):
            try:
                journal(event)
            except Exception as exc:
                self.reconciliation_required=True
                raise WorkflowFailure(name+' durable receipt',reconciliation_required=True,observation=observed) from exc
        # Currency rewards can alter a login wallet. Do not authorize a later
        # purchase against an old balance; a fresh login restores certainty.
        if hasattr(response, 'reward_info_bundle') and any(
                i.type in (2,3,4,44) for i in response.reward_info_bundle.item_info):
            self.wallet_current = False
            for kind in (2,3,4,44):
                self.state.balances.pop(kind,None)
        return response

    def _owned(self, friendship_id):
        s = self._ready()
        row = self.tables.get('FriendshipCostumeTable', friendship_id)
        costume = one(s.costumes.costume_info, lambda c:c.id == row.costumeId)
        if costume is None:
            raise RelationshipCondition('The friendship costume is not owned')
        return costume

    def max_friendship_level(self, friendship_id):
        costume = self._owned(friendship_id)
        settings = self.tables.get('FriendshipDefaultTable', 0)
        ct = self.tables.get('CostumeTable', costume.id)
        awake = one(self.state.awakening.char_awake_info, lambda a:a.unique_char_id == ct.useUniqueCharId)
        if awake is None or not awake.is_awake:
            return settings.friendshipMaxLevel1
        nodes = [n.id for n in self.tables.rows('CostumeNodeTable').values() if n.groupId == costume.id]
        if not nodes or set(nodes) != set(costume.potential_id) or len(nodes) != len(costume.potential_id):
            return settings.friendshipMaxLevel2
        return settings.friendshipMaxLevel3

    def _day(self, timestamp):
        # TimerManager 1AAA4 adds KST+9; 1AAB5 subtracts GameDefault dailyResetTime.
        reset = self.tables.get('GameDefaultTable', 0).dailyResetTime
        hours, minutes, seconds = (int(v) for v in reset.split(':'))
        return (timestamp + (9*3600-hours*3600-minutes*60-seconds)*1000)//86400000

    def counseling_plan(self, friendship_id, *, quick=False, session_id=None, select_index=None):
        s = self._ready()
        self._owned(friendship_id)
        settings = self.tables.get('FriendshipDefaultTable',0)
        info = one(s.friendship.friendship_info,lambda f:f.friendship_costume_id == friendship_id)
        history = one(s.friendship.counseling_info,lambda f:f.friendship_costume_id == friendship_id)
        seen = list(history.counseling_session_id) if history is not None else []
        level = info.level if info is not None else 1
        maximum = self.max_friendship_level(friendship_id)
        at_cap = level >= maximum
        # Regular replay remains available without AP only at absolute max cap.
        free_replay = at_cap and maximum == settings.friendshipMaxLevel3
        if quick and (len(seen) < settings.quickCounselingUnlockCount or at_cap):
            raise RelationshipCondition('Quick counseling is locked or friendship is at its current cap')
        if not free_replay:
            if info is not None and self._day(info.last_counseling_date) >= self._day(s.now_ms):
                raise RelationshipCondition('This costume has already been counseled today')
            if s.balances[71] + (s.balances.get(72,0) if self.wallet_current else 0) <= 0:
                raise RelationshipCondition('当前免费咨询次数不足，可堆叠次数尚未实时确认；未发送咨询请求。')
        sessions = sorted(k[1] for k in self.tables.rows('CounselingSessionTable') if k[0] == friendship_id)
        if session_id is None:
            candidates = seen if quick else [v for v in sessions if v not in seen] or sessions
            if not candidates:
                raise RelationshipCondition('No counseling session exists')
            session_id = min(candidates)
        if session_id not in sessions or (quick and session_id not in seen):
            raise RelationshipCondition('Session is not available for this counseling mode')
        if select_index is None:
            select_index = 1 if quick else settings.correctSelectDialogIndex
        if quick and select_index != 1:
            raise RelationshipCondition('Client quick counseling uses SelectIndex=1')
        if type(select_index) is not int or select_index < 0:
            raise ValueError('A nonnegative dialogue index is required')
        return RelationshipAction('FriendshipCounseling',dict(costume_id=friendship_id,
            session_id=session_id,select_index=select_index,is_quick=quick))

    def counsel(self, friendship_id, **options):
        self._prepare('FriendshipInfo','CostumeInfo','CharAwakeInfo')
        action = self.counseling_plan(friendship_id,**options)
        before_free = self.state.balances[71]
        old = one(self.state.friendship.friendship_info,lambda v:v.friendship_costume_id==friendship_id)
        consumes = old is None or old.level < self.tables.get('FriendshipDefaultTable',0).friendshipMaxLevel3
        def read():
            self.state.friendship = self._query('FriendshipInfo')
            self.state.balances.update(self._costs())
            return self.state.friendship
        def verify(r,post):
            info = one(post.friendship_info,lambda v:v.friendship_costume_id == friendship_id)
            history = one(post.counseling_info,lambda v:v.friendship_costume_id == friendship_id)
            return (info is not None and info.SerializeToString() == r.friendship_info.SerializeToString()
                    and (action.parameters['is_quick'] or (history is not None
                         and action.parameters['session_id'] in history.counseling_session_id)))
        response = self._mutate(action.name,action.parameters,read,verify)
        if consumes:
            self._consume_ap(71,72,before_free)
        return {'costume_id':friendship_id,'session_id':action.parameters['session_id'],
                'is_quick':action.parameters['is_quick'],'is_correct':response.is_correct,
                'gained_exp':response.gained_exp,'level':response.friendship_info.level,
                'exp':response.friendship_info.exp}

    def gift_plan(self, friendship_id, selection):
        s = self._ready()
        self._owned(friendship_id)
        if not selection:
            raise ValueError('Select a positive count of owned gifts')
        info = one(s.friendship.friendship_info,lambda f:f.friendship_costume_id == friendship_id)
        maximum = self.max_friendship_level(friendship_id)
        if info is not None and info.level >= maximum:
            raise RelationshipCondition('Friendship is at its current cap')
        level,exp = (info.level,info.exp) if info is not None else (1,0)
        remaining = sum(self.tables.get('FriendshipLevelTable',(friendship_id,i)).requiredExpNextLevel
                        for i in range(level,maximum))-exp
        if remaining<=0:
            raise RelationshipCondition('No friendship experience remains before the current cap')
        owned = {i.item_unique_id:i for i in s.items.item_info if i.item_unique_id}
        gifts = {(r.itemType,r.itemId):r for r in self.tables.rows('FriendshipGiftTable').values()}
        materials, expected = [], 0
        for index,count in selection.items():
            if type(index) is not int or type(count) is not int or count <= 0 or index not in owned:
                raise ValueError('Gift selection must use owned inventory indices and positive counts')
            item = owned[index]
            row = gifts.get((item.type,item.item_id))
            if row is None or count > item.item_count or item.keep_flag or (item.expiry_time > 0 and item.expiry_time <= s.now_ms):
                raise RelationshipCondition('Gift is invalid, protected, expired or insufficient')
            selected = pb.ItemDBInfo(item_unique_id=index,type=item.type,item_id=item.item_id,item_count=count)
            materials.append(selected)
            if row.giftType not in (0,1):
                raise RelationshipCondition('Unsupported gift type '+str(row.giftType))
            favorite = row.giftType == 1 or friendship_id in row.favorFriendshipCostumeId
            unit_exp = row.favorExp if favorite else row.expValue
            if unit_exp<=0:
                raise RelationshipCondition('Gift has no supported positive experience value')
            # F896 checks the preview level before EACH selected unit. Permit
            # the last unit's overflow, but never consume further gifts at cap.
            if expected>=remaining or (count-1)*unit_exp>=remaining-expected:
                raise RelationshipCondition('Gift selection contains extra units after reaching the current cap')
            expected += count*unit_exp
        return materials, expected

    def gift(self, friendship_id, selection):
        self._prepare('FriendshipInfo','CostumeInfo','CharAwakeInfo','ItemInfo')
        materials, expected = self.gift_plan(friendship_id,selection)
        before = {i.item_unique_id:i.item_count for i in materials}
        # before uses the complete inventory count, not the selected count.
        before.update({i.item_unique_id:i.item_count for i in self.state.items.item_info if i.item_unique_id in selection})
        def read():
            self.state.items = self._query('ItemInfo')
            self.state.friendship = self._query('FriendshipInfo')
            return self.state
        def verify(r,s):
            counts = {i.item_unique_id:i.item_count for i in s.items.item_info}
            info = one(s.friendship.friendship_info,lambda v:v.friendship_costume_id == friendship_id)
            return (all(before[i]-counts.get(i,0) == n for i,n in selection.items()) and info is not None
                    and info.SerializeToString() == r.friendship_info.SerializeToString())
        response = self._mutate('FriendshipGift',dict(costume_id=friendship_id,item_info=materials),read,verify)
        return {'costume_id':friendship_id,'gained_exp':response.gained_exp,'table_exp_before_cap':expected,
                'level':response.friendship_info.level,'exp':response.friendship_info.exp,'consumed':selection}

    def available_specials(self):
        s = self._ready()
        cleared = {(v.group_id,v.id) for v in s.special.info}
        owned = {v.id for v in s.costumes.costume_info}
        levels = {v.friendship_costume_id:v.level for v in s.friendship.friendship_info}
        mapping = self.tables.rows('FriendshipCostumeTable')
        return [(r.groupId,r.id) for r in self.tables.rows('FriendshipSpecialEpisodeTable').values()
                if r.groupId in mapping and mapping[r.groupId].costumeId in owned
                and levels.get(r.groupId,1) >= r.unlockFriendshipLevel and (r.groupId,r.id) not in cleared]

    def clear_special(self,group_id,episode_id):
        self._prepare('FriendshipInfo','FriendshipSpecialEpisodeInfo','CostumeInfo')
        if (group_id,episode_id) not in self.available_specials():
            raise RelationshipCondition('Special story is locked or already cleared')
        def read():
            self.state.special = self._query('FriendshipSpecialEpisodeInfo')
            return self.state.special
        response = self._mutate('FriendshipSpecialEpisodeClear',dict(group_id=group_id,id=episode_id),read,
            lambda r,p:(r.clear_info.group_id,r.clear_info.id)==(group_id,episode_id)
            and any((v.group_id,v.id)==(group_id,episode_id) for v in p.info))
        return {'group_id':group_id,'id':episode_id,'verified':True,
                'reward_entries':len(response.reward_info_bundle.item_info)}

    def _dating_state(self,group_id):
        return one(self._ready().dating.episode_info,lambda e:e.group_id==group_id)

    def _messages(self,group_id):
        return sorted((r for r in self.tables.rows('DatingMessageTable').values() if r.groupId==group_id),key=lambda r:r.id)

    def _dating_ap(self,group_id):
        ct = one(self.tables.rows('DatingCostumeTable').values(),lambda r:r.episodeGroupId==group_id)
        if ct is None:
            raise RelationshipCondition('Unknown dating costume')
        s = self._ready()
        return s.balances[41] if ct.glutalkNewCostume==1 else s.balances[41]+(s.balances.get(42,0) if self.wallet_current else 0)

    def _dating_message_order(self, episodes):
        """Chronology follows episode pre/post groups, never numeric IDs."""
        groups = []
        for row in sorted(episodes.values(), key=lambda r:r.id):
            for group in (row.datingMessage1,row.datingMessage2):
                if group and group not in groups:
                    groups.append(group)
        return groups

    def dating_rewards(self,group_id):
        """Already-read message gifts, independent of further story/AP progress."""
        s=self._ready()
        state=self._dating_state(group_id)
        if state is None:return []
        episodes={r.id:r for r in self.tables.rows('DatingEpisodeTable').values() if r.groupId==group_id}
        if not episodes:raise RelationshipCondition('Unknown dating group')
        groups=self._dating_message_order(episodes)
        if state.last_message_group_id and state.last_message_group_id not in groups:
            raise RelationshipCondition('Current message group is not in this dating storyline')
        position=groups.index(state.last_message_group_id) if state.last_message_group_id else -1
        claimed={(v.group_id,v.id) for v in s.dating.reward_info}
        return [RelationshipAction('DatingMessageReward',dict(group_id=row.groupId,id=row.id),'unclaimed message gift')
                for mid in groups[:position+1] for row in self._messages(mid)
                if row.messageType==3 and (mid!=state.last_message_group_id or row.id<=state.last_message_id)
                and (row.groupId,row.id) not in claimed]

    def dating_next(self,group_id,*,choice=0,claim_rewards=True):
        """0317A/7058: resume post-chat, pre-chat, meeting, and unread gifts."""
        s = self._ready()
        state = self._dating_state(group_id)
        episodes = {r.id:r for r in self.tables.rows('DatingEpisodeTable').values() if r.groupId==group_id}
        if not episodes:
            raise RelationshipCondition('Unknown dating group')
        if any(row.episodeType not in (0,1,2) for row in episodes.values()):
            raise RelationshipCondition('Unsupported dating episode type')
        if state is None:
            ct = one(self.tables.rows('DatingCostumeTable').values(),lambda r:r.episodeGroupId==group_id)
            if ct is None or ct.costumeId not in {c.id for c in s.costumes.costume_info}:
                raise RelationshipCondition('Dating costume is not owned')
            return RelationshipAction('DatingEpisodeClear',dict(group_id=group_id,id=1),'first meeting')
        current = episodes.get(state.last_clear_id)
        if current is None:
            raise RelationshipCondition('Server episode is absent from current tables')
        rewards = {(v.group_id,v.id) for v in s.dating.reward_info}
        # Reward-bearing messages already read remain claimable, including when
        # the player has since advanced to a later message group.
        message_groups = self._dating_message_order(episodes)
        if state.last_message_group_id and state.last_message_group_id not in message_groups:
            raise RelationshipCondition('Current message group is not in this dating storyline')
        position = message_groups.index(state.last_message_group_id) if state.last_message_group_id else -1
        if claim_rewards:
            for mid in message_groups[:position+1]:
                for row in self._messages(mid):
                    reached = mid != state.last_message_group_id or row.id <= state.last_message_id
                    if row.messageType==3 and reached and (row.groupId,row.id) not in rewards:
                        return RelationshipAction('DatingMessageReward',dict(group_id=row.groupId,id=row.id),'unclaimed message gift')
        else:
            # DatingChatMessage 0x0600CFB2 hides the next answer while the
            # current last message is an unclaimed gift. The caller must
            # claim that gift before advancing, rather than bypass the gate.
            last_message=one(self._messages(state.last_message_group_id),lambda r:r.id==state.last_message_id)
            if (last_message is not None and last_message.messageType==3
                    and (last_message.groupId,last_message.id) not in rewards):
                return RelationshipAction('blocked',{},'当前聊天礼物尚未领取，领取后才能继续该约会剧情')
        rows = self._messages(state.last_message_group_id)
        last = rows[-1].id if rows else 0
        next_row = None
        if state.last_message_id < last:
            next_row = one(rows,lambda r:r.id==state.last_message_id+1)
        elif ((state.last_message_group_id==current.datingMessage1 and state.last_message_id==last)
              or (state.last_message_group_id==0 and state.last_message_id==0)):
            next_row = one(self._messages(current.datingMessage2),lambda r:r.id==1)
        else:
            # End of the next episode's pre-chat enables its meeting.
            pending = episodes.get(state.last_clear_id+1)
            if pending is not None and pending.datingMessage1==state.last_message_group_id:
                if self._dating_ap(group_id)<=0:
                    return RelationshipAction('blocked',{},'dating AP exhausted')
                return RelationshipAction('DatingEpisodeClear',dict(group_id=group_id,id=pending.id),'pre-chat finished')
            # 7058 marks the daily pre-chat available only when AP is present.
            post_rows = self._messages(current.datingMessage2)
            if (state.last_clear_id < max(episodes) and self._dating_ap(group_id)>0 and post_rows
                    and state.last_message_group_id==current.datingMessage2 and state.last_message_id==post_rows[-1].id):
                pending = episodes.get(state.last_clear_id+1)
                if pending is not None:
                    next_row=one(self._messages(pending.datingMessage1),lambda r:r.id==1)
        if next_row is None:
            if state.last_clear_id < max(episodes) and self._dating_ap(group_id)<=0:
                return RelationshipAction('blocked',{},'dating AP exhausted')
            return RelationshipAction('done',{},'no available next message or meeting')
        if next_row.messageType not in (1,2,3):
            raise RelationshipCondition('Unsupported dating message type '+str(next_row.messageType))
        if next_row.triggerType not in (0,1):
            raise RelationshipCondition('Unsupported dating trigger type '+str(next_row.triggerType))
        selected = 0
        if next_row.messageType==1 and next_row.speakerType==1:
            choices=[next_row.message1DatingTextId,next_row.message2DatingTextId]
            if type(choice) is not int or choice not in (0,1) or not any(choices):
                raise ValueError('Dialogue choice index is unavailable')
            # D035: SetSelectAnswer marks ANY zero text ID as a single-answer
            # dialogue, whose wire SelectTextId MUST be zero, not its text ID.
            selected=choices[choice] if all(choices) else 0
        return RelationshipAction('DatingMessageUpdate',dict(group_id=next_row.groupId,id=next_row.id,select_text_id=selected),'next dialogue')

    def dating_step(self,group_id,*,choice=0):
        self._prepare('DatingInfo')
        action=self.dating_next(group_id,choice=choice)
        return self._execute_dating(group_id,action)

    def _execute_dating(self,group_id,action):
        if action.name in ('done','blocked'):
            return {'action':action.name,'reason':action.reason}
        before_free=self.state.balances[41]
        def read():
            self.state.dating=self._query('DatingInfo')
            if action.name=='DatingEpisodeClear':
                self.state.balances.update(self._costs())
            return self.state.dating
        def verify(r,p):
            if action.name=='DatingMessageReward':
                return any((v.group_id,v.id)==(action.parameters['group_id'],action.parameters['id']) for v in p.reward_info)
            info=one(p.episode_info,lambda v:v.group_id==group_id)
            if info is None or info.SerializeToString()!=r.episode_info.SerializeToString():
                return False
            if action.name=='DatingEpisodeClear':
                return info.last_clear_id==action.parameters['id']
            if (info.last_message_group_id,info.last_message_id)!=(action.parameters['group_id'],action.parameters['id']):
                return False
            selected=action.parameters['select_text_id']
            return not selected or any((v.group_id,v.id,v.select_text_id)==(action.parameters['group_id'],action.parameters['id'],selected) for v in p.message_choice_info)
        response=self._mutate(action.name,action.parameters,read,verify)
        if action.name=='DatingEpisodeClear' and action.parameters['id']>1:
            self._consume_ap(41,42,before_free)
        return {'action':action.name,**action.parameters,'verified':True}

    def run_dating(self,group_id,*,choice=0,max_steps=500,max_episodes=1):
        if type(max_steps) is not int or type(max_episodes) is not int or max_steps<1 or max_episodes<0:
            raise ValueError('Positive steps and nonnegative episode limit required')
        events=[]
        clears=0
        self._prepare('DatingInfo')
        for _ in range(max_steps):
            action=self.dating_next(group_id,choice=choice)
            if action.name in ('done','blocked'):
                return {'group_id':group_id,'stop':action.reason,'events':events,'episodes_completed':clears}
            if action.name=='DatingEpisodeClear' and clears>=max_episodes:
                return {'group_id':group_id,'stop':'episode limit reached','events':events,'episodes_completed':clears}
            if action.name=='DatingMessageUpdate' and clears>=max_episodes:
                current=self._dating_state(group_id)
                episode=self.tables.get('DatingEpisodeTable',(group_id,current.last_clear_id))
                if action.parameters['group_id']!=episode.datingMessage2:
                    return {'group_id':group_id,'stop':'episode limit reached; post-chat drained','events':events,'episodes_completed':clears}
            event=self._execute_dating(group_id,action)
            events.append(event)
            clears+=event['action']=='DatingEpisodeClear'
        raise RuntimeError('Dating watchdog exceeded; current state was saved, no mutation retried')

    def buy_dating_ap(self,count,*,price_index=0):
        self._prepare('DatingInfo')
        settings=self.tables.get('DatingDefaultTable',0)
        if type(count) is not int or count<1 or self.state.dating.daily_purchase_count+count>settings.DailyPurchaseLimit:
            raise RelationshipCondition('Dating purchase count exceeds daily allowance')
        if type(price_index) is not int or not 0<=price_index<len(settings.PurchasePriceType):
            raise ValueError('Unknown dating payment option')
        kind,identifier,amount=(settings.PurchasePriceType[price_index],settings.PurchasePriceId[price_index],settings.PurchasePriceCount[price_index]*count)
        if not self.wallet_current or kind not in self.state.balances:
            raise RelationshipCondition('Fresh login wallet is required for this payment')
        if self.state.balances[kind]<amount:
            raise RelationshipCondition('Insufficient selected currency; no fallback purchase')
        before=self.state.dating.daily_purchase_count
        item=pb.ItemDBInfo(type=kind,item_id=identifier,item_count=amount)
        def read():
            self.state.dating=self._query('DatingInfo')
            return self.state.dating
        r=self._mutate('DatingApBuy',dict(buy_count=count,use_item_info=item),read,
            lambda r,p:r.daily_purchase_count==before+count==p.daily_purchase_count)
        self.state.balances[kind]-=amount
        if 42 in self.state.balances:
            self.state.balances[42]+=count
        if self.user is not None:
            attr={2:'jewelry',3:'free_jewelry',44:'my_room_deco_coin'}.get(kind)
            if attr:setattr(self.user,attr,getattr(self.user,attr)-amount)
            self.user.dating_ap_stack+=count
        return {'purchased':count,'payment_type':kind,'payment_id':identifier,'payment_count':amount,'daily_purchase_count':r.daily_purchase_count}

    def partner_plans(self):
        s=self._ready()
        plans=[]
        levels=sorted(self.tables.rows('SolidarityLevelTable').values(),key=lambda v:v.id)
        for char in s.characters.char_info:
            config=self.tables.rows('LikabilityPartnerTable').get(char.id//10)
            if config is None:
                continue
            points=sum(v.point for v in s.partners.char_partner_info
                       if v.main_unique_id==char.id//10 and v.sub_unique_id in config.partnerUniqueIds)
            level=levels[-1].id
            for row in levels:
                if points<row.solidarityLevelRequire:
                    level=row.id;break
            if char.solidarity_reward<level:
                plans.append(RelationshipAction('CharPartnerReward',dict(inven_index=char.inven_index,reward_step=char.solidarity_reward+1)))
            for partner in s.partners.char_partner_info:
                if (partner.main_unique_id==char.id//10 and partner.reward==0
                        and partner.point>=self.tables.get('GameDefaultTable',0).partnerLikabilityMax
                        and partner.sub_unique_id in config.partnerUniqueIds):
                    other=one(s.characters.char_info,lambda c:c.id//10==partner.sub_unique_id)
                    if other is not None:
                        plans.append(RelationshipAction('CharPartnerStoryReward',dict(inven_index=char.inven_index,partner_char_index=other.inven_index)))
        return plans

    def claim_partner(self,action):
        self._prepare('CharInfo','CharPartnerInfo')
        if action not in self.partner_plans():
            raise RelationshipCondition('Partner reward is not currently available')
        char=one(self.state.characters.char_info,lambda c:c.inven_index==action.parameters['inven_index'])
        other=one(self.state.characters.char_info,lambda c:c.inven_index==action.parameters.get('partner_char_index'))
        def read():
            self.state.characters=self._query('CharInfo')
            self.state.partners=self._query('CharPartnerInfo')
            return self.state
        def verify(r,s):
            if action.name=='CharPartnerReward':
                updated=one(s.characters.char_info,lambda c:c.inven_index==char.inven_index)
                return updated is not None and updated.solidarity_reward>=action.parameters['reward_step']
            return any(v.main_unique_id==char.id//10 and v.sub_unique_id==other.id//10 and v.reward!=0 for v in s.partners.char_partner_info)
        self._mutate(action.name,action.parameters,read,verify)
        return {'action':action.name,**action.parameters,'verified':True}

    def summary(self):
        s=self._ready()
        owned={v.id for v in s.costumes.costume_info}
        friendship=[]
        for key,row in sorted(self.tables.rows('FriendshipCostumeTable').items()):
            if row.costumeId not in owned:continue
            info=one(s.friendship.friendship_info,lambda v:v.friendship_costume_id==key)
            item={'costume_id':key,'level':info.level if info is not None else 1,'exp':info.exp if info is not None else 0,
                  'max_level':self.max_friendship_level(key)}
            for mode in ('normal','quick'):
                try:item[mode]=self.counseling_plan(key,quick=mode=='quick').parameters
                except RelationshipCondition as exc:item[mode+'_blocked']=str(exc)
            friendship.append(item)
        dating=[]
        for row in sorted(self.tables.rows('DatingCostumeTable').values(),key=lambda r:r.id):
            if row.costumeId not in owned and self._dating_state(row.episodeGroupId) is None:continue
            action=self.dating_next(row.episodeGroupId)
            dating.append({'group_id':row.episodeGroupId,'costume_id':row.costumeId,'next':action.name,'parameters':action.parameters,'reason':action.reason})
        gift_keys={(r.itemType,r.itemId) for r in self.tables.rows('FriendshipGiftTable').values()}
        return {'friendship':friendship,'dating':dating,'balances':s.balances,
            'special_stories_available':self.available_specials(),
            'gifts':[{'inven_index':i.item_unique_id,'id':i.item_id,'type':i.type,'count':i.item_count,'protected':bool(i.keep_flag)} for i in s.items.item_info if (i.type,i.item_id) in gift_keys],
            'partner_rewards':[{'name':a.name,'parameters':a.parameters} for a in self.partner_plans()],
            'stacked_ap_known':self.user is not None and self.wallet_current,'wallet_current':self.wallet_current,
            'stacked_ap_and_wallet_known':self.user is not None and self.wallet_current}
