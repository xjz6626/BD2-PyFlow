"""Differential validation of actual equipment option level/rank combinations."""
import json
import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))
import protos_pb2 as pb
from battle_engine.tables import DesignTables
from battle_engine.modifiers import option_value

def main():
    base = ROOT / 'local-validation/2026-11-15/battle-engine'
    oracle = json.loads((base / 'equipment-oracle.json').read_text(encoding='utf-8-sig'))
    tables = DesignTables(ROOT / 'local-validation/2026-11-15/all-interfaces/design-db',
                          ROOT / 'local-validation/2026-11-15/all-interfaces/current-design-protocol.pb')
    failures = []
    for case in oracle['cases']:
        option = pb.EquipOptionInfo(group_id=case['group_id'], id=case['id'])
        actual = option_value(tables, option, case['level'], case['ranks'])
        if actual != float(case['result']):
            failures.append(dict(case, actual=actual))
    report = dict(cases=len(oracle['cases']), failures=failures[:20], failure_count=len(failures),
                  game_requests_sent=0, oracle=oracle['oracle'])
    (base / 'equipment-parity.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(report))
    return bool(failures)

if __name__ == '__main__':
    raise SystemExit(main())
