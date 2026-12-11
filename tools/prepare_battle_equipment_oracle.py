"""Build account-free original-table option cases at actual level/rank edges."""
import base64
import json
import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))
from battle_engine.tables import DesignTables
tables = DesignTables(ROOT / 'local-validation/2026-11-15/all-interfaces/design-db',
                      ROOT / 'local-validation/2026-11-15/all-interfaces/current-design-protocol.pb')
rows = []
for key, option in tables.rows('EquipmentOptionTable').items():
    ranks = [option.rankValue1, option.rankValue2, option.rankValue3]
    for level in sorted({0, max(0, len(option.levelValue) - 1)}):
        for pattern in [(0, 0, 0), (1, 2, 3), (4, 4, 4)]:
            selected = [min(rank, len(values)) if values else 0 for rank, values in zip(pattern, ranks)]
            rows.append(dict(group_id=key[0], id=key[1], level=level, ranks=selected,
                             table_pb=base64.b64encode(option.SerializeToString()).decode()))
path = ROOT / 'local-validation/2026-11-15/battle-engine/equipment-input.json'
path.write_text(json.dumps(rows), encoding='utf-8')
print(json.dumps({'cases': len(rows), 'account_data_included': False}))
