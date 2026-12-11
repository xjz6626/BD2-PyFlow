"""Execute installed arena designs in synthetic, five-distinct-character teams.

No account, network, historical outcome or settlement is used. These are
integration exercises, not evidence of client event-by-event battle parity.
The separate mirror exercise deliberately stresses illegal five-copy teams.
"""
from collections import Counter
import argparse
from dataclasses import replace
import json
from pathlib import Path
import sys
from types import SimpleNamespace as NS

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'backend'), str(ROOT / 'tools')]
from battle_engine.inputs import TeamSource, PvpInput
from battle_engine.runtime import PvpBattle
from game_catalog import default_tables
from diagnose_battle_watchdogs import mirror_input

OUTPUT = ROOT / 'local-validation/2026-11-16/arena-complete/distinct-design-exercise.json'


def team(tables, costumes, team_number, enhanced, levels=None):
    actors, inventory = [], []
    for sequence, (costume, position) in enumerate(zip(costumes, (0, 2, 4, 6, 8)), 1):
        one = mirror_input(tables, costume.id, enhanced, count=1).blue.actors[0]
        costume_source = NS(**vars(one.costume))
        if levels is not None and costume.id in levels:
            costume_source.level = levels[costume.id]
        costume_source.inven_index = team_number * 100 + sequence
        character = NS(**vars(one.character))
        character.inven_index = team_number * 1000 + sequence
        actors.append(replace(one, character=character, costume=costume_source,
            deck=NS(position=position, sequence=sequence,
                costume_seq=(NS(costume_inven_index=costume_source.inven_index,
                                burst_level=costume_source.burst_level),)),
            available_costumes=(costume_source,)))
        inventory.append(costume_source)
    if len({tables.get('CostumeTable', c.id).useUniqueCharId for c in inventory}) != 5:
        raise ValueError('Five different characters are required')
    return TeamSource(tuple(actors), tuple(inventory), (), ())


def main(all_levels=False, output=None):
    tables = default_tables()
    chars = {row.uniqueCharId for row in tables.rows('CharTable').values() if row.type == 0}
    costumes = sorted((row for row in tables.rows('CostumeTable').values()
                       if row.useUniqueCharId in chars), key=lambda row: row.id)
    # Prefer ordinary low-ID attack programs; the chosen IDs are recorded.
    attackers, used = [], set()
    for costume in costumes:
        if costume.id >= 900000 or costume.useUniqueCharId in used:
            continue
        level = max(lv for group, lv in tables.rows('SkillTable') if group == costume.skillGroupId)
        skill = tables.get('SkillTable', (costume.skillGroupId, level))
        if any((effect := tables.get('BuffTable', buff_id)).buffApplyType == 0
               and effect.classType == 'DotDamage' for buff_id in skill.buffId):
            attackers.append(costume)
            used.add(costume.useUniqueCharId)
        if len(attackers) == 6:
            break
    if len(attackers) < 6:
        raise ValueError('Need six distinct ordinary attack designs for fixtures')
    cases, errors, event_types, effects = [], [], Counter(), set()
    for costume in costumes:
        allies = [costume] + [c for c in attackers if c.useUniqueCharId != costume.useUniqueCharId][:4]
        levels = sorted(level for group, level in tables.rows('SkillTable') if group == costume.skillGroupId)
        for level in (levels if all_levels else [max(levels)]):
            for enhanced in (False, True):
                try:
                    battle = PvpBattle(tables, PvpInput(20261116,
                        team(tables, allies, 1, enhanced, {costume.id: level}),
                        team(tables, attackers[:5], 2, enhanced)))
                    outcome = battle.run(max_turns=200)
                    event_types.update(e['kind'] for e in battle.trace)
                    effects.update(e['buff'] for e in battle.trace if e['kind'] == 'effect_start')
                    cases.append(dict(costume=costume.id, level=level, enhanced=enhanced,
                        winner=outcome.winner, turns=outcome.final_turn,
                        events=len(battle.trace), random_draws=outcome.random_draws))
                except Exception as error:
                    errors.append(dict(costume=costume.id, level=level, enhanced=enhanced,
                        error=f'{type(error).__name__}: {error}'))
    report = dict(kind=__doc__.splitlines()[0], synthetic=True, full_client_parity=False,
        all_skill_levels=all_levels, attempted=len(cases) + len(errors), terminal=len(cases), error_count=len(errors),
        errors=errors, five_distinct_characters_per_team=True,
        baseline_costumes=[c.id for c in attackers[:5]],
        effects_exercised=len(effects), class_coverage=sorted({tables.get('BuffTable', key).classType for key in effects}),
        events=dict(event_types), game_requests=0, cases=cases)
    output = Path(output) if output else (
        OUTPUT.with_name('distinct-all-levels-exercise.json') if all_levels else OUTPUT)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({key: value for key, value in report.items() if key != 'cases'}, ensure_ascii=False, indent=2))
    return bool(errors)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--all-levels', action='store_true')
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    raise SystemExit(main(args.all_levels, args.output))
