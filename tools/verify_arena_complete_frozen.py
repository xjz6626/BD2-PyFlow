"""Recompute completed matches into new evidence, without game API access.

Historical calculations are read only AFTER both independent computations.
Trace differences remain visible; the original completed-match evidence is
never overwritten. A frozen regression is not complete-client parity proof.
"""
from collections import Counter
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'backend'), str(ROOT / 'tools')]
import protos_pb2 as pb
from battle_engine.provider import PythonPvpResultProvider
from game_catalog import default_tables
from verify_arena_engine_regression import CASES

OUTPUT = ROOT / 'local-validation/2026-11-16/arena-complete/frozen'
ALL_CASES = (*CASES, (
    'local-validation/2026-11-16/webui/live/20261116-155856-327977-e9289e9dcdae8da7',
    'local-validation/2026-11-16/webui/live/20261116-160834-846688-4e69f26bdee2400e'))


def recompute(tables, source):
    ledger = json.loads((source / 'ledger.private.json').read_text(encoding='utf-8'))
    matches = [i for i, row in enumerate(ledger)
               if row['path'] == '/PvpBattleMatching' and row.get('decoded')]
    if len(matches) != 1:
        raise ValueError('Expected exactly one successful frozen matching')
    index = matches[0]

    def read(name, rows):
        row = [r for r in rows if r['path'] == '/' + name and r.get('decoded')][-1]
        return getattr(pb, name + 'Response').FromString(
            (source / (row['prefix'] + '.response.private.pb')).read_bytes())

    messages = [read(name, ledger[:index]) for name in
                ('PvpBattleDeckInfo', 'CharInfo', 'CostumeInfo', 'EquipInfo', 'CharAwakeInfo')]
    matched = read('PvpBattleMatching', [ledger[index]])
    #The adapter validates only this message's type. Supply that contract
    #locally; no historical post-match state is read into recomputation.
    state = pb.BattleVerifyStateResponse()
    reports = []
    for _ in range(2):
        provider = PythonPvpResultProvider(tables, *messages)
        provider.validate_own_team()
        provider(matched, state)
        # Normalize tuples to their persisted JSON arrays before comparison.
        reports.append(json.loads(json.dumps(provider.report())))
    return matched.battle_random_seed, reports


def main():
    OUTPUT.mkdir(parents=True, exist_ok=True)
    results = []
    tables = default_tables()
    for source_name, completed_name in ALL_CASES:
        seed, (actual, repeat) = recompute(tables, ROOT / source_name)
        raw = json.dumps(actual, ensure_ascii=False, indent=2).encode('utf-8')
        (OUTPUT / f'seed{seed}-recomputed.private.json').write_bytes(raw)
        # No historical outcome/death/settlement data is passed to recompute.
        old_raw = (ROOT / completed_name / 'calculation.private.json').read_bytes()
        old = json.loads(old_raw)
        trace_diff = Counter()
        for previous, current in zip(old['trace'], actual['trace']):
            if previous != current:
                trace_diff[f"{previous['kind']} -> {current['kind']}"] += 1
        old_damage = [e for e in old['trace'] if e['kind'] in ('damage', 'reactive_damage')]
        new_damage = [e for e in actual['trace'] if e['kind'] in ('damage', 'reactive_damage')]
        checks = dict(deterministic_repeat=actual == repeat,
            outcome_identical=actual['outcome'] == old['outcome'],
            finish_identical=actual['finish'] == old['finish'],
            damage_events_identical=new_damage == old_damage)
        results.append(dict(seed=seed, checks=checks,
            trace_identical=actual['trace'] == old['trace'],
            original_events=len(old['trace']), current_events=len(actual['trace']),
            current_event_kinds=dict(Counter(e['kind'] for e in actual['trace'])),
            positional_trace_differences=dict(trace_diff),
            calculation_sha256=hashlib.sha256(raw).hexdigest(),
            original_sha256=hashlib.sha256(old_raw).hexdigest()))
    report = dict(kind=__doc__.splitlines()[0], cases=results,
                  passed=all(all(case['checks'].values()) for case in results),
                  game_requests=0, original_evidence_overwritten=False,
                  full_client_parity=False)
    (OUTPUT / 'regression.private.json').write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return not report['passed']


if __name__ == '__main__':
    raise SystemExit(main())
