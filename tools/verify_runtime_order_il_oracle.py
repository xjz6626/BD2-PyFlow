"""Compare runtime against retained client IL windows, never recompiled C#.

The PowerShell source index lists the original IL extents, intact helper
methods, injected external boundaries, and the installed DLL hash. These are
partial cancellation/cooldown proofs; they do not establish full battle parity.
"""
import json
import sys
from pathlib import Path
from types import SimpleNamespace as NS

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))

from battle_engine.actions import SkillState, TeamSP
from battle_engine.combatant import Combatant
from battle_engine.effects import EffectParameters, EffectState
from battle_engine.runtime import PvpBattle

BASE = ROOT / 'local-validation/2026-11-16/arena-complete'


def unit(reserved=False):
    actor = Combatant(identity=1, char_id=1, hp=100, team='blue',
        skill_state=SkillState(1))
    if reserved:
        actor.selected_skill = (NS(id=1), NS(action=NS(costume_id=1),
            burst_cooldown_decrease=0), ())
    return actor


def battle():
    b = PvpBattle.__new__(PvpBattle)
    b.turn, b.trace = 10, []
    b.sp = {'blue': TeamSP(0, 10000)}
    return b


def main():
    evidence = json.loads((BASE / 'runtime-order-il-source-index.json').read_text(encoding='utf-8-sig'))
    assert all(value['unchanged'] for value in evidence['original_prefixes'].values())
    assert all(evidence['unchanged_helpers'].values())
    output = json.loads((BASE / 'runtime-order-il-output.json').read_text(encoding='utf-8-sig'))
    failures = []
    for index, case in enumerate(output['cancellation']):
        b = battle()
        actor = unit(case['reserve'] != 0)
        actor.remaining_sp = case['remaining']
        b.current_sp_cost = lambda _: case['cost']
        b.cancel_reserved_skill(actor)
        actual = dict(current=actor.skill_state.current_costume,
            after_reserve=0 if actor.selected_skill is None else case['reserve'],
            after_remaining=actor.remaining_sp, calls=len(b.trace))
        expected = {key: case[key] for key in actual}
        if actual != expected or (case['calls'] and b.sp['blue'].current != case['refund']):
            failures.append(dict(kind='cancellation', index=index, actual=actual, native=case))
        if case['calls'] and case['remaining_at_refund'] != 0:
            failures.append(dict(kind='native remaining charge not cleared before refund', index=index, native=case))
    for index, case in enumerate(output['cooldown']):
        b = battle()
        actor = unit(case['reserved'])
        recipient = actor if case['self'] else unit()
        actor.skill_state.last_used[1] = 5
        if recipient is not actor:
            recipient.skill_state.last_used[1] = 7
        recipient.skill_state.last_used[2] = 4
        recipient.cooldown_recorded[1] = 3
        recipient.action_enemy_count = case['count']
        r = NS(classType='CoolTimeChange', subType=case['subtype'],
            buffCountType=0, buffValue=case['value'], magicValue=0,
            buffTurn=0, overLapCount=1, overLapMax=0, overLapRedeucePerTurn=0)
        e = EffectState(r, EffectParameters.from_table(r), creator=actor)
        b.execute(recipient, e)
        actual = dict(actor_history={str(k): v for k, v in actor.skill_state.last_used.items()},
            target_history={str(k): v for k, v in recipient.skill_state.last_used.items()},
            skip_final=actor.cooldown_recorded_early)
        expected = {key: case[key] for key in actual}
        if actual != expected or case['base_calls'] != int(case['subtype'] == 2):
            failures.append(dict(kind='cooldown', index=index, actual=actual, native=case))
    report = dict(kind='Python runtime compared with retained original-client business-prefix IL',
        cancellation_cases=len(output['cancellation']), cooldown_cases=len(output['cooldown']),
        failures=failures, game_requests=0,
        limitations=['Presentation tails omitted; explicit cost/resource/recording dependencies injected.',
            'No full E68/1450 method or full battle IL parity claim.',
            'EC1 ordering remains source-audited plus runtime regression tested, not an IL differential.'])
    (BASE / 'runtime-order-il-parity.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps({key: value for key, value in report.items() if key != 'failures'} |
        {'failure_count': len(failures)}, ensure_ascii=False))
    if failures:
        print(json.dumps(failures[:3], indent=2))
        raise SystemExit(1)


if __name__ == '__main__':
    main()
