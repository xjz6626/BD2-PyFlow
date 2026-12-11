"""Compare Python numeric primitives to isolated original client IL."""
import json
import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))
from battle_engine.numeric import client_truncate

def main():
    base = ROOT / 'local-validation/2026-11-15/battle-engine'
    oracle = json.loads((base / 'math-oracle.json').read_text(encoding='utf-8-sig'))
    failures = []
    for case in oracle['cases']:
        try:
            actual = client_truncate(float(case['value']), case['digits'])
            if 'exception' in case or actual != float(case['result']):
                failures.append(dict(case, actual=actual))
        except Exception as exc:
            if 'exception' not in case:
                failures.append(dict(case, actual_exception=type(exc).__name__))
    report = dict(cases=len(oracle['cases']), failures=failures[:20], failure_count=len(failures),
                  oracle=oracle['oracle'], game_requests_sent=0)
    (base / 'math-parity.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(report))
    return bool(failures)

if __name__ == '__main__':
    raise SystemExit(main())
