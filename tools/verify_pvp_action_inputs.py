"""Exercise new runtime primitives on pre-match data only; not a battle."""
import json
import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))
import protos_pb2 as pb
from battle_engine.inputs import PvpInput
from battle_engine.tables import DesignTables
from battle_engine.skills import resolve_skill
from battle_engine.targeting import ActionUnit, main_target, range_indices, next_actor


def main():
    base = ROOT / 'local-validation/2026-11-15/battle-engine'
    tables = DesignTables(ROOT / 'local-validation/2026-11-15/all-interfaces/design-db',
                          ROOT / 'local-validation/2026-11-15/all-interfaces/current-design-protocol.pb')
    names = ['PvpBattleMatching', 'PvpBattleDeckInfo', 'CharInfo', 'CostumeInfo', 'EquipInfo', 'CharAwakeInfo']
    snapshot = PvpInput.from_messages(tables, *[getattr(pb, n + 'Response').FromString(
        (base / (n + '.input.private.pb')).read_bytes()) for n in names])
    results = []
    for name, other in (('blue', 'red'), ('red', 'blue')):
        # Geometry probes deliberately use alive markers, not pretend HP stats.
        enemy = [None] * 12
        for actor in getattr(snapshot, other).actors:
            enemy[actor.deck.position] = ActionUnit(actor.character.id, 1)
        actors = getattr(snapshot, name).actors
        queue = [ActionUnit(a.character.id, 1) for a in actors]
        order = []
        index = 0
        while True:
            unit, index = next_actor(queue, 1, index)
            if unit is None:
                break
            order.append(unit.identity)
            unit.last_action_turn = 1
        assert order == [a.character.id for a in actors]
        for actor in actors:
            choices = {s.costume_inven_index: s.burst_level for s in actor.deck.costume_seq}
            for costume in actor.available_costumes:
                # 0x06000ED6: empty queue uses owned burst; a configured queue
                # caps the selected burst by ownership. D79 alone is insufficient.
                burst_level = (min(choices[costume.inven_index], costume.burst_level)
                               if choices else costume.burst_level)
                config = resolve_skill(tables, costume, active_node_ids=list(costume.potential_id),
                    burst_level=burst_level, dynamic_sp_adjustment=0,
                    dynamic_cooldown_decrease=0)
                targets = []
                for skip in (False, True):
                    main = main_target(enemy, actor.deck.position % 3, skip=skip)
                    targets.append(range_indices(main, config.attack_range,
                                   config.attack_range_count, red=name == 'red'))
                results.append({'team': name, 'costume_id': costume.id,
                    'active_node_ids': list(costume.potential_id), 'burst_level': burst_level,
                    'resolved_configuration': {**vars(config), 'action': vars(config.action)},
                    'front_and_skip_geometry_probes': targets})
    report = {'kind': 'real pre-match configuration and geometry probes; no effects or full battle',
              'seed': snapshot.seed, 'profiles': len(results), 'results': results,
              'dynamic_modifiers': 'explicit zero for pre-buff probe only',
              'full_battles': 0, 'game_requests': 0, 'settlement_packets_read': 0}
    (base / 'action-input-validation.private.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps({k: report[k] for k in ('kind', 'profiles', 'full_battles', 'game_requests', 'settlement_packets_read')}))


if __name__ == '__main__':
    main()
