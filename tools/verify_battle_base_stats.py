"""Differential validation of all installed character min/max base profiles."""
import json
import sys
from dataclasses import astuple
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))
from battle_engine.tables import DesignTables
from battle_engine.stats import base_stats

def main():
    base = ROOT / 'local-validation/2026-11-15/battle-engine'
    oracle = json.loads((base / 'base-stat-oracle.json').read_text(encoding='utf-8-sig'))
    tables = DesignTables(ROOT / 'local-validation/2026-11-15/all-interfaces/design-db',
                          ROOT / 'local-validation/2026-11-15/all-interfaces/current-design-protocol.pb')
    failures, count = [], 0
    for case in oracle['cases']:
        actual = astuple(base_stats(tables, case['character_id'], case['level']))
        for stat, (value, expected) in enumerate(zip(actual, case['results'])):
            count += 1
            if value != float(expected):
                failures.append(dict(character_id=case['character_id'], level=case['level'], stat=stat + 1,
                                     actual=value, expected=expected))
    report = dict(profiles=len(oracle['cases']), comparisons=count, failures=failures[:20],
                  failure_count=len(failures), game_requests_sent=0, oracle=oracle['oracle'])
    (base / 'base-stat-parity.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(report))
    return bool(failures)

if __name__ == '__main__':
    raise SystemExit(main())
