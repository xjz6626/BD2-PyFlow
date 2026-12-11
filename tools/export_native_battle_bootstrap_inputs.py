"""Export only real design rows and the six frozen pre-battle messages."""
import base64
import argparse
import json
import sys
from dataclasses import astuple
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))
import protos_pb2 as pb
from battle_engine.inputs import PvpInput
from battle_engine.tables import DesignTables
from battle_engine.stats import initial_stats

BASE = ROOT / 'local-validation/2026-11-16/arena-complete/native-parity/bootstrap'
SOURCE = ROOT / 'local-validation/2026-11-15/battle-engine'
TABLE_NAMES = ('CharTable', 'CharGrowthTable', 'CharLevelTable', 'CharAwakeTable', 'CharImprintTable',
               'CharAwakeGrowthTable', 'EquipmentTable', 'EquipmentGrowthTable',
               'EquipmentOptionTable', 'EquipmentRankTable', 'EquipmentGradeTable',
               'CostumeTable', 'CostumeGrowthTable', 'CostumeNodeGroupTable',
               'CostumeNodeTable', 'CostumeBurstTable', 'SkillTable', 'BuffTable',
               'BuffImmuneGroupTable', 'BuffConditionTable', 'BattleFieldBuffTable',
               'BattleDefaultTable', 'WorldBuffTable')

def encoded(message):
    return {'type': message.DESCRIPTOR.full_name,
            'pb': base64.b64encode(message.SerializeToString()).decode('ascii')}

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, default=SOURCE,
                        help='Directory containing only frozen pre-battle *.input.private.pb messages')
    parser.add_argument('--output', type=Path, default=BASE / 'input.private.json')
    args = parser.parse_args()
    tables = DesignTables(ROOT / 'local-validation/2026-11-15/all-interfaces/design-db',
                          ROOT / 'local-validation/2026-11-15/all-interfaces/current-design-protocol.pb')
    names = ('PvpBattleMatching', 'PvpBattleDeckInfo', 'CharInfo', 'CostumeInfo', 'EquipInfo', 'CharAwakeInfo')
    messages = [getattr(pb, name+'Response').FromString((args.source/(name+'.input.private.pb')).read_bytes()) for name in names]
    fixture = PvpInput.from_messages(tables, *messages)
    designs = {}
    for name in TABLE_NAMES:
        designs[name] = [dict(encoded(row), key=list(key) if isinstance(key, tuple) else [key])
                         for key, row in tables.rows(name).items()]
    teams = []
    for name, team in (('blue', fixture.blue), ('red', fixture.red)):
        actors = []
        for actor in team.actors:
            unique = tables.get('CharTable', actor.character.id).uniqueCharId
            awake = next((x for x in team.awakening if x.unique_char_id == unique), None)
            actors.append({'character': encoded(actor.character), 'costume': encoded(actor.costume),
                           'equipment': [encoded(x) for x in actor.equipment],
                           'deck': encoded(actor.deck), 'awake': encoded(awake) if awake else None,
                           'connected_potential': actor.connected_potential_costume,
                           'comparison_only_python_initial_stats': initial_stats(tables, actor, team)})
        teams.append({'name': name, 'actors': actors,
                      'inventory': [encoded(x) for x in team.inventory_costumes],
                      'buffs': [encoded(x) for x in team.buffs]})
    result = {'kind': 'Native bootstrap real protobuf input; no outcome packets',
              'game_requests': 0, 'settlement_inputs': 0, 'seed': fixture.seed,
              'sources': [str(args.source/(name+'.input.private.pb')) for name in names],
              'raw_messages': {name: encoded(message) for name, message in zip(names, messages)},
              'event_schedule_count': len(messages[0].event_schedule_info.ListFields()),
              'tables': designs, 'teams': teams}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, separators=(',',':')), encoding='utf-8')
    print(json.dumps({'rows': {name: len(rows) for name, rows in designs.items()},
                      'teams': [len(x['actors']) for x in teams], 'seed': fixture.seed}))

if __name__ == '__main__':
    main()

