"""Read-only field-mode death evidence under the original terminal-only policy.

Confirmed ECB events remain bound to every real request, returned seed and
immutable local-selection chain. No per-round verifier is invented. This
module proves battle deaths only; the exploration owner still binds the real
board/encounter, sends its single QuestUpdate and checks independent progress.
"""
import json
from pathlib import Path
import re

import protos_pb2 as pb
from battle_engine.native_pve import decode, encoded, state_matches_snapshot
from battle_engine.permanent import confirmed_deaths, death_fingerprint, selection_records, EXPLORATION_MODES
from event_combat import fingerprint
from permanent_combat_rules import signature


FIELD_POLICY='field_terminal_06000AC2_06000AC9'
DEATH_POLICY='source_confirmed_ecb_06000ECB_06000AB8'
BATTLE_ROUTES={'BattleEnter','BattleStart','BattleEnd','BattleExit'}


def _require(value,message):
    if not value:raise ValueError(message)


def _read(path):return json.loads(Path(path).read_text('utf8'))


def _snapshot(value,*,terminal=False):
    _require(isinstance(value,dict)and type(value.get('turn'))is int and value['turn']>0,
        'Original field snapshot has no real turn')
    _require(type(value.get('result'))is int and value['result']in((1,2,3)if terminal else(0,1,2,3)),
        'Original field snapshot is not a calculated source result')
    teams=value.get('teams');_require(isinstance(teams,dict),'Original field snapshot teams are missing')
    for side in('blue','red'):
        team=teams.get(side);_require(isinstance(team,dict),'Original field snapshot team is missing')
        units=team.get('units')
        _require(isinstance(units,list)and units,'Original field snapshot lacks a complete team')
        for unit in units:
            _require(isinstance(unit,dict)and all(type(unit.get(k))is int for k in('unique_index','char','inventory','position','hp'))
                and unit['unique_index']>0 and unit['char']>0 and unit['inventory']>=0,
                'Original field snapshot unit identity changed')
        _require(len({unit['unique_index']for unit in units})==len(units),'Original field snapshot has duplicate units')


def _verified(state,snapshot):
    """Any supplied side keeps the full two-team identity/HP contract."""
    _require(state.state==3,'Original field verifier is not explicit Success3')
    if state.blue_char_info or state.red_char_info:
        _require(state_matches_snapshot(state,snapshot),'Original field verifier has incomplete or mismatched teams/HP')
        return True
    _require(state.team_type==0,'Empty source field verifier has a conflicting winner')
    return False


def _proof_file(roots,name):
    found=[root/name for root in roots if(root/name).is_file()]
    if not found:return None
    raw=found[0].read_bytes()
    _require(all(path.read_bytes()==raw for path in found),'Original field verified proof is ambiguous across directories')
    return pb.BattleVerifyStateResponse.FromString(raw)


def _transport(roots):
    """Support nested child prefixes, but never let a prefix escape its root."""
    result=[];sequences=set()
    for root in roots:
        path=root/'ledger.private.json'
        _require(path.is_file(),'Original field transport ledger is missing')
        rows=_read(path);_require(isinstance(rows,list),'Original field transport ledger is invalid')
        for row in rows:
            route=row.get('path','').lstrip('/')
            if route not in BATTLE_ROUTES|{'BattleVerifyState'}:continue
            meta=row.get('transport')or{};prefix=row.get('prefix','')
            _require(isinstance(prefix,str)and prefix,'Original field transport prefix is missing')
            location=(root/prefix).resolve()
            _require(location!=root and location.is_relative_to(root),'Original field transport prefix escaped its evidence')
            _require(row.get('status')=='returned'and row.get('decoded')is True
                and meta.get('http_status')==200 and meta.get('error_type')==0,
                'Original field transport has an unconfirmed request or business error')
            seq=meta.get('request_seq')
            _require(type(seq)is int and seq>0 and seq not in sequences,'Original field transport sequence is duplicated or missing')
            sequences.add(seq)
            request=getattr(pb,route+'Request').FromString(Path(str(location)+'.request.private.pb').read_bytes())
            response=getattr(pb,route+'Response').FromString(Path(str(location)+'.response.private.pb').read_bytes())
            _require(request.seq==seq,'Original field typed transport sequence changed');request.ClearField('seq')
            if route=='BattleVerifyState':_require(request==pb.BattleVerifyStateRequest(),'Original field verifier request changed')
            result.append(dict(route=route,request=request,response=response,root=root,prefix=prefix))
    return result


def source_death_events(original_directory,boundary_directory,claims,boundary):
    """Prove one ended original mode-2/4/5 battle without rewriting evidence.

    The corrected native traces may live in an independent recovery directory.
    Every recorded phase must still match its original typed claim and actual
    transport, and the final Success3 must follow the last Start before End.
    A source defeat/draw may omit final BVS; any provided BVS remains strict.
    Returned deaths authorize no quest mutation or completion by themselves.
    """
    from assistant_permanent_recovery import _field_session
    root=Path(original_directory).resolve();target=Path(boundary_directory).resolve()
    _require(isinstance(boundary,dict),'Original field source boundary is missing')
    roots=[root]if root==target else[root,target]
    _,saved,plan,data,recorded_claims=_field_session(root)
    _require(plan.mode in EXPLORATION_MODES and data.get('runtime',{}).get('mode')==plan.mode,
        'Source confirmed-death proof requires its exact original field mode2/4/5')
    _require(claims==recorded_claims,'Original field source claims changed')
    _require(all(isinstance(saved.get('context',{}).get(k),str)and saved['context'][k]for k in('account','data_version')),
        'Original field account/data-version context is missing')
    decode(saved['before'],pb.TodayQuestInfoResponse)
    if target!=root and(target/'native-input.private.json').is_file():
        _require(signature(_read(target/'native-input.private.json'))==saved['native_input_sha256'],
            'Corrected source field input differs from original input')
    entered=pb.BattleEnterResponse.FromString((root/'combat-received-enter.private.pb').read_bytes())
    world=(encoded(entered.event_schedule_info)if entered.HasField('event_schedule_info')
        and entered.event_schedule_info.event_type==pb.EVENT_WORLD_BUFF
        and entered.event_schedule_info.event_sub_id==plan.pack_id else None)
    _require(boundary.get('verification_policy')==FIELD_POLICY and boundary.get('death_verification_policy')==DEATH_POLICY
        and boundary.get('source_enter')==encoded(entered)and boundary.get('source_entry_world_buff')==world,
        'Original field terminal-only source/Enter/world-buff binding is missing')
    turns=sorted(int(phase[5:])for phase in claims if phase.startswith('turn-'))
    phases=['enter']+['turn-'+str(turn)for turn in turns]+['end','exit']
    _require(turns and turns==list(range(1,len(turns)+1))and set(claims)==set(phases),
        'Original field source proof requires every round, typed End and Exit')
    expected=[]
    for phase in phases:
        route='BattleEnter'if phase=='enter'else'BattleStart'if phase.startswith('turn-')else'BattleEnd'if phase=='end'else'BattleExit'
        request=getattr(pb,route+'Request').FromString((root/('combat-request-'+phase+'.private.pb')).read_bytes())
        response=getattr(pb,route+'Response').FromString((root/('combat-received-'+phase+'.private.pb')).read_bytes())
        _require(not request.seq,'Original field claim unexpectedly contains a transport sequence')
        if route=='BattleStart':_require(request.battle_index==plan.battle_deck,'Original field Start changed its physical battle deck')
        expected.append(dict(route=route,request=request,response=response))
    records=_transport(roots);sent=[record for record in records if record['route']in BATTLE_ROUTES]
    _require(len(sent)==len(expected)and all(all(record[key]==action[key]for key in('route','request','response'))
        for record,action in zip(sent,expected)),'Original field phase/seed/settlement differs from actual single-send transport')
    selections=selection_records(target)
    _require(set(selections)==set(turns),'Original field selection chain has unsent or missing rounds')
    old_selections=selection_records(root)
    _require(all(selections.get(turn)==value for turn,value in old_selections.items()),'Original field auto-selection draws changed during source recovery')
    trace_files=list(target.glob('permanent-deaths-turn-*.private.json'))
    _require({p.name for p in trace_files}=={'permanent-deaths-turn-'+str(turn)+'.private.json'for turn in turns},
        'Original field confirmed-death trace has unsent or missing rounds')
    for directory in roots:
        for path in directory.glob('permanent-round-verified-turn-*.private.pb'):
            match=re.fullmatch(r'permanent-round-verified-turn-([1-9][0-9]*)\.private\.pb',path.name)
            _require(match is not None and int(match[1])in turns,'Original field has a proof for an unsent round')
    previous=None;exact_rounds=[];status_rounds=[]
    start_positions=[index for index,record in enumerate(records)if record['route']=='BattleStart']
    end_position=next(index for index,record in enumerate(records)if record['route']=='BattleEnd')
    for turn,start_position in zip(turns,start_positions):
        phase='turn-'+str(turn);trace=_read(target/('permanent-deaths-'+phase+'.private.json'))
        action=expected[turn];selection=selections[turn];snapshot=trace.get('snapshot');_snapshot(snapshot)
        _require(trace.get('schema')==1 and trace.get('phase')==phase
            and trace.get('request_sha256')==fingerprint(action['request'])
            and trace.get('response_sha256')==fingerprint(action['response'])
            and trace.get('snapshot_sha256')==death_fingerprint(snapshot)
            and trace.get('previous_sha256')==(death_fingerprint(previous)if previous is not None else None)
            and selection.get('request_sha256')==fingerprint(action['request'])
            and trace.get('selection_sha256')==death_fingerprint(selection),
            'Original field ECB chain is not bound to its exact request/seed/selection/snapshot')
        confirmed_deaths(trace.get('events'))
        _require(not any(event['turn']>turn for event in trace['events'])
            and(previous is None or trace['events'][:len(previous['events'])]==previous['events']),
            'Original field cumulative confirmed-death events changed')
        stop=start_positions[turn]if turn<len(turns)else end_position
        polls=[record['response']for record in records[start_position+1:stop]if record['route']=='BattleVerifyState']
        _require(all(state.state!=4 for state in polls),'Original field server explicitly rejected calculation with Error4')
        for state in polls:
            if state.state==3 and(state.blue_char_info or state.red_char_info):_verified(state,snapshot)
        verified=_proof_file(roots,'permanent-round-verified-'+phase+'.private.pb')
        if verified is not None:
            _require(any(state==verified for state in polls),'Original field round proof has no exact actual verifier response')
            (exact_rounds if _verified(verified,snapshot)else status_rounds).append(turn)
        previous=trace
    _snapshot(previous['snapshot'],terminal=True)
    _require(boundary.get('death_event_schema')==1 and boundary.get('death_events')==previous['events']
        and boundary.get('death_trace_sha256')==death_fingerprint(previous)and boundary.get('snapshot')==previous['snapshot']
        and boundary.get('request_sha256')==previous['request_sha256']and boundary.get('response_sha256')==previous['response_sha256'],
        'Original field terminal boundary changed its complete confirmed-death chain')
    finish=expected[-2]['request'];receipt=expected[-2]['response'];local_result=previous['snapshot']['result']
    _require(finish.pack_id==plan.pack_id and finish.battle_result==receipt.battle_result==(1 if local_result==1 else 2),
        'Original field local terminal and actual typed End result disagree')
    final=_proof_file(roots,'permanent-final-verified.private.pb')
    terminal_polls=[record['response']for record in records[start_positions[-1]+1:end_position]if record['route']=='BattleVerifyState']
    if final is None:_require(local_result!=1,'Original field victory is missing its actual terminal Success3')
    else:
        _require(terminal_polls and terminal_polls[-1]==final,'Original field final proof is not the last real verifier between final Start and End')
        _verified(final,previous['snapshot'])
    return dict(events=previous['events'],defeated_chars=confirmed_deaths(previous['events']),trace_sha256=death_fingerprint(previous),
        verification_policy=FIELD_POLICY,death_verification_policy=DEATH_POLICY,battle_result=receipt.battle_result,
        terminal_verified=final is not None,exact_round_verifications=exact_rounds,status_only_round_verifications=status_rounds,
        quest_completion_claimed=False)
