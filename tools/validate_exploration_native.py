"""Offline original-IL mode4 execution and immutable cross-directory replay.

No API client is imported and no game request is sent. BattleStart and HP
responses are synthetic identity fixtures, never server acceptance evidence.
The input must be an explicitly supplied local current-state field fixture.
"""
import argparse
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'backend'))
import protos_pb2 as pb
from battle_engine.permanent import (FieldPlan,NativeFieldDriver,
    selection_records,verified_death_events)


def synthetic_hp(snapshot):
    return pb.BattleVerifyStateResponse(state=3,team_type=1,**{
        side+'_char_info':[dict(unique_index=u['unique_index'],id=u['char'],
            inven_index=u['inventory'],grid_index=u['position'],hp=u['hp'])
            for u in snapshot['teams'][side]['units']]for side in('blue','red')})


def execute(data,plan,directory,*,original=None):
    driver=NativeFieldDriver(plan,data,directory)
    if original is not None:driver.boundary_directory=Path(original)
    requests=[];claims={}
    try:
        driver.preflight(plan)
        driver.begin(pb.BattleEnterResponse(battle_deck=plan.battle_deck),pb.SupporterBattleInfoResponse())
        for _ in range(200):
            if driver.terminal:break
            turn,request=driver.next_round();requests.append(request.SerializeToString(deterministic=True))
            # The fixture has no network endpoint. Mirror this exact original
            # request into a clearly synthetic response and use a frozen seed.
            response=pb.BattleStartResponse(battle_random_seed=-700-turn,
                blue_char_info=request.blue_char_info,red_char_info=request.red_char_info)
            if original is None:
                (Path(directory)/('combat-request-turn-'+str(turn)+'.private.pb')).write_bytes(request.SerializeToString())
                (Path(directory)/('combat-received-turn-'+str(turn)+'.private.pb')).write_bytes(response.SerializeToString())
            else:
                saved=Path(original)/('combat-request-turn-'+str(turn)+'.private.pb')
                if saved.read_bytes()!=request.SerializeToString():raise AssertionError('Original typed request changed')
                response=pb.BattleStartResponse.FromString((Path(original)/('combat-received-turn-'+str(turn)+'.private.pb')).read_bytes())
            driver.accept_round(response)
            if not driver.verify_round_state(synthetic_hp(driver.action['state'])):raise AssertionError('Synthetic HP projection differs')
            claims['turn-'+str(turn)]={}
        if not driver.terminal:raise AssertionError('Offline original worker did not terminate')
        boundary=json.loads((driver.boundary_directory/'native-boundary.private.json').read_text('utf8'))
        proof=verified_death_events(driver.boundary_directory,claims,boundary)
        draws=selection_records(driver.boundary_directory)
        return requests,dict(rounds=len(requests),computed_result=driver.settlement().battle_result,
            raw_death_events=len(proof['events']),counted_red_deaths=len(proof['defeated_chars']),
            local_draws=len(draws[max(draws)]['draws']),trace_sha256=proof['trace_sha256'])
    finally:driver.close()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input',required=True,type=Path)
    parser.add_argument('--output',required=True,type=Path)
    args=parser.parse_args();data=json.loads(args.input.read_text('utf8'))
    if data.get('runtime',{}).get('mode')!=4:raise ValueError('Only an explicit mode4 fixture is accepted')
    from battle_engine.native_pve import decode
    from game_catalog import NameCatalog
    from routine_design import PackDesign
    deck_type=type(PackDesign(NameCatalog().tables,1).rows('BattleDeckTable')[206])
    plan=FieldPlan(4,decode(data['cases'][0]['deck'],deck_type).id,1,1,206)
    # Field IDs describe this fixture's authored pack1/deck206 encounter.
    if plan.battle_deck!=206:raise ValueError('Use the authored pack1/deck206 validation fixture')
    args.output.mkdir(parents=True,exist_ok=False)
    first_dir=args.output/'original';replay_dir=args.output/'replay'
    first,one=execute(data,plan,first_dir)
    replay,two=execute(data,plan,replay_dir,original=first_dir)
    if first!=replay or one!=two:raise AssertionError('Cross-directory original replay differs')
    summary=dict(offline_only=True,game_requests=0,
        server_responses='synthetic identity fixtures, not server validation',
        first=one,replayed=two,all_original_requests_equal=True)
    (args.output/'summary.json').write_text(json.dumps(summary,indent=2),encoding='utf8')
    print(json.dumps(summary))


if __name__=='__main__':main()
