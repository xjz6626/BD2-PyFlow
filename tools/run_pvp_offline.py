"""Execute and freeze a pre-match-only PvP calculation; no network/outcome reads."""
import hashlib
import json
import sys
from dataclasses import asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))
import protos_pb2 as pb
from battle_engine.inputs import PvpInput
from battle_engine.tables import DesignTables
from battle_engine.runtime import PvpBattle


def fixture():
    base = ROOT / 'local-validation/2026-11-15/battle-engine'
    tables = DesignTables(ROOT / 'local-validation/2026-11-15/all-interfaces/design-db',
                          ROOT / 'local-validation/2026-11-15/all-interfaces/current-design-protocol.pb')
    names = ['PvpBattleMatching', 'PvpBattleDeckInfo', 'CharInfo', 'CostumeInfo', 'EquipInfo', 'CharAwakeInfo']
    snapshot = PvpInput.from_messages(tables, *[getattr(pb, n + 'Response').FromString(
        (base / (n + '.input.private.pb')).read_bytes()) for n in names])
    return base, tables, snapshot


def main():
    base, tables, snapshot = fixture()
    battle = PvpBattle(tables, snapshot)
    report = {'kind': 'independent Python full PvP calculation; parity NOT implied',
              'inputs': 'six frozen pre-match protobuf snapshots',
              'game_requests': 0, 'settlement_packets_read': 0, 'seed': snapshot.seed}
    try:
        report['outcome'] = asdict(battle.run())
    except Exception as exc:
        report['error'] = {'type': type(exc).__name__, 'message': str(exc)}
        raise
    finally:
        report['trace'] = battle.trace
        encoded = json.dumps(report, ensure_ascii=False, indent=2).encode('utf-8')
        destination = base / 'python-battle-independent.private.json'
        destination.write_bytes(encoded)
        print(json.dumps({'events': len(battle.trace), 'sha256': hashlib.sha256(encoded).hexdigest(),
                          'outcome': report.get('outcome'), 'error': report.get('error')}, ensure_ascii=False))


if __name__ == '__main__':
    main()
