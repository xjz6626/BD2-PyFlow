"""Compare whole native107B after real F0C initialization with production act."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))
sys.path.insert(0, str(ROOT))
from tools.arena_native_state import input_from_export
from battle_engine.runtime import PvpBattle
from game_catalog import default_tables

BASE = ROOT / 'local-validation/2026-11-16/arena-complete/native-parity/action/frozen'


def main():
    native = json.loads((BASE / 'normal-output.private.json').read_text(encoding='utf-8-sig'))
    data = json.loads((BASE.parents[1] / 'bootstrap/input.private.json').read_text(encoding='utf-8-sig'))
    battle = PvpBattle(default_tables(), input_from_export(data))
    differences, fields_compared = [], 0
    def compare_units(phase):
        nonlocal fields_compared
        for expected in native[phase]:
            owner = next(u for u in battle.teams[expected['team']] if u.char_id == expected['character'])
            actual = dict(hp=owner.hp, chain=owner.chain, last_damage=owner.last_damage,
                          grid=owner.position, sequence=owner.sequence,
                          identity=owner.identity, current_costume=owner.skill_state.current_costume,
                          reserved_costume=owner.selected_skill[0].id if owner.selected_skill else 0,
                          critical_mode=int(owner.critical_mode),
                          stats=[owner.get_stat(stat) for stat in range(1, 11)])
            for key, value in actual.items():
                fields_compared += len(value) if isinstance(value, list) else 1
                if value != expected[key]:
                    differences.append(dict(phase=phase, team=owner.team,
                        character=owner.char_id, field=key, native=expected[key], python=value))
            if [e.row.id for e in owner.effects] != [e['id'] for e in expected['effects']]:
                differences.append(dict(phase=phase, team=owner.team, character=owner.char_id, field='effects'))
    compare_units('before')
    actor = next(u for u in battle.teams[native['actor']['team']] if u.char_id == native['actor']['character'])
    targets = [next(u for u in battle.teams[choice['team']] if u.char_id == choice['character'])
               for choice in native['targets']]
    battle.targets = lambda _: targets
    battle.act(actor)
    compare_units('after')
    state = battle.rng.snapshot()
    words = next(row['value'] for row in native['rng'] if row['type'] == 'System.UInt64[]')
    index = next(row['value'] for row in native['rng'] if row['type'] == 'System.UInt32')
    for key, actual, expected in (('rng.words', list(state.words), words), ('rng.index', state.index, index)):
        if actual != expected:
            differences.append(dict(field=key, python=actual, native=expected))
    report = dict(kind=__doc__, units=10, unit_phase_fields=fields_compared,
        native_initial_stats_compared=native['initialization']['attributes_compared'],
        native_initial_stats_differences=native['initialization']['attribute_differences'],
        rng_words_compared=16, rng_index_compared=True, python_rng_draws=state.draws,
        difference_count=len(differences), differences=differences,
        game_requests=0, settlement_inputs=0, limitations=native['limitations'])
    (BASE / 'normal-parity.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({k: v for k, v in report.items() if k not in ('limitations', 'differences')}))
    if differences:
        print(json.dumps(differences[:3], ensure_ascii=False, indent=2))
        raise SystemExit(1)


if __name__ == '__main__':
    main()
