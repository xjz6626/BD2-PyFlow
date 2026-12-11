"""Offline DeathTime comparison; no API clients and no settlement inputs."""
import argparse
import base64
import itertools
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'backend'), str(ROOT / 'backend/tests')]
from game_catalog import default_tables
from battle_engine.effects import EffectParameters, EffectState
from battle_engine.runtime import PvpBattle
from test_battle_runtime import unit

BASE = ROOT / 'local-validation/2026-11-16/webui-logic-replan/arena-engine'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--prepare', action='store_true')
    args = parser.parse_args()
    BASE.mkdir(parents=True, exist_ok=True)
    tables = default_tables()
    settings = tables.get('BattleDefaultTable', 0)
    if args.prepare:
        cases = []
        for value, level, elapsed in itertools.product((.1, .3, 1., 1.75), (1, 2, 4), (0, 1)):
            row = tables.get('BuffTable', settings.deathTimeBuffId)
            row.buffValue = value
            cases.append(dict(id=len(cases), value=value, initial_level=level,
                initial_elapsed=elapsed,
                row_pb=base64.b64encode(row.SerializeToString()).decode(),
                operations=['initial'] + ['tick'] * 12))
        (BASE/'death-time-input.private.json').write_text(json.dumps(cases), encoding='utf-8')
        print(json.dumps(dict(prepared=len(cases), game_requests=0)))
        return
    cases = json.loads((BASE/'death-time-output.private.json').read_text(encoding='utf-8-sig'))
    failures, comparisons = [], 0
    for case in cases['cases']:
        battle = PvpBattle.__new__(PvpBattle)
        battle.turn, battle.trace = 11, []
        row = tables.get('BuffTable', settings.deathTimeBuffId)
        row.buffValue = case['value']
        target = unit()
        effect = EffectState(row, EffectParameters.from_table(row), target,
                             elapsed=case['initial_elapsed'])
        for step in case['steps']:
            if step['op'] == 'initial':
                battle.change_death_time_stats(target, effect, case['initial_level'])
            else:
                battle.execute(target, effect)
            actual = dict(elapsed=effect.elapsed, attack=target.relative[3],
                magic=target.relative[4], defense=target.additive[5],
                magic_defense=target.additive[6])
            comparisons += len(actual)
            if any(actual[k] != step[k] for k in actual):
                failures.append(dict(case=case['id'], actual=actual, expected=step))
    report = dict(kind=cases['kind'], cases=len(cases['cases']), comparisons=comparisons,
                  failure_count=len(failures), failures=failures[:10], game_requests=0,
                  additional_original_il=dict(shield_vectors=len(cases['shield_cases']),
                                             zero_counter_no_context=cases['zero_counter_no_context']))
    (BASE/'death-time-parity.private.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    # Sanitized design-only vectors make the original-IL regression portable.
    (ROOT/'backend/tests/fixtures/death-time-vectors.json').write_text(
        json.dumps(cases, indent=2), encoding='utf-8')
    print(json.dumps(report, indent=2))
    if failures:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
