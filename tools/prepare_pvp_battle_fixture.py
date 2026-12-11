"""Build an offline PvP input snapshot from actual pre-match client responses.

No settlement/winner packet is read or copied into simulation input.
"""
import json
import sys
from pathlib import Path
from google.protobuf.json_format import ParseDict
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))
import protos_pb2 as pb
from captured_api import _json_value
from battle_engine.inputs import PvpInput
from battle_engine.tables import DesignTables

def main():
    base = ROOT / 'local-validation/2026-11-15/battle-engine'
    source = ROOT / 'local-validation/2026-11-15/authorized-live/client-audit/capture-audit.json'
    audit = json.loads(source.read_text(encoding='utf-8'))
    entries = [dict(row, parent_id=parent['id']) for parent in audit['sessions'] for row in parent.get('children', [parent])]
    match = next(row for row in entries if row['path'] == '/PvpBattleMatching')
    saved = {}
    def message(name):
        row = max((row for row in entries if row['path'] == '/' + name and row['parent_id'] <= match['parent_id']), key=lambda row: row['parent_id'])
        value = json.loads((ROOT / row['response']['artifact']).read_text(encoding='utf-8'))
        cls = getattr(pb, name + 'Response')
        obj = ParseDict(_json_value(value, cls.DESCRIPTOR), cls())
        (base / (name + '.input.private.pb')).write_bytes(obj.SerializeToString())
        saved[name] = row['parent_id']
        return obj
    tables = DesignTables(ROOT / 'local-validation/2026-11-15/all-interfaces/design-db',
                          ROOT / 'local-validation/2026-11-15/all-interfaces/current-design-protocol.pb')
    snapshot = PvpInput.from_messages(tables, message('PvpBattleMatching'), message('PvpBattleDeckInfo'),
                                     message('CharInfo'), message('CostumeInfo'), message('EquipInfo'), message('CharAwakeInfo'))
    report = {'source_sessions': saved, 'seed': snapshot.seed,
              'blue_actors': len(snapshot.blue.actors), 'red_actors': len(snapshot.red.actors),
              'input_references_validated': True, 'settlement_packets_read': 0, 'game_requests_sent': 0}
    (base / 'pvp-input-validation.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(report))

if __name__ == '__main__':
    main()
