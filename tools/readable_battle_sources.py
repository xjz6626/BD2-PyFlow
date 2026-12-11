"""Create local readable aliases; original tokens and original files are kept."""
import hashlib
import json
import re
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / 'local-validation/2026-11-15/battle-engine'
known = {
    'ὩὮὢὭὮὥὫὮὪὩὭ': 'BattleEngine', 'ὮὦὨὭὬὨὣὬὢὠὦ': 'BattleUnit',
    'ὣὩὮὩὥὬὬὯὢὧὯ': 'BattleMath', 'ὮὬὤὣὢὦὨὡὭὩὧ': 'BattleConstants',
    'ὪὥὬὤὫὥὦὭὢὡὪ': 'Instance', 'ὧὣὯὡὥὫὬὬὠὡὩ': 'NextRandom',
    'ὭὤὩὠὢὧὨὧὢὥὠ': 'BattleRandom', 'ὭὣὨὪὥὣὢὥὫὪὧ': 'InitRandom',
    'ὬὦὠὢὥὡὧὨὨὣὭ': 'Team', 'ὠὯὫὨὦὦὨὥὫὧὥ': 'UniqueIndex',
    'ὭὩὮὢὡὪὥὣὧὫὯ': 'CharId', 'ὬὣὩὪὧὧὦὢὦὨὣ': 'GridIndex',
    'ὯὯὤὭὯὣὨὠὩὢὠ': 'IsDead', 'ὦὧὨὠὯὩὣὧὧὦὧ': 'MaxHP',
    'ὯὯὡὣὦὭὫὯὫὭὥ': 'CurrentHP', 'ὡὧὫὤὨὦὪὯὬὮὮ': 'GetStat',
    'ὪὠὫὥὠὧὭὩὮὧὦ': 'ClientTruncate', 'ὡὪὭὧὣὨὦὨὢὨὮ': 'TruncateInteger',
    'ὮὠὢὩὠὥὠὫὩὩὠ': 'CharStatType', 'ὫὮὡὢὤὤὩὠὯὬὩ': 'TeamType',
    'ὮὦὭὦὭὩὡὮὯὯὥ': 'BattleResult', 'ὫὪὫὠὦὭὯὫὫὬὮ': 'ProcessTurnAsync',
    'ὧὤὡὩὨὬὠὡὦὮὥ': 'CheckBattleEnd', 'ὠὡὨὩὭὯὯὪὤὨὪ': 'CostumeId',
}
pattern = re.compile(r'[\u0370-\u03ff\u1f00-\u1fff]+')
mapping = {}
def replace(match):
    value = match[0]
    name = known.get(value, 's_' + hashlib.sha256(value.encode()).hexdigest()[:8])
    mapping[name] = value
    return name
for path in BASE.glob('*.cs'):
    if path.name.endswith('.readable.cs'):
        continue
    output = pattern.sub(replace, path.read_text(encoding='utf-8-sig'))
    path.with_suffix('.readable.cs').write_text(output, encoding='utf-8')
(BASE / 'aliases.json').write_text(json.dumps(mapping, ensure_ascii=False, indent=2), encoding='utf-8')
print(json.dumps({'aliases': len(mapping), 'original_files_preserved': True}))
