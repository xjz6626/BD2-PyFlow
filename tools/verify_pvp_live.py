"""Audit a completed calculated live match; NEVER sends requests."""
import argparse
import hashlib
import json
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/'backend'),str(ROOT/'tools')]
import protos_pb2 as pb
from pvp_live_session import read_response


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory',type=Path)
    d = parser.parse_args().directory
    rows=json.loads((d/'ledger.private.json').read_text(encoding='utf-8'))
    raw=(d/'calculation.private.json').read_bytes()
    calc=json.loads(raw)
    end=read_response(d,rows,'PvpBattleEnd')
    end_row=next(r for r in rows if r['path']=='/PvpBattleEnd')
    request=pb.PvpBattleEndRequest.FromString((d/(end_row['prefix']+'.request.private.pb')).read_bytes())
    before=read_response(d,rows,'PvpBattleUserInfo',first=True)
    after=read_response(d,rows,'PvpBattleUserInfo')
    final=read_response(d,rows,'BattleVerifyState')
    own_deck=read_response(d,rows,'PvpBattleDeckInfo')
    chars={v.inven_index:v.id for v in read_response(d,rows,'CharInfo').char_info}
    costumes={v.inven_index:v.id for v in read_response(d,rows,'CostumeInfo').costume_info}
    current={chars[v.char_inven_index]:costumes[v.costume_inven_index]
             for v in own_deck.attack_deck_info if v.position>=0}
    attacks,received=defaultdict(int),defaultdict(int)
    for e in calc['trace']:
        if e['kind']=='action' and e['team']=='blue' and e['costume']:
            current[e['char']]=e['costume']
        if e['kind']=='damage':
            if e['actor_team']=='blue' and e['team']=='red':attacks[e['costume']]+=e['damage']
            if e['actor_team']=='red' and e['team']=='blue':received[current[e['target']]]+=e['damage']
    def nz(mapping):return {str(k):v for k,v in sorted(mapping.items()) if v}
    server_attack=nz({v.id:v.value for v in end.battle_statistics_info.attack_damage_info})
    server_received=nz({v.id:v.value for v in end.battle_statistics_info.received_damage_info})
    checks={
        'all_journaled_calls_business_zero':all(r.get('transport',{}).get('error_type')==0 and r.get('decoded') for r in rows),
        'one_matching':sum(r['path']=='/PvpBattleMatching' for r in rows)==1,
        'one_end':sum(r['path']=='/PvpBattleEnd' for r in rows)==1,
        'computed_request_winner':request.battle_result==calc['finish']['battle_result'],
        'server_response_winner':end.battle_result==request.battle_result,
        'computed_request_survivors':set(request.end_inven_index)==set(calc['finish']['end_inven_index']),
        'attack_damage_statistics':nz(attacks)==server_attack,
        'received_damage_statistics':nz(received)==server_received,
        'exit_acknowledged':any(r['path']=='/BattleExit' and r.get('decoded') for r in rows),
        'post_exit_empty':final.state==3 and not final.blue_char_info and not final.red_char_info,
        'vp_delta':after.base_info.vp-before.base_info.vp==end.change_vp,
        'win_count_delta':after.base_info.win_count-before.base_info.win_count==1,
    }
    report={'kind':'current live full match: independent Python computation, accepted end, exit and post-state verification',
        'passed':all(checks.values()),'checks':checks,'calculation_sha256':hashlib.sha256(raw).hexdigest(),
        'seed':read_response(d,rows,'PvpBattleMatching').battle_random_seed,
        'calculated_action_turns':calc['outcome']['final_turn'],'event_count':len(calc['trace']),
        'blue_survivors':len(request.end_inven_index),'python_attack_damage':nz(attacks),'server_attack_damage':server_attack,
        'python_received_damage':nz(received),'server_received_damage':server_received,
        'vp_before':before.base_info.vp,'vp_after':after.base_info.vp,'change_vp':end.change_vp,
        'wins_before':before.base_info.win_count,'wins_after':after.base_info.win_count,
        'ticket_boost':1,'journaled_authenticated_calls':len(rows),
        'not_proven':['per-event client trace parity','client final HP parity','all ordinary PvP mechanisms'],
        'game_requests_sent_by_this_verifier':0}
    (d/'live-verification.private.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps(report,indent=2))
    if not report['passed']:raise SystemExit(1)


if __name__=='__main__':main()
