"""Freeze design-only vectors and compare skill/effect modifiers to original IL.

No pre-match packets, game process, session data, network, or settlement data
are needed. The oracle is a private copy with four explicit table accessors.
"""
import base64
import json
import sys
from dataclasses import astuple
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))
from battle_engine.effects import burst_parameters
from battle_engine.skills import resolve_skill
from battle_engine.tables import DesignTables


def main():
    base = ROOT / 'local-validation/2026-11-16/arena-complete/graphs'
    source = ROOT / 'local-validation/2026-11-15/all-interfaces'
    tables = DesignTables(source / 'design-db', source / 'current-design-protocol.pb')
    playable = {r.uniqueCharId for r in tables.rows('CharTable').values() if r.type == 0}
    costumes = [c for c in tables.rows('CostumeTable').values() if c.useUniqueCharId in playable]
    if '--prepare' in sys.argv:
        data = {}
        for dest, name in (('buffs', 'BuffTable'), ('nodes', 'CostumeNodeTable'),
                           ('bursts', 'CostumeBurstTable'), ('areas', 'BattleFieldBuffTable')):
            data[dest] = [{'key': list(key) if isinstance(key, tuple) else [key],
                           'pb': base64.b64encode(row.SerializeToString()).decode()}
                          for key, row in tables.rows(name).items()]
        data['cases'] = cases = []
        for costume in costumes:
            levels = sorted(k[1] for k in tables.rows('SkillTable') if k[0] == costume.skillGroupId)
            active = [k[1] for k in tables.rows('CostumeNodeTable') if k[0] == costume.id]
            maximum = max((k[1] for k in tables.rows('CostumeBurstTable') if k[0] == costume.id), default=0)
            for level in levels:
                skill = tables.get('SkillTable', (costume.skillGroupId, level))
                for nodes, burst, dynamic_cd in (([], 0, 0), (active, maximum, 0),
                                                  (active, maximum, 100)):
                    cases.append({'id': len(cases), 'costume': costume.id, 'level': level,
                        'skill': base64.b64encode(skill.SerializeToString()).decode(),
                        'active': nodes, 'burst': burst, 'dynamic_cd': dynamic_cd})
        (base / 'configuration-input.json').write_text(json.dumps(data), encoding='utf-8')
        print(json.dumps({'cases': len(cases), 'network_requests': 0}))
        return
    data = json.loads((base / 'configuration-input.json').read_text(encoding='utf-8'))
    oracle = json.loads((base / 'configuration-output.json').read_text(encoding='utf-8-sig'))
    failures, comparisons = [], 0
    for case, expected in zip(data['cases'], oracle['cases'], strict=True):
        costume = SimpleNamespace(id=case['costume'], level=case['level'])
        config = resolve_skill(tables, costume, active_node_ids=case['active'],
            burst_level=case['burst'], dynamic_sp_adjustment=0,
            dynamic_cooldown_decrease=case['dynamic_cd'])
        values = [config.action.cooldown, config.action.eligibility_sp - config.action.burst_sp,
                  config.action.charged_sp, config.attack_range, config.attack_range_count]
        comparisons += len(values)
        if values != expected['values']:
            failures.append({'case': case['id'], 'actual': values, 'expected': expected['values']})
        # Sum original 312D-generated deltas in the original descending level
        # order, checking every channel/index (including unused indices).
        for index in range(5):
            for channel_index, child in enumerate(('', 'add', 'condition')):
                sums = [0.0, 0.0, 0, 0, 0, 0]
                for node in expected['modifiers']:
                    if node['orders'][channel_index] == index:
                        for offset in range(6):
                            sums[offset] += node['values'][channel_index * 6 + offset]
                actual = astuple(burst_parameters(tables, costume, index, case['burst'], child=child))
                comparisons += 6
                if tuple(sums) != actual:
                    failures.append({'case': case['id'], 'index': index, 'channel': child,
                                     'actual': actual, 'expected': sums})
    report = {'oracle': oracle['oracle'], 'cases': len(data['cases']), 'comparisons': comparisons,
              'failure_count': len(failures), 'failures': failures[:20], 'network_requests': 0}
    (base / 'configuration-parity.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(report, ensure_ascii=False))
    if failures:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
