"""Audit completed-input replays after original-machine lifecycle corrections.

The historical calculation remains an observable legacy reference, never a
calculation input. The complete-machine125E terminal turn is one greater than
the old early-return implementation. Exact legacy equality is still reported;
the legacy equality checks stay visible. Current results are independently
checked against the original-client machine, rather than forced to old bugs.
"""
import hashlib
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'backend'), str(ROOT / 'tools')]

from game_catalog import default_tables
from verify_arena_complete_frozen import ALL_CASES, recompute

OUTPUT = ROOT / 'local-validation/2026-11-16/arena-complete/native-parity/frozen'
NATIVE = OUTPUT.parent / 'cases'


def main():
    OUTPUT.mkdir(parents=True, exist_ok=True)
    tables = default_tables()
    cases = []
    for source, completed in ALL_CASES:
        seed, (actual, repeat) = recompute(tables, ROOT / source)
        raw = json.dumps(actual, ensure_ascii=False, indent=2).encode('utf-8')
        (OUTPUT / f'seed{seed}-machine-recomputed.private.json').write_bytes(raw)
        # Only now load the previous calculation, after independent runs.
        old_raw = (ROOT / completed / 'calculation.private.json').read_bytes()
        old = json.loads(old_raw)
        outcome_changes = {key: dict(previous=old['outcome'].get(key), current=value)
                           for key, value in actual['outcome'].items()
                           if old['outcome'].get(key) != value}
        old_damage = [e for e in old['trace'] if e['kind'] in ('damage', 'reactive_damage')]
        new_damage = [e for e in actual['trace'] if e['kind'] in ('damage', 'reactive_damage')]
        current_turn = actual['outcome']['final_turn']
        old_turn = old['outcome']['final_turn']
        legacy_checks = dict(
            winner_survivors_hp_random_identical=all(
                value == old['outcome'].get(key) for key, value in actual['outcome'].items()
                if key != 'final_turn'),
            damage_events_identical=new_damage == old_damage,
            only_outcome_change_is_machine_final_turn=set(outcome_changes) == {'final_turn'},
            final_turn_advanced_by_original_125E=current_turn == old_turn + 1,
        )
        native_base = NATIVE / f'seed{seed}'
        comparison = subprocess.run([sys.executable, '-X', 'utf8',
            str(ROOT / 'tools/verify_native_battle_turn.py'),
            '--base', str(native_base / 'action'),
            '--input', str(native_base / 'bootstrap/input.private.json')],
            cwd=ROOT, capture_output=True, text=True, encoding='utf-8')
        native_parity = json.loads((native_base / 'action/turn-parity.private.json').read_text(
            encoding='utf-8-sig'))
        native = json.loads((native_base / 'action/turn-output.private.json').read_text(
            encoding='utf-8-sig'))
        final_state = native['observations'][-1]['state']
        native_hp = {(u['team'], u['character']): int(u['hp']) for u in final_state['units']}
        actual_hp = {(team, char): hp for team, char, hp in actual['outcome']['hp']}
        checks = dict(
            independent_runs_identical=actual == repeat,
            settlement_payload_identical=actual['finish'] == old['finish'],
            original_native_phase_comparison_passed=comparison.returncode == 0 and native_parity['passed'],
            original_native_final_hp_identical=native_hp == actual_hp,
            original_native_terminal_identical=all(actual['outcome'][key] == native_parity[key]
                for key in ('winner', 'final_turn')) and
                actual['outcome']['random_draws'] == native_parity['python_rng_draws'],
            final_turn_follows_last_executed_boundary=current_turn ==
                max(event['turn'] for event in actual['trace']) + 1,
        )
        cases.append(dict(seed=seed, checks=checks, legacy_checks=legacy_checks,
                          outcome_changes=outcome_changes,
                          native_evidence=str((native_base / 'action').relative_to(ROOT)),
                          native_comparisons=native_parity['exact_comparisons'],
                          legacy_outcome_identical=actual['outcome'] == old['outcome'],
                          legacy_trace_identical=actual['trace'] == old['trace'],
                          previous_events=len(old['trace']), current_events=len(actual['trace']),
                          calculation_sha256=hashlib.sha256(raw).hexdigest(),
                          original_calculation_sha256=hashlib.sha256(old_raw).hexdigest()))
    report = dict(kind=__doc__.splitlines()[0], cases=cases,
                  passed=all(all(case['checks'].values()) for case in cases),
                  original_machine_terminal_order='125E: E75 red/blue, SP red/blue, turn++, CheckBattleEnd',
                  historical_reference='previous Python calculations, not official per-event or HP oracle',
                  correction_scope='Original125E final-turn completion;1118 empty queue selects burst0 rather than owned maximum; confirmed-death ordering and chain lifecycle.',
                  original_evidence_overwritten=False, game_requests=0, game_mutations=0,
                  settlement_inputs=0, full_client_battle_parity=False)
    (OUTPUT / 'machine-migration.private.json').write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return not report['passed']


if __name__ == '__main__':
    raise SystemExit(main())
