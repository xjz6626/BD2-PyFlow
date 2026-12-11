"""Check complete original damage arithmetic against production PvpBattle.

Only resolved factors cross the native oracle boundary. This does not assert
complete action/battle parity, nor does it consume captured settlement data.
"""
import argparse
import json
import random
import sys
from pathlib import Path
from types import SimpleNamespace as NS

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))

from battle_engine.actions import SkillState
from battle_engine.combatant import Combatant
from battle_engine.effects import EffectParameters, EffectState
from battle_engine.runtime import PvpBattle

BASE = ROOT / 'local-validation/2026-11-16/arena-complete/native-parity/damage'


def prepare():
    rng = random.Random(20261116)
    cases = []
    raw_values = [0., .00001, .99999999999999, 1., 1.00000000000001,
                  1.99999999999999, 10.49, 1234.56789, 99999999.9999999,
                  1e12 + .125, -1.99999999999999]
    for index in range(4096):
        chain_count = rng.randrange(0, 21)
        chain_bonus = rng.choice([0., .1, .07500000298023224, .33333333333333])
        cases.append(dict(
            id=index, attack_type=index % 2,
            raw=raw_values[index] if index < len(raw_values) else
                (rng.random() - .02) * 10. ** rng.randrange(-3, 10),
            minimum=rng.choice([0, 1, 10]), critical=bool(index % 3),
            critical_damage=rng.choice([0., .5, 1.25, 2.675, rng.random() * 5]),
            defense=rng.choice([-1., -.12345, 0., .99995, 1., 1.2, rng.random()]),
            barrier=rng.choice([0., .5, 1., .33335, rng.random()]),
            vulnerability=rng.choice([-.5, 0., .25, .99995, rng.random() * 3]),
            enhanced=rng.choice([-.5, 0., .2, .12345, rng.random() * 3]),
            element=rng.choice([-.5, -.33335, 0., .5, 1., rng.random() * 2]),
            chain_count=chain_count, chain_bonus=chain_bonus,
            chain=1. + chain_count * chain_bonus,
            death_time=rng.choice([0., -.1, .1, .8, rng.random() * 3]),
        ))
    BASE.mkdir(parents=True, exist_ok=True)
    (BASE / 'input.json').write_text(json.dumps(cases, ensure_ascii=False), encoding='utf-8')
    print(json.dumps(dict(prepared=len(cases), native_executions=len(cases) * 3)))


def effect(kind, value):
    row = NS(id=1, classType=kind, subType=0, magicValue=0, buffGroup=[],
             buffValue=value, buffTurn=3, buffCountType=0, overLapCount=1,
             overLapMax=0, overLapRedeucePerTurn=0)
    return EffectState(row, EffectParameters.from_table(row))


def python_damage(case, dtype):
    battle = PvpBattle.__new__(PvpBattle)
    battle.turn, battle.trace = 1, []
    battle.settings = NS(chainDamageValue=case['chain_bonus'],
                         minAttackDamage=case['minimum'])
    actor = Combatant(identity=1, char_id=1, hp=1000, team='blue',
                      attack_type=case['attack_type'], element=0,
                      skill_state=SkillState(101))
    target = Combatant(identity=2, char_id=2, hp=1000, team='red', element=1,
                       chain=case['chain_count'], skill_state=SkillState(102))
    # Same explicit resolved-stat boundary as native GetStat/element inputs.
    actor.get_stat = lambda stat: {8: case['critical_damage'], 9: case['element']}[stat]
    target.get_stat = lambda stat: 1000 if stat == 2 else case['defense']
    target.max_hp = lambda: 1000
    battle.death_time_damage_bonus = lambda _: case['death_time']
    actor.effects.append(effect('EnhancedDamage', case['enhanced']))
    target.effects.extend((effect('Vulnerable', case['vulnerability']),
                           effect('Barrier', 1. - case['barrier'])))
    amount, critical = battle.damage(actor, target, case['raw'], dtype=dtype,
        forced_critical=case['critical'], raw_result=True)
    return dict(damage=amount, critical=critical)


def verify():
    index = json.loads((BASE / 'source-index.json').read_text(encoding='utf-8-sig'))
    assert all(item['unchanged'] for item in index['original_methods'].values())
    inputs = json.loads((BASE / 'input.json').read_text(encoding='utf-8'))
    native = json.loads((BASE / 'output.json').read_text(encoding='utf-8-sig'))
    failures = []
    comparisons = 0
    for native_case in native['cases']:
        case = inputs[native_case['id']]
        actual = python_damage(case, native_case['dtype'])
        expected = dict(damage=float(native_case['damage']), critical=native_case['critical'])
        # Calls are observed by the explicit input getters, not assumed from
        # decompiled text:1094 must completely bypass Vulnerable for108F.
        expected_calls = 0 if native_case['dtype'] == 'true' else 1
        observed = dict(actual, vulnerability_calls=native_case['vulnerability_calls'],
                        enhanced_calls=native_case['enhanced_calls'])
        expected.update(vulnerability_calls=expected_calls, enhanced_calls=1)
        different = {key: dict(python=observed[key], native=value)
                     for key, value in expected.items() if observed[key] != value}
        comparisons += len(expected)
        if different:
            failures.append(dict(id=case['id'], dtype=native_case['dtype'],
                                 factors=case, differences=different))
    report = dict(scope=native['scope'], native_cases=len(native['cases']),
                  input_factor_vectors=len(inputs), comparisons=comparisons,
                  differences=len(failures), failures=failures,
                  original_methods=index['original_methods'], game_requests=0,
                  settlement_inputs=0,
                  limitations=index['excludes'])
    (BASE / 'parity.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({k: v for k, v in report.items() if k not in
                      ('failures', 'original_methods', 'limitations')}, ensure_ascii=False))
    for failure in failures[:3]:
        print(json.dumps(failure, ensure_ascii=False))
    if failures:
        raise SystemExit(1)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--prepare', action='store_true')
    args = parser.parse_args()
    prepare() if args.prepare else verify()
