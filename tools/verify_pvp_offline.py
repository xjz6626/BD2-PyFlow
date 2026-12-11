"""Compare an ALREADY FROZEN independent calculation with client settlement.

This verifier is deliberately separate from runtime/provider. Captured end
packets are read only here and cannot influence the calculator's inputs.
"""
import hashlib
import json
from collections import defaultdict
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'backend'), str(ROOT / 'tools')]
import protos_pb2 as pb
from captured_api import _json_value
from google.protobuf.json_format import ParseDict
from run_pvp_offline import fixture


def compare_calculation(calculated, request, response, snapshot):
    current_costumes = {a.character.id: a.costume.id for a in snapshot.blue.actors}
    own_ids = set(current_costumes)
    attacks, received = defaultdict(int), defaultdict(int)
    for event in calculated['trace']:
        if event['kind'] == 'action' and event['char'] in own_ids and event['costume']:
            current_costumes[event['char']] = event['costume']
        if event['kind'] in ('damage', 'reactive_damage'):
            if event['actor'] in own_ids and event['team'] == 'red':
                attacks[event.get('costume', current_costumes[event['actor']])] += event['damage']
            if event['team'] == 'blue':
                received[current_costumes[event['target']]] += event['damage']
    def nonzero(items):
        return dict(sorted((str(k), v) for k, v in items.items() if v))
    attack_expected = {v.id: v.value for v in response.battle_statistics_info.attack_damage_info}
    received_expected = {v.id: v.value for v in response.battle_statistics_info.received_damage_info}
    dead = set(calculated['outcome']['blue_dead'])
    survivors = [a.character.inven_index for a in snapshot.blue.actors if a.character.id not in dead]
    winner = 1 if calculated['outcome']['winner'] == 'blue' else 2
    comparisons = {
        'request_winner': winner == request.battle_result,
        'response_winner': winner == response.battle_result,
        'blue_survivor_inventory_set': set(survivors) == set(request.end_inven_index),
        'attack_damage_by_costume': nonzero(attacks) == nonzero(attack_expected),
        'received_damage_by_costume': nonzero(received) == nonzero(received_expected),
    }
    return {'passed': all(comparisons.values()), 'comparisons': comparisons,
            'python_attack_damage': nonzero(attacks), 'client_attack_damage': nonzero(attack_expected),
            'python_received_damage': nonzero(received), 'client_received_damage': nonzero(received_expected),
            'blue_survivor_count': len(survivors)}


def main():
    base, _, snapshot = fixture()
    audit = ROOT / 'local-validation/2026-11-15/authorized-live/client-audit'
    def message(name, cls):
        data = json.loads((audit / name).read_text(encoding='utf-8'))
        return ParseDict(_json_value(data, cls.DESCRIPTOR), cls())
    request = message('464-request.decoded.private.json', pb.PvpBattleEndRequest)
    response = message('464-response.decoded.private.json', pb.PvpBattleEndResponse)
    reports = []
    for filename in ('python-battle-before-client-comparison.private.json', 'python-battle-independent.private.json'):
        raw = (base / filename).read_bytes()
        reports.append({'calculation_file': filename, 'sha256': hashlib.sha256(raw).hexdigest(),
                        **compare_calculation(json.loads(raw), request, response, snapshot)})
    report = {'kind': 'full frozen real-match final-result/statistics differential',
              'seed': snapshot.seed, 'client_settlement_session': 464, 'calculations': reports,
              'event_by_event_parity': False, 'turn_count_parity': False,
              'limitation': 'Client end packets have no per-event trace or turn count. This turn-one sample does not exercise all configured effects or multi-turn lifecycle.',
              'game_requests': 0}
    (base / 'full-battle-parity.private.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if not all(r['passed'] for r in reports):
        raise SystemExit(1)


if __name__ == '__main__':
    main()
