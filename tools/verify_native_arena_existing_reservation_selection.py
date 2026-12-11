"""Validate explicit manager1046 existing-reserve vectors without game IO."""
import argparse
import json
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base', type=Path, default=Path(
        'local-validation/2026-11-16/arena-complete/special/existing-reservation-selection'))
    parser.add_argument('--require-fallback103', action='store_true')
    args = parser.parse_args()
    data = json.loads((args.base / 'selection-vectors.private.json').read_text(encoding='utf-8-sig'))
    comparisons, differences = 0, []

    def check(label, actual, expected):
        nonlocal comparisons
        comparisons += 1
        if actual != expected:
            differences.append(dict(label=label, actual=actual, expected=expected))

    check('request count', data['game_requests'], 0)
    check('settlement inputs', data['settlement_inputs'], 0)
    check('native vector count', len(data['vectors']), 20)
    for token, entry in data['retained_original_methods'].items():
        check(token + ' original IL', entry['unchanged'], True)
    fallback_seen = False
    for index, row in enumerate(data['vectors']):
        label = f"[{index}] {row['team']} {row['condition']} old-reserve={row['has_reservation']}"
        check(label + ' executed', row['success'], True)
        if not row['success']:
            continue
        check(label + ' machine unchanged', row['machine_unchanged'], True)
        before, after = row['before'], row['after']
        if row['has_reservation'] or row['condition'] != 'alive':
            check(label + ' failed selection preserves complete observed state', after, before)
        else:
            check(label + ' selected costume', after['reserved_costume'], row['queued_costume'])
            check(label + ' current costume', after['current_costume'], row['queued_costume'])
            check(label + ' display hints do not pay SP', after['current_sp'], before['current_sp'])
            expected_queue = ((before['queue_index'] + 1) % row['queue_count']
                              if row['queue_inventory_positive'] and row['queue_count'] else before['queue_index'])
            check(label + ' queue advances only on actual queued selection', after['queue_index'], expected_queue)
        if (row['team'] == 'red' and row['old_costume'] == 103
                and not row['queue_count'] and row['candidate_owned_burst'] == 3):
            fallback_seen = True
            check(label + ' fallback keeps current burst zero', after['current_burst'], 0)
            check(label + ' fallback original current cost', after['current_charged_cost'], 1)
            check(label + ' fallback adds no burst SP', after['burst_reserved'], 0)
            if not row['has_reservation'] and row['condition'] == 'alive':
                check(label + ' fallback reserves base cost only', after['regular_reserved'], 1)
    if args.require_fallback103:
        check('real5521 red14 owned-burst3 fallback observed', fallback_seen, True)
    report = dict(kind=__doc__.splitlines()[0], native_vectors=len(data['vectors']),
        retained_original_methods=len(data['retained_original_methods']),
        comparisons=comparisons, difference_count=len(differences), differences=differences,
        passed=not differences, fallback103_observed=fallback_seen,
        game_requests=0, full_outer_preprocess_clear_proven=False,
        scope='Direct original1046/1118 on independent native manager plays; external outer clear/UI replay is not inferred.')
    (args.base / 'selection-parity.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({key: value for key, value in report.items() if key != 'differences'}, ensure_ascii=False))
    if differences:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
