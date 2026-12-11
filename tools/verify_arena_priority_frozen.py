"""Replay frozen PvP inputs, then compare with separately read server oracles.

No API client is constructed. Only the six pre-battle protobufs enter the
executor. BattleVerifyState is decoded after run() has returned and is used
solely for acceptance; old calculation reports and end requests are not read.
"""
import argparse
import hashlib
import json
import sys
from dataclasses import asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))

import protos_pb2 as pb
from battle_engine.inputs import PvpInput
from battle_engine.runtime import PvpBattle
from game_catalog import default_tables


def replay(source, tables):
    records = json.loads((source / 'ledger.private.json').read_text(encoding='utf-8-sig'))
    matches = [r for r in records if r['path'] == '/PvpBattleMatching' and r.get('decoded')]
    if not matches:
        return None  # Empty resumed child; no matching request was sent here.
    if len(matches) != 1:
        raise ValueError('Requires exactly one frozen match per child')
    match = matches[0]
    position = records.index(match)
    hashes = {}

    def decode(record, name):
        path = source / (record['prefix'] + '.response.private.pb')
        raw = path.read_bytes()
        hashes[str(path.relative_to(ROOT))] = hashlib.sha256(raw).hexdigest()
        return getattr(pb, name + 'Response').FromString(raw)

    own = []
    for name in ('PvpBattleDeckInfo', 'CharInfo', 'CostumeInfo', 'EquipInfo', 'CharAwakeInfo'):
        candidates = [r for r in records[:position] if r['path'] == '/' + name and r.get('decoded')]
        if not candidates:
            raise ValueError('Missing frozen pre-battle ' + name)
        own.append(decode(candidates[-1], name))
    inputs = PvpInput.from_messages(tables, decode(match, 'PvpBattleMatching'), *own)
    battle = PvpBattle(tables, inputs)
    outcome = battle.run()
    # Deliberate boundary: no verification-state bytes were read above.
    verification = None
    for record in records[position + 1:]:
        if record['path'] != '/BattleVerifyState' or not record.get('decoded'):
            continue
        candidate = decode(record, 'BattleVerifyState')
        if candidate.team_type in (1, 2) and candidate.blue_char_info and candidate.red_char_info:
            verification = candidate
            break
    if verification is None:
        raise ValueError('No terminal server oracle available for offline comparison')
    expected = {(team, c.inven_index, c.id): c.hp
                for team, units in (('blue', verification.blue_char_info), ('red', verification.red_char_info))
                for c in units}
    actual = {(team, u.identity, u.char_id): u.get_stat(2)
              for team, units in battle.teams.items() for u in units}
    differences = [dict(team=key[0], identity=key[1], character=key[2],
                        calculated=actual.get(key), server=expected.get(key))
                   for key in sorted(expected.keys() | actual.keys()) if actual.get(key) != expected.get(key)]
    server_winner = 'blue' if verification.team_type == 1 else 'red'
    return dict(index=int(source.name.rsplit('-', 1)[-1]), source=str(source.relative_to(ROOT)),
                seed=inputs.seed, outcome=asdict(outcome), server_winner=server_winner,
                passed=outcome.winner == server_winner and not differences,
                hp_values_compared=len(expected), hp_differences=differences,
                opening_skills=[e for e in battle.trace if e['kind'] == 'priority_skill'],
                source_sha256=hashes)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--live-root', type=Path, default=ROOT / 'local-validation/2026-11-17/webui/live')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    tables = default_tables()
    results = [result for ledger in sorted(args.live_root.glob('*/arena-match-*/ledger.private.json'))
               if (result := replay(ledger.parent, tables)) is not None]
    indices = [r['index'] for r in results]
    if len(set(indices)) != len(indices):
        raise ValueError('Duplicate actual match indices; select a single frozen batch')
    summary = dict(matches=len(results), passed=sum(r['passed'] for r in results),
                   hp_values_compared=sum(r['hp_values_compared'] for r in results),
                   winner_differences=sum(r['outcome']['winner'] != r['server_winner'] for r in results),
                   hp_difference_matches=[r['index'] for r in results if r['hp_differences']],
                   with_priority=sum(bool(r['opening_skills']) for r in results),
                   game_requests=0, settlement_inputs=0,
                   oracle_read_after_calculation=True)
    report = dict(kind=__doc__.splitlines()[0], summary=summary, results=results)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(summary, ensure_ascii=False))
    if not results or summary['passed'] != summary['matches']:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
