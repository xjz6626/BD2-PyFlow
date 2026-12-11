"""Compare full installed DotDamage13D9 with actual production execute.

No game I/O. Explicit fixture rows and current design constants feed a derivative
offline assembly. Damage is observed, never replaced, in either implementation.
The SP-program lookup is an explicit scalar boundary in both runtimes.
"""
import argparse
import base64
import hashlib
import json
import math
import sys
from collections import Counter
from pathlib import Path
from types import SimpleNamespace as NS

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))
sys.path.insert(0, str(ROOT))

from battle_engine.actions import SkillState
from battle_engine.combatant import Combatant
from battle_engine.effects import EffectParameters, EffectState
from battle_engine.random import BattleRandom
from battle_engine.runtime import PvpBattle

BASE = ROOT / 'local-validation/2026-11-16/arena-complete/native-parity/dot'
SUBTYPES = (0, 1, 2, 10, 11, 12, 20, 21, 22, 30, 31, 32, 40, 41, 42,
            51, 52, 53, 60, 61, 62, 70, 80, 81, 82, 90, 91, 92)


def context_buffs():
    return [dict(id=301, maker=0, buff_type=1, stacks=2, groups=[7]),
            dict(id=302, maker=0, buff_type=1, stacks=3, groups=[7, 9]),
            dict(id=303, maker=5, buff_type=1, stacks=4, groups=[7]),
            dict(id=304, maker=0, buff_type=0, stacks=1, groups=[9])]


def fixture(subtype, **changes):
    result = dict(subtype=subtype, actor_hp=10000, target_hp=10000,
        attack_type=0, owner_type=0, stat_type=3, value=.6137,
        magic=.1771, duration=0, count_type=0, stacks=1, maximum=0,
        reduce=0, elapsed=0, target_count=3, creator_buff_count=5,
        remaining_sp=4, sp_cost=3, actor_shield=47, target_shield=0,
        actor_buffs=context_buffs(), target_buffs=context_buffs(), immune=0)
    result.update(changes)
    return result


def prepare(design):
    cases = []
    # Run the newly corrected formula/dtype cases first, across defense,
    # remaining SP, shield bypass and duration classification.
    for subtype in (40, 41, 42):
        for attack in (0, 1):
            for remaining in (0, 4):
                for shield in (0, 60):
                    for duration in (0, 3):
                        cases.append(fixture(subtype, attack_type=attack,
                            stat_type=3 + attack, remaining_sp=remaining,
                            target_shield=shield, duration=duration))
    for subtype in SUBTYPES:
        magic = 7 if subtype in (80, 81, 82, 90, 91, 92) else .1771
        variants = [dict(), dict(target_count=0, creator_buff_count=0,
                    remaining_sp=0, sp_cost=0, actor_shield=0,
                    actor_buffs=[], target_buffs=[]),
            dict(attack_type=1, stat_type=4, duration=3, count_type=2,
                 target_shield=60),
            dict(stacks=3, maximum=5, reduce=1, duration=3),
            dict(owner_type=1, stat_type=3, target_shield=200),
            dict(stat_type=2, value=.005137, duration=3, target_shield=40),
            dict(attack_type=1, stat_type=4, immune=8, duration=3),
            dict(owner_type=1, stat_type=1, value=.005137, count_type=1,
                 elapsed=1, target_shield=80)]
        for variant in variants:
            cases.append(fixture(subtype, magic=magic, **variant))
    for index, case in enumerate(cases):
        case['id'] = f'dot-{index:04d}'
    BASE.mkdir(parents=True, exist_ok=True)
    payload = dict(row_pb=base64.b64encode(design.get('BattleDefaultTable', 0).SerializeToString()).decode(),
        guild_row_pb=base64.b64encode(design.get('GuildRaidDefaultTable', 0).SerializeToString()).decode(), cases=cases)
    (BASE / 'dot-input.json').write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding='utf-8')
    print(f'Prepared {len(cases)} offline DOT fixtures across {len(SUBTYPES)} supported subtypes')


def row(**changes):
    values = dict(id=100, classType='DotDamage', subType=0, ownerType=0,
        statType=3, buffValue=1., magicValue=0., buffTurn=0, buffCountType=0,
        overLapCount=1, overLapMax=0, overLapRedeucePerTurn=0,
        buffMakerType=0, buffType=0, buffGroup=[], AddBuffId=0)
    values.update(changes)
    return NS(**values)


def effect(kind='BuffParent', creator=None, **changes):
    definition = row(classType=kind, **changes)
    return EffectState(definition, EffectParameters.from_table(definition), creator=creator)


def python_execute(case, settings):
    battle = PvpBattle.__new__(PvpBattle)
    battle.turn, battle.trace = 1, []
    battle.settings, battle.rng = settings, BattleRandom(1)
    def unit(identity, hp, attack_type):
        return Combatant(identity=identity, char_id=1, hp=hp,
            team='blue' if identity == 1 else 'red',
            base=(max(1000, hp), 120, 150, .25, .3, 0, 1, 0, 0),
            settings=settings, attack_type=attack_type, char_type=0,
            skill_state=SkillState(101))
    actor = unit(1, case['actor_hp'], case['attack_type'])
    target = unit(2, case['target_hp'], 0)
    actor.remaining_sp = case['remaining_sp']
    target.last_damage = 7
    for owner, prefix in ((actor, 'actor'), (target, 'target')):
        energy = case[f'{prefix}_shield']
        if energy:
            shield = effect('EnergyGuard', owner, id=200, buffCountType=2)
            shield.energy = shield.max_energy = energy
            owner.effects.append(shield)
        for spec in case[f'{prefix}_buffs']:
            owner.effects.append(effect(creator=owner, id=spec['id'],
                buffMakerType=spec['maker'], buffType=spec['buff_type'],
                overLapCount=spec['stacks'], overLapMax=spec['stacks'],
                buffGroup=spec['groups'], buffCountType=2))
    if case['immune']:
        target.effects.append(effect(creator=target, subType=case['immune']))
    e = effect('DotDamage', actor, subType=case['subtype'],
        ownerType=case['owner_type'], statType=case['stat_type'],
        buffValue=case['value'], magicValue=case['magic'],
        buffTurn=case['duration'], buffCountType=case['count_type'],
        overLapCount=case['stacks'], overLapMax=case['maximum'],
        overLapRedeucePerTurn=case['reduce'])
    e.elapsed = case['elapsed']
    e.target_count = case['target_count']
    e.creator_buff_count = case['creator_buff_count']
    # External skill-program input is supplied at E64 in the native oracle.
    battle.current_sp_cost = lambda owner: case['sp_cost']
    observed = {}
    original_damage, original_hurt = battle.damage, battle.hurt
    def observe_damage(*args, **options):
        observed.update(raw=args[2], dtype={'normal': 0, 'true': 1, 'pure': 2}[options['dtype']])
        return original_damage(*args, **options)
    def observe_hurt(*args, **options):
        observed.update(damage=args[2], critical=args[4],
            bypass=options['bypass_energy'],
            event_type={'damage': 1, 'dot': 6}[options['event_type']])
        return original_hurt(*args, **options)
    battle.damage, battle.hurt = observe_damage, observe_hurt
    battle.execute(target, e)
    damage = next((entry for entry in battle.trace if entry['kind'] == 'damage'), {})
    shields = [s for s in target.effects if s.row.classType == 'EnergyGuard']
    observed.update(after_hp=target.hp, last_damage=target.last_damage,
        hp_damage=damage.get('hp_damage', 0),
        shield_after=sum(s.energy for s in shields), shield_count=len(shields),
        elapsed=e.elapsed, consumed=e.consumed)
    return observed


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--prepare', action='store_true')
    parser.add_argument('--allow-differences', action='store_true')
    args = parser.parse_args()
    from tools.verify_complete_battle_targeting import tables
    design = tables()
    if args.prepare:
        prepare(design)
        return
    evidence = json.loads((BASE / 'source-index.json').read_text(encoding='utf-8-sig'))
    assert all(m['unchanged'] and m['serialized_unchanged'] for m in evidence['unchanged_methods'].values())
    assert evidence['damage_dispatch']['serialized_sequence_unchanged']
    input_data = json.loads((BASE / 'dot-input.json').read_text(encoding='utf-8-sig'))
    fixtures = {case['id']: case for case in input_data['cases']}
    native = json.loads((BASE / 'dot-output.json').read_text(encoding='utf-8-sig'))
    failures, fields, subtypes = [], Counter(), Counter()
    settings = design.get('BattleDefaultTable', 0)
    for result in native['cases']:
        case = fixtures[result['id']]
        assert result['presentation_calls'] == 1, case['id']
        actual = python_execute(case, settings)
        difference = {key: dict(python=value, native=result[key])
            for key, value in actual.items()
            if not (math.isclose(value, result[key], rel_tol=1e-13, abs_tol=1e-12)
                    if isinstance(value, float) else value == result[key])}
        subtypes[case['subtype']] += 1
        if difference:
            fields.update(difference)
            failures.append(dict(id=case['id'], input=case, differences=difference))
    report = dict(kind='Whole original native13D9 versus actual production PvpBattle.execute/damage/hurt',
        native_method_scope='full13D9, never business-prefix',
        case_count=len(native['cases']), supported_subtypes=list(SUBTYPES),
        executed_subtype_counts=dict(subtypes), difference_count=len(failures),
        coverage_complete=(len(native['cases']) == len(fixtures) and set(subtypes) == set(SUBTYPES)),
        difference_fields=dict(fields), failures=failures,
        game_requests=0, settlement_inputs=0,
        source_il=evidence,
        hashes={str(path.relative_to(ROOT)): sha256(path) for path in (
            ROOT / 'tools/native_battle_dot.ps1', ROOT / 'tools/verify_native_battle_dot.py',
            ROOT / 'backend/battle_engine/runtime.py', ROOT / 'backend/battle_engine/combatant.py',
            ROOT / 'backend/battle_engine/damage.py', ROOT / 'backend/battle_engine/effects.py',
            BASE / 'dot-input.json',
            BASE / 'dot-output.json', BASE / 'dot-original-il.json')},
        boundaries=[
            'E64 current skill SP cost is supplied as a scalar on both sides; skill-program resolution is excluded.',
            'Native108D has a transparent entry observer; every original native instruction is retained and compared after serialization. Python damage/hurt observers forward arguments and results unchanged.',
            'Full1377/1378 effect counters, native damage arithmetic, payload and EC1 execute. Explicit current design constants and ready Combatants/effect rows supply external state.',
            'Display=false, null BattleChar, AddBuffId=0, no critical chance, neutral elements, no attack overrides; no death settlement or whole-battle orchestration.'])
    (BASE / 'dot-parity.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({key: value for key, value in report.items()
        if key in ('kind', 'native_method_scope', 'case_count', 'executed_subtype_counts',
                   'difference_count', 'difference_fields', 'coverage_complete', 'game_requests')}, ensure_ascii=False))
    if failures:
        print(json.dumps(failures[:3], ensure_ascii=False, indent=2))
        if not args.allow_differences:
            raise SystemExit(1)
    if not report['coverage_complete']:
        raise SystemExit('Incomplete DOT fixture coverage; rerun native oracle without -Limit')


if __name__ == '__main__':
    main()
