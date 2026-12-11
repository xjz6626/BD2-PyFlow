"""Offline validation of current ordinary summon designs and real dispatch.

No match input, captured battle result, HTTP client, or game process is used.
The supplied local design snapshots are the only external data source.
"""
import argparse
from dataclasses import astuple
import json
from pathlib import Path
import sys
from types import SimpleNamespace as NS

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))
from battle_engine.actions import SkillState, TeamSP
from battle_engine.combatant import Combatant
from battle_engine.effects import EffectDefinition, EffectParameters, EffectState
from battle_engine.numeric import client_round
from battle_engine.random import BattleRandom
from battle_engine.runtime import PvpBattle
from battle_engine.special_effects import perform_summon, validate_special_effect
from battle_engine.stats import base_stats
from battle_engine.tables import DesignTables


def battle_context(tables):
    b = PvpBattle.__new__(PvpBattle)
    b.tables, b.settings = tables, tables.get('BattleDefaultTable', 0)
    b.turn, b.trace = 3, []
    b.rng = BattleRandom(17)
    b.programs, b.shared_potential = {}, {}
    b.teams = {'blue': [], 'red': []}
    b.grids = {'blue': [None] * 12, 'red': [None] * 12}
    b.sp = {team: TeamSP(10, b.settings.spMaxCount) for team in b.teams}
    character = next(c for c in tables.rows('CharTable').values()
                     if c.type == 0 and c.defaultCostumeId in tables.rows('CostumeTable')
                     and (tables.get('CharGrowthTable', c.charGrowthId).charLevelGroupId, 30)
                     in tables.rows('CharLevelTable'))
    ct = tables.get('CostumeTable', character.defaultCostumeId)
    native = astuple(base_stats(tables, character.id, 30))
    attributes = tuple(v if i < 3 else client_round(v * 0.009999999776482582, 4)
                       for i, v in enumerate(native))
    for identity, team, position in ((1, 'blue', 6), (2, 'red', 0)):
        costume = NS(id=ct.id, level=0, inven_index=identity,
                     potential_id=(), potential_lock_id=(), burst_level=0)
        source = NS(character=NS(id=character.id, level=30, inven_index=identity),
            costume=costume, available_costumes=(costume,), equipment=(),
            connected_potential_costume=0,
            deck=NS(position=position, sequence=1, costume_seq=()))
        unit = Combatant(identity=identity, char_id=character.id,
            hp=attributes[0], source=source, team=team, position=position,
            base=attributes, settings=b.settings, attack_type=ct.attackType,
            attack_move_type=ct.attackMoveType, element=character.element,
            skill_state=SkillState(ct.id), sequence=1, char_type=0,
            innate_immunity=ct.buffImmuneGroupID)
        b.teams[team].append(unit)
        b.grids[team][position] = unit
    return b


def validate(tables):
    results, executed, programs = [], set(), []
    for row in tables.rows('BuffTable').values():
        if row.classType != 'Summon':
            continue
        char = tables.get('CharTable', int(row.buffValue))
        if char.type != 4:
            continue  # Monster-deck/other-mode programs are outside this audit.
        b = battle_context(tables)
        actor = b.teams['blue'][0]
        validate_special_effect(b, row)
        definition = EffectDefinition(row, EffectParameters.from_table(row), 0)
        e = EffectState(row, definition.parameters, creator=actor, definition=definition)
        units = perform_summon(b, e)
        assert len(units) == min(max(0, int(row.magicValue)), 11)
        assert all(u.base == actor.base and u.hp == actor.base[0] for u in units)
        assert all(u.last_action_turn == b.turn and u.source.character.level == 30
                   and u.source.costume.level == 0 for u in units)
        assert all(u.sequence == u.source.deck.sequence for u in units)
        result = {'buff_id': row.id, 'character': char.id,
                  'spawned': len(units), 'positions': [u.position for u in units]}
        if char.id not in executed and units:
            unit = units[0]
            config, definitions = b.program(unit, unit.source.costume, 0)
            kinds = [d.row.classType for d in definitions]
            unit.selected_skill = (unit.source.costume, config, definitions)
            b.turn += 1
            b.act(unit)
            if 'SelfDestruction' in kinds:
                assert unit.is_dead() and unit.char_id == 0
                assert any(event['kind'] == 'self_destruct' for event in b.trace)
            executed.add(char.id)
            programs.append({'character': char.id, 'costume': unit.source.costume.id,
                             'root_effects': kinds, 'action_executed': True,
                             'random_draws': b.rng.draws})
        results.append(result)
    return {'kind': 'offline current-design normal summon runtime validation',
            'status': 'passed', 'game_requests_sent': 0,
            'ordinary_summon_rows': len(results), 'spawned_units': sum(r['spawned'] for r in results),
            'unique_programs_executed': len(executed), 'rows': results,
            'programs': programs}


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--tables', default=str(ROOT / 'local-validation/2026-11-15/all-interfaces/design-db'))
    parser.add_argument('--descriptors', default=str(ROOT / 'local-validation/2026-11-15/all-interfaces/current-design-protocol.pb'))
    parser.add_argument('--output', default=str(ROOT / 'local-validation/2026-11-16/arena-complete/special/current-design-runtime-proof.json'))
    args = parser.parse_args()
    result = validate(DesignTables(args.tables, args.descriptors))
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2), encoding='utf-8')
    print(json.dumps({key: value for key, value in result.items()
                      if key not in ('rows', 'programs')}))
