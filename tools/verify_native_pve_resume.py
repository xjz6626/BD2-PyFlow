"""Offline original-IL interruption/resume verification, without game transport.

Uses an explicit runtime fixture's OWN account and design input. A synthetic
remote supplies artificial per-round seeds and holds the acknowledged boundary.
It does not claim independent server calculation or live account acceptance.
"""
from copy import deepcopy
import argparse
import base64
import hashlib
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace as NS
from google.protobuf import message_factory

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'backend'))
import protos_pb2 as pb
from battle_engine.native_pve import NativePveDriver,encoded
from battle_engine.pve_resume import saved_session,boundary_matches
from event_combat import CombatPlan,EventCombatFlow,EVENT_MODE
from game_workflows import WorkflowFailure


class OfflineRemote:
    def __init__(self,plan,directory,level):
        self.plan,self.level=plan,level
        self.client=NS(directory=directory,state_context=dict(account_hash='offline-only',data_version='offline-native-resume'))
        self.calls=[];self.driver=None;self.idle=True;self.frozen=None;self.starts=0
    def state(self):
        if self.idle:return pb.BattleVerifyStateResponse(state=3)
        snapshot=self.frozen or self.driver.action['state']
        state=pb.BattleVerifyStateResponse(state=3)
        for side in ('blue','red'):
            for row in snapshot['teams'][side]['units']:
                getattr(state,side+'_char_info').add(unique_index=row['unique_index'],id=row['char'],inven_index=row['inventory'],grid_index=row['position'],hp=row['hp'])
        return state
    def call(self,name,request=None,**params):
        self.calls.append(name)
        if name=='BattleVerifyState':return self.state()
        if name=='BattleEnter':
            assert self.idle;self.idle=False
            value=pb.BattleEnterResponse(battle_deck=self.plan.battle_deck,engine_type=pb.BATTLE_ENGINE_V2)
            if self.plan.monster_hunt_id:value.monster_hunt_user_info.CopyFrom(pb.MonsterHuntUserDBInfo(
                season=self.plan.season,monster_hunt_id=self.plan.monster_hunt_id,level=self.level))
            return value
        if name=='SupporterBattleInfo':return pb.SupporterBattleInfoResponse()
        if name=='BattleStart':
            self.starts+=1;self.frozen=None
            return pb.BattleStartResponse(battle_random_seed=13631 if self.starts%2 else -13631,
                blue_char_info=request.blue_char_info,red_char_info=request.red_char_info)
        if name=='MonsterHuntChangeTeam':self.frozen=None;return pb.MonsterHuntChangeTeamResponse()
        if name=='BattleEnd':return pb.BattleEndResponse(battle_result=request.battle_result)
        if name=='BattleExit':self.idle=True;return pb.BattleExitResponse()
        raise AssertionError('Unexpected offline protocol '+name)


def verify(source,output):
    raw=source.read_bytes();data=json.loads(raw)
    assert len(data['cases'])==1 and data.get('runtime',{}).get('pack')
    case=data['cases'][0]
    if case['mode']=='PackEventBattle':
        from game_catalog import NameCatalog
        tables=NameCatalog().tables
        def design(value):
            cls=message_factory.GetMessageClass(tables.pool.FindMessageTypeByName(value['type']))
            return cls.FromString(base64.b64decode(value['pb'],validate=True))
        deck=design(case['deck']);pack=design(data['runtime']['pack'])
        match=[r for r in tables.rows('PackEventBattleTable').values() if r.battleDeckId==deck.id]
        if len(match)!=1:raise ValueError('An exact offline event design row is required')
        row=match[0]
        plan=CombatPlan(EVENT_MODE,row.battleDeckId,pack.id,event_uid=900001+row.groupId,group_id=row.groupId,stage_id=row.id)
        stop_after=1
    else:
        from game_catalog import NameCatalog
        row=NameCatalog().tables.get('MonsterHuntTable',case['hunt_id'])
        plan=CombatPlan(data['runtime']['mode'],row.battleDeckId,row.packId,season=20,monster_hunt_id=row.id)
        stop_after=3
    output.mkdir(parents=True,exist_ok=True)
    original=Path(tempfile.mkdtemp(prefix='original-',dir=output))
    canonical=json.dumps(data,separators=(',',':')).encode('utf-8')
    (original/'combat-context.private.json').write_text(json.dumps(dict(plan=plan.__dict__,before=encoded(
        pb.PackEventBattleInfoResponse() if plan.mode==EVENT_MODE else pb.MonsterHuntUserDBInfo(season=20,monster_hunt_id=plan.monster_hunt_id,level=case['level'])),
        wallet=None,input_sha256=hashlib.sha256(canonical).hexdigest())),encoding='utf-8')
    remote=OfflineRemote(plan,original,case['level'])
    first=NativePveDriver(plan,data,original);remote.driver=first
    try:
        EventCombatFlow(remote,plan,first,stopped=lambda:remote.starts>=stop_after).run(lambda _:dict(verified=True))
        raise AssertionError('The offline case terminated before its requested interruption')
    except WorkflowFailure as exc:
        assert exc.reconciliation_required
    remote.frozen=deepcopy(first.action['state'])
    _,_,_,claims=saved_session(original,remote.client.state_context)
    assert boundary_matches(remote,original,claims)
    count_before=len(remote.calls)
    resumed=Path(tempfile.mkdtemp(prefix='resumed-',dir=output));remote.client.directory=resumed
    second=NativePveDriver(plan,data,resumed);second.boundary_directory=original;remote.driver=second
    result=EventCombatFlow(remote,plan,second,restore_directory=original,
        restore_guard=lambda:boundary_matches(remote,original,claims)).run(lambda _:dict(verified=True))
    new_calls=remote.calls[count_before:]
    assert 'BattleEnter' not in new_calls and 'SupporterBattleInfo' not in new_calls
    assert remote.calls.count('BattleEnter')==1 and remote.calls.count('BattleEnd')==1 and remote.calls.count('BattleExit')==1
    assert remote.calls.count('BattleStart')==len(result['rounds'])
    report=dict(kind='Original IL same-session offline replay; not live acceptance',mode=plan.mode,
        rounds=[r['turn'] for r in result['rounds']],interrupted_after=stop_after,
        enter_sends=remote.calls.count('BattleEnter'),start_sends=remote.calls.count('BattleStart'),
        team_sends=remote.calls.count('MonsterHuntChangeTeam'),end_sends=remote.calls.count('BattleEnd'),exit_sends=remote.calls.count('BattleExit'),
        same_request_hashes_confirmed=True,original=str(original.relative_to(ROOT)),resumed=str(resumed.relative_to(ROOT)),game_requests=0)
    (output/'resume-verification.private.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report,ensure_ascii=False),flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source',type=Path,required=True,help='Explicit current-design offline native input, never a saved result')
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args();verify(args.source,args.output)
