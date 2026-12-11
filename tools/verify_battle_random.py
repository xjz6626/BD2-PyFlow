"""Compare Python calculations to original client IL, without networking."""
import json
import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))
from battle_engine import BattleRandom

def main():
    base = ROOT / 'local-validation/2026-11-15/battle-engine'
    oracle = json.loads((base / 'random-oracle.json').read_text(encoding='utf-8-sig'))
    failures, count = [], 0
    for case in oracle['cases']:
        rng = BattleRandom(int(case['seed']))
        for index, expected in enumerate(case['values']):
            if case['kind'] == 'raw':
                actual = rng.next_u64()
            else:
                method = rng.next_int if case['kind'] == 'int32' else rng.next_long
                actual = method(int(case['lower']), int(case['upper']))
            count += 1
            if actual != int(expected):
                failures.append(dict(kind=case['kind'], seed=case['seed'], index=index, actual=actual, expected=expected))
                break
    report = dict(oracle=oracle['oracle'], assembly_sha256=oracle['assembly_sha256'],
                  cases=len(oracle['cases']), comparisons=count, failures=failures,
                  game_requests_sent=0)
    (base / 'random-parity.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(report))
    return bool(failures)

if __name__ == '__main__':
    raise SystemExit(main())
