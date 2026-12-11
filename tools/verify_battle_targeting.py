"""Source differential validation, kept distinct from original-IL or battles."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))
from battle_engine.targeting import range_indices


def main():
    base = ROOT / 'local-validation/2026-11-15/battle-engine'
    rows = json.loads((base / 'targeting-source-vectors.json').read_text(encoding='utf-8-sig'))
    failures = []
    for row in rows:
        actual = range_indices(row['main'], row['kind'], row['count'])
        if actual != row['indices']:
            failures.append(dict(row, actual=actual))
    report = {'validation_kind': 'decompiled-source differential, not original IL',
              'source_token': '0x0600109D', 'cases': len(rows),
              'failure_count': len(failures), 'failures': failures,
              'executed_full_battles': 0, 'game_requests_sent': 0}
    (base / 'targeting-source-parity.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(report))
    return bool(failures)


if __name__ == '__main__':
    raise SystemExit(main())
