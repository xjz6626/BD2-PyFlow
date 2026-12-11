"""Synthetic integration exercise using installed designs, no game account.

This is NOT original-client battle differential or online acceptance. Each
mirror fixture uses five copies of a costume solely to exercise its lifetime,
summons and repeated effects in a deterministic whole-battle execution.
"""
import argparse
from collections import Counter
import json
from pathlib import Path
import sys
from types import SimpleNamespace as NS

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))
from game_catalog import default_tables
from battle_engine.inputs import ActorSource, TeamSource, PvpInput
from battle_engine.runtime import PvpBattle


def run(limit=0):
    tables = default_tables()
    chars = {r.uniqueCharId: r for r in tables.rows('CharTable').values() if r.type == 0}
    costumes = sorted((c for c in tables.rows('CostumeTable').values()
                       if c.useUniqueCharId in chars), key=lambda c:c.id)
    cases, errors, event_types, effects = [], [], Counter(), Counter()
    for costume in costumes[:limit or None]:
        levels = [level for group,level in tables.rows('SkillTable') if group == costume.skillGroupId]
        for enhanced in (False, True):
            level = max(levels)
            burst = max((k[1] for k in tables.rows('CostumeBurstTable') if k[0] == costume.id), default=0) if enhanced else 0
            nodes = tuple(k[1] for k in tables.rows('CostumeNodeTable') if k[0] == costume.id) if enhanced else ()
            char = chars[costume.useUniqueCharId]
            growth = tables.get('CharGrowthTable', char.charGrowthId)
            hero_level = max(lv for group, lv in tables.rows('CharLevelTable')
                             if group == growth.charLevelGroupId)
            def source(team_index):
                cs = tuple(NS(id=costume.id, level=level, inven_index=team_index*100+i,
                    potential_id=nodes, potential_lock_id=(), burst_level=burst) for i in range(1,6))
                actors = tuple(ActorSource(NS(id=char.id, level=hero_level, inven_index=team_index*1000+i),
                    cs[i-1], (), NS(position=p, sequence=i, costume_seq=()), costume.id, (cs[i-1],))
                    for i,p in enumerate((0,2,4,6,8),1))
                # One inventory entry avoids inventing five copies of potential stats.
                return TeamSource(actors, (cs[0],), (), ())
            try:
                battle = PvpBattle(tables, PvpInput(20261116, source(1), source(2)))
                outcome = battle.run(max_turns=200)
                event_types.update(event['kind'] for event in battle.trace)
                effects.update(event['buff'] for event in battle.trace if event['kind']=='effect_start')
                cases.append({'costume': costume.id, 'enhanced': enhanced, 'hero_level': hero_level, 'turns': outcome.final_turn,
                              'winner': outcome.winner, 'events': len(battle.trace), 'rng': outcome.random_draws})
            except Exception as exc:
                errors.append({'costume': costume.id, 'enhanced': enhanced, 'error': f'{type(exc).__name__}: {exc}'})
    report = {'kind': __doc__.splitlines()[0], 'synthetic': True, 'full_client_parity': False,
        'cases': len(cases), 'errors': errors, 'error_count': len(errors),
        'events': dict(event_types), 'effects_exercised': len(effects),
        'class_coverage': sorted({tables.get('BuffTable', key).classType for key in effects}),
        'game_requests': 0, 'details': cases}
    output = ROOT / 'local-validation/2026-11-16/arena-complete/design-exercise.json'
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({k:v for k,v in report.items() if k != 'details'}, ensure_ascii=False, indent=2))
    return bool(errors)


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--limit', type=int, default=0)
    raise SystemExit(run(p.parse_args().limit))
