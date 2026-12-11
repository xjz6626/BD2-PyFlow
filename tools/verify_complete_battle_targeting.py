"""Offline full targeting/condition differential; proof types stay separate."""
import base64
import json
import random
import sys
from pathlib import Path
from types import SimpleNamespace as NS

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))
from battle_engine.conditions import condition_matches
from battle_engine.effects import EffectParameters, EffectState
from battle_engine.tables import DesignTables
from battle_engine.targeting import ActionUnit, range_indices, select_main_target, next_turn_owner

BASE = ROOT / 'local-validation/2026-11-16/arena-complete'


def tables():
    return DesignTables(ROOT / 'local-validation/2026-11-15/all-interfaces/design-db',
                        ROOT / 'local-validation/2026-11-15/all-interfaces/current-design-protocol.pb')


def encoded(row):
    return base64.b64encode(row.SerializeToString()).decode()


def prepare():
    design = tables()
    sample = design.get('BuffTable', 103501)
    buff_type = type(sample)
    condition_type = type(next(iter(design.rows('BuffConditionTable').values())))
    contexts = []
    randomizer = random.Random(20261116)
    for index in range(24):
        effects = []
        attacker_effects = []
        for j in range(index % 6):
            effect = buff_type()
            effect.id = j + 1
            effect.classType = 'StatBuff'
            effect.buffType = j % 2
            effect.buffMakerType = 0 if j % 3 else 1
            effect.buffGroup.extend((j % 3, (j + 1) % 3))
            effect.buffValue = .5
            effect.overLapCount, effect.overLapMax = 1, 0 if j % 2 else 5
            effects.append(encoded(effect))
        for j in range(index % 3):
            effect = buff_type(id=50 + j, classType='ChainBuff', subType=0,
                               buffValue=1.9, overLapCount=1)
            attacker_effects.append(encoded(effect))
        if index % 2:
            effect = buff_type(id=60, classType='ChainBuff', subType=1,
                               buffValue=2.9, overLapCount=1)
            effects.append(encoded(effect))
        contexts.append(dict(effects=effects, attacker_effects=attacker_effects, chain=index % 16,
                             element=index % 5, attack_type=index % 2,
                             role=('', 'main', 'sub')[index % 3],
                             suppress_chain=index % 4 == 0, char_id=int(index % 11 != 0),
                             costume_id=1 if index % 7 else 0))
    rows = list(design.rows('BuffConditionTable').values())
    for logical in (0, 1):
        for field in ('mainTarget', 'subTarget', 'chainMultiple', 'chainLess', 'chainMore',
                      'buffMore', 'buffless', 'DebuffMore', 'Debuffless', 'buffId'):
            for value in (1, 2, 3):
                row = condition_type(id=10000 + len(rows), logicalType=logical)
                setattr(row, field, value)
                row.buffOverLapCount = value
                rows.append(row)
        for field in ('element', 'attackType', 'buffGroup'):
            for values in ((0,), (1,), (0, 1), (1, 2)):
                row = condition_type(id=10000 + len(rows), logicalType=logical)
                getattr(row, field).extend(values)
                rows.append(row)
    cases = [dict(id=i * len(contexts) + j, row_pb=encoded(row), **context)
             for i, row in enumerate(rows) for j, context in enumerate(contexts)]
    selector_cases = []
    for index in range(256):
        units = []
        for position in range(12):
            units.append(dict(sequence=randomizer.randrange(1, 9),
                              alive=randomizer.random() > .25,
                              subtypes=randomizer.sample((2, 3, 6), randomizer.randrange(4))))
        selector_cases.append(dict(id=index, units=units, column=index % 3,
                                   target_type=index % 2,
                                   main_target_type=int(index % 5 == 0),
                                   main_target_value=index % 12,
                                   sequence_limit=index % 13, actor_index=(index // 3) % 12))
    (BASE / 'complete-targeting-il-input.json').write_text(json.dumps(
        {'conditions': cases, 'selectors': selector_cases}), encoding='utf-8')
    print(json.dumps({'prepared_conditions': len(cases), 'prepared_selectors': len(selector_cases)}))


def verify():
    design = tables()
    condition_type = type(next(iter(design.rows('BuffConditionTable').values())))
    buff_type = type(design.get('BuffTable', 103501))
    inputs = json.loads((BASE / 'complete-targeting-il-input.json').read_text())
    source = json.loads((BASE / 'complete-targeting-source-vectors.json').read_text(encoding='utf-8-sig'))
    oracle = json.loads((BASE / 'complete-targeting-il-output.json').read_text(encoding='utf-8-sig'))
    failures = []
    counts = {'source_geometry': 0, 'original_il_geometry': 0, 'original_il_conditions': 0,
              'original_il_selectors': 0, 'original_il_next_owner': 0}
    for proof, rows in (('source_geometry', source['cases']), ('original_il_geometry', oracle['ranges'])):
        for row in rows:
            try:
                actual = range_indices(row['main'], row['kind'], row['count'], red=row['red'])
                if row.get('exception') or actual != row['indices']:
                    failures.append(dict(proof=proof, case=row, actual=actual))
            except IndexError:
                if row.get('exception') not in ('ArgumentOutOfRangeException', 'IndexOutOfRangeException'):
                    failures.append(dict(proof=proof, case=row, exception='IndexError'))
            counts[proof] += 1
    for case, expected in zip(inputs['conditions'], oracle['conditions'], strict=True):
        effects = [EffectState((row := buff_type.FromString(base64.b64decode(data))), EffectParameters.from_table(row))
                   for data in case['effects']]
        target = NS(effects=effects, chain=case['chain'], char_id=case['char_id'],
                    element=case['element'], attack_type=case['attack_type'],
                    target_role=case['role'], skill_state=NS(current_costume=case['costume_id']))
        row = condition_type.FromString(base64.b64decode(case['row_pb']))
        attacker = NS(effects=[EffectState((buff := buff_type.FromString(base64.b64decode(data))), EffectParameters.from_table(buff))
                               for data in case['attacker_effects']])
        actual = condition_matches(row, target, attacker=attacker,
                                   suppress_chain=case['suppress_chain'])
        if actual != expected['matches']:
            failures.append(dict(proof='original_il_conditions', id=case['id'], row_id=row.id,
                                 actual=actual, expected=expected['matches']))
        counts['original_il_conditions'] += 1
    for case, expected in zip(inputs['selectors'], oracle['selectors'], strict=True):
        grid = []
        for i, item in enumerate(case['units']):
            unit = ActionUnit(i + 1, 100 if item['alive'] else 0,
                              hidden=6 in item['subtypes'])
            unit.sequence = item['sequence']
            unit.parent_subtypes = set(item['subtypes'])
            grid.append(unit)
        kwargs = {k: case[k] for k in ('target_type', 'main_target_type', 'main_target_value', 'sequence_limit')}
        actual = select_main_target(grid, case['column'], **kwargs)
        owner = next_turn_owner(grid, grid[case['actor_index']])
        owner_index = next(i for i, unit in enumerate(grid) if unit is owner)
        for proof, value, wanted in (('original_il_selectors', actual, expected['main']),
                                      ('original_il_next_owner', owner_index, expected['owner'])):
            counts[proof] += 1
            if value != wanted:
                failures.append(dict(proof=proof, id=case['id'], actual=value, expected=wanted))
    report = dict(counts=counts, failures=failures[:30], failure_count=len(failures),
                  proof_separation='decompiled source and isolated original IL reported separately',
                  game_requests=0, full_battles=0)
    (BASE / 'complete-targeting-parity.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(report, indent=2))
    return bool(failures)


if __name__ == '__main__':
    if '--prepare' in sys.argv:
        prepare()
    else:
        raise SystemExit(verify())
