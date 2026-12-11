"""Compare original125C machine observations with the production PvP executor.

Native observations originate at an external logging sink; the complete
business IL block remains unchanged. This verifier never supplies skill,
target, HP, resource, random, death or victory decisions to either executor.
"""
import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'backend'), str(ROOT)]

from game_catalog import default_tables
from tools.arena_native_state import RecordingPvpBattle, input_from_export

BASE = ROOT / 'local-validation/2026-11-16/arena-complete/native-parity'


def compare_native(native, python, prefix, differences):
    """Return an exact scalar comparison count, preserving order in effects."""
    count = 0

    def check(path, expected, actual):
        nonlocal count
        if isinstance(expected, dict) and isinstance(actual, dict):
            for key in sorted(expected.keys() | actual.keys()):
                check(path + '.' + str(key), expected.get(key), actual.get(key))
        elif isinstance(expected, list) and isinstance(actual, list):
            count += 1
            if len(expected) != len(actual):
                differences.append(dict(path=path + '.length', native=len(expected), python=len(actual)))
            for index, (left, right) in enumerate(zip(expected, actual)):
                check(f'{path}[{index}]', left, right)
        else:
            count += 1
            if expected != actual:
                differences.append(dict(path=path, native=expected, python=actual))

    for key in ('turn', 'sp'):
        check(prefix + '.' + key, native[key], python[key])
    for key in ('words', 'index'):
        check(prefix + '.rng.' + key, native['rng'][key], python['rng'][key])
    py_units = {(unit['team'], unit['char_id'], unit['identity']): unit
                for unit in python['units']}
    check(prefix + '.unit_count', len(native['units']), len(python['units']))
    for unit in native['units']:
        key = (unit['team'], unit['character'], unit['identity'])
        current = py_units.get(key)
        unit_path = prefix + f'.units.{key[0]}.{key[1]}.{key[2]}'
        if current is None:
            differences.append(dict(path=unit_path, native='present', python='missing'))
            continue
        for name, py_name in (('identity', 'identity'), ('grid', 'position'),
                              ('sequence', 'sequence'), ('hp', 'hp'),
                              ('current_costume', 'current_costume'),
                              ('reserved_costume', 'reserved_costume'),
                              ('last_action_turn', 'last_action_turn'),
                              ('critical_mode', 'critical_mode'), ('stats', 'stats'),
                              ('chain', 'chain'), ('last_damage', 'last_damage')):
            check(unit_path + '.' + name, unit[name], current[py_name])
        effects = []
        for effect in current['effects']:
            effects.append(dict(id=effect['id'], creator_character=effect['creator_character'],
                **{name: effect[name] for name in ('value', 'magic', 'turns', 'elapsed',
                    'added', 'consumed', 'duration_adjustment')},
                **({'creator_team': effect['creator_team']} if any(
                    'creator_team' in item for item in unit['effects']) else {})))
        native_effects = [{key: value for key, value in effect.items() if key != 'type'}
                          for effect in unit['effects']]
        check(unit_path + '.effects', native_effects, effects)
    return count


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--base', type=Path, default=BASE / 'action/frozen')
    parser.add_argument('--input', type=Path, default=BASE / 'bootstrap/input.private.json')
    args = parser.parse_args()
    native = json.loads((args.base / 'turn-output.private.json').read_text(encoding='utf-8-sig'))
    evidence = json.loads((args.base / 'source-index.json').read_text(encoding='utf-8-sig'))
    assert all(item['unchanged'] for item in evidence['unchanged_methods'].values())
    for token in ('0x0600125C', '0x0600125D', '0x0600125E', '0x0600125F',
                  '0x06001260', '0x06001080', '0x0600115D'):
        assert evidence['unchanged_methods'][token]['unchanged'], token
    data = json.loads(args.input.read_text(encoding='utf-8-sig'))
    inputs = input_from_export(data)
    priority_count = sum(len(actor.deck.priority_skill) for team in (inputs.blue, inputs.red)
                         for actor in team.actors)
    if priority_count:
        for token in ('0x06000881', '0x06000A59', '0x06000A68', '0x06000A6B',
                      '0x060011EA', '0x060012C1', '0x06001258', '0x06000779'):
            assert evidence['unchanged_methods'][token]['unchanged'], token
    battle = RecordingPvpBattle(default_tables(), inputs)
    outcome = battle.run(max_turns=200)
    phases = battle.phase_states
    actual_actions = [index for index, phase in enumerate(phases) if phase['phase'] == 'action']
    action_cursor = boundary_cursor = comparisons = 0
    boundaries = [phase for phase in phases if phase['phase'] == 'turn_return']
    differences, matches = [], []
    for number, observation in enumerate(native['observations']):
        phase = observation['phase']
        if phase == 'before_action':
            if action_cursor >= len(actual_actions):
                differences.append(dict(path=f'observation[{number}]', native='extra action', python='no action'))
                continue
            index = actual_actions[action_cursor]
            expected = phases[index - 1]['state']
            actor_id = phases[index]['actor']
            actor = next(unit for unit in expected['units'] if unit['identity'] == actor_id
                         and unit['team'] == phases[index]['actor_team'])
            selected_char = re.search(r'CharID:\s*(\d+)', observation['log'])
            selected_team = re.search(r'TeamType:\s*TT_(BLUE|RED)', observation['log'])
            comparisons += 2
            if selected_team is None or selected_team[1].lower() != actor['team']:
                differences.append(dict(path=f'observation[{number}].actor_team',
                    native=selected_team[1].lower() if selected_team else None,
                    python=actor['team']))
            if selected_char is None or int(selected_char[1]) != actor['char_id']:
                differences.append(dict(path=f'observation[{number}].actor',
                    native=int(selected_char[1]) if selected_char else None, python=actor['char_id']))
            action_cursor += 1
        elif phase == 'turn_return':
            if boundary_cursor >= len(boundaries):
                differences.append(dict(path=f'observation[{number}]', native='extra turn', python='no turn'))
                continue
            expected = boundaries[boundary_cursor]['state']
            boundary_cursor += 1
        else:
            raise ValueError('Unknown native observation phase: ' + phase)
        before = len(differences)
        comparisons += compare_native(observation['state'], expected,
                                      f'observation[{number}].{phase}', differences)
        matches.append(dict(observation=number, phase=phase, differences=len(differences) - before))
    if action_cursor != len(actual_actions):
        differences.append(dict(path='action_count', native=action_cursor, python=len(actual_actions)))
    if boundary_cursor != len(boundaries):
        differences.append(dict(path='turn_count', native=boundary_cursor, python=len(boundaries)))
    native_result = native['observations'][-1]['state']['result'] if native['observations'] else None
    expected_result = 1 if outcome.winner == 'blue' else 2
    comparisons += 2
    if not native['ended'] or native_result != expected_result:
        differences.append(dict(path='terminal_result', native=native_result,
                                python=expected_result, native_ended=native['ended']))
    report = dict(kind=__doc__.splitlines()[0], seed=data['seed'],
        actions_compared=action_cursor, turn_boundaries_compared=boundary_cursor,
        exact_comparisons=comparisons, difference_count=len(differences), passed=not differences,
        differences=differences, observations=matches,
        original_business_methods_verified=len(evidence['unchanged_methods']),
        original_client_sha256=evidence['client_sha256'],
        final_turn=outcome.final_turn, winner=outcome.winner,
        python_rng_draws=outcome.random_draws, game_requests=0, settlement_inputs=0,
        enabled_priority_skills=priority_count,
        initial_pre_controller_frame_compared=False,
        scope='Actual native125C-controlled preparation, targeting, skills/actions, effects, damage, death, SP, terminal state and observed PRNG words/index for this exact frozen input.',
        limitations=['One frozen input is not proof for all designs, teams, equipment, positions or seeds.',
            'External cache/design IO, display/statistics and logging observer boundaries are enumerated in source-index.json.',
            'Unobserved state fields and intra-action event sequences are not claimed by this phase comparison.'])
    (args.base / 'turn-parity.private.json').write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({key: value for key, value in report.items() if key not in
        ('differences', 'observations', 'scope', 'limitations')}, ensure_ascii=False))
    for difference in differences[:10]:
        print(json.dumps(difference, ensure_ascii=False))
    if differences:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
