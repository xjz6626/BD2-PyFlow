"""Resolve every installed CharTable.type=0 skill configuration, offline.

Reachability is an inventory/configuration check, not an execution or client
parity claim. Shared owned-costume ordering is covered by focused unit tests;
this exhaustive pass uses all nodes and the maximum breakthrough per costume.
CharTable.type=0 also includes NPC/helper designs; this is not a playable roster.
"""
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))
from battle_engine.effect_graph import resolve_effect_graph
from battle_engine.tables import DesignTables


def main():
    source = ROOT / 'local-validation/2026-11-15/all-interfaces'
    base = ROOT / 'local-validation/2026-11-16/arena-complete/graphs'
    tables = DesignTables(source / 'design-db', source / 'current-design-protocol.pb')
    ordinary_type_zero = {r.uniqueCharId for r in tables.rows('CharTable').values() if r.type == 0}
    costumes = [r for r in tables.rows('CostumeTable').values() if r.useUniqueCharId in ordinary_type_zero]
    programs, slots, edges, classes, subtypes, effects, failures = 0, 0, 0, Counter(), defaultdict(set), set(), []
    runtime, runtime_failures = None, []
    if '--runtime' in sys.argv:
        from battle_engine.runtime import PvpBattle
        from battle_engine.conditions import validate_condition
        runtime = PvpBattle.__new__(PvpBattle)
        runtime.tables, runtime.settings = tables, tables.get('BattleDefaultTable', 0)
    for costume in costumes:
        levels = sorted(k[1] for k in tables.rows('SkillTable') if k[0] == costume.skillGroupId)
        nodes = [k[1] for k in tables.rows('CostumeNodeTable') if k[0] == costume.id]
        burst = max((k[1] for k in tables.rows('CostumeBurstTable') if k[0] == costume.id), default=0)
        for level in levels:
            try:
                graph = resolve_effect_graph(tables, SimpleNamespace(id=costume.id, level=level),
                    active_node_ids=nodes, burst_level=burst)
                programs += 1
                slots += len(graph.roots)
                for definition in graph.walk():
                    row = definition.row
                    if row.id in effects:
                        continue
                    effects.add(row.id)
                    classes[row.classType] += 1
                    subtypes[row.classType].add(row.subType)
                    edges += int(definition.additional is not None) + int(definition.conditional is not None)
                    if runtime is not None:
                        try:
                            runtime.check_effect(row, additional=definition.additional,
                                conditional=definition.conditional)
                            if definition.condition is not None:
                                validate_condition(definition.condition)
                        except Exception as exc:
                            runtime_failures.append({'effect': row.id, 'kind': row.classType, 'error': str(exc)})
            except Exception as exc:
                failures.append({'costume': costume.id, 'level': level, 'error': str(exc)})
    report = {'kind': 'all installed CharTable.type=0 costume skill levels (including NPC/helpers), all potential nodes, maximum burst',
        'costumes': len(costumes), 'programs': programs, 'root_slots': slots,
        'unique_effects': len(effects), 'child_edges': edges, 'classes': dict(classes),
        'subtypes': {k: sorted(v) for k, v in subtypes.items()}, 'errors': failures, 'network_requests': 0}
    base.mkdir(parents=True, exist_ok=True)
    (base / 'reachability.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps({k: report[k] for k in ('costumes', 'programs', 'root_slots', 'unique_effects', 'child_edges', 'errors', 'network_requests')}))
    if runtime is not None:
        closure = {'kind': 'runtime static effect/condition support against reachable installed CharTable.type=0 designs including NPC/helpers; not execution parity',
                   'effect_ids': len(effects), 'failures': runtime_failures, 'network_requests': 0}
        (base / 'runtime-static-closure.json').write_text(json.dumps(closure, indent=2), encoding='utf-8')
        print(json.dumps(closure))
    if failures or runtime_failures:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
