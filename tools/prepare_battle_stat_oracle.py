"""Prepare account-free base-attribute inputs from the installed design tables."""
import base64
import json
import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))
from battle_engine.tables import DesignTables
tables = DesignTables(ROOT / 'local-validation/2026-11-15/all-interfaces/design-db',
                      ROOT / 'local-validation/2026-11-15/all-interfaces/current-design-protocol.pb')
cases = []
# Include each table character's legal min/max levels, not invented stat inputs.
for character in tables.rows('CharTable').values():
    growth = tables.get('CharGrowthTable', character.charGrowthId)
    for level in sorted({1, growth.maxLevel}):
        level_row = tables.get('CharLevelTable', (growth.charLevelGroupId, level))
        cases.append(dict(character_id=character.id, level=level,
            character_pb=base64.b64encode(character.SerializeToString()).decode(),
            level_pb=base64.b64encode(level_row.SerializeToString()).decode()))
path = ROOT / 'local-validation/2026-11-15/battle-engine/base-stat-input.json'
path.write_text(json.dumps(cases), encoding='utf-8')
print(json.dumps({'cases': len(cases), 'account_data_included': False}))
