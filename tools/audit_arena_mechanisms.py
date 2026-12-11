"""Audit every installed ordinary-PvP skill graph without any game requests.

Static reachability is configuration coverage, not proof of runtime parity.
Report those distinct claims explicitly and include summoned/death programs.
"""
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path
from types import SimpleNamespace as NS

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))
from battle_engine.effect_graph import resolve_effect_graph
from battle_engine.runtime import PvpBattle
from battle_engine.conditions import validate_condition
from game_catalog import default_tables


def audit():
    tables = default_tables()
    context = PvpBattle.__new__(PvpBattle)
    context.tables, context.settings, context.programs = tables, tables.get('BattleDefaultTable', 0), {}
    normal_type = {r.uniqueCharId for r in tables.rows('CharTable').values() if r.type == 0}
    costumes = [c for c in tables.rows('CostumeTable').values() if c.useUniqueCharId in normal_type]
    visited, classes, subtypes, pending, errors = set(), Counter(), defaultdict(set), [], []
    programs = 0
    for costume in costumes:
        maximum = max((k[1] for k in tables.rows('CostumeBurstTable') if k[0] == costume.id), default=0)
        nodes = [k[1] for k in tables.rows('CostumeNodeTable') if k[0] == costume.id]
        for group, level in tables.rows('SkillTable'):
            if group != costume.skillGroupId:
                continue
            for active, burst in (((), 0), (nodes, maximum)):
                pending.append((costume.id, level, active, burst))
    while pending:
        costume_id, level, active, burst = pending.pop(0)
        key = costume_id, level, tuple(active), burst
        if key in visited:
            continue
        visited.add(key)
        programs += 1
        try:
            graph = resolve_effect_graph(tables, NS(id=costume_id, level=level),
                active_node_ids=active, burst_level=burst)
            for definition in graph.walk():
                row = definition.row
                classes[row.classType] += 1
                subtypes[row.classType].add(row.subType)
                context.check_effect(row, conditional=definition.conditional, additional=definition.additional)
                if definition.condition is not None:
                    validate_condition(definition.condition)
                if row.classType == 'Summon':
                    char = tables.get('CharTable', int(row.buffValue))
                    pending.append((char.defaultCostumeId, 0, (), 0))
        except Exception as exc:
            errors.append({'costume': costume_id, 'level': level, 'burst': burst,
                           'error': f'{type(exc).__name__}: {exc}'})
    all_classes = sorted({r.classType for r in tables.rows('BuffTable').values()})
    return {'kind': 'installed design reachability and dispatch validation; NOT full-engine parity',
        'ordinary_costumes': len(costumes), 'configurations': programs,
        'costume_scope': 'all CharTable.type=0 designs, including story NPC and helper designs; not a release/ownership census',
        'reachable_class_count': len(classes), 'reachable_classes': dict(sorted(classes.items())),
        'reachable_subtypes': {k: sorted(v) for k,v in sorted(subtypes.items())},
        'table_class_count': len(all_classes),
        'table_classes_without_dispatch': sorted(set(all_classes) - PvpBattle.SUPPORTED),
        'errors': errors, 'error_count': len(errors), 'game_requests': 0}


if __name__ == '__main__':
    result = audit()
    destination = ROOT / 'local-validation/2026-11-16/arena-complete/dispatch-coverage.json'
    destination.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(result, ensure_ascii=False, indent=2))
    raise SystemExit(bool(result['errors']))
