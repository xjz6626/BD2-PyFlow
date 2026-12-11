"""Exercise the production native PvE driver OFFLINE with explicit own records.

No API client is imported and no game transport exists in this verifier. Seeds
below are artificial test inputs, not reused server seeds. The source may only
supply pre-battle own inventory/loadout; its cases/results are discarded.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import sys
import tempfile

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'backend'))
import protos_pb2 as pb
from battle_engine.native_pve import NativePveDriver,decode,encoded,runtime_input,selected_queues,state_matches_snapshot
from event_combat import CombatPlan,EVENT_MODE,HUNT_MODE,PRACTICE_MODE
from game_catalog import NameCatalog


def verify(source,output):
    source=json.loads(source.read_text(encoding='utf-8-sig'))
    tables=NameCatalog().tables
    messages={name:decode(source['party']['raw_messages'][name],getattr(pb,name+'Response'))
              for name in ('CharInfo','CostumeInfo','EquipInfo','CharAwakeInfo')}
    if source.get('runtime',{}).get('teams'):
        original=[decode(t,pb.MonsterHuntDeckDBInfo) for t in source['runtime']['teams']]
        actors=[entry for team in original for entry in team.deck_info if entry.position>=0]
    else:
        actors=[decode(a['deck'],pb.DeckDBInfo) for a in source['party']['actors']]
    if len(actors)<5:raise ValueError('The offline matrix requires five distinct supplied own characters')
    def teams(sizes):
        result=[];offset=0
        for number,size in enumerate(sizes,1):
            team=pb.MonsterHuntDeckDBInfo(team=number)
            for i,entry in enumerate(actors[offset:offset+size]):
                team.deck_info.add(char_inven_index=entry.char_inven_index,position=entry.position,sequence=i+1)
            result.append(team);offset+=size
        return tuple(result)
    chars={r.inven_index:r for r in messages['CharInfo'].char_info}
    outfits=list(messages['CostumeInfo'].costume_info)
    output.mkdir(parents=True,exist_ok=True)
    specifications=[('normal-11',1,11,0,False,(5,)),('challenge-1',2,1,0,False,(5,)),
        ('challenge-15',2,15,0,False,(1,)),('hunt-77-level-5',0,0,5,False,(1,2,2)),
        ('hunt-practice-queues',0,0,5,True,(1,2,2)),('normal-story-down',1,11,0,False,(5,))]
    def run(spec):
        name,group,stage,level,practice,sizes=spec
        selected=teams(sizes);schedule=None;queues=()
        if group:
            row=tables.get('PackEventBattleTable',(group,stage));pack=10001
            plan=CombatPlan(EVENT_MODE,row.battleDeckId,pack,event_uid=900001+group,group_id=group,stage_id=stage)
        else:
            row=tables.get('MonsterHuntTable',77);pack=row.packId
            plan=CombatPlan(PRACTICE_MODE if practice else HUNT_MODE,row.battleDeckId,pack,season=20,monster_hunt_id=77)
            schedule=pb.MonsterHuntScheduleInfo(monster_hunt_id=77)
            if practice:
                settings=pb.MonsterHuntDeckInfoResponse()
                for team in selected:
                    for entry in team.deck_info:
                        char=chars[entry.char_inven_index];unique=tables.get('CharTable',char.id).uniqueCharId
                        candidates=[o for o in outfits if tables.get('CostumeTable',o.id).useUniqueCharId==unique]
                        costume=next((o for o in candidates if o.inven_index!=char.use_costume),candidates[0])
                        q=settings.deck_costume_setting_info.add(char_inven_index=char.inven_index,battle_mode=plan.mode,monster_id=row.monsterId)
                        q.costume_seq.add(costume_inven_index=costume.inven_index,burst_level=5)
                        q.costume_seq.add(costume_inven_index=-1);q.costume_seq.add(costume_inven_index=0)
                first=settings.deck_costume_setting_info[0].costume_seq[0].costume_inven_index
                schedule.burst_ban_id.append(next(o.id for o in outfits if o.inven_index==first))
                queues=selected_queues(tables,plan,settings,messages['CharInfo'],messages['CostumeInfo'],schedule)
        deck=tables.pack_row('BattleDeckTable',row.battleDeckId,pack_id='common')
        data=runtime_input(tables,plan,deck,messages,selected,queues,level=level,schedule=schedule)
        if name=='normal-story-down':
            injured=pb.CharInfoResponse();injured.CopyFrom(messages['CharInfo'])
            next(r for r in injured.char_info if r.inven_index==selected[0].deck_info[0].char_inven_index).hp=0
            data['party']['raw_messages']['CharInfo']=encoded(injured)
        directory=Path(tempfile.mkdtemp(prefix=name+'-',dir=output))
        driver=NativePveDriver(plan,data,directory)
        rounds=[];changes=[];seeds=[13631,-13631,2147483647,-2147483648]
        try:
            proof=driver.preflight(plan)
            entered=pb.BattleEnterResponse(battle_deck=plan.battle_deck,engine_type=pb.BATTLE_ENGINE_V2)
            if not group:entered.monster_hunt_user_info.CopyFrom(pb.MonsterHuntUserDBInfo(season=20,monster_hunt_id=77,level=level))
            driver.begin(entered,pb.SupporterBattleInfoResponse())
            while not driver.terminal:
                change=driver.next_team_change()
                if change is not None:
                    assert change.battle_mode==plan.mode and not change.is_change_manual
                    changes.append(change.monster_hunt_deck_info.team)
                    driver.accept_team_change(pb.MonsterHuntChangeTeamResponse())
                turn,request=driver.next_round()
                assert request.battle_index==plan.battle_deck and not request.seq
                # The original B1F -> AAF ready stage populates every skill
                # option before the packet builder copies both burst maps.
                for unit in request.blue_char_info:
                    if tables.get('CharTable',unit.id).type == 0 and unit.hp > 0:
                        assert unit.costume_id in unit.use_costume_burst_level_dic, (name,turn,unit.id,'used burst missing')
                        assert unit.costume_id in unit.reserve_use_costume_burst_level_dic, (name,turn,unit.id,'reserved burst missing')
                if name=='normal-story-down' and not rounds:
                    assert next(r for r in request.blue_char_info if r.inven_index==selected[0].deck_info[0].char_inven_index).hp>0
                started=pb.BattleStartResponse(battle_random_seed=seeds[len(rounds)%len(seeds)],
                    blue_char_info=request.blue_char_info,red_char_info=request.red_char_info)
                driver.accept_round(started);rounds.append(turn)
                state=pb.BattleVerifyStateResponse(state=3)
                for side in ('blue','red'):
                    for u in driver.action['state']['teams'][side]['units']:
                        getattr(state,side+'_char_info').add(unique_index=u['unique_index'],id=u['char'],inven_index=u['inventory'],grid_index=u['position'],hp=u['hp'])
                assert state_matches_snapshot(state,driver.action['state'])
                if len(rounds)>200:raise AssertionError('Native driver did not reach terminal')
            finish=driver.settlement()
            assert finish.pack_id==pack and finish.battle_result in (1,2)
            if not group:assert changes==[2,3],changes
            result=dict(case=name,mode=plan.mode,deck=plan.battle_deck,rounds=rounds,team_changes=changes,
                result=finish.battle_result,challenge_indices=list(finish.achieve_index),
                monster_hp=str(finish.monster_hunt_hp),queues=len(queues),preflight=proof,
                synthetic_signed_seeds=True,game_requests=0,evidence=str(directory.relative_to(ROOT)))
            (directory/'verification.private.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
            print(json.dumps(result,ensure_ascii=False),flush=True)
            return result
        finally:driver.close()
    with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(run,specifications))
    report=dict(kind='Production-driver offline matrix; not live game acceptance',game_requests=0,cases=results)
    (output/'matrix.private.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    return report


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source',type=Path,required=True,help='Explicit offline own-loadout input; never interpreted as live account state')
    parser.add_argument('--output',type=Path,default=ROOT/'local-validation/2026-11-17/event-combat/session-matrix')
    args=parser.parse_args();verify(args.source,args.output)
