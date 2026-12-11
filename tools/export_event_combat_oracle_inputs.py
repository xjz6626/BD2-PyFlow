"""Export current design rows and computation-only event/MH oracle cases.

No account, transport, captured BattleStart or BattleEnd is loaded. Expected
attributes are Python calculations used only as native-IL comparison targets.
"""
import argparse
from dataclasses import asdict
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))
sys.path.insert(0, str(ROOT / 'tools'))
from export_native_battle_bootstrap_inputs import TABLE_NAMES, encoded
from battle_engine.monster_hunt import MonsterHuntChange, MonsterHuntMechanics
from battle_engine.pve_rules import RuleUnit, enemy_stats, validate_deck
from game_catalog import NameCatalog, DATA


def export(output, *, all_hunts=False, party_source=None):
    tables = NameCatalog().tables
    names = (*TABLE_NAMES, 'MonsterHuntTable', 'MonsterHuntBattleTable', 'MonsterHuntPartsTable',
             'MonsterHuntSkillConditionTable', 'MonsterHuntChangeTable', 'GuildRaidDefaultTable')
    designs = {name: [dict(encoded(row), key=list(key) if isinstance(key, tuple) else [key])
                     for key, row in tables.rows(name).items()] for name in names}
    cases = []
    selected = []
    # Difficulty is a design GROUP, never a stage-number threshold. Keep the
    # old three normal samples in order, then add the real challenge group.
    for group_id in (1, 2):
        stages = sorted((row for row in tables.rows('PackEventBattleTable').values()
                         if row.groupId == group_id), key=lambda row: row.id)
        if not stages:
            raise ValueError('Current event comparison group is absent')
        indices = sorted({0, min(10, len(stages)-1), len(stages)-1})
        selected.extend(stages[index] for index in indices)
    for stage in selected:
        deck = validate_deck(tables.pack_row('BattleDeckTable', stage.battleDeckId, pack_id='common'))
        cases.append(dict(mode='PackEventBattle', deck=encoded(deck), group_id=stage.groupId,
                          stage_id=stage.id, hunt_id=0, level=0,
                          comparison_only=[enemy_stats(tables, deck, i) for i in range(len(deck.charId))]))
    for ident in (sorted(tables.rows('MonsterHuntTable')) if all_hunts else (1, 76, 77)):
        hunt = tables.get('MonsterHuntTable', ident)
        deck = validate_deck(tables.pack_row('BattleDeckTable', hunt.battleDeckId, pack_id='common'))
        for level in sorted({1, 2, hunt.stage2Level, hunt.stage2Level + 1, hunt.stage3Level, hunt.stage3Level + 1}):
            if level < 1:
                continue
            model = MonsterHuntMechanics(tables, hunt, deck, level)
            linked = {p.bossBodyPosition for p in model.linked}
            case = dict(mode='MonsterHunt', deck=encoded(deck), hunt_id=ident, level=level,
                              comparison_only_body=asdict(model.stats), body_position=model.body.bossBodyPosition,
                              comparison_only=[model.stats.values if deck.position[i] in linked else enemy_stats(tables, deck, i)
                                               for i in range(len(deck.charId))])
            if model.change is not None:
                controller = MonsterHuntChange(model.change)
                steps = []
                # Computation-only inputs exercise exact threshold, throttle,
                # deferred transformation and the post-change damage factor.
                for op, turn, action, chain in [('action', 1, 0, 24), ('action', 1, 1, 25),
                        ('action', 1, 2, 25), ('end', 1, 0, 25), ('begin', 2, 0, 25),
                        ('action', 2, 0, 25), ('end', 2, 0, 25), ('begin', 3, 0, 25),
                        ('action', 3, 0, 25), ('begin', 4, 0, 25), ('action', 4, 0, 25)]:
                    red = [RuleUnit(char_id=deck.charId[i], unique_char_id=deck.charId[i], element=0,
                        hp=model.hp, max_hp=model.max_hp, position=deck.position[i],
                        accumulated_chain=chain, is_body=deck.position[i] == model.body.bossBodyPosition)
                        for i in range(len(deck.charId))]
                    if op == 'action':
                        changed = controller.try_trigger(red, [], turn=turn, blue_sp=0, action_index=action)
                    elif op == 'end':
                        controller.finish_turn(turn); changed = None
                    else:
                        changed = controller.begin_turn()
                    steps.append(dict(op=op, turn=turn, action=action, chain=chain,
                        comparison_only=dict(controller.snapshot(), triggered=changed,
                            damage_multiplier=controller.damage_multiplier)))
                case['change_steps'] = steps
            cases.append(case)
    result = dict(kind='Current-design computation-only PvE oracle input', game_requests=0, settlement_inputs=0,
                  descriptor_sha256=hashlib.sha256((DATA / 'current-design-protocol.pb').read_bytes()).hexdigest(),
                  tables=designs, cases=cases)
    if party_source is not None:
        source = json.loads(party_source.read_text(encoding='utf-8-sig'))
        # Explicit offline loadout, copied from pre-battle OWN records only.
        # No opponent, matching seed, current round, or settlement is imported.
        own = next(team for team in source['teams'] if team['name'] == 'blue')
        own_messages = ('CharInfo', 'CostumeInfo', 'EquipInfo', 'CharAwakeInfo')
        result['party'] = dict(actors=own['actors'], inventory=own['inventory'], buffs=own['buffs'],
            raw_messages={name: source['raw_messages'][name] for name in own_messages},
            provenance='Explicit frozen offline loadout; not a current account-state observation')
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, separators=(',', ':')), encoding='utf-8')
    return dict(cases=len(cases), tables={name: len(rows) for name, rows in designs.items()}, game_requests=0)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=ROOT / 'local-validation/2026-11-17/event-combat/native/input.private.json')
    parser.add_argument('--all-hunts', action='store_true', help='Compare every current monster design at its actual stage boundaries')
    parser.add_argument('--party-source', type=Path, help='Explicit frozen native bootstrap JSON; copy only own records for offline execution')
    args = parser.parse_args()
    print(json.dumps(export(args.output, all_hunts=args.all_hunts, party_source=args.party_source), ensure_ascii=False))
