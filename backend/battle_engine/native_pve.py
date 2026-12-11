"""Local original-client PvE worker; the Python transport alone sends game IO.

The worker receives current account/configuration messages. No historic battle
seed, opponent packet, result, or settlement is accepted as an input. Each
BattleStart response is delivered once at its actual round boundary.
"""
import base64
import hashlib
import json
from pathlib import Path
import queue
import shutil
import subprocess
import threading
import os

import protos_pb2 as pb
from .inputs import clone
from .initialization import valid_initialization,validate_initialization_scripts
from .source_terminal import validate_source_terminal, valid_terminal_action
from .native_registry import current_host, verify_registered_host, script_path
from game_workflows import WorkflowPrecondition


ROOT = Path(__file__).resolve().parents[2]
HOST = current_host(ROOT / 'local-validation/2026-11-17/event-combat/native')
CLIENT_SHA = '35d67a3f7c420d8975a49a84ab08b35ff055e91ccaec20c797d9e5eb7c4afe50'
from content_adapter import settings as content_settings
CLIENT_DLL = content_settings()['assembly']
TABLES = ('CharTable', 'CharGrowthTable', 'CharLevelTable', 'CharAwakeTable', 'CharImprintTable',
          'CharAwakeGrowthTable', 'EquipmentTable', 'EquipmentGrowthTable', 'EquipmentOptionTable',
          'EquipmentRankTable', 'EquipmentGradeTable', 'CostumeTable', 'CostumeGrowthTable',
          'CostumeNodeGroupTable', 'CostumeNodeTable', 'CostumeBurstTable', 'SkillTable', 'BuffTable',
          'BuffImmuneGroupTable', 'BuffConditionTable', 'BattleFieldBuffTable', 'BattleDefaultTable',
          'WorldBuffTable', 'MonsterHuntTable', 'MonsterHuntBattleTable', 'MonsterHuntPartsTable',
          'MonsterHuntSkillConditionTable', 'MonsterHuntChangeTable', 'GuildRaidDefaultTable')


def encoded(message):
    return dict(type=message.DESCRIPTOR.full_name,
                pb=base64.b64encode(message.SerializeToString(deterministic=True)).decode('ascii'))


def decode(value, cls):
    if not isinstance(value, dict) or value.get('type') != cls.DESCRIPTOR.full_name:
        raise ValueError('Native battle response type mismatch')
    return cls.FromString(base64.b64decode(value['pb'], validate=True))


def state_matches_snapshot(state, snapshot):
    """Verify contains the server's CALCULATED round, not its Start input.

    Captured 225→230, 253→256, 277→280, 312→316 and 333→337 show
    enemy damage and expired summons applied before state=3 is returned.
    Only dead summons may be omitted; every real unit and every living summon
    must agree by unique index, character, inventory, position and exact HP.
    """
    if state.state != 3 or not isinstance(snapshot,dict):return False
    for side in ('blue','red'):
        units = snapshot.get('teams',{}).get(side,{}).get('units',[])
        expected={int(r['unique_index']):r for r in units}
        rows=getattr(state,side+'_char_info')
        actual={r.unique_index:r for r in rows}
        if not expected or len(expected)!=len(units) or len(actual)!=len(rows) or 0 in expected or 0 in actual:return False
        for ident,row in expected.items():
            remote=actual.pop(ident,None)
            if remote is None:
                if side=='blue' and not int(row['inventory']) and int(row['hp'])<=0:continue
                return False
            if (remote.id,remote.inven_index,remote.grid_index,remote.hp)!=(int(row['char']),int(row['inventory']),int(row['position']),int(row['hp'])):
                return False
        if actual:return False
    return True


def selected_queues(tables, plan, settings, characters, costumes, schedule=None):
    """Current saved queues, following original 1979C/B7/A1 and ED7.

    A banned costume removes that entire saved MH queue in the client, rather
    than removing a single entry and inventing a new sequence. Burst bans zero
    its burst level. Normal DeckCostumeSettingInfo is already the normal-deck
    list (19144); MH data is filtered by protocol mode and design MonsterId.
    """
    chars = {r.inven_index: r for r in characters.char_info}
    outfits = {r.inven_index: r for r in costumes.costume_info}
    rows = settings.costume_setting_info if plan.mode == pb.PACK_EVENT_BATTLE else settings.deck_costume_setting_info
    monster = tables.get('MonsterHuntTable', plan.monster_hunt_id).monsterId if plan.monster_hunt_id else 0
    bans = set(schedule.costume_ban_id) if schedule is not None else set()
    bursts = set(schedule.burst_ban_id) if schedule is not None else set()
    selected, seen = [], set()
    for raw in rows:
        if plan.monster_hunt_id and (raw.battle_mode != plan.mode or raw.monster_id != monster):
            continue
        row = clone(raw)
        char = chars.get(row.char_inven_index)
        if char is None or row.char_inven_index in seen:
            raise WorkflowPrecondition('保存的服装队列包含缺失或重复的角色；请在游戏中重新保存。')
        seen.add(row.char_inven_index)
        unique = tables.get('CharTable', char.id).uniqueCharId
        banned = False
        for entry in row.costume_seq:
            # Original ED7 explicitly retains the -1/0 empty/basic slots.
            if entry.costume_inven_index in (-1, 0):
                continue
            outfit = outfits.get(entry.costume_inven_index)
            if outfit is None or tables.get('CostumeTable', outfit.id).useUniqueCharId != unique:
                raise WorkflowPrecondition('保存的服装队列包含未持有或不属于该角色的服装。')
            if entry.burst_level < 0:
                raise WorkflowPrecondition('服装爆发等级无效。')
            banned |= outfit.id in bans
            if outfit.id in bursts:
                entry.burst_level = 0
            # ED7 performs the owned burst-level cap in original IL. Practice
            # deliberately permits higher burst, matching the original flag.
        if not banned:
            selected.append(row)
    return tuple(selected)


def runtime_input(tables, plan, deck, messages, teams, queues, *, level=0, schedule=None, world_buff=None):
    names = ('CharInfo', 'CostumeInfo', 'EquipInfo', 'CharAwakeInfo')
    if set(messages) != set(names) or any(not isinstance(messages[n], getattr(pb, n + 'Response')) for n in names):
        raise ValueError('Exact current character/costume/equipment/awakening messages required')
    return dict(kind='Current-state original PvE worker input',
        tables={name: [dict(encoded(row), key=list(key) if isinstance(key, tuple) else [key])
                       for key, row in tables.rows(name).items()] for name in TABLES},
        cases=[dict(mode='PackEventBattle' if plan.mode == pb.PACK_EVENT_BATTLE else 'MonsterHunt',
                    deck=encoded(deck), hunt_id=plan.monster_hunt_id, level=level)],
        party=dict(raw_messages={n: encoded(messages[n]) for n in names}, buffs=[]),
        runtime=dict(mode=plan.mode, practice=plan.mode == pb.MONSTER_HUNT_PRACTICE,
                     pack=encoded(tables.get('PackTable',plan.pack_id)),
                     world_buff=encoded(world_buff) if world_buff is not None else None,
                     teams=[encoded(t) for t in teams], costume_queues=[encoded(q) for q in queues],
                     costume_ban=list(schedule.costume_ban_id) if schedule is not None else [],
                     burst_ban=list(schedule.burst_ban_id) if schedule is not None else []))


def validate_host(base=HOST):
    """Reject a stale/corrupt worker before BattleEnter, never auto-patch live IL."""
    base = Path(base)
    try:
        source_sha, source_root = verify_registered_host(base)
        validate_initialization_scripts(source_root,source_sha)
        audit = json.loads((base / 'pve-rounds-host.json').read_text(encoding='utf-8-sig'))
        from battle_engine.source_statistics import validate_source_statistics
        validate_source_statistics(source_root, audit)
        validate_source_terminal(source_root, audit)
        action = json.loads((base / 'source-index.json').read_text(encoding='utf-8-sig'))
        for name, expected in [('pve-rounds.dll', audit['oracle_sha256']),
                               ('pve-action-oracle.dll', audit['input_sha256'])]:
            if hashlib.sha256((base / name).read_bytes()).hexdigest().lower() != expected.lower():
                raise ValueError('Changed worker assembly')
        if not action['preserve_pve_mode_and_statistics']:
            raise ValueError('PvE statistics not preserved')
        if action.get('client_sha256', '').lower() != source_sha:
            raise ValueError('Unsupported source client version')
        if source_sha != CLIENT_SHA and action['external_unity_rng'].get('monotonic_clock') != {
                'method':'UnityEngine.Time.get_realtimeSinceStartup',
                'implementation':'Environment.TickCount64 / 1000f',
                'unit':'seconds','gameplay_timestamp_rewrite':False}:
            raise ValueError('New source diagnostics clock has no audited external runtime boundary')
        from client_data import load_client_data
        if load_client_data().get('assembly_sha256','').lower() != source_sha:
            raise ValueError('Design extraction belongs to another client')
        if hashlib.sha256(CLIENT_DLL.read_bytes()).hexdigest() != source_sha:
            raise ValueError('Installed client changed; rebuild and verify its host first')
        rng=base/'unity-guaranteed-rng/UnityEngine.CoreModule.dll'
        if hashlib.sha256(rng.read_bytes()).hexdigest().lower()!=action['external_unity_rng']['oracle_sha256'].lower():
            raise ValueError('Changed Unity probability boundary')
        if audit['input_sha256'].lower() != action['oracle_sha256'].lower():
            raise ValueError('Worker audit chain mismatch')
        if not any('7DF' in entry for entry in audit['explicit_io']):
            raise ValueError('Current saved-queue boundary is absent')
        return audit
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise WorkflowPrecondition('原客户端战斗宿主未构建或校验不匹配；未进入战斗。') from exc


class NativePveDriver:
    # BattleProcessManager 06000AC2 -> AC3 -> AC6 verifies at the final
    # result, not after every BattleStart. The event SAZ likewise has three
    # consecutive Starts before its sole pre-End verifier. Keep the complete
    # terminal HP/identity check below; an intermediate idle BVS is no proof.
    requires_round_verification = False

    def __init__(self, plan, data, directory, *, host=HOST, timeout=120):
        self.plan, self.data, self.directory = plan, data, Path(directory)
        self.host, self.timeout = Path(host), timeout
        self.process = None
        self.action = None
        self.last_request = self.last_response = None
        self.stderr = None
        self.reader_thread = None
        self.inbox = queue.Queue()
        self.boundary_directory=self.directory

    def _receive(self):
        try:
            value = self.inbox.get(timeout=self.timeout)
        except queue.Empty as exc:
            self.close()
            raise RuntimeError('Original PvE worker timed out; retain its durable session') from exc
        if value is None:
            raise RuntimeError('Original PvE worker exited; inspect native-stderr.private.log')
        if value.get('kind') == 'failure':
            raise RuntimeError('Original PvE worker failed; inspect native-stderr.private.log')
        if value.get('kind') not in ('ready', 'round', 'change_team', 'terminal'):
            raise RuntimeError('Unknown original PvE worker response')
        if not valid_initialization(value.get('source_initialization')):
            raise RuntimeError('Original native IsBattlePlaying entry initialization was not proven')
        if not valid_terminal_action(value, mode=self.plan.mode):
            raise RuntimeError('Original display terminal snapshot was not proven')
        self.action = value
        return value

    def _write(self, command, **params):
        if self.process is None or self.process.poll() is not None:
            raise RuntimeError('Original PvE worker is not running')
        self.process.stdin.write(json.dumps(dict(command=command, **params), separators=(',', ':')) + '\n')
        self.process.stdin.flush()
        return self._receive()

    def _launch(self, executable, path, *, validate=False):
        self.inbox = queue.Queue()
        log = 'native-preflight-stderr.private.log' if validate else 'native-stderr.private.log'
        self.stderr = (self.directory / log).open('x', encoding='utf-8')
        self.process = subprocess.Popen([executable, '-NoProfile', '-NonInteractive', '-File',
            str(script_path(self.host, 'native_pve_rounds.ps1')), '-ValidateOnly' if validate else '-Session', '-InputPath', str(path.resolve()),
            '-Base', str(self.host.resolve()), '-PackId', str(self.plan.pack_id)], cwd=ROOT,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.stderr,
            text=True, encoding='utf-8', creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        process, inbox = self.process, self.inbox
        def reader():
            try:
                for line in process.stdout:
                    try:
                        inbox.put(json.loads(line))
                    except ValueError:
                        inbox.put(dict(kind='failure'))
                        break
            finally:
                inbox.put(None)
        self.reader_thread = threading.Thread(target=reader, daemon=True)
        self.reader_thread.start()

    def preflight(self, plan):
        if plan != self.plan or self.process is not None:
            raise ValueError('Driver must be fresh and bound to exactly this plan')
        validate_host(self.host)
        executable = shutil.which('pwsh')
        if not executable:
            raise WorkflowPrecondition('未找到 PowerShell 7 战斗运行环境，未进入战斗。')
        self.directory.mkdir(parents=True, exist_ok=True)
        path = self.directory / 'native-input.private.json'
        with path.open('x', encoding='utf-8') as f:
            json.dump(self.data, f, separators=(',', ':'))
            f.flush()
            os.fsync(f.fileno())
        self._launch(executable, path, validate=True)
        try:
            checked = self._receive()
            if (checked['kind'] != 'ready' or checked.get('mode') != plan.mode
                    or checked.get('battle_deck') != plan.battle_deck or checked.get('initialized') is not True):
                raise WorkflowPrecondition('当前全部队伍和怪物未完成原客户端初始化预检。')
            if self.process.wait(timeout=self.timeout) != 0:
                raise WorkflowPrecondition('原客户端初始化预检异常退出，未进入战斗。')
        finally:
            self.close()
        self._launch(executable, path)
        value = self._receive()
        if value['kind'] != 'ready' or value.get('mode') != plan.mode or value.get('battle_deck') != plan.battle_deck:
            self.close()
            raise WorkflowPrecondition('原战斗宿主未完成当前模式预检。')
        return dict(mode=plan.mode, verified=True, kind='Original client IL with current account input')

    def begin(self, entered, supporter):
        if not isinstance(supporter, pb.SupporterBattleInfoResponse):
            raise ValueError('Current supporter observation required')
        # No supporter is selected; this driver uses only the saved own teams.
        self._write('begin', entered=encoded(entered))

    @property
    def terminal(self):return bool(self.action and self.action['kind'] == 'terminal')

    def next_team_change(self):
        if self.action and self.action['kind'] == 'change_team':
            return decode(self.action['request'], pb.MonsterHuntChangeTeamRequest)
        return None

    def accept_team_change(self, response):
        self._write('team_accepted', response=encoded(response))
        self._save_boundary()

    def next_round(self):
        if self.action['kind'] != 'round':
            raise ValueError('Original worker is not at a round boundary')
        self.last_request = decode(self.action['request'], pb.BattleStartRequest)
        return self.action['turn'], clone(self.last_request)

    def accept_round(self, started):
        if not isinstance(started, pb.BattleStartResponse):
            raise ValueError('A real typed BattleStart response is required')
        self.last_response = clone(started)
        self._write('round_accepted', response=encoded(started))
        self._save_boundary()

    def _save_boundary(self):
        if self.last_request is None or self.last_response is None:return
        value=dict(request_sha256=hashlib.sha256(self.last_request.SerializeToString(deterministic=True)).hexdigest(),
                   response_sha256=hashlib.sha256(self.last_response.SerializeToString(deterministic=True)).hexdigest(),
                   snapshot=self.action.get('state'))
        if self.action.get('source_initialization')is not None:
            if not valid_initialization(self.action['source_initialization']):raise ValueError('Original native entry initialization changed at a boundary')
            value['source_initialization']=self.action['source_initialization']
        if self.action.get('source_terminal') is not None:
            if not valid_terminal_action(self.action, mode=self.plan.mode):
                raise ValueError('Original display terminal boundary changed')
            value['source_terminal'] = self.action['source_terminal']
            value['machine_snapshot'] = self.action['machine_state']
        target=self.boundary_directory/'native-boundary.private.json'
        temporary=target.with_suffix('.tmp')
        with temporary.open('w',encoding='utf-8') as stream:
            json.dump(value,stream,separators=(',',':'));stream.flush();os.fsync(stream.fileno())
        temporary.replace(target)

    def verify_round_state(self,state):return state_matches_snapshot(state,self.action.get('state') if self.action else None)

    def settlement(self):
        if not self.terminal:raise ValueError('Original controller has no terminal result')
        return decode(self.action['request'], pb.BattleEndRequest)

    def verify_server_state(self, state):
        return (self.terminal and valid_terminal_action(self.action, mode=self.plan.mode)
                and self.verify_round_state(state))

    def close(self):
        if self.process is not None:
            if self.process.stdin and not self.process.stdin.closed:self.process.stdin.close()
            try:self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.terminate()
                self.process.wait(timeout=5)
            if self.process.stdout:self.process.stdout.close()
            self.process = None
        if self.reader_thread is not None:
            self.reader_thread.join(timeout=5)
            self.reader_thread = None
        if self.stderr is not None:self.stderr.close()
