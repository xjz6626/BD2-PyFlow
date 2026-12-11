"""Canonical production-runtime observations for native battle comparisons.

Inputs are raw design/pre-battle protobuf exports. Recording only wraps real
PvpBattle methods and reads their resulting state; it supplies no decisions.
"""
import argparse
import base64
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))

import protos_pb2 as pb
from battle_engine.inputs import ActorSource, PvpInput, TeamSource
from battle_engine.runtime import PvpBattle
from game_catalog import default_tables

BASE = ROOT / 'local-validation/2026-11-16/arena-complete/native-parity/bootstrap'


def decode(row):
    return getattr(pb, row['type'].rsplit('.', 1)[-1]).FromString(
        base64.b64decode(row['pb']))


def input_from_export(data):
    teams = []
    for team in data['teams']:
        inventory = tuple(decode(row) for row in team['inventory'])
        by_index = {row.inven_index: row for row in inventory}
        actors, awakening = [], {}
        for actor in team['actors']:
            costume, deck = decode(actor['costume']), decode(actor['deck'])
            available = tuple(by_index[choice.costume_inven_index]
                              for choice in deck.costume_seq) or (costume,)
            actors.append(ActorSource(decode(actor['character']), costume,
                tuple(decode(row) for row in actor['equipment']), deck,
                actor['connected_potential'], available))
            if actor['awake']:
                awake = decode(actor['awake'])
                awakening[awake.unique_char_id] = awake
        teams.append(TeamSource(tuple(actors), inventory,
            tuple(decode(row) for row in team['buffs']), tuple(awakening.values())))
    if [team['name'] for team in data['teams']] != ['blue', 'red']:
        raise ValueError('Expected ordered BLUE and RED input exports')
    return PvpInput(data['seed'], *teams)


def unit_state(unit):
    return dict(identity=unit.identity, char_id=unit.char_id, team=unit.team,
        position=unit.position, sequence=unit.sequence,
        hp=unit.get_stat(2), stats=[unit.get_stat(stat) for stat in range(1, 11)],
        base=list(unit.base), attack_type=unit.attack_type, element=unit.element,
        current_costume=unit.skill_state.current_costume,
        reserved_costume=unit.selected_skill[0].id if unit.selected_skill else 0,
        cooldown_history={str(key): value for key, value in unit.skill_state.last_used.items()},
        burst_history={str(key): value for key, value in unit.costume_burst_levels.items()},
        remaining_sp=unit.remaining_sp, chain=unit.chain,
        critical_mode=int(unit.critical_mode), last_damage=unit.last_damage,
        last_action_turn=unit.last_action_turn,
        effects=[dict(id=effect.row.id, creator_identity=effect.creator.identity,
            creator_team=effect.creator.team, creator_character=effect.creator.char_id,
            value=effect.parameters.value, magic=effect.parameters.magic,
            turns=effect.duration, elapsed=effect.elapsed,
            added=effect.added, consumed=effect.consumed,
            duration_adjustment=effect.duration_adjustment,
            target_count=effect.target_count, creator_buff_count=effect.creator_buff_count,
            energy=effect.energy) for effect in unit.effects])


def battle_state(battle):
    rng = battle.rng.snapshot()
    return dict(turn=battle.turn,
        sp={team: dict(current=value.current, reserved=value.reserved,
            reserved_burst=value.reserved_burst, last_burst=value.last_burst)
            for team, value in battle.sp.items()},
        rng=dict(words=list(rng.words), index=rng.index, draws=rng.draws),
        units=[unit_state(unit) for team in ('blue', 'red')
               for unit in sorted(battle.teams[team], key=lambda value:
                   (value.position, value.identity))],
        grid={team: [unit.identity if unit is not None else None for unit in grid]
              for team, grid in battle.grids.items()})


class RecordingPvpBattle(PvpBattle):
    """Record real phase boundaries without substituting runtime decisions."""
    @property
    def turn(self):
        return self._observed_turn

    @turn.setter
    def turn(self, value):
        previous = getattr(self, '_observed_turn', None)
        self._observed_turn = value
        # Observe the real run() assignment after SP and pending removals. No
        # turn is synthesized, skipped or advanced by this recording wrapper.
        if previous is not None and hasattr(self, 'phase_states'):
            self.phase_states.append(dict(phase='turn_return', state=battle_state(self)))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.phase_states = [dict(phase='initial', state=battle_state(self))]

    def prepare(self, team):
        result = super().prepare(team)
        self.phase_states.append(dict(phase='prepared', team=team,
                                      state=battle_state(self)))
        return result

    def act(self, actor):
        result = super().act(actor)
        self.phase_states.append(dict(phase='action', actor=actor.identity,
                                      actor_team=actor.team,
                                      state=battle_state(self)))
        return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--input', type=Path, default=BASE / 'input.private.json')
    parser.add_argument('--output', type=Path, default=BASE / 'python-phases.private.json')
    parser.add_argument('--max-turns', type=int, default=200)
    args = parser.parse_args()
    data = json.loads(args.input.read_text(encoding='utf-8-sig'))
    battle = RecordingPvpBattle(default_tables(), input_from_export(data))
    outcome = battle.run(max_turns=args.max_turns)
    battle.phase_states.append(dict(phase='terminal', state=battle_state(battle)))
    report = dict(kind=__doc__.splitlines()[0], seed=data['seed'],
                  winner=outcome.winner, phases=battle.phase_states,
                  game_requests=0, settlement_inputs=0)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(dict(phases=len(battle.phase_states), winner=outcome.winner,
                         final_turn=outcome.final_turn, game_requests=0)))


if __name__ == '__main__':
    main()
