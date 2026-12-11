"""Compare actual Python receiver state with complete original EC1 execution.

The receiver fixture supplies a ready C53 payload, including optional reactive
amounts. The same precomputed amount is injected at Python's payload boundary;
this does not claim C52/C4A/1091 reactive-math or whole-action parity.
"""
import argparse
import base64
import json
import sys
from collections import Counter
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))
sys.path.insert(0, str(ROOT))

from battle_engine.actions import SkillState
from battle_engine.combatant import Combatant
from battle_engine.effects import EffectParameters, EffectState
from battle_engine.runtime import PvpBattle
from battle_engine.random import BattleRandom

BASE = ROOT / 'local-validation/2026-11-16/arena-complete/native-parity/action'


def unit(identity, hp=1000, attack_type=0, char_type=1):
    return Combatant(identity=identity, char_id=identity, hp=hp,
        team='blue' if identity == 1 else 'red',
        base=(max(1000, hp), 0, 0, 0, 0, 0, 0, 0, 0),
        settings=NS(), attack_type=attack_type, char_type=char_type,
        skill_state=SkillState(101))


def effect(kind='EnergyGuard', subtype=0, creator=None):
    row = NS(id=1, classType=kind, subType=subtype, buffCountType=2,
        buffTurn=0, buffValue=1, magicValue=0, overLapCount=1,
        overLapMax=0, overLapRedeucePerTurn=0)
    return EffectState(row, EffectParameters.from_table(row), creator=creator)


def python_receiver(case):
    battle = PvpBattle.__new__(PvpBattle)
    battle.turn, battle.trace = 1, []
    actor = unit(1, attack_type=case['attack_type'])
    target = unit(2, case['hp'], char_type=8 if case['protection'] else 1)
    target.last_damage = 7
    if case['immune']:
        target.effects.append(effect('BuffParent', case['immune']))
    shield = None
    if case['shield']:
        shield = effect(creator=target)
        shield.energy = shield.max_energy = case['shield']
        target.effects.append(shield)
    specs = []
    if case['reactive']:
        specs = [NS(creator=actor, target=target, effect=NS(row=NS(id=2)),
                    raw_damage=case['reactive'], buff_groups=(), multiplier=1)]
    battle.damage = lambda *args, **kwargs: (case['reactive'], False)
    with patch('battle_engine.runtime.reactive_damage_specs', return_value=specs):
        battle.hurt(actor, target, case['damage'], 0, False,
                    bypass_energy=case['bypass'])
    damage_event = next((e for e in battle.trace if e['kind'] == 'damage'), {})
    return dict(after_hp=target.hp, last_damage=target.last_damage,
        hp_damage=damage_event.get('hp_damage', 0),
        shield_after=shield.energy if shield else 0,
        shield_count=sum(e.row.classType == 'EnergyGuard' for e in target.effects))


def reachability():
    """Audit supplied current tables; no game I/O or historical battle outcome."""
    from tools.verify_complete_battle_targeting import tables
    design = tables()
    chars = design.rows('CharTable')
    costumes = design.rows('CostumeTable')
    protected = [c for c in chars.values() if c.type in (8, 9)]
    return dict(
        protected_character_rows=[dict(id=c.id, type=c.type,
            default_costume=c.defaultCostumeId, unique_char_id=c.uniqueCharId)
            for c in protected],
        protected_costumes=[c.id for c in costumes.values()
            if c.useUniqueCharId in {x.uniqueCharId for x in protected}],
        interpretation='Current design marks nine special objects type8/9, uniqueCharId2500; ordinary playable actors are type0. Input actor construction and PvpBattle.__init__ do not explicitly reject type8/9, but summon validation permits only type3/4/5. Protection cases are reachable through direct Combatant/hurt and unvalidated external ActorSource, not ordinary legal player inventories.',
        production_files=['backend/battle_engine/inputs.py',
                          'backend/battle_engine/runtime.py',
                          'backend/battle_engine/special_effects.py'])


def python_reactive_receiver(case, settings):
    battle = PvpBattle.__new__(PvpBattle)
    battle.turn, battle.trace = 1, []
    battle.settings, battle.rng = settings, BattleRandom(1)
    actor = unit(1, attack_type=case['primary_attack'], char_type=0)
    target = unit(2, char_type=0)
    creator = unit(1, attack_type=case['reactive_attack'], char_type=0)
    for owner in (actor, target, creator):
        owner.base = (1000, 120, 150, .25, .3, 0, 1, 0, 0)
        owner.settings = settings
    target.last_damage = 7
    if case['immune']:
        target.effects.append(effect('BuffParent', case['immune']))
    shield = None
    if case['shield']:
        shield = effect(creator=target)
        shield.energy = shield.max_energy = case['shield']
        target.effects.append(shield)
    reactive = effect('HitCountReactiveBuff', creator=creator)
    reactive.row.statType = 3 + case['reactive_attack']
    reactive.row.buffGroup = []
    reactive.row.buffValue = case['multiplier']
    reactive.parameters = EffectParameters.from_table(reactive.row)
    target.effects.append(reactive)
    calculated_payload = []
    original_damage = battle.damage
    def observe_damage(*values, **options):
        result = original_damage(*values, **options)
        from battle_engine.advanced_effects import reactive_damage_amount
        calculated_payload.append(reactive_damage_amount(
            NS(multiplier=case['multiplier']), result[0]))
        return result
    battle.damage = observe_damage
    battle.hurt(actor, target, 25, 0, False)
    damage = next((e for e in battle.trace if e['kind'] == 'damage'), {})
    # Observe real production math calls even when primary immunity suppresses
    # the resulting damage presentation. The observer never replaces results.
    return dict(after_hp=target.hp, last_damage=target.last_damage,
        hp_damage=damage.get('hp_damage', 0), shield_after=shield.energy if shield else 0,
        shield_count=sum(e.row.classType == 'EnergyGuard' for e in target.effects),
        reactive_amounts=calculated_payload)


def python_normal_action(case, settings):
    """Run production act with the same explicit ordered recipient input as107B."""
    battle = PvpBattle.__new__(PvpBattle)
    battle.turn, battle.trace = 1, []
    battle.settings, battle.rng = settings, BattleRandom(1)
    battle.sp = {'blue': NS(current=0, maximum=20)}
    # The native isolated fixture supplies an explicit costume wrapper with
    # attack_type and default zero SP gain, not a real initialization graph.
    battle.tables = NS(get=lambda table, key: NS(spAttackAddCount=0))
    actor = unit(1, attack_type=case['attack_type'], char_type=0)
    target = unit(2, char_type=0)
    for owner in (actor, target):
        owner.base = (1000, 120, 150, .25, .3, 0, 1, 0, 0)
        owner.settings = settings
    battle.teams = {'blue': [actor], 'red': [target]}
    battle.targets = lambda _: [target] * case['visits']
    if case['immune']:
        target.effects.append(effect('BuffParent', case['immune']))
    if case.get('counter_subtype', -1) >= 0:
        counter = effect('WoundedAddBuff', case['counter_subtype'], creator=target)
        counter.row.id, counter.row.statType, counter.row.ownerType = 3, 3, 0
        counter.row.buffValue, counter.row.AddBuffId, counter.row.buffGroup = .25, 0, []
        counter.parameters = EffectParameters.from_table(counter.row)
        target.effects.append(counter)
    shield = None
    if case['shield']:
        shield = effect(creator=target)
        shield.energy = shield.max_energy = case['shield']
        target.effects.append(shield)
    battle.act(actor)
    result = dict(after_hp=target.hp, last_damage=target.last_damage,
        chain=target.chain, shield_after=shield.energy if shield else 0,
        shield_count=sum(e.row.classType == 'EnergyGuard' for e in target.effects))
    if 'actor_hp' in case:
        result.update(actor_hp=actor.hp, actor_last_damage=actor.last_damage)
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--allow-differences', action='store_true')
    parser.add_argument('--prepare', action='store_true')
    parser.add_argument('--phase', choices=('receiver', 'reactive', 'normal', 'counter'), default='receiver')
    args = parser.parse_args()
    from tools.verify_complete_battle_targeting import tables
    design = tables()
    if args.prepare:
        (BASE / 'settings-input.json').write_text(json.dumps(dict(
            row_pb=base64.b64encode(design.get('BattleDefaultTable', 0).SerializeToString()).decode(),
            guild_row_pb=base64.b64encode(design.get('GuildRaidDefaultTable', 0).SerializeToString()).decode())), encoding='utf-8')
        print('Prepared explicit current design rows for native constants/statistics getters')
        return
    evidence = json.loads((BASE / 'source-index.json').read_text(encoding='utf-8-sig'))
    assert all(m['unchanged'] for m in evidence['unchanged_methods'].values())
    native = json.loads((BASE / f'{args.phase}-output.json').read_text(encoding='utf-8-sig'))
    failures, fields, scopes = [], Counter(), Counter()
    for index, case in enumerate(native['cases']):
        if args.phase == 'receiver':
            actual = python_receiver(case)
        elif args.phase == 'reactive':
            actual = python_reactive_receiver(case, design.get('BattleDefaultTable', 0))
        else:
            actual = python_normal_action(case, design.get('BattleDefaultTable', 0))
        different = {key: dict(python=value, native=case[key])
                     for key, value in actual.items() if value != case[key]}
        scope = ('special_type8_protection' if case['protection'] else 'ordinary_receiver') if args.phase == 'receiver' else args.phase
        scopes[scope + '_cases'] += 1
        if different:
            scopes[scope + '_differences'] += 1
            fields.update(different.keys())
            failures.append(dict(index=index, scope=scope,
                input={key: value for key, value in case.items() if key not in actual},
                differences=different))
    phase_names = {'receiver': 'Complete original EC1 receiver IL versus production Python hurt',
                   'reactive': 'Original C52/C4A/C4B/1091/108D/108E plus EC1 versus production Python hurt',
                   'normal': 'Whole original107B normal action versus production Python act',
                   'counter': 'Whole original107B with real1403/1404 wounded-counter execution versus production Python act'}
    report = dict(kind=phase_names[args.phase],
        cases=len(native['cases']), failures=failures,
        difference_count=len(failures), difference_fields=dict(fields), scopes=dict(scopes),
        game_requests=0, settlement_inputs=0, reachability=reachability(),
        limitations=[('C53 ready reactive payload is supplied to both receivers; actual reactive construction not claimed.' if args.phase == 'receiver' else 'Real action/reactive damage dispatch and math run; neutral elements, no critical roll (rate0), no external graph construction in this phase.'),
                     'Display and statistics sinks are external injections; presentation-only absorbed_display is not represented by Python.',
                     ('Whole original107B including death/counter/hit/chain phases executed. Explicit ordered target list, effect state and costume wrapper supplied; no chain children.1080/115D not executed.' if args.phase in ('normal', 'counter') else 'Action107B/1080/115D bodies retained unchanged but not executed in this receiver report.')])
    (BASE / f'{args.phase}-parity.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({k: v for k, v in report.items()
        if k not in ('failures', 'reachability', 'limitations')}, ensure_ascii=False))
    if failures:
        print(json.dumps(failures[:2], ensure_ascii=False, indent=2))
        if not args.allow_differences:
            raise SystemExit(1)


if __name__ == '__main__':
    main()
