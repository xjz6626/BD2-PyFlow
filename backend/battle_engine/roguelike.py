"""Original modes 21/27 with the current run's temporary roster and relics."""
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import os
import queue
import shutil
import subprocess
import threading

import protos_pb2 as pb
from .native_pve import NativePveDriver,ROOT,TABLES,CLIENT_SHA,CLIENT_DLL,encoded
from .permanent import NativeFieldDriver
from .initialization import validate_initialization_scripts
from .native_registry import current_host, verify_registered_host, script_path, translated_token
from game_workflows import WorkflowPrecondition
from permanent_combat_rules import validate_roguelike_deck

HOST=current_host(ROOT/'local-validation/2026-11-17/permanent-combat/roguelike-native')
RL_TABLES=('RLDefaultTable','RLLevelTable','RLRoomTable','RLFloorTable','RLGrowthTable','RLRelicTable','RLBuffTable','RLRelicMixTable')


@dataclass(frozen=True)
class RoguePlan:
    mode:int
    battle_deck:int
    pack_id:int=3003
    group_id:int=0
    monster_id:int=0
    stage_index:int=0

    def __post_init__(self):
        if self.mode not in(21,27)or self.battle_deck<=0 or self.pack_id!=3003:raise ValueError('Exact current RogueLike battle identity required')
        if self.stage_index<=0:raise ValueError('Current RogueLike floor is required by original local initialization')
        if self.group_id!=0 or self.monster_id!=0:raise ValueError('Pending RogueLike rooms have no field monster identity')

    def enter_parameters(self):
        # This runner resumes the current pending room from Info, matching
        # Lobby 1325B -> 1325C: state3 uses 21, state9 crystal uses 27.
        # Main-map RoomEnter -> 132F3 is a different entry path (fixed21).
        return dict(battle_mode=self.mode,battle_deck=self.battle_deck,group_id=0,monster_id=0)


def validate_pending_state(plan,info):
    if not isinstance(info,pb.EvilCastleRogueLikeInfoResponse):
        raise ValueError('Current pending RogueLike state required')
    expected={3:21,9:27}.get(info.state_info.state)
    if expected!=plan.mode:
        raise ValueError('Pending RogueLike state does not match its Lobby network/local mode')
    if info.state_info.floor!=plan.stage_index:
        raise ValueError('Current RogueLike floor differs from local initialization plan')


def runtime_input(tables,plan,deck,info,messages):
    names=('CharInfo','CostumeInfo','EquipInfo','CharAwakeInfo')
    if (not isinstance(messages,dict)or set(messages)!=set(names)
        or any(not isinstance(messages[n],getattr(pb,n+'Response'))for n in names)):
        raise ValueError('Exact current ordinary character, costume, equipment and awakening messages required')
    if not isinstance(info,pb.EvilCastleRogueLikeInfoResponse)or info.level<=0 or info.battle_level<=0:
        raise ValueError('Current run temporary state required')
    if deck.id!=plan.battle_deck or deck.DESCRIPTOR.full_name!='Proto.Design.pack3003.BattleDeckTable':
        raise ValueError('Physical pack3003 current room deck required')
    validate_pending_state(plan,info)
    active=validate_roguelike_deck(info.deck_info,info.char_info)
    chars={r.inven_index:r for r in info.char_info};outfits={r.inven_index:r for r in info.costume_info}
    for r in active:
        c=chars.get(r.char_inven_index)
        if c is None or c.use_costume not in outfits:raise WorkflowPrecondition('救赎之塔战队包含缺失的本轮角色或服装。')
        if tables.get('CostumeTable',outfits[c.use_costume].id).useUniqueCharId!=tables.get('CharTable',c.id).uniqueCharId:
            raise WorkflowPrecondition('本轮救赎之塔服装归属不一致。')
    # Original F0A/EB8 resolves the run's character through 19305/7E0A,
    # but connected potential nodes use ordinary 6F1B and awakening uses
    # ordinary 6CC9. Keep those complete account caches separate from the
    # temporary 7E0A/7E0C roster, costumes and levels carried below.
    return dict(kind='Current original RogueLike temporary run input',
        tables={name:[dict(encoded(row),key=list(key)if isinstance(key,tuple)else[key])for key,row in tables.rows(name).items()]for name in(*TABLES,*RL_TABLES)},
        cases=[dict(mode='EvilCastleRogueLike'if plan.mode==21 else'EvilCastleRogueLikeCrystal',deck=encoded(deck),hunt_id=0,level=info.level)],
        party=dict(raw_messages={n:encoded(messages[n])for n in names},buffs=[]),
        runtime=dict(mode=plan.mode,practice=False,battle_index=plan.stage_index,pack=encoded(tables.get('PackTable',plan.pack_id)),world_buff=None,
            teams=[encoded(pb.MonsterHuntDeckDBInfo(team=1,deck_info=active))],costume_queues=[],costume_ban=[],burst_ban=[],roguelike=encoded(info)))


def validate_roguelike_host(base=HOST):
    base=Path(base)
    try:
        source_sha, source_root = verify_registered_host(base)
        validate_initialization_scripts(source_root,source_sha)
        audit=json.loads((base/'roguelike-rounds-host.json').read_text('utf-8-sig'))
        from battle_engine.source_statistics import validate_source_statistics
        validate_source_statistics(source_root, audit)
        action=json.loads((base/'source-index.json').read_text('utf-8-sig'))
        if audit['client_sha256'].lower()!=source_sha or action['client_sha256'].lower()!=source_sha:raise ValueError('Unsupported source client')
        for name,expected in (('roguelike-rounds.dll',audit['oracle_sha256']),('pve-action-oracle.dll',audit['input_sha256']),('unity-guaranteed-rng/UnityEngine.CoreModule.dll',action['external_unity_rng']['oracle_sha256'])):
            if hashlib.sha256((base/name).read_bytes()).hexdigest().lower()!=expected.lower():raise ValueError('Worker audit chain mismatch')
        if action['oracle_sha256'].lower()!=audit['input_sha256'].lower()or not action['preserve_pve_mode_and_statistics']:raise ValueError('Original mode/stats absent')
        if hashlib.sha256(CLIENT_DLL.read_bytes()).hexdigest()!=source_sha:raise ValueError('Installed client changed')
        from client_data import load_client_data
        if load_client_data().get('assembly_sha256','').lower()!=source_sha:raise ValueError('Design extraction version changed')
        for token in ('0x06000C32','0x06001246','0x06001248','0x06000F9E','0x06000FC9','0x06019305','0x060007AE','0x06007E93','0x060014CF','0x060014D3'):
            if audit['preserved_original'][translated_token(base,token)]['identical']is not True:raise ValueError('Original RogueLike gameplay audit absent')
        return audit
    except(OSError,ValueError,KeyError,TypeError)as exc:raise WorkflowPrecondition('救赎之塔原客户端宿主未完成当前版本校验，未进入战斗。')from exc


class NativeRogueDriver(NativeFieldDriver):
    def __init__(self,plan,data,directory,*,host=HOST,timeout=120):super().__init__(plan,data,directory,host=host,timeout=timeout)

    def preflight(self,plan):
        if plan!=self.plan or self.process is not None:raise ValueError('Fresh exact RogueLike driver required')
        validate_roguelike_host(self.host)
        executable=shutil.which('pwsh')
        if not executable:raise WorkflowPrecondition('未找到 PowerShell 7 战斗运行环境。')
        self.directory.mkdir(parents=True,exist_ok=True);path=self.directory/'native-input.private.json'
        with path.open('x',encoding='utf8')as stream:json.dump(self.data,stream,separators=(',',':'));stream.flush();os.fsync(stream.fileno())
        self._launch(executable,path,validate=True)
        try:
            value=self._receive()
            if value.get('kind')!='ready'or value.get('mode')!=plan.mode or value.get('battle_deck')!=plan.battle_deck or value.get('initialized')is not True:
                raise WorkflowPrecondition('本轮临时队伍、遗物、成长和怪物未完成原初始化。')
            if self.process.wait(timeout=self.timeout)!=0:raise WorkflowPrecondition('救赎之塔原初始化异常退出。')
        finally:self.close()
        self._launch(executable,path)
        value=self._receive()
        if value.get('kind')!='ready'or value.get('mode')!=plan.mode or value.get('battle_deck')!=plan.battle_deck:
            self.close();raise WorkflowPrecondition('救赎之塔宿主模式或关卡不一致。')
        return dict(mode=plan.mode,verified=True,kind='Original RogueLike IL with current temporary run')

    def _launch(self,executable,path,*,validate=False):
        self.inbox=queue.Queue();log='native-preflight-stderr.private.log'if validate else'native-stderr.private.log'
        self.stderr=(self.directory/log).open('x',encoding='utf8')
        self.process=subprocess.Popen([executable,'-NoProfile','-NonInteractive','-File',str(script_path(self.host,'native_roguelike_rounds.ps1')),'-ValidateOnly'if validate else'-Session','-InputPath',str(path.resolve()),'-Base',str(self.host.resolve()),'-PackId',str(self.plan.pack_id)],cwd=ROOT,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=self.stderr,text=True,encoding='utf8',creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        process,inbox=self.process,self.inbox
        def reader():
            try:
                for line in process.stdout:
                    try:inbox.put(json.loads(line))
                    except ValueError:inbox.put(dict(kind='failure'));break
            finally:inbox.put(None)
        self.reader_thread=threading.Thread(target=reader,daemon=True);self.reader_thread.start()
