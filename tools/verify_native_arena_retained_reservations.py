"""Check the explicitly scoped original-IL reservation vectors, offline."""
import argparse
import json
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', type=Path, default=Path(
        'local-validation/2026-11-16/arena-complete/special/reservation-native/'
        'retained-reservations.private.json'))
    parser.add_argument('--output', type=Path, default=Path(
        'local-validation/2026-11-16/arena-complete/special/reservation-native/'
        'retained-reservations-parity.json'))
    args = parser.parse_args()
    data = json.loads(args.input.read_text(encoding='utf-8-sig'))
    comparisons, failures = 0, []

    def check(label, actual, expected):
        nonlocal comparisons
        comparisons += 1
        if actual != expected:
            failures.append(dict(label=label, actual=actual, expected=expected))

    check('machine selector', data['machine_display_selector'], False)
    check('no requests', data['game_requests'], 0)
    check('no settlement inputs', data['settlement_inputs'], 0)
    check('charge vector count', len(data['native_vectors']), 24)
    check('remaining vector count', len(data['remaining_sp_vectors']), 16)
    check('nonzero burst vector count', len(data['burst_vectors']), 48)
    for token, method in data['retained_original_methods'].items():
        check(token + ' original IL', method['unchanged'], True)
    for index, row in enumerate(data['native_vectors']):
        label = f"charge[{index}] {row['team']} active={row['active_team']} {row['condition']}"
        check(label + ' executed', row['success'], True)
        if not row['success']:
            continue
        condition = row['condition']
        cancel = row['team'] == 'blue' and condition in ('silenced', 'insufficient_sp')
        skip = condition in ('stunned', 'dead')
        check(label + ' reservation', row['output_reserved_costume'],
              0 if cancel else row['input_reserved_costume'])
        expected_cost = row['baseline_cost'] + (
            data['dynamic_cost_row']['value'] if condition == 'dynamic_cost' else 0)
        check(label + ' dynamic current cost', row['current_cost'], expected_cost)
        expected_sp = row['before']['current'] if skip or cancel else max(
            0, row['before']['current'] - row['current_cost'])
        check(label + ' charge', row['after_per_unit_charge']['current'], expected_sp)
        check(label + ' flush preserves charge', row['after_final_empty_flush']['current'], expected_sp)
        check(label + ' final burst', row['after_final_empty_flush']['last_burst'], 0)
        check(label + ' final regular reservations', row['after_final_empty_flush']['reserved'], 0)
        check(label + ' final burst reservations', row['after_final_empty_flush']['reserved_burst'], 0)
    for index, row in enumerate(data['remaining_sp_vectors']):
        label = f"remaining[{index}] {row['team']} active={row['active_team']} dead={row['first_dead']}"
        check(label + ' executed and fixture assertion', row['success'], True)
        if not row['success']:
            continue
        check(label + ' first recipient', row['first_assigned'], row['balance'])
        check(label + ' second unchanged', row['second_assigned'], 7)
        check(label + ' amount spent', row['spent'], row['balance'])
        check(label + ' final SP', row['after']['current'], 0)
    for index, row in enumerate(data['burst_vectors']):
        label = f"burst[{index}] active={row['active_team']} level={row['requested_level']} {row['balance_kind']}"
        check(label + ' executed and fixture assertion', row['success'], True)
        if not row['success']:
            continue
        level, adjustment = row['burst_level'], -row['negative_adjustment_count']
        # Native fixture3802 has base SP2 and each original burst row adds1.
        # Three distinct real negative rows each contribute-1 when active.
        check(label + ' native burst level', level, row['requested_level'])
        check(label + ' real burst surcharge', row['surcharge'], level)
        check(label + ' live negative effects', row['native_dynamic_adjustment'], adjustment)
        check(label + ' total cost clamps after burst', row['charged_cost'], max(0, 2 + level + adjustment))
        eligibility = max(0, 2 + adjustment) + level
        check(label + ' eligibility adds burst after clamp', row['eligibility'], eligibility)
        allowed = row['balance'] >= eligibility
        check(label + ' blue qualification', row['allowed'], allowed)
        check(label + ' blue reservation', row['output_reserved_costume'], 3802 if allowed else 0)
        charge = max(0, row['charged_cost'] - level) + level if allowed else 0
        check(label + ' independent regular/burst clamp', row['expected_charge'], charge)
        check(label + ' actual payment', row['after_per_unit_charge']['current'], max(0, row['balance'] - charge))
        check(label + ' per-unit burst accounting', row['after_per_unit_charge']['last_burst'], level if allowed else 7)
        check(label + ' final empty flush last burst', row['after_final_empty_flush']['last_burst'], 0)
        check(label + ' final empty flush current SP', row['after_final_empty_flush']['current'], max(0, row['balance'] - charge))
    report = dict(kind=__doc__.splitlines()[0], charging_vectors=24,
        remaining_sp_vectors=16, nonzero_burst_vectors=48, retained_original_methods=len(data['retained_original_methods']),
        comparisons=comparisons, failures=failures, passed=not failures,
        game_requests=0, full_battle_equivalence=False,
        limitations=['Explicit retained-reservation and effect-state inputs; no queue selection or playback proof.',
                     'Nonzero burst vectors use original blue costume3802 levels1/3; other burst programs are not exhaustively covered.'])
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({key: value for key, value in report.items() if key not in ('failures', 'limitations')},
                     ensure_ascii=False))
    if failures:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
