"""Original-client field/tower worker with the real pack and mode preserved.

Only the presentation boundary differs from the established PvE host.  The
source game assembly, action IL, round builders, RNG, and statistics are kept.
TotalWar, Colosseum and RogueLike deliberately use their own controllers.
"""
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import subprocess
import shutil
import threading
import queue
import os
import re

import protos_pb2 as pb
from .native_pve import (NativePveDriver, ROOT, HOST, TABLES, encoded,
                         validate_host)
from .inputs import clone
from .native_registry import verify_registered_host, script_path
from game_workflows import WorkflowPrecondition


FIELD_MODES = {pb.QUEST: 'Quest', 2: 'NormalHunt', 4: 'TodayQuest', 5: 'HuntingGround', 7: 'EvilCastle', 16: 'EvilCastleGreedTower',
               19: 'EvilCastleRageTower', 20: 'EvilCastleEnvyTower'}
TOWER_MODES = frozenset((16, 19, 20))
EXPLORATION_MODES = frozenset((2, 4, 5))
FIELD_SELECTION_MODES = EXPLORATION_MODES | {pb.QUEST}
SOURCE_TERMINAL_MODES = frozenset((pb.QUEST, 2, 4, 5, 7, 16, 19, 20, 21, 27))


def source_terminal_policy(mode):
    if mode not in SOURCE_TERMINAL_MODES:
        raise ValueError('Mode has no audited original terminal-only verifier policy')
    return 'tower_terminal_06000AC2_06000AC9'if mode in TOWER_MODES else'field_terminal_06000AC2_06000AC9'


def source_terminal_state_matches(state,snapshot):
    """AC2->AC3->AC6->AC9 checks the true native terminal, not every Start.

    Empty Success=3 is only meaningful after an actual native terminal result.
    If a server supplies calculated units, retain the exact unit/HP check.
    """
    from .native_pve import state_matches_snapshot
    if(not isinstance(state,pb.BattleVerifyStateResponse)or state.state!=3
        or not isinstance(snapshot,dict)or type(snapshot.get('result'))is not int or snapshot['result']not in(1,2,3)):return False
    teams=snapshot.get('teams')
    if not isinstance(teams,dict):return False
    for side in('blue','red'):
        team=teams.get(side)
        if not isinstance(team,dict):return False
        units=team.get('units')
        if(not isinstance(units,list)or not units or any(not isinstance(u,dict)
            or any(type(u.get(k))is not int for k in('unique_index','char','inventory','position','hp'))
            or u['unique_index']<=0 or u['char']<=0 or u['inventory']<0 for u in units)):return False
        if len({u['unique_index']for u in units})!=len(units):return False
    if state.blue_char_info or state.red_char_info:return state_matches_snapshot(state,snapshot)
    return state.team_type==0 and type(snapshot.get('turn'))is int and snapshot['turn']>=1


def source_boundary_matches(boundary,entered,plan):
    """Bind an audited source policy to its actual Enter and native metadata."""
    if not isinstance(boundary,dict)or plan.mode not in SOURCE_TERMINAL_MODES or not isinstance(entered,pb.BattleEnterResponse):return False
    expected=(encoded(entered.event_schedule_info)if entered.HasField('event_schedule_info')
        and entered.event_schedule_info.event_type==pb.EVENT_WORLD_BUFF
        and entered.event_schedule_info.event_sub_id==plan.pack_id else None)
    if 'source_initialization'in boundary:
        from .initialization import valid_initialization
        if not valid_initialization(boundary['source_initialization']):return False
    return(boundary.get('verification_policy')==source_terminal_policy(plan.mode)
        and boundary.get('source_enter')==encoded(entered)
        and boundary.get('source_entry_world_buff')==expected)


def tower_terminal_state_matches(state,snapshot):
    """Compatibility name for already recorded three-tower evidence."""
    return source_terminal_state_matches(state,snapshot)


def tower_source_boundary_matches(boundary,entered,plan):
    return plan.mode in TOWER_MODES and source_boundary_matches(boundary,entered,plan)


def _source_plan(value):
    if value.get('mode')in(21,27):
        from .roguelike import RoguePlan
        return RoguePlan(**value)
    return FieldPlan(**value)


def _source_job(directory):
    """A scoped field child belongs to the job immediately above it."""
    directory=Path(directory).resolve()
    return directory.parent if re.fullmatch(r'(?:exploration-battle|event-battle)-[0-9]{4}',directory.name)else directory


def field_terminal_boundary(directory):
    """A source-corrected resume keeps the old unverified boundary untouched."""
    root=Path(directory).resolve();link=root/'permanent-terminal-source-link.private.json'
    if not link.is_file():return root,json.loads((root/'native-boundary.private.json').read_text('utf8'))
    from permanent_combat_rules import signature
    value=json.loads(link.read_text('utf8'));saved=json.loads((root/'permanent-field-context.private.json').read_text('utf8'))
    if signature(json.loads((root/'native-input.private.json').read_text('utf8')))!=saved.get('native_input_sha256'):
        raise ValueError('Original source-corrected field input changed')
    target=Path(value['boundary']).resolve()
    if(value.get('context')!=saved.get('context')or value.get('plan')!=saved.get('plan')
        or value.get('native_input_sha256')!=saved.get('native_input_sha256')
        or value.get('original_evidence')!=str(root.resolve())or target.parent==root.resolve()
        or _source_job(target.parent).parent!=_source_job(root).parent
        or _source_job(target.parent)==_source_job(root)or target.name!='native-boundary.private.json'
        or hashlib.sha256(target.read_bytes()).hexdigest()!=value.get('boundary_sha256')):
        raise ValueError('Original field/tower source-corrected terminal boundary link changed')
    boundary=json.loads(target.read_text('utf8'))
    entered=pb.BattleEnterResponse.FromString((root/'combat-received-enter.private.pb').read_bytes())
    if not source_boundary_matches(boundary,entered,_source_plan(saved['plan'])):
        raise ValueError('Corrected source boundary is not bound to its original successful Enter')
    return target.parent,boundary


def death_fingerprint(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':')).encode('utf8')).hexdigest()


def selection_records(directory):
    root=Path(directory);found={}
    for path in root.glob('permanent-selection-turn-*.private.json'):
        match=re.fullmatch(r'permanent-selection-turn-([1-9][0-9]*)\.private\.json',path.name)
        if not match:raise ValueError('Original local selection trace filename changed')
        found[int(match[1])]=json.loads(path.read_text('utf8'))
    if found and sorted(found)!=list(range(1,max(found)+1)):raise ValueError('Original local selection rounds are not consecutive')
    previous=None
    for turn,value in sorted(found.items()):
        draws=value.get('draws')
        if(value.get('schema')!=1 or value.get('phase')!='turn-'+str(turn)or not isinstance(draws,list)
            or any(type(v)is not int or not 0<=v<100 for v in draws)
            or value.get('previous_sha256')!=(death_fingerprint(previous)if previous is not None else None)
            or previous is not None and draws[:len(previous['draws'])]!=previous['draws']):
            raise ValueError('Original uniform local selection draw chain changed')
        previous=value
    return found


def confirmed_deaths(events):
    """Original ECB confirmed events, deduped like AB5 within each AB8 batch."""
    if not isinstance(events,list):raise ValueError('Original confirmed-death event chain is missing')
    previous=(0,0);seen={};result=[]
    for ordinal,event in enumerate(events,1):
        if(not isinstance(event,dict)or set(event)!={'ordinal','turn','batch','unique_index','char','team'}
            or any(type(event[k])is not int for k in event)or event['ordinal']!=ordinal
            or min(event['turn'],event['batch'],event['unique_index'],event['char'])<=0
            or event['team']not in(1,2)or(event['turn'],event['batch'])<previous):
            raise ValueError('Original confirmed-death event identity/order changed')
        previous=(event['turn'],event['batch']);key=(*previous,event['team'],event['unique_index'])
        if key in seen and seen[key]!=event['char']:raise ValueError('One original death identity has two characters')
        if key not in seen and event['team']==2:result.append(event['char'])
        seen[key]=event['char']
    return result


def verified_death_events(directory,claims,boundary):
    """Read each exact server-verified round's immutable cumulative event chain."""
    if boundary.get('death_verification_policy')=='source_confirmed_ecb_06000ECB_06000AB8':
        from field_source_deaths import source_death_events
        actual_root,actual_boundary=field_terminal_boundary(directory)
        if actual_boundary!=boundary:raise ValueError('Source field death boundary is not the immutable current terminal link')
        return source_death_events(directory,actual_root,claims,boundary)
    if 'death_verification_policy'in boundary:
        raise ValueError('Unknown original field confirmed-death verification policy')
    from event_combat import fingerprint
    from .native_pve import state_matches_snapshot
    root=Path(directory);previous=None;turns=sorted(int(p[5:])for p in claims if p.startswith('turn-'));selections=selection_records(root)
    if set(selections)!=set(turns):raise ValueError('Original local selection trace has unsent or missing rounds')
    for turn in turns:
        phase='turn-'+str(turn);trace=json.loads((root/('permanent-deaths-'+phase+'.private.json')).read_text('utf8'))
        request=pb.BattleStartRequest.FromString((root/('combat-request-'+phase+'.private.pb')).read_bytes())
        response=pb.BattleStartResponse.FromString((root/('combat-received-'+phase+'.private.pb')).read_bytes())
        verified=pb.BattleVerifyStateResponse.FromString((root/('permanent-round-verified-'+phase+'.private.pb')).read_bytes())
        selection=selections.get(turn)
        if(trace.get('schema')!=1 or trace.get('phase')!=phase or trace.get('request_sha256')!=fingerprint(request)
            or trace.get('response_sha256')!=fingerprint(response)or trace.get('snapshot_sha256')!=death_fingerprint(trace.get('snapshot'))
            or not state_matches_snapshot(verified,trace.get('snapshot'))
            or trace.get('previous_sha256')!=(death_fingerprint(previous)if previous is not None else None)
            or selection is None or selection.get('request_sha256')!=fingerprint(request)
            or trace.get('selection_sha256')!=death_fingerprint(selection)):
            raise ValueError('Original confirmed-death trace is not bound to its exact verified round')
        confirmed_deaths(trace.get('events'))
        if(any(e['turn']>turn for e in trace['events'])or previous is not None
            and trace['events'][:len(previous['events'])]!=previous['events']):raise ValueError('Original cumulative death chain changed')
        previous=trace
    if(previous is None or boundary.get('death_event_schema')!=1 or boundary.get('death_events')!=previous['events']
        or boundary.get('death_trace_sha256')!=death_fingerprint(previous)or boundary.get('snapshot')!=previous['snapshot']):
        raise ValueError('Original final field boundary lacks its verified confirmed-death chain')
    return dict(events=previous['events'],defeated_chars=confirmed_deaths(previous['events']),trace_sha256=death_fingerprint(previous))


@dataclass(frozen=True)
class FieldPlan:
    mode: int
    battle_deck: int
    pack_id: int
    group_id: int
    monster_id: int
    stage_index: int = 0

    def __post_init__(self):
        if self.mode not in FIELD_MODES or min(self.battle_deck, self.pack_id) <= 0:
            raise ValueError('Current field/tower mode, deck and pack required')
        if min(self.group_id, self.monster_id, self.stage_index) < 0:
            raise ValueError('Negative field encounter identity')
        if self.mode == 4 and min(self.group_id, self.monster_id) <= 0:
            raise ValueError('Weekly quest requires the actual current map encounter')
        if self.mode == pb.QUEST and (self.group_id != 0 or self.monster_id <= 0 or self.stage_index):
            raise ValueError('Quick story battle requires the current scripted monster')
        if self.mode in (2, 5) and self.monster_id <= 0:
            raise ValueError('Current normal/hunting-ground monster identity is required')

    def enter_parameters(self):
        if self.mode in TOWER_MODES:
            if self.stage_index <= 0:
                raise ValueError('Current tower stage identity is required')
            # EvilCastleUI.0600EBAC uses 06007220, whose first two
            # arguments are StageMagicGroupId/StageMagicId, not the
            # GroupId/MonsterId arguments of the field builder 0600721F.
            return dict(battle_mode=self.mode, battle_deck=self.battle_deck,
                        group_id=0, monster_id=0, stage_magic_group_id=0,
                        stage_magic_id=self.stage_index, stage_magic_level=0)
        value = dict(battle_mode=self.mode, battle_deck=self.battle_deck,
                     group_id=self.group_id, monster_id=self.monster_id)
        if self.mode == pb.QUEST:
            value['is_quest_quick_battle'] = True
        return value


def field_runtime(tables, plan, deck, messages, teams, queues, *, world_buff=None):
    names = ('CharInfo', 'CostumeInfo', 'EquipInfo', 'CharAwakeInfo')
    if set(messages) != set(names) or any(not isinstance(messages[n], getattr(pb, n+'Response')) for n in names):
        raise ValueError('Current owned roster, costumes, gear and awakening required')
    pack = tables.get('PackTable', plan.pack_id)
    if pack.id != plan.pack_id:
        raise ValueError('Pack identity changed')
    tower_stage = {}
    if plan.mode in TOWER_MODES:
        plan.enter_parameters()  # Reject missing stage before native preflight.
        tower_stage['battle_enter_stage_id'] = plan.stage_index
    return dict(kind='Current-state original field/tower input',
        tables={name: [dict(encoded(row), key=list(key) if isinstance(key, tuple) else [key])
                       for key, row in tables.rows(name).items()] for name in TABLES},
        cases=[dict(mode=FIELD_MODES[plan.mode], deck=encoded(deck), hunt_id=0, level=0)],
        party=dict(raw_messages={n: encoded(messages[n]) for n in names}, buffs=[]),
        runtime=dict(mode=plan.mode, practice=False, pack=encoded(pack),
            **tower_stage,
            world_buff=encoded(world_buff) if world_buff is not None else None,
            teams=[encoded(t) for t in teams], costume_queues=[encoded(q) for q in queues],
            costume_ban=[], burst_ban=[]))


def validate_field_host(base=HOST):
    validate_host(base)
    base = Path(base)
    try:
        audit = json.loads((base/'permanent-rounds-host.json').read_text(encoding='utf-8-sig'))
        from battle_engine.source_statistics import validate_source_statistics
        _, source_root = verify_registered_host(base)
        validate_source_statistics(source_root, audit)
        action = json.loads((base/'source-index.json').read_text(encoding='utf-8-sig'))
        if hashlib.sha256((base/'permanent-rounds.dll').read_bytes()).hexdigest().lower() != audit['oracle_sha256'].lower():
            raise ValueError('Permanent worker changed')
        if audit['input_sha256'].lower() != action['oracle_sha256'].lower():
            raise ValueError('Permanent worker action audit mismatch')
        if not any('real pack' in s for s in audit['explicit_io']):
            raise ValueError('Original current-pack initialization absent')
        observer=audit.get('death_event_observer')or{}
        if(observer.get('schema')!=1 or observer.get('confirmed_death')!='06000ECB:00DF after 06001081'
            or observer.get('action_boundary')!='06001260 entry'or observer.get('gameplay_instructions_preserved')is not True):
            raise ValueError('Original confirmed-death observer is absent')
        selection=audit.get('local_selection_io')or{}
        if(selection.get('original_probability')!='06001045 unchanged'or selection.get('bounds')!=[0,100]
            or selection.get('source_sha256','').lower()!=action['external_unity_rng']['input_sha256'].lower()
            or hashlib.sha256((base/'unity-field-rng/UnityEngine.CoreModule.dll').read_bytes()).hexdigest()!=selection.get('oracle_sha256','').lower()):
            raise ValueError('Original pre-request local selection IO audit changed')
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise WorkflowPrecondition('普通战斗原客户端宿主尚未通过当前版本校验，未进入战斗。') from exc
    return audit


class NativeFieldDriver(NativePveDriver):
    @property
    def requires_round_verification(self):
        # AC2/AC9 is reached after the native terminal, not after each Start.
        return self.plan.mode not in SOURCE_TERMINAL_MODES

    @property
    def terminal_verification_attempts(self):
        return 30 if self.plan.mode in SOURCE_TERMINAL_MODES else 1

    def _receive(self):
        value = super()._receive()
        if (self.plan.mode in TOWER_MODES and value.get('kind') == 'ready'
                and value.get('battle_enter_stage_id') != self.plan.stage_index):
            raise WorkflowPrecondition('塔的原客户端宿主楼层与当前入场目标不一致，未进入战斗。')
        return value

    def preflight(self, plan):
        validate_field_host(self.host)
        self.field_script = script_path(self.host, 'native_permanent_rounds.ps1')
        if plan.mode == pb.QUEST:
            self.field_script = self._quick_story_worker(self.field_script)
        return super().preflight(plan)

    def _quick_story_worker(self, source):
        # Registered kits predate Quest mode. Use the same audited DLL and
        # source bindings, with Quest routed to the original field UI and RNG.
        replacements = {
            "@('NormalHunt','TodayQuest','HuntingGround')": "@('Quest','NormalHunt','TodayQuest','HuntingGround')",
            '@(2,4,5)': '@(1,2,4,5)',
            '@(2,4,5,7)': '@(1,2,4,5,7)',
        }
        script = source.read_text(encoding='utf-8-sig')
        if all(new in script for new in replacements.values()):
            return source
        if any(script.count(old) != count for old, count in zip(replacements, (1, 3, 1))):
            raise WorkflowPrecondition('当前原客户端战斗宿主的剧情分支需要重新核对。')
        for old, new in replacements.items():
            script = script.replace(old, new)
        kit = self.directory / 'quest-worker'
        shutil.copytree(source.parent, kit / 'tools')
        shutil.copy2(source.parent.parent / 'aliases.json', kit / 'aliases.json')
        worker = kit / 'tools' / source.name
        worker.write_text(script, encoding='utf-8')
        return worker

    def _launch(self, executable, path, *, validate=False):
        self.inbox = queue.Queue()
        log = 'native-preflight-stderr.private.log' if validate else 'native-stderr.private.log'
        self.stderr = (self.directory/log).open('x', encoding='utf-8')
        self.process = subprocess.Popen([executable, '-NoProfile', '-NonInteractive', '-File',
            str(self.field_script), '-ValidateOnly' if validate else '-Session',
            '-InputPath', str(path.resolve()), '-Base', str(self.host.resolve()),
            '-PackId', str(self.plan.pack_id)], cwd=ROOT,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.stderr,
            text=True, encoding='utf-8', creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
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

    def verify_server_state(self,state):
        source=self.plan.mode in SOURCE_TERMINAL_MODES
        verified=(self.terminal and source_terminal_state_matches(state,(self.action or{}).get('state'))
            if source else super().verify_server_state(state))
        if verified and source:
            boundary=json.loads((self.boundary_directory/'native-boundary.private.json').read_text('utf8'))
            verified=(hasattr(self,'source_enter')and self.last_request is not None and self.last_response is not None
                and source_boundary_matches(boundary,self.source_enter,self.plan)
                and boundary.get('snapshot')==(self.action or{}).get('state')
                and boundary.get('request_sha256')==hashlib.sha256(self.last_request.SerializeToString(deterministic=True)).hexdigest()
                and boundary.get('response_sha256')==hashlib.sha256(self.last_response.SerializeToString(deterministic=True)).hexdigest())
        if verified:
            target=self.boundary_directory/'permanent-final-verified.private.pb'
            raw=state.SerializeToString(deterministic=True)
            if target.exists():
                if target.read_bytes()!=raw:raise ValueError('Original final server state changed')
            else:
                with target.open('xb')as stream:stream.write(raw);stream.flush();os.fsync(stream.fileno())
            original=getattr(self,'source_original_directory',None)
            if source and original is not None:
                from permanent_combat_rules import signature
                original=Path(original);saved=json.loads((original/'permanent-field-context.private.json').read_text('utf8'))
                boundary=self.boundary_directory/'native-boundary.private.json'
                value=dict(context=saved['context'],plan=saved['plan'],native_input_sha256=saved['native_input_sha256'],
                    original_evidence=str(original.resolve()),boundary=str(boundary.resolve()),
                    boundary_sha256=hashlib.sha256(boundary.read_bytes()).hexdigest())
                link=original/'permanent-terminal-source-link.private.json'
                if link.exists():
                    previous_root,previous=field_terminal_boundary(original)
                    if(signature(previous)!=signature(json.loads(boundary.read_text('utf8')))
                        or(previous_root/'permanent-final-verified.private.pb').read_bytes()!=raw):
                        raise ValueError('Original source-corrected field terminal changed')
                else:
                    with link.open('x',encoding='utf8')as stream:
                        json.dump(value,stream,sort_keys=True);stream.flush();os.fsync(stream.fileno())
        return verified

    def verify_round_state(self,state):
        verified=super().verify_round_state(state)
        if verified and self.plan.mode in EXPLORATION_MODES:
            turn=getattr(self,'death_turn',None)
            if type(turn)is not int or turn<1:raise ValueError('Verified field round has no original identity')
            target=self.boundary_directory/('permanent-round-verified-turn-'+str(turn)+'.private.pb')
            raw=state.SerializeToString(deterministic=True)
            if target.exists():
                if target.read_bytes()!=raw:raise ValueError('Original verified round state changed')
            else:
                with target.open('xb')as stream:stream.write(raw);stream.flush();os.fsync(stream.fileno())
        return verified

    def next_round(self):
        turn,request=super().next_round();self.death_turn=turn
        if self.plan.mode in FIELD_SELECTION_MODES:
            records=selection_records(self.boundary_directory);previous=records.get(turn-1);draws=(self.action or{}).get('selection_draws')
            if not isinstance(draws,list)or any(type(v)is not int or not 0<=v<100 for v in draws):raise ValueError('Original local entropy draws are absent')
            if previous is not None and draws[:len(previous['draws'])]!=previous['draws']:raise ValueError('Original local entropy was not replayed')
            value=dict(schema=1,phase='turn-'+str(turn),draws=draws,
                previous_sha256=death_fingerprint(previous)if previous is not None else None,
                request_sha256=hashlib.sha256(request.SerializeToString(deterministic=True)).hexdigest())
            original=Path(getattr(self,'source_selection_directory',self.boundary_directory))
            original_records=selection_records(original)
            if turn in original_records and original_records[turn]!=value:
                raise ValueError('Original source auto-selection request/draws changed during replay')
            target=self.boundary_directory/('permanent-selection-turn-'+str(turn)+'.private.json')
            if target.exists():
                if records.get(turn)!=value:raise ValueError('Original auto-selection request/draws changed during replay')
            else:
                with target.open('x',encoding='utf8')as stream:json.dump(value,stream,separators=(',',':'));stream.flush();os.fsync(stream.fileno())
        return turn,request

    def begin(self,entered,supporter):
        self.source_enter=clone(entered)
        self.source_entry_world_buff=(encoded(entered.event_schedule_info)if entered.HasField('event_schedule_info')
            and entered.event_schedule_info.event_type==pb.EVENT_WORLD_BUFF
            and entered.event_schedule_info.event_sub_id==self.plan.pack_id else None)
        if self.plan.mode not in FIELD_SELECTION_MODES:
            result=super().begin(entered,supporter)
            if self.plan.mode in SOURCE_TERMINAL_MODES and(self.action or{}).get('entry_world_buff')!=self.source_entry_world_buff:
                raise ValueError('Original Enter world buff was not installed by the native field host')
            return result
        if not isinstance(supporter,pb.SupporterBattleInfoResponse):raise ValueError('Current supporter observation required')
        records=selection_records(getattr(self,'source_selection_directory',self.boundary_directory))
        draws=records[max(records)]['draws']if records else[]
        self._write('begin',entered=encoded(entered),selection_draws=draws)
        if(self.action or{}).get('entry_world_buff')!=self.source_entry_world_buff:
            raise ValueError('Original Enter world buff was not installed by the native quest host')

    def _source_metadata(self,value):
        """Only original native output can establish the initialization proof."""
        if self.plan.mode not in SOURCE_TERMINAL_MODES or not hasattr(self,'source_enter'):return value
        action=self.action or{}
        if action.get('entry_world_buff')!=getattr(self,'source_entry_world_buff',None):
            raise ValueError('Original Enter world buff changed at a source round boundary')
        value.update(source_enter=encoded(self.source_enter),source_entry_world_buff=self.source_entry_world_buff,
            verification_policy=source_terminal_policy(self.plan.mode))
        if 'source_initialization'in action:
            from .initialization import valid_initialization
            if not valid_initialization(action['source_initialization']):
                raise ValueError('Original native playing initialization metadata changed')
            value['source_initialization']=dict(action['source_initialization'])
        if self.plan.mode in EXPLORATION_MODES:value['death_verification_policy']='source_confirmed_ecb_06000ECB_06000AB8'
        return value

    def _save_boundary(self):
        if self.last_request is None or self.last_response is None:return
        original=getattr(self,'source_original_directory',None)
        if original is not None and Path(original).resolve()==self.boundary_directory.resolve():
            raise ValueError('Corrected source replay must not overwrite original boundary evidence')
        if self.plan.mode not in EXPLORATION_MODES:
            value=self._source_metadata(dict(request_sha256=hashlib.sha256(self.last_request.SerializeToString(deterministic=True)).hexdigest(),
                response_sha256=hashlib.sha256(self.last_response.SerializeToString(deterministic=True)).hexdigest(),snapshot=(self.action or{}).get('state')))
            target=self.boundary_directory/'native-boundary.private.json'
            temporary=target.with_suffix('.tmp')
            with temporary.open('w',encoding='utf8')as stream:
                json.dump(value,stream,separators=(',',':'));stream.flush();os.fsync(stream.fileno())
            temporary.replace(target)
            return
        turn=getattr(self,'death_turn',None);action=self.action or{}
        if type(turn)is not int or turn<1 or action.get('death_event_schema')!=1:
            raise ValueError('Original worker did not expose its confirmed-death events')
        events=action.get('death_events');confirmed_deaths(events)
        if any(e['turn']>turn for e in events):raise ValueError('Death events belong to an unsent future round')
        root=self.boundary_directory;previous=None
        if turn>1:
            previous=json.loads((root/('permanent-deaths-turn-'+str(turn-1)+'.private.json')).read_text('utf8'))
            if events[:len(previous['events'])]!=previous['events']:raise ValueError('Original cumulative death events changed during resume')
        boundary_path=root/'native-boundary.private.json'
        boundary=self._source_metadata(dict(request_sha256=hashlib.sha256(self.last_request.SerializeToString(deterministic=True)).hexdigest(),
            response_sha256=hashlib.sha256(self.last_response.SerializeToString(deterministic=True)).hexdigest(),snapshot=action.get('state')))
        trace=dict(schema=1,phase='turn-'+str(turn),events=events,
            previous_sha256=death_fingerprint(previous)if previous is not None else None,
            request_sha256=boundary['request_sha256'],response_sha256=boundary['response_sha256'],
            snapshot_sha256=death_fingerprint(boundary['snapshot']),snapshot=boundary['snapshot'],
            selection_sha256=death_fingerprint(selection_records(root)[turn]))
        target=root/('permanent-deaths-turn-'+str(turn)+'.private.json')
        if target.exists():
            if json.loads(target.read_text('utf8'))!=trace:raise ValueError('Original confirmed-death trace changed during replay')
        else:
            with target.open('x',encoding='utf8')as stream:json.dump(trace,stream,separators=(',',':'));stream.flush();os.fsync(stream.fileno())
        boundary.update(death_event_schema=1,death_events=events,death_trace_sha256=death_fingerprint(trace))
        temporary=boundary_path.with_suffix('.tmp')
        with temporary.open('w',encoding='utf8')as stream:json.dump(boundary,stream,separators=(',',':'));stream.flush();os.fsync(stream.fileno())
        temporary.replace(boundary_path)
