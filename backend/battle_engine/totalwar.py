"""Mode 18 direct Start and the client's server-verified skip path.

The native process performs no network IO. It builds Start from the current
TotalWar costume deck and independent equipment, applies the actual returned
seed through original 143F2, and builds End through original 143D6 only after
the transport supplies a complete terminal verification response. Server End
and TotalWarInfo remain authoritative for score, percentile and rewards.
"""
import hashlib
import json
import os
from pathlib import Path
import queue
import shutil
import subprocess
import threading
from types import SimpleNamespace

import protos_pb2 as pb
from .inputs import clone
from .native_registry import entry_for_host, script_path, translated_token
from .native_pve import (NativePveDriver, ROOT, HOST, TABLES, CLIENT_SHA,
                         encoded, decode, validate_host)
from game_workflows import WorkflowPrecondition


MODE, PACK, DECK = 18, 3005, 1


def validate_deck_plan(data, value):
    """Bind the original client's conditional Save to its actual input."""
    if (value.get('kind') != 'deck_plan' or type(value.get('needed')) is not bool
            or value.get('source') != 'TotalWarUI14425/1439D/1439E/143C5/143C3'):
        raise ValueError('Original TotalWar UI roster/contents builder boundary required')
    saved = decode(data['runtime']['totalwar_deck'], pb.TotalWarDeckInfoResponse)
    if decode(value.get('saved'), pb.TotalWarDeckInfoResponse) != saved:
        raise ValueError('Original TotalWar saved deck changed during planning')
    desired = decode(value.get('desired'), pb.TotalWarDeckInfoResponse)
    old = {r.inven_index:r for r in saved.deck_info}
    new = {r.inven_index:r for r in desired.deck_info}
    costumes = decode(data['party']['raw_messages']['CostumeInfo'], pb.CostumeInfoResponse)
    owned = {r.inven_index for r in costumes.costume_info}
    if (len(old) != len(saved.deck_info) or len(new) != len(desired.deck_info)
            or len(owned) != len(costumes.costume_info) or set(new) != owned or not set(old) <= owned
            or any(new[k] != row for k,row in old.items())
            or [r for r in desired.deck_info if r.play_type == 0] != [r for r in saved.deck_info if r.play_type == 0]
            or any(row.play_type != 1 for k,row in new.items() if k not in old)):
        raise ValueError('Original TotalWar plan must preserve saved rows and add every newly owned costume only as cheer')
    prior_contents = {r.char_inven_index:r for r in saved.contents_item_info}
    next_contents = {r.char_inven_index:r for r in desired.contents_item_info}
    chars = {r.inven_index:r for r in decode(data['party']['raw_messages']['CharInfo'],pb.CharInfoResponse).char_info}
    extra = {row.char_inven_index for k,row in new.items() if k not in old}-set(prior_contents)
    if (len(prior_contents) != len(saved.contents_item_info) or len(next_contents) != len(desired.contents_item_info)
            or set(next_contents) != set(prior_contents)|extra
            or any(next_contents[k] != row for k,row in prior_contents.items())):
        raise ValueError('Original TotalWar plan changed existing independent equipment/potential')
    for ident in extra:
        row = next_contents[ident]
        if (ident not in chars or row.connect_potential_costume != chars[ident].connect_potential_costume
                or [r.equip_type for r in row.equip_info] != list(range(5))):
            raise ValueError('Original TotalWar new-character contents default differs from current character')
    needed = bool(owned-set(old))
    if value['needed'] != needed:
        raise ValueError('Original TotalWar conditional Save flag differs from current ownership')
    request = None
    if needed:
        request = decode(value.get('request'), pb.TotalWarDeckSaveRequest)
        if request.seq or list(request.deck_info) != list(desired.deck_info) or list(request.contents_item_info) != list(desired.contents_item_info):
            raise ValueError('Original TotalWar captured Save request differs from desired complete roster')
    elif value.get('request') is not None or desired != saved:
        raise ValueError('Original TotalWar unchanged saved deck must not generate a Save')
    return dict(needed=needed,request=request,desired=desired,added_costumes=len(owned-set(old)))


def runtime_input(tables, deck, messages, totalwar_deck_info, *, totalwar_info=None, world_buff=None):
    names = ('CharInfo', 'CostumeInfo', 'EquipInfo', 'CharAwakeInfo')
    if set(messages) != set(names) or any(not isinstance(messages[n], getattr(pb, n+'Response')) for n in names):
        raise ValueError('Exact current character, costume, equipment and awakening messages required')
    if not isinstance(totalwar_deck_info, pb.TotalWarDeckInfoResponse):
        raise ValueError('Exact current TotalWar costume deck and contents equipment required')
    if not isinstance(totalwar_info, pb.TotalWarInfoResponse) or totalwar_info.engine_type != pb.BATTLE_ENGINE_V2:
        raise ValueError('Current TotalWarInfo original engine version required')
    if (deck.DESCRIPTOR.full_name != 'Proto.Design.pack3005.BattleDeckTable'
            or deck.id != DECK or list(deck.charId) != [96000]
            or list(deck.costumeId) != [960000]):
        raise ValueError('TotalWar must use the physical pack3005 deck1 boss')
    pack = tables.get('PackTable', PACK)
    if pack.id != PACK or pack.packType != 7:
        raise ValueError('Original TotalWar pack identity/type changed')
    if not totalwar_deck_info.deck_info or not any(r.play_type == 0 for r in totalwar_deck_info.deck_info):
        raise ValueError('Current TotalWar deck has no active costumes')
    # The installed client loads pack-local wire rows into pack1 generated
    # classes. Preserve source-pack identity separately; never look up common
    # deck1 or read a frozen fixture as a runtime fallback.
    battle_deck = encoded(deck)
    battle_deck['type'] = 'Proto.Design.pack1.BattleDeckTable'
    return dict(kind='Current-state original TotalWar worker input',
        # 2E3B's original RawDataManager loader ignores its key. The constants
        # cache accesses singleton row100 through key0; do not alter row.id.
        tables={name: [dict(encoded(row), key=[0] if name == 'BattlePowerTable' else list(key) if isinstance(key, tuple) else [key])
                       for key, row in tables.rows(name).items()] for name in (*TABLES, 'BattlePowerTable', 'AdventuregroupBuffTable')},
        cases=[dict(mode='TotalWar', deck=battle_deck)],
        party=dict(raw_messages={n: encoded(messages[n]) for n in names}),
        runtime=dict(mode=MODE, pack_id=PACK, pack=encoded(pack), totalwar_deck=encoded(totalwar_deck_info),
            totalwar_info=encoded(totalwar_info),
            world_buff=encoded(world_buff) if world_buff is not None else None))


def validate_totalwar_host(base=HOST):
    validate_host(base)
    base = Path(base)
    try:
        audit = json.loads((base/'totalwar-host.json').read_text(encoding='utf-8-sig'))
        upstream = json.loads((base/'pve-rounds-host.json').read_text(encoding='utf-8-sig'))
        if audit['client_sha256'].lower() != entry_for_host(base)[0]:
            raise ValueError('Unsupported TotalWar client version')
        if entry_for_host(base)[0] != CLIENT_SHA and audit.get('source_diagnostics_clock') != {
                'preserved':True,'presentation_offset_shift':11,
                'external_clock':'UnityEngine.Time.get_realtimeSinceStartup',
                'gameplay_instructions_preserved':True}:
            raise ValueError('New original TotalWar diagnostics prelude or presentation boundary changed')
        if hashlib.sha256((base/'totalwar.dll').read_bytes()).hexdigest().lower() != audit['oracle_sha256'].lower():
            raise ValueError('Changed TotalWar native worker')
        if audit['input_sha256'].lower() != upstream['oracle_sha256'].lower():
            raise ValueError('TotalWar audit chain mismatch')
        required = ('0x06000FA8', '0x06000F09', '0x060143B2', '0x060143F0',
                    '0x060143F1', '0x060143F2', '0x06001463', '0x06001466',
                    '0x0601439D', '0x0601439E', '0x060143C5', '0x0600407B', '0x0600407C',
                    '0x06002D6A', '0x06002D6C', '0x06002D6E', '0x060070C8')
        if any(audit['preserved_original'].get(translated_token(base,k), {}).get('identical') is not True for k in required):
            raise ValueError('Original TotalWar initialization/equipment/cheer/seed audit absent')
        if {r['request'] for r in audit['packet_captures']} != {
                'Proto.Net.TotalWarDeckSaveRequest', 'Proto.Net.TotalWarBattleStartRequest', 'Proto.Net.TotalWarBattleEndRequest'}:
            raise ValueError('Original TotalWar packet builders absent')
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise WorkflowPrecondition('末日之书原客户端宿主未构建或校验不匹配，未开始挑战。') from exc
    return audit


def verified_terminal(start, state):
    """A complete authoritative final, bound to this original Start roster."""
    if (not isinstance(start, pb.TotalWarBattleStartRequest)
            or not isinstance(state, pb.BattleVerifyStateResponse)
            or state.state not in (2, 3) or state.team_type != 1):
        return False
    for side in ('blue', 'red'):
        original = [r for r in getattr(start, side+'_char_info') if side != 'blue' or r.total_war_play_type == 0]
        expected = {r.unique_index: r for r in original}
        observed = {r.unique_index: r for r in getattr(state, side+'_char_info')}
        if not expected or 0 in expected or len(expected) != len(original) or len(observed) != len(getattr(state, side+'_char_info')):
            return False
        for ident, before in expected.items():
            after = observed.pop(ident, None)
            if after is None or (after.id, after.inven_index) != (before.id, before.inven_index):
                return False
            if side == 'blue' and after.costume_id != before.costume_id:
                return False
        # Original state may retain summons; a different real owned unit is
        # never a harmless omission or a valid match to this Start boundary.
        if any(r.inven_index != 0 for r in observed.values()):
            return False
    return True


class NativeTotalWarDriver(NativePveDriver):
    def __init__(self, data, directory, *, host=HOST, timeout=120):
        super().__init__(SimpleNamespace(mode=MODE, pack_id=PACK, battle_deck=DECK),
                         data, directory, host=host, timeout=timeout)
        self.ready = None

    def _receive(self):
        try:
            value = self.inbox.get(timeout=self.timeout)
        except queue.Empty as exc:
            self.close()
            raise RuntimeError('Original TotalWar worker timed out; retain the durable operation') from exc
        if value is None or value.get('kind') == 'failure':
            raise RuntimeError('Original TotalWar worker failed; inspect native stderr evidence')
        if value.get('kind') not in ('deck_plan', 'prepared', 'ready', 'wait_server', 'terminal'):
            raise RuntimeError('Unknown original TotalWar worker boundary')
        self.action = value
        return value

    def _launch(self, executable, path, *, validate=False, plan=False):
        self.inbox = queue.Queue()
        self.stderr = (self.directory/('native-deck-plan-stderr.private.log' if plan else 'native-preflight-stderr.private.log' if validate else 'native-stderr.private.log')).open('x', encoding='utf-8')
        self.process = subprocess.Popen([executable, '-NoProfile', '-NonInteractive', '-File',
            str(script_path(self.host, 'native_totalwar.ps1')), '-PlanDeck' if plan else '-ValidateOnly' if validate else '-Session',
            '-InputPath', str(path.resolve()), '-Base', str(self.host.resolve())], cwd=ROOT,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.stderr, text=True,
            encoding='utf-8', creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        process, inbox = self.process, self.inbox
        def reader():
            try:
                for line in process.stdout:
                    try: inbox.put(json.loads(line))
                    except ValueError:
                        inbox.put(dict(kind='failure')); break
            finally: inbox.put(None)
        self.reader_thread = threading.Thread(target=reader, daemon=True)
        self.reader_thread.start()

    def plan_deck(self):
        """Capture original UI clone/merge/default-contents/Save; never send it."""
        if self.process is not None:
            raise ValueError('TotalWar deck planner must be fresh')
        validate_totalwar_host(self.host)
        executable = shutil.which('pwsh')
        if not executable:
            raise WorkflowPrecondition('未找到 PowerShell 7 原战斗运行环境。')
        self.directory.mkdir(parents=True, exist_ok=True)
        path = self.directory/'native-input.private.json'
        with path.open('x', encoding='utf-8') as f:
            json.dump(self.data, f, separators=(',', ':')); f.flush(); os.fsync(f.fileno())
        self._launch(executable, path, plan=True)
        try:
            value = self._receive()
            result = validate_deck_plan(self.data, value)
            if self.process.wait(timeout=self.timeout) != 0:
                raise WorkflowPrecondition('末日之书原名单合并预检异常，未保存配置。')
            with (self.directory/'deck-plan.private.json').open('x',encoding='utf-8') as f:
                json.dump(value,f,ensure_ascii=False)
            return result
        finally:
            self.close()

    def preflight(self):
        if self.process is not None:
            raise ValueError('TotalWar driver must be fresh')
        validate_totalwar_host(self.host)
        executable = shutil.which('pwsh')
        if not executable:
            raise WorkflowPrecondition('未找到 PowerShell 7 原战斗运行环境。')
        self.directory.mkdir(parents=True, exist_ok=True)
        path = self.directory/'native-input.private.json'
        with path.open('x', encoding='utf-8') as f:
            json.dump(self.data, f, separators=(',', ':')); f.flush(); os.fsync(f.fileno())
        self._launch(executable, path, validate=True)
        try:
            checked = self._receive()
            self._check_ready(checked)
            self.start_request()
            if self.process.wait(timeout=self.timeout) != 0:
                raise WorkflowPrecondition('末日之书原初始化预检异常，未开始挑战。')
        finally: self.close()
        self._launch(executable, path)
        prepared = self._receive()
        try:
            if (prepared.get('kind') != 'prepared' or prepared.get('mode') != MODE
                    or prepared.get('pack_id') != PACK or prepared.get('battle_deck') != DECK
                    or prepared.get('collection_buffs_deferred') is not True):
                raise WorkflowPrecondition('末日之书未停在真实收藏加成刷新边界。')
        except Exception:
            self.close(); raise
        return dict({k: checked[k] for k in ('mode', 'pack_id', 'battle_deck', 'initialized', 'active', 'cheer', 'cheer_bonus')},
                    collection_buffs_deferred=True)

    def begin(self, collection):
        if not self.action or self.action['kind'] != 'prepared' or not isinstance(collection, pb.AllCharRefreshResponse):
            raise ValueError('Real current AllCharRefresh collection response required; TotalWar has no BattleEnter')
        info = decode(self.data['runtime']['totalwar_info'], pb.TotalWarInfoResponse)
        value = self._write('collection_refreshed', response=encoded(collection))
        self._check_ready(value)
        if (value.get('collection_buffs_applied') is not True or value.get('buff_count') != len(collection.buff_stat_info)
                or value.get('engine_type') != info.engine_type or value.get('engine_source') != 'TotalWarInfo'
                or decode(value.get('collection'), pb.AllCharRefreshResponse) != collection):
            raise RuntimeError('Original TotalWar collection buffs and TotalWarInfo engine version were not applied')
        self.ready = value
        return {k: value[k] for k in ('mode', 'pack_id', 'battle_deck', 'initialized', 'active', 'cheer', 'cheer_bonus', 'buff_count', 'engine_type')}

    @staticmethod
    def _check_ready(value):
        if (value.get('kind') != 'ready' or value.get('mode') != MODE or value.get('pack_id') != PACK
                or value.get('battle_deck') != DECK or value.get('initialized') is not True
                or not value.get('active') or value.get('cheer_bonus', -1) < 0):
            raise WorkflowPrecondition('末日之书出战／应援／独立装备未完成原初始化。')
        request = decode(value['request'], pb.TotalWarBattleStartRequest)
        if request.seq or request.battle_index != DECK:
            raise WorkflowPrecondition('原末日之书请求标识不一致。')

    def start_request(self):
        if not self.action or self.action['kind'] != 'ready':
            raise ValueError('TotalWar worker is not at Start')
        self.last_request = decode(self.action['request'], pb.TotalWarBattleStartRequest)
        total = decode(self.data['runtime']['totalwar_deck'], pb.TotalWarDeckInfoResponse)
        expected = {r.inven_index: r for r in total.deck_info}
        contents = {r.char_inven_index: r for r in total.contents_item_info}
        actual = {r.costume_inven_index: r for r in self.last_request.blue_char_info}
        if len(expected) != len(total.deck_info) or len(actual) != len(self.last_request.blue_char_info) or set(actual) != set(expected):
            raise ValueError('Original TotalWar Start must include every selected active and cheer costume exactly once')
        raw_costumes = self.data.get('party',{}).get('raw_messages',{}).get('CostumeInfo')
        if raw_costumes is not None:
            outfits = decode(raw_costumes,pb.CostumeInfoResponse)
            owned = {r.inven_index for r in outfits.costume_info}
            if len(owned) != len(outfits.costume_info) or set(actual) != owned:
                raise ValueError('Original TotalWar Start must include all currently owned non-attack costumes as cheer after source synchronization')
        for ident, selected in expected.items():
            char = actual[ident]; equipment = contents.get(selected.char_inven_index)
            if equipment is None or (char.inven_index, char.total_war_play_type) != (selected.char_inven_index, selected.play_type):
                raise ValueError('Original TotalWar Start character/type differs from saved independent deck')
            # Original143F0/F1 contents closures omit empty equipment slots.
            # EquipIndex is a compact list, never a padded five-slot array.
            expected_equipment = [e.equip_inven_index for e in equipment.equip_info if e.equip_inven_index]
            if list(char.equip_index) != expected_equipment or char.connect_potential_costume != equipment.connect_potential_costume:
                raise ValueError('Original TotalWar Start did not preserve independent equipment/potential')
        return clone(self.last_request)

    def accept_start(self, response):
        if self.last_request is None or not isinstance(response, pb.TotalWarBattleStartResponse):
            raise ValueError('Real typed TotalWar Start response and matching original request required')
        self.last_response = clone(response)
        value = self._write('start_accepted', response=encoded(response))
        if (value['kind'] != 'wait_server' or value.get('seed_applied') is not True or value.get('seed') != response.battle_random_seed
                or value.get('seed_u64') != str(response.battle_random_seed & ((1 << 64)-1))):
            raise RuntimeError('Original TotalWar seed callback was not applied')
        self._save_boundary()

    def settlement(self, server_final):
        if (self.last_response is None or not self.action or self.action['kind'] != 'wait_server'
                or not verified_terminal(self.last_request, server_final)):
            raise ValueError('Complete terminal server verification bound to current TotalWar Start is required')
        value = self._write('verified_skip', response=encoded(server_final))
        if value['kind'] != 'terminal' or value.get('official_skip') is not True:
            raise RuntimeError('Original TotalWar skip End was not constructed')
        request = decode(value['request'], pb.TotalWarBattleEndRequest)
        if request.seq or request.score_info:
            raise RuntimeError('Original official skip unexpectedly submitted local scores')
        return request
