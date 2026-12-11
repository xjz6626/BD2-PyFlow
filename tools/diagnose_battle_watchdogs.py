"""Offline diagnostics for artificial five-copy mirror watchdogs.

These fixtures are intentionally synthetic and are not legal-account teams or
original-client differential evidence. A watchdog is never scored as a winner.
"""
import argparse
from collections import Counter
from dataclasses import asdict
import json
from pathlib import Path
import sys
from types import SimpleNamespace as NS

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))
from battle_engine.inputs import ActorSource, TeamSource, PvpInput
from battle_engine.runtime import PvpBattle
from game_catalog import default_tables


def mirror_input(tables, costume_id, enhanced=False, *, count=5):
    """Valid design levels; one shared inventory record, no account fixture."""
    costume = tables.get('CostumeTable', costume_id)
    char = next(row for row in tables.rows('CharTable').values()
                if row.type == 0 and row.uniqueCharId == costume.useUniqueCharId)
    growth = tables.get('CharGrowthTable', char.charGrowthId)
    hero_level = max(level for group, level in tables.rows('CharLevelTable')
                     if group == growth.charLevelGroupId)
    skill_level = max(level for group, level in tables.rows('SkillTable')
                      if group == costume.skillGroupId)
    nodes = tuple(key[1] for key in tables.rows('CostumeNodeTable')
                  if key[0] == costume_id) if enhanced else ()
    burst = max((key[1] for key in tables.rows('CostumeBurstTable')
                 if key[0] == costume_id), default=0) if enhanced else 0

    def source(team):
        costumes = tuple(NS(id=costume_id, level=skill_level,
            inven_index=team * 100 + i, potential_id=nodes,
            potential_lock_id=(), burst_level=burst) for i in range(1, count + 1))
        actors = tuple(ActorSource(
            NS(id=char.id, level=hero_level, inven_index=team * 1000 + i),
            costumes[i - 1], (), NS(position=position, sequence=i,
                costume_seq=(NS(costume_inven_index=costumes[i - 1].inven_index,
                                burst_level=burst),)),
            costume_id, (costumes[i - 1],))
            for i, position in enumerate((0, 2, 4, 6, 8)[:count], 1))
        return TeamSource(actors, (costumes[0],), (), ())

    return PvpInput(20261116, source(1), source(2))


class ObservedBattle(PvpBattle):
    """Read-only observations around the same unmodified runtime calls."""
    def __init__(self, *args, **kwargs):
        self.action_observations = []
        self.dodge_observations = []
        self.dodge_renewals = []
        super().__init__(*args, **kwargs)

    def act(self, actor):
        costume = actor.selected_skill[0].id if actor.selected_skill else 0
        start = len(self.trace)
        super().act(actor)
        self.action_observations.append({'turn': self.turn, 'actor': actor.identity,
            'team': actor.team, 'costume': costume,
            'events': dict(Counter(e['kind'] for e in self.trace[start:]))})

    def dodges(self, actor, target):
        before = [(e.row.id, e.elapsed, e.duration) for e in target.effects
                  if e.row.classType == 'Dodge']
        result = super().dodges(actor, target)
        self.dodge_observations.append({'turn': self.turn, 'actor': actor.identity,
            'target': target.identity, 'success': result, 'effects_before': before})
        return result

    def apply(self, actor, target, definition, target_count=None):
        if definition.row.classType == 'Dodge':
            previous = next((e for e in target.effects
                if e.row.id == definition.row.id and e.creator is actor), None)
            self.dodge_renewals.append({'turn': self.turn, 'target': target.identity,
                'previous_elapsed': previous.elapsed if previous else None,
                'previous_successes': previous.dodge_successes if previous else None,
                'duration': definition.parameters.turns})
        return super().apply(actor, target, definition, target_count)


def diagnose(tables, costume_id, enhanced, max_turns):
    inputs = mirror_input(tables, costume_id, enhanced)
    battle = ObservedBattle(tables, inputs)
    unit = battle.teams['blue'][0]
    config, definitions = battle.program(unit, unit.source.costume,
                                         unit.source.costume.burst_level)
    try:
        outcome = asdict(battle.run(max_turns=max_turns))
        watchdog = False
    except RuntimeError as exc:
        if str(exc) != 'Battle watchdog exceeded without a computed winner':
            raise
        outcome, watchdog = None, True
    actions = Counter((e['team'], e['costume']) for e in battle.action_observations)
    damage = [e for e in battle.trace if e['kind'] == 'damage']
    renewal_counts = [e['previous_elapsed'] for e in battle.dodge_renewals
                      if e['previous_elapsed'] is not None]
    return {'costume': costume_id, 'enhanced': enhanced,
        'synthetic': True, 'full_client_parity': False, 'watchdog': watchdog,
        'winner': battle.winner(), 'outcome': outcome, 'max_turns': max_turns,
        'hero_level': unit.source.character.level,
        'nodes': unit.source.costume.potential_id,
        'burst': unit.source.costume.burst_level,
        'configuration': asdict(config),
        'roots': [{'id': d.row.id, 'class': d.row.classType,
                   'apply_type': d.row.buffApplyType, 'count_type': d.row.buffCountType,
                   'parameters': asdict(d.parameters)} for d in definitions],
        'sp_boundary_gain': battle.settings.spTurnAddPvPCount,
        'actions': [{'team': team, 'costume': costume, 'count': count}
                    for (team, costume), count in sorted(actions.items())],
        'event_counts': dict(Counter(e['kind'] for e in battle.trace)),
        'damage_turns': sorted({e['turn'] for e in damage}),
        'damage': damage,
        'dodge_attempts': len(battle.dodge_observations),
        'dodge_successes': sum(e['success'] for e in battle.dodge_observations),
        'max_consumed_at_refresh': max(renewal_counts, default=None),
        'dodge_refreshes': battle.dodge_renewals[:10] + battle.dodge_renewals[-10:],
        'opening_actions': battle.action_observations[:20],
        'last_actions': battle.action_observations[-10:],
        'late_non_skill_actions': sum(e['costume'] == 0 and e['turn'] > 10
                                     for e in battle.action_observations),
        'late_undodged_attempts': sum(not e['success'] and e['turn'] > 10
                                    for e in battle.dodge_observations),
        'final_sp': {name: resource.current for name, resource in battle.sp.items()},
        'final_units': [{'team': u.team, 'identity': u.identity, 'hp': u.hp,
            'effects': [{'id': e.row.id, 'class': e.row.classType,
                         'elapsed': e.elapsed, 'duration': e.duration,
                         'dodge_successes': e.dodge_successes, 'energy': e.energy}
                        for e in u.effects]}
            for units in battle.teams.values() for u in units]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--max-turns', type=int, default=400)
    args = parser.parse_args()
    tables = default_tables()
    report = {'kind': __doc__.splitlines()[0], 'game_requests': 0,
        'evidence_scope': 'Python whole-runtime synthetic execution plus original client design/source audit; not full original-client parity',
        'interpretation': {
            '206_enhanced': 'Dodge subtype 1 counts successful dodges, not action turns. Resolved duration is seven successes. In this five-copy placement every reapplication follows at most six successes; after the opening, all normal attack attempts dodge. DeathTime increases attack/damage but does not bypass Dodge.',
            '61902': 'All roots target allies: two StatBuffs and Heal. Cooldown one permits every team action. Five skills cost five SP without enhancement and zero with enhancement, while the two intervening turn boundaries restore twelve SP. Every actor keeps selecting a support skill; no root attacks the enemy.',
            '66802': 'All roots target allies: StatBuff, ChainBuff and EnergyGuard. Cooldown one permits every team action. Five skills cost ten SP while two turn boundaries restore twelve SP. Only the initial blue SP shortage produces three normal attacks; thereafter both teams select support skills.',
            'watchdog': 'These artificial mirror loops are nonterminal synthetic executions. A watchdog is a bounded diagnostic failure, never a tie or computed victory. Finite traces support the stated stable mechanism, not general whole-client parity.'},
        'source_methods': {
            'Dodge_success_and_expiry': ['0x060013A8', '0x060013AC'],
            'readiness_and_reservations': ['0x0600104F', '0x06001118'],
            'skill_target_processing': ['0x0600115D'],
            'DeathTime_global_level': ['0x06001256'],
            'child_creator_modifiers': ['0x06001365', '0x0600136E'],
            'Aura_parent_context': ['0x0600139E'],
            'Wounded_parent_context': ['0x06001409'],
            'Chain_current_context': ['0x06001426'],
            'Group_owner_current_context': ['0x0600145A']},
        'dormant_class_table_rows': {kind: sum(row.classType == kind
            for row in tables.rows('BuffTable').values())
            for kind in ('ElementBuff', 'ChangeChar')},
        'cases': [diagnose(tables, costume, enhanced, args.max_turns)
                  for costume in (206, 61902, 66802) for enhanced in (False, True)]}
    output = ROOT / 'local-validation/2026-11-16/arena-complete/graphs/watchdog-diagnostics.json'
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps([{'costume': c['costume'], 'enhanced': c['enhanced'],
        'watchdog': c['watchdog'], 'winner': c['winner'],
        'damage_turns': c['damage_turns'], 'damage_events': len(c['damage']),
        'late_non_skill_actions': c['late_non_skill_actions'],
        'late_undodged_attempts': c['late_undodged_attempts'],
        'max_consumed_at_refresh': c['max_consumed_at_refresh']}
        for c in report['cases']], ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
