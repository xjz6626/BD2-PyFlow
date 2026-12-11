"""State-aware workflows on top of all captured protocol bindings.

Battle providers must compute current battle inputs/results; captured results
are not defaults. Mutations are never automatically retried.
"""
from dataclasses import dataclass
import time
import protos_pb2 as pb
from account_inventory_module import AccountInventory, prepare_equipment_break
from assistant_resources import free_balances
from arena_rules import arena_eligibility, arena_postcheck, arena_idle, arena_boost_max
from battle_charge import initialize_battle_charge_costs


class WorkflowPrecondition(ValueError):
    """Authored local eligibility failure; no mutation was sent."""


class BattleTeamPrecondition(WorkflowPrecondition):
    """Fixed public explanations for invalid saved ordinary battle teams."""
    MESSAGES = {
        'formation': '请在游戏的活动编队中保存 1–5 人且站位不重复的普通战队，再继续剩余日常。',
        'sequence': '普通战队出手顺序重复或无效，请在游戏中重新保存普通战队，再继续剩余日常。',
        'character': '普通战队包含未持有的角色或无效站位，请重新保存普通战队，再继续剩余日常。',
        'duplicate': '普通战队重复使用同一角色，请重新保存普通战队，再继续剩余日常。',
        'temporary': '当前普通战队中的剧情／试用临时角色没有可用服装，无法用于本次挑战。请在游戏的活动编队中保存已持有常驻角色组成的普通战队，再继续剩余日常。',
        'costume': '普通战队所选服装不在当前库存中，请在游戏中重新选择已持有服装并保存普通战队，再继续剩余日常。',
        'ownership': '普通战队所选服装与角色不匹配，请重新保存普通战队，再继续剩余日常。',
    }

    def __init__(self, reason):
        self.public_message = self.MESSAGES.get(reason, '普通战队配置未通过本地校验，请检查并保存普通战队。')
        super().__init__(self.public_message)


class WorkflowFailure(RuntimeError):
    def __init__(self, phase, *, reconciliation_required=False, observation=None, diagnostics=None):
        super().__init__(phase + ' failed')
        self.phase = phase
        self.reconciliation_required = reconciliation_required
        self.observation = observation
        self.diagnostics = diagnostics or {}


def require(value, phase):
    if value is None:
        raise WorkflowFailure(phase)
    return value


def require_mutation(value, phase, observation=None):
    if value is None:
        raise WorkflowFailure(phase, reconciliation_required=True, observation=observation)
    return value


def observe_after(phase, reader):
    try:
        observation = reader()
    except Exception as exc:
        raise WorkflowFailure(phase + ' post-state query', reconciliation_required=True) from exc
    if observation is None:
        raise WorkflowFailure(phase + ' post-state query', reconciliation_required=True)
    return observation


@dataclass
class MailReceipt:
    responses: tuple
    selected_indices: tuple
    remaining_count: int

    def combined_response(self):
        if not self.responses:
            return None
        response = pb.MailOpenResponse()
        for item in self.responses:
            response.MergeFrom(item)
        return response


class MailFlow:
    def __init__(self, api):
        self.api = api

    def inbox(self, page_size=100, max_pages=100):
        if not 1 <= page_size <= 100 or max_pages < 1:
            raise ValueError('Mail page size must be 1..100 and max_pages positive')
        cursor = 0
        records = {}
        for _ in range(max_pages):
            response = require(self.api.mail.mail_info(start_inven_index=cursor, select_count=page_size), 'MailInfo')
            page = list(response.mail_info)
            if not page:
                return list(records.values()), response.total_count
            for mail in page:
                records[mail.inven_index] = mail
            if response.total_count > 0 and len(records) >= response.total_count:
                return list(records.values()), response.total_count
            # Client captured cursor = last (largest) returned inventory index;
            # neither min-1 nor max+1 matches the observed request sequence.
            next_cursor = max(mail.inven_index for mail in page)
            if next_cursor <= cursor:
                raise WorkflowFailure('MailInfo cursor did not advance')
            cursor = next_cursor
        raise WorkflowFailure('MailInfo pagination limit')

    def claim_all(self, batch_size=100, now_ms=None):
        if not 1 <= batch_size <= 100:
            raise ValueError('Local claim batch size must be 1..100')
        mails, total = self.inbox()
        now_ms = int(time.time() * 1000) if now_ms is None else now_ms
        indices = [mail.inven_index for mail in mails if not mail.is_open and
                   (not mail.reward_expire_time or mail.reward_expire_time > now_ms) and
                   any(count > 0 for count in mail.item_count)]
        responses = []
        for start in range(0, len(indices), batch_size):
            selected = indices[start:start + batch_size]
            response = self.api.mail.mail_open(inven_index=selected)
            post, remaining = observe_after('MailOpen', self.inbox)
            require_mutation(response, 'MailOpen', observation=post)
            if set(selected) & {mail.inven_index for mail in post if not mail.is_open}:
                raise WorkflowFailure('MailOpen post-state still claimable', reconciliation_required=True, observation=post)
            responses.append(response)
            total = remaining
        return MailReceipt(tuple(responses), tuple(indices), total)


@dataclass
class BattleRun:
    enter: object
    supporter: object
    start: object
    verified_state: object
    end: object


class BattleFlow:
    def __init__(self, api):
        self.api = api

    def run(self, enter_parameters, start_provider, result_provider):
        if not callable(start_provider) or not callable(result_provider):
            raise TypeError('Current battle start/result providers are required')
        entered = self.api.battle.battle_enter(**enter_parameters)
        if entered is None:
            require_mutation(entered, 'BattleEnter', observation=self.api.battle.battle_verify_state())
        supporter = require(self.api.battle.supporter_battle_info(
            battle_mode=enter_parameters.get('battle_mode', 0)), 'SupporterBattleInfo')
        start_parameters = start_provider(entered, supporter)
        started = self.api.battle.battle_start(**start_parameters)
        if started is None:
            require_mutation(started, 'BattleStart', observation=self.api.battle.battle_verify_state())
        verified = require(self.api.battle.battle_verify_state(), 'BattleVerifyState')
        finish_parameters = result_provider(entered, started, verified)
        if 'battle_result' not in finish_parameters:
            raise ValueError('A computed battle_result is required, not a captured default')
        ended = self.api.battle.battle_end(**finish_parameters)
        if ended is None:
            require_mutation(ended, 'BattleEnd', observation=self.api.battle.battle_verify_state())
        if ended.battle_result != finish_parameters['battle_result']:
            raise WorkflowFailure('BattleEnd result mismatch', reconciliation_required=True, observation=ended)
        return BattleRun(entered, supporter, started, verified, ended)

    def verify(self):
        return self.api.battle.battle_verify_state()

    def exit(self, resume_cancel=False):
        response = self.api.battle.battle_exit(is_resume_cancel=resume_cancel)
        if response is None:
            require_mutation(response, 'BattleExit', observation=self.api.battle.battle_verify_state())
        return response


class PvpFlow:
    def __init__(self, api, tables=None):
        self.api = api
        self.tables = tables
        self.result_provider = None

    def run(self, boost_pvp_ticket, result_provider=None, *, persistent_tickets=0, on_matching=None,
            client_verified_skip=False):
        if type(boost_pvp_ticket) is not int or not 1 <= boost_pvp_ticket <= arena_boost_max(self.tables):
            raise ValueError('Ticket boost is outside the current client range')
        if type(persistent_tickets) is not int or persistent_tickets < 0:
            raise ValueError('Persistent ticket budget must be nonnegative')
        if result_provider is not None and not callable(result_provider):
            raise TypeError('A computed-result provider must be callable')
        self.before_persistent = self.after_persistent = None
        idle = require(self.api.battle.battle_verify_state(), 'BattleVerifyState before PvP')
        if not arena_idle(idle):
            raise WorkflowFailure('Existing battle requires reconciliation', reconciliation_required=True,
                                  observation=idle)
        costs = initialize_battle_charge_costs(
            lambda name, **params: self.api.call(name, **params), idle_state=idle)
        refresh_wallet = getattr(self.api.client, 'arena_refresh_wallet', None)
        if persistent_tickets:
            if not callable(refresh_wallet):
                raise WorkflowPrecondition('当前服务未提供持久竞技场券实时登录刷新，未发送匹配请求。')
            wallet = require(refresh_wallet('before'), 'LoginUser before PvP payment')
            self.before_persistent = int(wallet.pvp_ticket_stack)
        # Apply payment and state gates to every provider, including injected
        # calculators. A provider is never permission to bypass eligibility.
        info = require(self.api.pvp.pvp_battle_user_info(), 'PvpBattleUserInfo before PvP')
        self.before_free = free_balances(costs).get(15)
        self.before_user = info
        self.eligibility = arena_eligibility(dict(BattleVerifyState=idle, ChargeCostInfo=costs,
                                                 PvpBattleUserInfo=info), boost_pvp_ticket,
             persistent_tickets=persistent_tickets, persistent_balance=self.before_persistent,
             persistent_balance_current=self.before_persistent is not None,
             max_tickets=arena_boost_max(self.tables))
        if not self.eligibility['available']:
            error=WorkflowPrecondition(self.eligibility['reason'])
            error.eligibility=self.eligibility
            raise error
        if result_provider is None:
            if self.tables is None:
                raise ValueError('Current design tables are required for the Python PvP provider')
            from battle_engine.provider import PythonPvpResultProvider
            result_provider = PythonPvpResultProvider.capture(self.tables, self.api)
        self.result_provider = result_provider
        if on_matching is not None:
            on_matching()
        self.matching_started = True
        matched = self.api.pvp.pvp_battle_matching(boost_pvp_ticket=boost_pvp_ticket)
        if matched is None:
            # Save the matching response before the reconciliation read replaces
            # last_result. A business rejection plus a confirmed idle state is
            # a definite failed match, unlike a timeout or an undecoded success.
            transport = dict(getattr(self.api.client, 'last_result', {}))
            observation = self.api.battle.battle_verify_state()
            rejected = (transport.get('path') == '/PvpBattleMatching'
                        and transport.get('http_status') == 200
                        and type(transport.get('error_type')) is int
                        and transport['error_type'] != 0)
            idle = arena_idle(observation)
            unchanged=False
            if rejected and idle and getattr(self,'before_user',None) is not None:
                after_costs=self.api.call('ChargeCostInfo',element_type=[15])
                after_info=self.api.pvp.pvp_battle_user_info()
                unchanged=(after_costs is not None and after_info is not None
                    and free_balances(after_costs).get(15)==self.before_free
                    and after_info.SerializeToString(deterministic=True)==self.before_user.SerializeToString(deterministic=True))
                if self.eligibility['payment']['persistent']:
                    wallet = refresh_wallet('matching-rejection')
                    unchanged = unchanged and wallet is not None and wallet.pvp_ticket_stack == self.before_persistent
            raise WorkflowFailure('PvpBattleMatching', reconciliation_required=not (rejected and idle and unchanged),
                                  observation=observation, diagnostics=transport)
        state = observe_after('PvpBattleMatching', self.api.battle.battle_verify_state)
        from assistant_recovery import arena_match_verified, arena_finish
        if not arena_match_verified(state, info.engine_type):
            raise WorkflowFailure('Matched battle verification incomplete or teams missing', reconciliation_required=True,
                                  observation=state)
        frozen_state = state.SerializeToString(deterministic=True)
        finish = arena_finish(result_provider, matched, state, client_verified_skip=client_verified_skip)
        if type(finish.get('battle_result')) is not int or finish['battle_result'] not in (1, 2):
            raise WorkflowFailure('A terminal computed PvP result is required', reconciliation_required=True)
        current = observe_after('PvP pre-settlement', self.api.battle.battle_verify_state)
        if current.SerializeToString(deterministic=True) != frozen_state:
            raise WorkflowFailure('Battle changed during PvP calculation', reconciliation_required=True,
                                  observation=current)
        arena_claim_send(self.api, 'end', details=finish)
        ended = self.api.pvp.pvp_battle_end(**finish)
        if ended is None:
            require_mutation(ended, 'PvpBattleEnd', observation=self.api.battle.battle_verify_state())
        if ended.battle_result != finish['battle_result']:
            raise WorkflowFailure('PvP result mismatch', reconciliation_required=True, observation=ended)
        # This journaled checkpoint permits a later attempt to exit only this
        # confirmed settled match. A failed checkpoint leaves the end untouched.
        observe_after('PvpBattleEnd', self.api.battle.battle_verify_state)
        arena_claim_send(self.api, 'exit')
        BattleFlow(self.api).exit()
        if self.eligibility['payment']['persistent']:
            wallet = observe_after('PvP persistent payment', lambda: refresh_wallet('after'))
            self.after_persistent = int(wallet.pvp_ticket_stack)
        self.post_state = observe_after('BattleExit', self.api.battle.battle_verify_state)
        self.post_user = observe_after('PvP account', self.api.pvp.pvp_battle_user_info)
        self.post_costs = observe_after('PvP payment', lambda: self.api.call('ChargeCostInfo', element_type=[15]))
        self.postcheck = arena_postcheck(self.before_user, self.before_free, boost_pvp_ticket,
                                        ended, self.post_state, self.post_user, self.post_costs,
                                        before_persistent=self.before_persistent,
                                        after_persistent=self.after_persistent)
        self.resource_changes = self.postcheck['resource_changes']
        if not self.postcheck['verified']:
            failed = ','.join(k for k, v in self.postcheck['checks'].items() if not v)
            raise WorkflowFailure('PvP final post-state ' + failed, reconciliation_required=True,
                                  observation=self.post_state)
        return ended


def arena_claim_send(api, phase, *, source=None, details=None):
    """Atomically reserve a mutation in its original match evidence directory.

    The immutable claim survives a process crash and links resume directories.
    It is local duplicate-send protection, not server-supported idempotency.
    Non-journal clients (offline protocol tests) have no filesystem to reserve.
    """
    import json
    from pathlib import Path
    destination = getattr(api.client, 'directory', None)
    if not isinstance(destination, (str, Path)):
        return
    destination = Path(destination).resolve()
    origin = Path(source).resolve() if source is not None else destination
    value = dict(phase=phase, source=str(origin), evidence=str(destination), parameters=details or {})
    try:
        with (origin / ('arena-' + phase + '-claim.private.json')).open('x', encoding='utf-8') as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2)
            stream.flush()
            import os
            os.fsync(stream.fileno())
    except FileExistsError as exc:
        raise WorkflowFailure('PvP ' + phase + ' already reserved; reconcile original evidence',
                              reconciliation_required=True) from exc


@dataclass
class EquipmentChange:
    responses: tuple
    post_inventory: object


class EquipmentFlow:
    def __init__(self, api):
        self.api = api

    def snapshot(self):
        return AccountInventory(self.api.client).refresh_client_subset()

    def dismantle(self, snapshot, indices):
        plan = prepare_equipment_break(snapshot, indices)
        results = []
        post = None
        for request in plan.requests():
            result = self.api.equipment.equip_break(request)
            post = observe_after('EquipBreak', self.api.equipment.equip_info)
            require_mutation(result, 'EquipBreak', observation=post)
            require(post, 'EquipInfo after dismantling')
            if set(request.inven_index) & {item.inven_index for item in post.equip_info}:
                raise WorkflowFailure('EquipBreak post-state mismatch', reconciliation_required=True, observation=post)
            results.append(result)
        return EquipmentChange(tuple(results), post)

    def smelt(self, snapshot, inven_index, attempts, target_score=0):
        if inven_index not in {item.inven_index for item in snapshot.equipment.equip_info}:
            raise ValueError('Equipment is not owned in the supplied fresh snapshot')
        response = self.api.equipment.equip_sequence_smelting(inven_index=inven_index,
                                                             smelting_count=attempts, target_score=target_score)
        post = observe_after('EquipSequenceSmelting', self.api.equipment.equip_info)
        require_mutation(response, 'EquipSequenceSmelting', observation=post)
        require(post, 'EquipInfo after smelting')
        if response.try_count > attempts:
            raise WorkflowFailure('Smelting attempt count exceeded request', reconciliation_required=True, observation=response)
        return EquipmentChange((response,), post)

    def upgrade_to_break(self, snapshot, indices, target_level):
        # Uses the same conservative ownership/protection checks as dismantling.
        selected = prepare_equipment_break(snapshot, indices).indices
        response = self.api.equipment.equip_upgrade_to_break_auto(equip_inven_index=selected,
                                                                 upgrade_target_level=target_level)
        post = observe_after('EquipUpgradeToBreakAuto', self.api.equipment.equip_info)
        require_mutation(response, 'EquipUpgradeToBreakAuto', observation=post)
        require(post, 'EquipInfo after upgrade-to-break')
        # result_type controls whether it stopped at target level or another
        # condition; HTTP/business success must not imply every item was deleted.
        return EquipmentChange((response,), post)

    def use_preset(self, slot, deck_power):
        response = self.api.equipment.preset_use(slot=slot, deck_power=deck_power)
        deck = observe_after('PresetUse', self.api.characters.deck_info)
        require_mutation(response, 'PresetUse', observation=deck)
        require(deck, 'DeckInfo after PresetUse')
        return response, deck

    def apply_batch(self, snapshot, changes):
        owned_chars = {char.inven_index for char in snapshot.characters.char_info}
        owned_equipment = {equip.inven_index for equip in snapshot.equipment.equip_info}
        selected = []
        used = set()
        for char_index, equipment in changes.items():
            if char_index not in owned_chars:
                raise ValueError('Character is not in the supplied owned snapshot')
            equipment = list(equipment)
            # Zero denotes an empty slot; nonzero indices must be owned and not
            # assigned twice within the same batch.
            indices = [index for index in equipment if index]
            if any(index not in owned_equipment for index in indices) or used.intersection(indices) or len(set(indices)) != len(indices):
                raise ValueError('Equipment is unowned or assigned more than once')
            used.update(indices)
            selected.append({'char_inven_index': char_index, 'equip_inven_index': equipment})
        response = self.api.equipment.equip_batch_use(equip_batch_info=selected)
        post = observe_after('EquipBatchUse', self.api.characters.char_info)
        require_mutation(response, 'EquipBatchUse', observation=post)
        return response, require(post, 'CharInfo after equipment batch')


def material_selection(snapshot, selection, now_ms=None):
    """Build exact ItemDBInfo costs from owned inventory; never substitute money."""
    now_ms = int(time.time() * 1000) if now_ms is None else now_ms
    owned = {item.item_unique_id: item for item in snapshot.items.item_info}
    materials = []
    for index, count in selection.items():
        if type(index) is not int or index <= 0 or index not in owned or type(count) is not int or count <= 0:
            raise ValueError('Material selection must use owned indices and positive counts')
        item = owned[index]
        if count > item.item_count or item.keep_flag or (item.expiry_time > 0 and item.expiry_time <= now_ms):
            raise ValueError('Material is insufficient, protected or expired')
        selected = pb.ItemDBInfo()
        selected.CopyFrom(item)
        selected.item_count = count
        materials.append(selected)
    return materials


class GrowthFlow:
    def __init__(self, api):
        self.api = api

    def grow(self, snapshot, character_index, selection):
        if character_index not in {char.inven_index for char in snapshot.characters.char_info}:
            raise ValueError('Character is not in the current owned snapshot')
        response = self.api.characters.char_growth(inven_index=character_index,
                                                   item_info=material_selection(snapshot, selection))
        post = observe_after('CharGrowth', self.api.characters.char_info)
        require_mutation(response, 'CharGrowth', observation=post)
        return response, require(post, 'CharInfo after growth')

    def activate_nodes(self, snapshot, character_index, costume_index, node_ids, selection):
        if character_index not in {char.inven_index for char in snapshot.characters.char_info}:
            raise ValueError('Character is not owned')
        if costume_index not in {costume.inven_index for costume in snapshot.costumes.costume_info}:
            raise ValueError('Costume is not owned')
        response = self.api.characters.costume_node_activation(char_inven_index=character_index,
            costume_inven_index=costume_index, id=list(node_ids), item_info=material_selection(snapshot, selection))
        post = observe_after('CostumeNodeActivation', self.api.characters.costume_info)
        require_mutation(response, 'CostumeNodeActivation', observation=post)
        return response, require(post, 'CostumeInfo after activation')


class DatingFlow:
    """Legacy explicit calls plus the table-backed relationship state machine.

    Prefer run()/step() for automated progression. messages()/clear_episode()
    retain the original explicit-call API for existing integrations.
    """
    def __init__(self, api, *, tables=None, user=None):
        self.api = api
        self.tables = tables
        self.user = user
        self._relationship_service = None

    def service(self):
        if self.tables is None:
            raise ValueError('Automatic dating requires current extracted design tables')
        if self._relationship_service is None:
            from relationship_module import RelationshipService
            self._relationship_service = RelationshipService(self.api,self.tables,self.user)
        return self._relationship_service

    def run(self, group_id, **options):
        return self.service().run_dating(group_id,**options)

    def step(self, group_id, **options):
        return self.service().dating_step(group_id,**options)

    def messages(self, group_id, message_ids):
        ids = list(message_ids)
        if not ids or len(set(ids)) != len(ids) or any(type(index) is not int or index <= 0 for index in ids):
            raise ValueError('Provide an ordered selection of current message IDs')
        require(self.api.dating.dating_info(), 'DatingInfo before messages')
        results = []
        for index in ids:
            response = self.api.dating.dating_message_update(group_id=group_id, id=index)
            if response is None:
                state = observe_after('DatingMessageUpdate', self.api.dating.dating_info)
                require_mutation(response, 'DatingMessageUpdate', observation=state)
            results.append(response)
        return tuple(results), observe_after('DatingMessageUpdate', self.api.dating.dating_info)

    def clear_episode(self, group_id, episode_id):
        require(self.api.dating.dating_info(), 'DatingInfo before clear')
        response = self.api.dating.dating_episode_clear(group_id=group_id, id=episode_id)
        post = observe_after('DatingEpisodeClear', self.api.dating.dating_info)
        require_mutation(response, 'DatingEpisodeClear', observation=post)
        return response, require(post, 'DatingInfo after clear')


class RouletteFlow:
    def __init__(self, api):
        self.api = api

    def draw(self, snapshot, event_schedule_id, draw_type, count, selection):
        before = require(self.api.minigames.mini_game_roulette_info(event_schedule_id=[event_schedule_id]), 'MiniGameRouletteInfo')
        if event_schedule_id not in {entry.event_schedule_id for entry in before.roulette_info}:
            raise ValueError('Roulette schedule is not in the current server response')
        response = self.api.minigames.mini_game_roulette_draw(event_schedule_id=event_schedule_id,
            draw_type=draw_type, draw_count=count, consume_item=material_selection(snapshot, selection))
        post = observe_after('MiniGameRouletteDraw', lambda: self.api.minigames.mini_game_roulette_info(event_schedule_id=[event_schedule_id]))
        require_mutation(response, 'MiniGameRouletteDraw', observation=post)
        return response, require(post, 'MiniGameRouletteInfo after draw')


class RewardFlow:
    def __init__(self, api):
        self.api = api

    def completed_dispatches(self):
        before = require(self.api.dispatch.dispatch_info(), 'DispatchInfo')
        indices = [item.id for item in before.dispatch_info if 0 < item.end_time <= item.server_now_time]
        if not indices:
            return None
        # DispatchReward was validated before this user capture, but is absent
        # from its 143-route set. Retain the already implemented legacy route.
        response = self.api.client.send_request('/DispatchReward', pb.DispatchRewardRequest(dispatch_id=indices),
                                                pb.DispatchRewardResponse, retries=1)
        post = observe_after('DispatchReward', self.api.dispatch.dispatch_info)
        require_mutation(response, 'DispatchReward', observation=post)
        require(post, 'DispatchInfo after reward')
        if set(indices) & {item.id for item in post.dispatch_info}:
            raise WorkflowFailure('Dispatch reward post-state mismatch', reconciliation_required=True, observation=post)
        return response

    def cafeteria(self, *, before=None):
        before = require(self.api.cafeteria.cafeteria_info(), 'CafeteriaInfo') if before is None else before
        response = self.api.cafeteria.cafeteria_cumulative_reward()
        post = observe_after('CafeteriaCumulativeReward', self.api.cafeteria.cafeteria_info)
        require_mutation(response, 'CafeteriaCumulativeReward', observation=post)
        require(post, 'CafeteriaInfo after reward')
        if post.cafeteria_info.reward_receipt_time <= before.cafeteria_info.reward_receipt_time:
            raise WorkflowFailure('Cafeteria receipt time post-state', reconciliation_required=True, observation=post)
        return response, before, post

    def missions(self, group_type, group_id, event_id=0, *, expected=None, period_reset=None):
        if group_type not in (0, 1, 2) or group_id < 0:
            raise ValueError('Use a current server/table-backed mission group')
        info = (self.api.events.event_mission_info if group_type == 2 else self.api.missions.mission_info)
        before=require(info(), 'Mission info pre-state')
        if expected is not None:
            reset_field='daily_mission_reset_time' if group_type==0 else 'weekly_mission_reset_time'
            current={(m.group_id,m.id) for m in before.mission_info if m.group_type==group_type and not m.is_complete}
            if getattr(before,reset_field)!=period_reset or not set(expected)<=current:
                raise WorkflowFailure('Mission pre-state changed; no claim sent',reconciliation_required=False,observation=before)
        response = self.api.missions.mission_clear(is_all=True, group_type=group_type,
                                                   group_id=group_id, event_id=event_id)
        transport=dict(getattr(self.api.client,'last_result',{}))
        post = observe_after('MissionClear', info)
        if response is None and (transport.get('path')=='/MissionClear' and transport.get('http_status')==200
            and type(transport.get('error_type')) is int and transport['error_type']!=0
            and before.SerializeToString(deterministic=True)==post.SerializeToString(deterministic=True)):
            raise WorkflowFailure('MissionClear business rejection; current mission state unchanged',
                                  reconciliation_required=False,observation=post,diagnostics=transport)
        require_mutation(response, 'MissionClear', observation=post)
        require(post, 'Mission info post-state')
        return response, post

    def pass_rewards(self, pass_id, *, before=None):
        before = require(self.api.missions.pass_info(), 'PassInfo') if before is None else before
        if pass_id not in {entry.id for entry in before.pass_info}:
            raise ValueError('Pass ID not in the current server response')
        response = self.api.missions.pass_reward(pass_id=pass_id, is_all=True)
        transport=dict(getattr(self.api.client,'last_result',{}))
        post = observe_after('PassReward', self.api.missions.pass_info)
        if response is None and post is not None and (transport.get('path')=='/PassReward' and transport.get('http_status')==200
            and type(transport.get('error_type')) is int and transport['error_type']!=0
            and before.SerializeToString(deterministic=True)==post.SerializeToString(deterministic=True)):
            raise WorkflowFailure('PassReward business rejection; current pass state unchanged',
                                  reconciliation_required=False,observation=post,diagnostics=transport)
        require_mutation(response, 'PassReward', observation=post)
        require(post, 'PassInfo after reward')
        return response, post


def connect(access_token=None):
    """Use the maintained login flow, returning bindings for the new session."""
    from captured_api import CapturedAPI
    from api_client import APIClient
    from login_module import perform_game_login
    key, cookie = perform_game_login(access_token)
    if not key or not cookie:
        raise WorkflowFailure('LoginUser', diagnostics=dict(perform_game_login.last_result))
    return CapturedAPI(APIClient(key, cookie, getattr(perform_game_login, 'last_owner_index', None)))
