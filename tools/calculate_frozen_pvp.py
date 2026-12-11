"""Calculate one frozen match offline; never creates an API client."""
import argparse
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))
import protos_pb2 as pb
from game_catalog import default_tables
from battle_engine.provider import PythonPvpResultProvider


def calculate(source, destination):
    rows = json.loads((source / 'ledger.private.json').read_text(encoding='utf-8'))
    matches = [r for r in rows if r['path'] == '/PvpBattleMatching' and r.get('decoded')]
    if len(matches) != 1:
        raise ValueError('Requires exactly one successful frozen match')
    position = rows.index(matches[0])
    def read(name, subset):
        row = [r for r in subset if r['path'] == '/' + name and r.get('decoded')][-1]
        raw = (source / (row['prefix'] + '.response.private.pb')).read_bytes()
        return getattr(pb, name + 'Response').FromString(raw)
    names = ('PvpBattleDeckInfo', 'CharInfo', 'CostumeInfo', 'EquipInfo', 'CharAwakeInfo')
    inputs = [read(name, rows[:position]) for name in names]
    provider = PythonPvpResultProvider(default_tables(), *inputs)
    try:
        provider(read('PvpBattleMatching', rows), read('BattleVerifyState', rows[position+1:]))
    finally:
        raw = json.dumps(provider.report(), ensure_ascii=False, indent=2).encode('utf-8')
        destination.write_bytes(raw)
    print(json.dumps(dict(outcome=provider.report()['outcome'], events=len(provider.battle.trace),
                          calculation_sha256=hashlib.sha256(raw).hexdigest(),
                          output=str(destination)), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('source', type=Path)
    p.add_argument('destination', type=Path)
    args = p.parse_args()
    calculate(args.source, args.destination)
