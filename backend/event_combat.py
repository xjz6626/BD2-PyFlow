"""Mode-specific event combat plans and single-send session coordination.

BattleStart.BattleIndex is the selected DECK ID (19124), not a turn number.
Round identity is maintained separately. A computational driver must construct
every round from its live state, import that round's server seed/corrections,
and construct the final settlement. There is intentionally no winning-result
fallback and no replay of a captured BattleStart/BattleEnd.
"""
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import time

import protos_pb2 as pb
from battle_engine.inputs import clone
from battle_engine.pve_rules import validate_deck
from game_workflows import WorkflowFailure, WorkflowPrecondition, arena_idle, require, require_mutation


EVENT_MODE = pb.PACK_EVENT_BATTLE
HUNT_MODE = pb.MONSTER_HUNT
PRACTICE_MODE = pb.MONSTER_HUNT_PRACTICE
MODES = (EVENT_MODE, HUNT_MODE, PRACTICE_MODE)


def fingerprint(message):
    return hashlib.sha256(message.SerializeToString(deterministic=True)).hexdigest()


@dataclass(frozen=True)
class CombatPlan:
    mode: int
    battle_deck: int
    pack_id: int
    event_uid: int = 0
    group_id: int = 0
    stage_id: int = 0
    season: int = 0
    monster_hunt_id: int = 0

    def __post_init__(self):
        if self.mode not in MODES or min(self.battle_deck, self.pack_id) <= 0:
            raise ValueError('A supported mode and current deck/pack are required')
        if self.mode == EVENT_MODE:
            if min(self.event_uid, self.group_id, self.stage_id) <= 0 or self.monster_hunt_id or self.season:
                raise ValueError('Event battle requires its current UID/group/stage')
        elif min(self.monster_hunt_id, self.season) <= 0 or self.event_uid or self.group_id or self.stage_id:
            raise ValueError('MH battle requires its current season and monster')

    def enter_parameters(self):
        if self.mode == EVENT_MODE:
            return dict(battle_deck=self.battle_deck, battle_mode=self.mode,
                        stage_magic_group_id=self.group_id, stage_magic_id=self.stage_id)
        return dict(battle_deck=self.battle_deck, battle_mode=self.mode,
                    monster_hunt_id=self.monster_hunt_id)


def event_plan(tables, schedule, stage_id, hub, *, now):
    """Resolve current schedule UID -> current design group -> current deck."""
    if (schedule.event_type != pb.EVENT_BATTLE or not schedule.is_active or now <= 0
            or not schedule.start_date <= now < schedule.end_date):
        raise WorkflowPrecondition('所选活动挑战当前未开放；请刷新服务器日程。')
    settings = [s for s in hub.setting_info if schedule.id in s.event_uid]
    if len(settings) != 1 or not hub.start_time <= now < hub.play_end_time:
        raise WorkflowPrecondition('所选活动不在当前可游玩的活动中心中。')
    design = tables.get('PackEventHubTable', hub.hub_id)
    row = tables.get('PackEventBattleTable', (schedule.event_id, stage_id))
    if (row.groupId, row.id) != (schedule.event_id, stage_id):
        raise WorkflowPrecondition('活动关卡的设计主键与当前日程不一致。')
    deck = validate_deck(tables.pack_row('BattleDeckTable', row.battleDeckId, pack_id='common'))
    plan = CombatPlan(EVENT_MODE, deck.id, design.packId, schedule.id, row.groupId, row.id)
    return plan, row, deck


def hunt_plan(tables, schedule, user, *, now, practice=False):
    season = schedule.seasonInfo
    if (now <= 0 or schedule.error_flag or not season.start_time <= now < season.end_time):
        raise WorkflowPrecondition('所选魔兽赛季未开放、已结束或服务器标记异常。')
    if (user.season != season.season or user.monster_hunt_id != schedule.monster_hunt_id
            or user.level < 1):
        raise WorkflowPrecondition('魔兽进度与当前赛季不一致；请重新读取进度。')
    row = tables.get('MonsterHuntTable', schedule.monster_hunt_id)
    if row.id != schedule.monster_hunt_id:
        raise WorkflowPrecondition('魔兽设计数据与当前赛季不一致。')
    deck = validate_deck(tables.pack_row('BattleDeckTable', row.battleDeckId, pack_id='common'))
    return (CombatPlan(PRACTICE_MODE if practice else HUNT_MODE, deck.id, row.packId,
                       season=season.season, monster_hunt_id=row.id), row, deck)


def validate_hunt_teams(decks, characters, costumes, schedule, hunt, level, *, tables=None):
    """Validate each saved team, cross-team ownership, positions and bans.

    Opening levels are read from MonsterHuntTable.TeamOpenLevel. Team numbers
    and int64 inventory indices retain their server representation.
    """
    chars = {r.inven_index: r for r in characters.char_info}
    outfits = {r.inven_index: r for r in costumes.costume_info}
    if len(chars) != len(characters.char_info) or len(outfits) != len(costumes.costume_info):
        raise ValueError('Duplicate current account inventory indices')
    if type(level) is not int or level < 1:
        raise ValueError('A positive current MH level is required')
    used, used_unique, teams = set(), set(), set()
    result = []
    for team in sorted(decks.monster_hunt_deck_info, key=lambda r: r.team):
        if team.team in teams or not 1 <= team.team <= len(hunt.teamOpenLevel) + 1:
            raise ValueError('Duplicate or out-of-range saved MH team')
        teams.add(team.team)
        if team.team > 1 and level < hunt.teamOpenLevel[team.team - 2]:
            continue
        active = [r for r in team.deck_info if r.position >= 0]
        if not active:
            continue
        if len(active) > 5 or len({r.position for r in active}) != len(active):
            raise ValueError('A MH team requires at most five distinct active positions')
        if len({r.sequence for r in active}) != len(active) or any(r.sequence < 1 for r in active):
            raise ValueError('Duplicate MH action sequence')
        for entry in active:
            char = chars.get(entry.char_inven_index)
            if char is None or char.inven_index in used or entry.position not in range(12):
                raise ValueError('Missing, multiply assigned or misplaced MH character')
            outfit = outfits.get(char.use_costume)
            if outfit is None or outfit.id in schedule.costume_ban_id:
                raise WorkflowPrecondition('魔兽队伍包含缺失或本期禁用的服装。')
            if tables is not None:
                unique = tables.get('CharTable', char.id).uniqueCharId
                if unique in used_unique or tables.get('CostumeTable', outfit.id).useUniqueCharId != unique:
                    raise WorkflowPrecondition('魔兽队伍重复使用同一角色，或当前服装归属不一致。')
                used_unique.add(unique)
            used.add(char.inven_index)
        result.append(clone(team))
    if not result or result[0].team != 1:
        raise WorkflowPrecondition('请先在游戏中保存当前魔兽的第一队。')
    if [t.team for t in result] != list(range(1, len(result) + 1)):
        raise WorkflowPrecondition('已开放的魔兽队伍必须从第一队连续保存，不能跳过空队。')
    return tuple(result)


class CombatJournal:
    """Immutable send claims protect against process-crash duplicate sends."""
    def __init__(self, client, plan, *, directory=None, restore=False):
        directory = directory if directory is not None else getattr(client, 'directory', None)
        self.directory = Path(directory) if isinstance(directory, (str, Path)) else None
        self.plan = plan
        self.claimed = set()
        self.context = dict(getattr(client, 'state_context', {}) or {})
        self.restore = restore
        self.replayed = set()
        self.original_phases = {p.name[len('combat-send-'):-len('.private.json')]
                                for p in self.directory.glob('combat-send-*.private.json')} if restore and self.directory else set()

    def replay(self, phase, request, response_type):
        if not self.restore or not self.directory:return None
        path=self.directory / ('combat-send-' + phase + '.private.json')
        if not path.exists():return None
        saved=json.loads(path.read_text(encoding='utf-8'))
        if (saved.get('phase')!=phase or saved.get('plan')!=self.plan.__dict__
                or saved.get('context')!=self.context or saved.get('request_sha256')!=fingerprint(request)):
            raise WorkflowFailure('原战斗的重算请求、账号或数据版本不一致，未重发。',reconciliation_required=True)
        receipt=self.directory / ('combat-received-' + phase + '.private.pb')
        if not receipt.is_file():
            raise WorkflowFailure('原步骤缺少成功回执，不能重发或猜测结果。',reconciliation_required=True)
        response = response_type.FromString(receipt.read_bytes())
        self.replayed.add(phase)
        return response

    def read_once(self, label, cls, reader):
        path=self.directory / ('combat-observed-'+label+'.private.pb') if self.directory else None
        if self.restore and path is not None and path.exists():return cls.FromString(path.read_bytes())
        value=reader()
        if path is not None:
            self.directory.mkdir(parents=True,exist_ok=True)
            with path.open('xb') as stream:
                stream.write(value.SerializeToString(deterministic=True))
                stream.flush()
                os.fsync(stream.fileno())
        return value

    def claim(self, phase, request):
        if not re.fullmatch(r'enter|turn-[1-9][0-9]*|team-[1-9][0-9]*|end|exit', phase):
            raise ValueError('Unknown combat send phase')
        if phase in self.claimed:
            raise WorkflowFailure('原战斗步骤已经保留发送记录，不能重发。', reconciliation_required=True)
        value = dict(phase=phase, plan=self.plan.__dict__,
                     request_sha256=fingerprint(request), context=self.context)
        if self.directory:
            self.directory.mkdir(parents=True, exist_ok=True)
            path = self.directory / ('combat-send-' + phase + '.private.json')
            try:
                with path.open('x', encoding='utf-8') as stream:
                    json.dump(value, stream, ensure_ascii=False, sort_keys=True)
                    stream.flush()
                    import os
                    os.fsync(stream.fileno())
            except FileExistsError as exc:
                raise WorkflowFailure('原战斗步骤存在持久发送记录，必须先核对原局。', reconciliation_required=True) from exc
        self.claimed.add(phase)
        if self.directory:
            with (self.directory / ('combat-request-' + phase + '.private.pb')).open('xb') as stream:
                stream.write(request.SerializeToString(deterministic=True))
                stream.flush()
                import os
                os.fsync(stream.fileno())

    def receive(self, phase, response):
        if phase not in self.claimed:
            raise ValueError('Cannot record a response without its send claim')
        if self.directory:
            # A receipt is proof of a decoded response, not proof of settlement
            # or a successful account-state postcheck. Never overwrite one.
            path = self.directory / ('combat-received-' + phase + '.private.pb')
            with path.open('xb') as stream:
                stream.write(response.SerializeToString(deterministic=True))
                stream.flush()
                import os
                os.fsync(stream.fileno())


class EventCombatFlow:
    """Coordinate a fully computing driver, preserving server round boundaries.

    Driver preflight runs before BattleEnter. The transport owns seq assignment.
    Driver methods return typed requests and expose no desired-result argument.
    An absent or unverified driver is a precondition failure before any mutation.
    """
    def __init__(self, api, plan, driver, *, stopped=lambda: False, before_mutation=lambda: None,
                 restore_directory=None, restore_guard=None):
        self.api, self.plan, self.driver, self.stopped = api, plan, driver, stopped
        self.before_mutation = before_mutation
        self.journal = CombatJournal(api.client, plan,directory=restore_directory,restore=restore_directory is not None)
        self.restore_guard=restore_guard
        self.restore_guard_checked=False
        self.last_send_replayed = False
        self.entered = False
        self.settled = False
        self.mutation_started = False
        self.rounds = []

    def read(self, name, **params):
        return require(self.api.call(name, **params), name)

    def send(self, name, request, phase):
        self.last_send_replayed = False
        expected = getattr(pb, name + 'Request')
        if not isinstance(request, expected) or request.seq:
            raise ValueError('Combat driver must return a typed request without a transport sequence')
        replay=self.journal.replay(phase,request,getattr(pb,name+'Response'))
        if replay is not None:
            self.mutation_started=True
            self.last_send_replayed = True
            return replay
        if self.journal.restore and not self.restore_guard_checked:
            if self.journal.replayed != self.journal.original_phases:
                raise WorkflowFailure('原局尚有未重算的历史阶段，不能提前发送新步骤。', reconciliation_required=True)
            if not callable(self.restore_guard) or self.restore_guard() is not True:
                raise WorkflowFailure('原局当前状态未通过恢复核对。',reconciliation_required=True)
            self.restore_guard_checked=True
        self.journal.claim(phase, request)
        self.mutation_started = True
        self.before_mutation()
        response = self.api.call(name, request=request)
        response = require_mutation(response, name)
        if not isinstance(response, getattr(pb, name + 'Response')):
            raise WorkflowFailure('战斗响应协议类型不匹配。', reconciliation_required=True)
        self.journal.receive(phase, response)
        return response

    def run(self, postcheck):
        try:
            return self._run(postcheck)
        except Exception as exc:
            if self.mutation_started:
                if isinstance(exc, WorkflowFailure):
                    exc.reconciliation_required = True
                    raise
                raise WorkflowFailure('战斗进入或后续处理未完成；保留原局和已发送步骤。',
                                      reconciliation_required=True) from exc
            raise
        finally:
            close = getattr(self.driver, 'close', None)
            if callable(close):close()

    def _run(self, postcheck):
        if self.driver is None or not callable(postcheck):
            raise WorkflowPrecondition('完整的当前模式战斗计算器和业务后查尚未就绪，未进入战斗。')
        proof = self.driver.preflight(self.plan)
        if not isinstance(proof, dict) or proof.get('mode') != self.plan.mode or proof.get('verified') is not True:
            raise WorkflowPrecondition('当前队伍／怪物机制未通过该模式计算器的完整预检，未进入战斗。')
        if self.stopped():
            raise WorkflowPrecondition('战斗进入前已停止。')
        idle = self.journal.read_once('initial',pb.BattleVerifyStateResponse,lambda:self.read('BattleVerifyState'))
        if not arena_idle(idle):
            raise WorkflowPrecondition('服务器存在待处理的原战斗，不能另开新局。')
        entered = self.send('BattleEnter', pb.BattleEnterRequest(**self.plan.enter_parameters()), 'enter')
        self.entered = True
        if entered.battle_deck != self.plan.battle_deck or entered.engine_type != pb.BATTLE_ENGINE_V2:
            raise WorkflowFailure('服务器返回的战斗关卡／引擎与预检不一致；保留原局。', reconciliation_required=True)
        supporter = self.journal.read_once('supporter',pb.SupporterBattleInfoResponse,
                    lambda:self.read('SupporterBattleInfo',battle_mode=self.plan.mode))
        self.driver.begin(clone(entered), clone(supporter))
        previous_turn = 0
        previous_team = 1
        for _ in range(200):
            if self.stopped():
                raise WorkflowFailure('战斗已在回合边界停止；保留原局供核对。', reconciliation_required=True)
            if self.driver.terminal:
                break
            change = getattr(self.driver, 'next_team_change', lambda: None)()
            if change is not None:
                if (self.plan.mode not in (HUNT_MODE, PRACTICE_MODE)
                        or not isinstance(change, pb.MonsterHuntChangeTeamRequest)
                        or change.battle_mode != self.plan.mode or change.is_change_manual
                        or change.monster_hunt_deck_info.team != previous_team + 1
                        or not change.monster_hunt_deck_info.deck_info):
                    raise WorkflowFailure('魔兽自动换队参数与当前原局不一致。', reconciliation_required=True)
                changed = self.send('MonsterHuntChangeTeam', change, f'team-{previous_team+1}')
                self.driver.accept_team_change(clone(changed))
                previous_team += 1
            turn, request = self.driver.next_round()
            if type(turn) is not int or turn <= previous_turn:
                raise WorkflowFailure('计算器回合没有前进；保留原局。', reconciliation_required=True)
            if not isinstance(request, pb.BattleStartRequest) or request.battle_index != self.plan.battle_deck:
                raise WorkflowFailure('计算器的战斗索引与当前关卡不一致。', reconciliation_required=True)
            started = self.send('BattleStart', request, f'turn-{turn}')
            replayed_round = self.last_send_replayed
            self.driver.accept_round(clone(started))
            round_check=getattr(self.driver,'verify_round_state',None)
            if callable(round_check) and not replayed_round and getattr(self.driver,'requires_round_verification',True):
                # Only polling queries repeat. Never resend a Start while its
                # server calculation is running, or when its result disagrees.
                for attempt in range(30):
                    computed=self.read('BattleVerifyState')
                    if computed.state==3 and round_check(clone(computed)) is True:break
                    if self.stopped():raise WorkflowFailure('已在原回合计算边界停止。',reconciliation_required=True)
                    time.sleep(.2)
                else:
                    raise WorkflowFailure('当前回合的服务器结果与原客户端计算不一致。',reconciliation_required=True)
            self.rounds.append(dict(turn=turn, request_sha256=fingerprint(request),
                                    response_sha256=fingerprint(started), seed=started.battle_random_seed))
            previous_turn = turn
        if not self.driver.terminal:
            raise WorkflowFailure('战斗达到本机回合监控上限但没有计算终局；未猜测胜负。', reconciliation_required=True)
        finish = self.driver.settlement()
        if (not isinstance(finish, pb.BattleEndRequest) or finish.pack_id != self.plan.pack_id
                or finish.battle_result not in (1, 2)):
            raise WorkflowFailure('计算器未生成当前关卡的有效终局结算。', reconciliation_required=True)
        # Unlike PvP, event state=3 can still carry both teams. Its integer
        # value alone is never accepted as a proof that a PvE session is idle.
        end_known=(self.journal.directory / 'combat-received-end.private.pb').is_file() if self.journal.restore else False
        if not end_known:
            attempts=getattr(self.driver,'terminal_verification_attempts',1)
            if type(attempts)is not int or not 1<=attempts<=30:raise ValueError('Invalid source terminal polling contract')
            for attempt in range(attempts):
                state = self.read('BattleVerifyState')
                if self.driver.verify_server_state(clone(state)) is True:break
                # Original AC6 only repeats read-only InProgress. A declared
                # error, undefined state or HP mismatch cannot become a retry.
                if state.state!=1 or attempt+1==attempts:
                    raise WorkflowFailure('当前战斗的服务器核对未通过。', reconciliation_required=True)
                if self.stopped():raise WorkflowFailure('已在原终局计算边界停止。',reconciliation_required=True)
                time.sleep(.2)
        ended = self.send('BattleEnd', finish, 'end')
        if ended.battle_result != finish.battle_result:
            raise WorkflowFailure('服务器结算结果与原局计算不一致。', reconciliation_required=True)
        self.settled = True
        self.send('BattleExit', pb.BattleExitRequest(), 'exit')
        after = self.read('BattleVerifyState')
        if not arena_idle(after):
            raise WorkflowFailure('结算已收到，但退出后的战斗状态未清空。', reconciliation_required=True)
        checks = postcheck(clone(ended))
        if self.journal.restore and self.journal.replayed != self.journal.original_phases:
            raise WorkflowFailure('原局阶段未完整重算核对，保留记录。', reconciliation_required=True)
        if not isinstance(checks, dict) or checks.get('verified') is not True:
            raise WorkflowFailure('结算已收到，战斗结果或进度后查未通过。', reconciliation_required=True)
        return dict(response=ended, rounds=self.rounds, postcheck=checks)
