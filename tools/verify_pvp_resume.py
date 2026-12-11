"""Offline audit/recomputation of a completed resumed match. No network calls."""
import argparse
from collections import defaultdict
import hashlib
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'backend'))
import protos_pb2 as pb
from battle_engine.provider import PythonPvpResultProvider
from game_catalog import NameCatalog


def audit(source,destination):
    source=Path(source);destination=Path(destination)
    original=json.loads((source/'ledger.private.json').read_text(encoding='utf-8'))
    resumed=json.loads((destination/'ledger.private.json').read_text(encoding='utf-8'))
    def read(directory,rows,name,first=False):
        selected=[r for r in rows if r['path']=='/'+name and r.get('decoded')]
        if not selected:raise ValueError('Missing confirmed '+name)
        row=selected[0] if first else selected[-1]
        return getattr(pb,name+'Response').FromString((directory/(row['prefix']+'.response.private.pb')).read_bytes())
    matching=next(i for i,r in enumerate(original) if r['path']=='/PvpBattleMatching')
    matched=read(source,original,'PvpBattleMatching')
    state=read(source,original[matching+1:],'BattleVerifyState')
    inputs=[read(source,original[:matching],name) for name in
        ('PvpBattleDeckInfo','CharInfo','CostumeInfo','EquipInfo','CharAwakeInfo')]
    provider=PythonPvpResultProvider(NameCatalog().tables,*inputs)
    finish=provider(matched,state)
    recomputed=json.dumps(provider.report(),ensure_ascii=False,indent=2).encode('utf-8')
    frozen=(destination/'calculation.private.json').read_bytes()
    # Compute only from pre-match data above, then inspect the accepted result.
    end=read(destination,resumed,'PvpBattleEnd')
    end_row=next(r for r in resumed if r['path']=='/PvpBattleEnd')
    request=pb.PvpBattleEndRequest.FromString((destination/(end_row['prefix']+'.request.private.pb')).read_bytes())
    before=read(source,original[:matching],'PvpBattleUserInfo')
    after=read(destination,resumed,'PvpBattleUserInfo')
    pre_resume=read(destination,resumed,'BattleVerifyState',first=True)
    final=read(destination,resumed,'BattleVerifyState')
    characters={c.inven_index:c.id for c in inputs[1].char_info}
    costumes={c.inven_index:c.id for c in inputs[2].costume_info}
    current={characters[c.char_inven_index]:costumes[c.costume_inven_index]
        for c in inputs[0].attack_deck_info if c.position>=0}
    attacks=defaultdict(int);received=defaultdict(int)
    for event in provider.battle.trace:
        if event['kind']=='action' and event['team']=='blue' and event['costume']:
            current[event['char']]=event['costume']
        if event['kind'] in ('damage', 'reactive_damage'):
            if event['actor_team']=='blue' and event['team']=='red':attacks[event['costume']]+=event['damage']
            if event['actor_team']=='red' and event['team']=='blue':received[current[event['target']]]+=event['damage']
    nz=lambda d:{str(k):v for k,v in sorted(d.items()) if v}
    server_attacks=nz({r.id:r.value for r in end.battle_statistics_info.attack_damage_info})
    server_received=nz({r.id:r.value for r in end.battle_statistics_info.received_damage_info})
    checks=dict(one_matching=sum(r['path']=='/PvpBattleMatching' for r in original)==1,
        no_original_end=not any(r['path'] in ('/PvpBattleEnd','/BattleExit') for r in original),
        no_resume_matching=not any(r['path']=='/PvpBattleMatching' for r in resumed),
        one_end=sum(r['path']=='/PvpBattleEnd' for r in resumed)==1,
        one_exit=sum(r['path']=='/BattleExit' for r in resumed)==1,
        all_resume_requests_succeeded=all(r.get('decoded') and r.get('transport',{}).get('error_type')==0 for r in resumed),
        byte_identical_recomputation=frozen==recomputed,
        state_unchanged_before_settlement=state.SerializeToString(deterministic=True)==pre_resume.SerializeToString(deterministic=True),
        computed_request_winner=request.battle_result==finish['battle_result'],
        accepted_winner=end.battle_result==request.battle_result,
        computed_survivors=set(request.end_inven_index)==set(finish['end_inven_index']),
        attack_statistics=nz(attacks)==server_attacks,
        received_statistics=nz(received)==server_received,
        final_idle=final.state==3 and not final.blue_char_info and not final.red_char_info,
        vp_delta=after.base_info.vp-before.base_info.vp==end.change_vp,
        wins_delta=after.base_info.win_count-before.base_info.win_count==(1 if end.battle_result==1 else 0))
    report=dict(kind='completed resumed match: offline deterministic recomputation and settlement audit',
        passed=all(checks.values()),checks=checks,seed=matched.battle_random_seed,
        calculation_sha256=hashlib.sha256(frozen).hexdigest(),calculated_action_turns=provider.outcome.final_turn,
        event_count=len(provider.battle.trace),blue_survivors=len(finish['end_inven_index']),
        python_attack_damage=nz(attacks),server_attack_damage=server_attacks,
        python_received_damage=nz(received),server_received_damage=server_received,
        vp_before=before.base_info.vp,vp_after=after.base_info.vp,change_vp=end.change_vp,
        wins_before=before.base_info.win_count,wins_after=after.base_info.win_count,
        game_requests_sent_by_this_verifier=0,
        not_proven=['per-event client trace parity','client final HP parity','all PvP mechanisms'])
    (destination/'final-code-verification.private.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    return report


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source',type=Path);parser.add_argument('destination',type=Path)
    args=parser.parse_args();report=audit(args.source,args.destination)
    print(json.dumps(report,ensure_ascii=False,indent=2))
    if not report['passed']:raise SystemExit(1)
