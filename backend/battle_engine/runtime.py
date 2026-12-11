"""Headless, deterministic ordinary PvP execution (client 2.38.11).

Only pre-battle PvpInput and design tables are accepted. No desired winner,
captured deaths, end request or replay actions enter this executor. Unsupported
mechanics fail closed; the diagnostic trace is available even on failure.

Evidence: BattleEngine 125C..1260, BattleMath 1046/1118, 1080/1158/115D,
BattleUnit E90/E92/E95/E96, and the effect subclasses named in effects.py.
"""
from dataclasses import dataclass

from .actions import SkillState, TeamSP, skill_ready, record_skill_use
from .combatant import Combatant
from .conditions import validate_condition, condition_matches
from .damage import CriticalMode, NormalDamageFactors, critical_decision, normal_damage
from .effects import (EffectDefinition, EffectParameters, EffectState, STAT_COMPONENTS,
                      resolve_effects, stat_contributions)
from .numeric import client_truncate
from .random import BattleRandom
from .skills import (resolve_skill, with_dynamic_modifiers, dynamic_sp_adjustment,
                     dynamic_cooldown_decrease, remember_cooldown_decrease)
from .effect_graph import (resolve_effect_graph, resolve_effect_definition,
                           unit_potential_records)
from .passive_effects import (effect_immunity, immune_group_matches,
    duration_change_applies, chain_addition, chain_limit, chain_multiplier,
    reset_chain, change_cooldown)
from .special_effects import (SPECIAL_EFFECTS, validate_special_effect,
    apply_special_effect, execute_special_effect, resolve_death,
    finish_deferred_deaths, clear_dead_summons, counts_for_victory, tick_death_zones,
    renumber_actions)
from .advanced_effects import (aura_update, aura_expiry_removals, dispatch_aura_update,
    chain_add_applications, buff_group_check_applications, dispatch_applications,
    reactive_damage_specs, reactive_damage_amount)
from .action_extras import assign_remaining_sp
from .stats import initial_stats
from .inputs import priority_skills
from .targeting import (UnsupportedBattleMechanism, next_actor, select_main_target,
                        owner_target_indices, range_indices, validate_range_configuration)


def as_long(value):
    """Original extension 0x06019C2E: ClientTruncate(0), then conv.i8."""
    return int(client_truncate(value, 0))


@dataclass(frozen=True)
class BattleOutcome:
    winner: str
    final_turn: int
    blue_dead: tuple
    red_dead: tuple
    hp: tuple
    random_draws: int


class PvpBattle:
    SUPPORTED = {'StatBuff', 'DotDamage', 'BloodBlessing', 'SkillPointBuff',
                 'EnhancedDamage', 'Heal', 'Barrier', 'BuffGroupCancel', 'BuffParent',
                 'EnergyGuard', 'Vulnerable', 'Transformation', 'BattleAreaBuff', 'Dodge', 'WoundedAddBuff', 'DeathTime',
                 'AttackTypeChange', 'BuffTurnChange', 'ChainBonusBuff', 'ChainBuff',
                 'ChainKeeperBuff', 'ChainLimit', 'ContentAddBuff', 'CoolTimeChange',
                 'Immune', 'InitialCoolTime', 'Pressure', 'SpReduction', 'Vampire',
                 'Aura', 'ChainAddBuff', 'BuffGroupCheckAddBuff', 'HitCountReactiveBuff'} | SPECIAL_EFFECTS

    def __init__(self, tables, inputs):
        self.tables = tables
        self.inputs = inputs
        self.settings = tables.get('BattleDefaultTable', 0)
        if self.settings.weakElementEffect != 0:
            raise UnsupportedBattleMechanism('Nonzero elemental dodge rate')
        self.rng = BattleRandom(inputs.seed)
        self.turn = 1
        self.trace = []
        self.teams = {}
        self.grids = {}
        self.sp = {}
        self.programs = {}
        self.shared_potential = {}
        self.priority_choices = {}
        self.priority_initialized = False
        for name in ('blue', 'red'):
            source = getattr(inputs, name)
            units, grid = [], [None] * 12
            for actor in source.actors:
                ct = tables.get('CostumeTable', actor.costume.id)
                char = tables.get('CharTable', actor.character.id)
                owned = [c for c in source.inventory_costumes
                         if tables.get('CostumeTable', c.id).useUniqueCharId == char.uniqueCharId]
                records = unit_potential_records(tables, owned)
                for costume in (*owned, actor.costume):
                    self.shared_potential[(name, costume.inven_index, costume.id)] = records
                priorities = priority_skills(tables, actor, source.inventory_costumes)
                self.priority_choices[(name, actor.character.inven_index)] = priorities
                base = initial_stats(tables, actor, source)
                unit = Combatant(identity=actor.character.inven_index,
                    hp=base[0], char_id=actor.character.id, source=actor,
                    team=name, position=actor.deck.position, base=base,
                    settings=self.settings, attack_type=ct.attackType,
                    element=char.element, skill_state=SkillState(actor.costume.id),
                    sequence=actor.deck.sequence, char_type=char.type,
                    innate_immunity=ct.buffImmuneGroupID, attack_move_type=ct.attackMoveType)
                if not 0 <= unit.position < 12:
                    raise ValueError('Ordinary PvP position outside 3x4 grid')
                grid[unit.position] = unit
                units.append(unit)
                for choice_index, costume in enumerate(actor.available_costumes):
                    # Fail on unsupported pre-match effects even if not selected
                    # on turn one; never return an apparently complete result.
                    entries = actor.deck.costume_seq
                    burst = min(entries[choice_index].burst_level, costume.burst_level) if entries else 0
                    self.program(unit, costume, burst)
                for costume, burst in priorities:
                    self.program(unit, costume, burst)
            self.teams[name], self.grids[name] = units, grid
            # Names come from the actual BattleDefaultTable descriptor.
            initial = self.settings.spStartPvPBLUECount if name == 'blue' else self.settings.spStartPvPREDCount
            self.sp[name] = TeamSP(initial, self.settings.spMaxCount)

    def event(self, kind, **values):
        self.trace.append({'turn': self.turn, 'kind': kind, **values})

    @classmethod
    def validate_own_team_configuration(cls, tables, source):
        """Static own-team checks; no opponent, RNG, combatants, or simulation.

        Only the design tables/settings and program cache are initialized. This
        reuses the same program checks as execution without running __init__.
        Full stat calculation and opponent interactions require matching data.
        """
        context = cls.__new__(cls)
        context.tables = tables
        context.settings = tables.get('BattleDefaultTable', 0)
        context.programs = {}
        if context.settings.weakElementEffect != 0:
            raise UnsupportedBattleMechanism('Nonzero elemental dodge rate')
        queued = priority_count = 0
        for actor in source.actors:
            if not 0 <= actor.deck.position < 12:
                raise ValueError('Ordinary PvP position outside 3x4 grid')
            # A queued costume can later supply the normal attack after skill
            # use. Inspect the selected costume as well as the actual queue.
            priorities = priority_skills(tables, actor, source.inventory_costumes)
            for costume in (actor.costume, *actor.available_costumes, *(c for c, _ in priorities)):
                row = tables.get('CostumeTable', costume.id)
                if row.targetType not in (0, 1):
                    raise UnsupportedBattleMechanism(f'TargetType {row.targetType}')
                validate_range_configuration(row.attackRange, row.attackRangeCount)
            for index, costume in enumerate(actor.available_costumes):
                entries = actor.deck.costume_seq
                burst = min(entries[index].burst_level, costume.burst_level) if entries else 0
                config, _ = context.costume_program('blue', costume, burst)
                row = tables.get('CostumeTable', costume.id)
                skill = tables.get('SkillTable', (row.skillGroupId, costume.level))
                if skill.mainTargetType not in (0, 1):
                    raise UnsupportedBattleMechanism(f'Fixed/special MainTargetType {skill.mainTargetType}')
                if skill.targetType not in (0, 1):
                    raise UnsupportedBattleMechanism(f'TargetType {skill.targetType}')
                validate_range_configuration(config.attack_range, config.attack_range_count)
                if config.action.use_rate * 100 < 99:
                    raise UnsupportedBattleMechanism('Non-guaranteed SkillUseRate requires Unity random stream')
                queued += 1
            for costume, burst in priorities:
                config, _ = context.costume_program('blue', costume, burst)
                if config.action.use_rate * 100 < 99:
                    raise UnsupportedBattleMechanism('Non-guaranteed SkillUseRate requires Unity random stream')
                priority_count += 1
        return {
            'kind': 'static validation of actual selected own PvP team',
            'status': 'passed', 'actor_count': len(source.actors),
            'queued_costume_count': queued, 'program_count': len(context.programs),
            'priority_skill_count': priority_count,
            'checked': ['active deck and ownership references', 'selected equipment references',
                        'selected and queued normal attack geometry',
                        'queued skill, potential, burst and effect configuration',
                        'enabled priority skill ownership, breakthrough and effect configuration'],
            'not_checked': ['unknown opponent', 'matching collection buffs and full stats',
                            'runtime opponent interactions'],
            'guarantees_full_battle_support': False,
        }

    @staticmethod
    def enemy(team):
        return 'red' if team == 'blue' else 'blue'

    def program(self, unit, costume, burst):
        return self.costume_program(unit.team, costume, burst)

    def costume_program(self, team, costume, burst):
        key = (team, costume.inven_index, costume.id, burst)
        if key not in self.programs:
            config = resolve_skill(self.tables, costume, active_node_ids=costume.potential_id,
                burst_level=burst, dynamic_sp_adjustment=0, dynamic_cooldown_decrease=0)
            graph = resolve_effect_graph(self.tables, costume,
                active_node_ids=costume.potential_id, burst_level=burst,
                shared_potential=getattr(self, 'shared_potential', {}).get((team, costume.inven_index, costume.id)))
            definitions = graph.roots
            for effect in graph.walk():
                self.check_effect(effect.row, conditional=effect.conditional, additional=effect.additional)
                if effect.conditional is not None:
                    validate_condition(effect.condition)
            self.programs[key] = config, definitions
        return self.programs[key]

    def check_effect(self, row, *, conditional=None, additional=None):
        if row.classType not in self.SUPPORTED:
            raise UnsupportedBattleMechanism(f'Effect {row.id}: {row.classType}')
        if row.AddBuffId and additional is None:
            raise UnsupportedBattleMechanism(f'Effect {row.id}: unresolved additional child')
        if row.buffConditionId and conditional is None:
            raise UnsupportedBattleMechanism(f'Effect {row.id}: unresolved BuffCondition {row.buffConditionId}')
        validate_special_effect(self, row)
        if row.buffCountType not in range(6):
            raise UnsupportedBattleMechanism(f'Effect {row.id}: BuffCountType {row.buffCountType}')
        if row.classType == 'BuffParent' and row.subType not in range(10):
            raise UnsupportedBattleMechanism(f'BuffParent subtype {row.subType}')
        if row.classType == 'Dodge' and row.subType not in (0, 1):
            raise UnsupportedBattleMechanism(f'Dodge subtype {row.subType}')
        if row.classType == 'WoundedAddBuff' and (row.subType not in (0,1,2,3,4,10,11,12) or int(row.magicValue) not in range(4)):
            raise UnsupportedBattleMechanism(f'WoundedAddBuff program {row.subType}/{row.magicValue}')
        if row.classType in ('StatBuff', 'BloodBlessing') and row.statType not in STAT_COMPONENTS:
            raise UnsupportedBattleMechanism(f'{row.classType} statType {row.statType}')
        if row.classType == 'Barrier' and row.subType not in (0, 1, 2):
            raise UnsupportedBattleMechanism(f'Barrier subtype {row.subType}')
        if row.classType == 'EnergyGuard' and row.subType not in (0,1):
            raise UnsupportedBattleMechanism(f'EnergyGuard subtype {row.subType}')
        if row.classType == 'Vulnerable' and row.subType not in range(10):
            raise UnsupportedBattleMechanism(f'Vulnerable subtype {row.subType}')
        if row.classType == 'EnhancedDamage' and row.subType not in range(17):
            raise UnsupportedBattleMechanism(f'EnhancedDamage subtype {row.subType}')
        if row.classType == 'BuffGroupCancel' and row.subType not in (0, 1, 2, 3, 6):
            raise UnsupportedBattleMechanism(f'Cancel subtype {row.subType}')
        if row.classType == 'DotDamage' and row.subType not in (0,1,2,10,11,12,20,21,22,30,31,32,40,41,42,51,52,53,60,61,62,70,80,81,82,90,91,92):
            raise UnsupportedBattleMechanism(f'DotDamage subtype {row.subType}')
        if row.classType == 'SkillPointBuff' and row.subType not in (0, 1):
            raise UnsupportedBattleMechanism(f'SkillPointBuff subtype {row.subType}')
        if row.buffApplyType not in range(5):
            raise UnsupportedBattleMechanism(f'BuffApplyType {row.buffApplyType}')
        if row.ownerType not in (0, 1):
            raise UnsupportedBattleMechanism(f'OwnerType {row.ownerType}')
        if row.classType == 'BattleAreaBuff':
            self.area_program(row)
        if row.classType == 'DeathTime' and (
                row.id != self.settings.deathTimeBuffId or row.buffCountType != 2
                or row.buffMakerType != 3 or row.buffTurn != 0 or row.overLapMax != 0 or row.AddBuffId):
            raise UnsupportedBattleMechanism(f'DeathTime program {row.id}')

    def death_time_level(self):
        """1256: ordinary (non-phase) PvP, two action turns per level."""
        start = self.settings.deathTimeStartTurnPvP
        return (self.turn - start) // 2 + 1 if start != -1 and self.turn >= start else 0

    def change_death_time_stats(self, target, effect, levels):
        """13E5: relative ATK/MATK and additive DEF/MDEF, in client order."""
        delta = effect.parameters.value * levels
        for stat in (3, 4):
            target.relative[stat] = target.relative.get(stat, 0.0) + delta
        for stat in (5, 6):
            target.additive[stat] = target.additive.get(stat, 0.0) - delta
        effect.death_time_stacks += levels

    def start_death_time(self):
        """1167/1231/1082: register once on living units at odd turn start."""
        if self.turn % 2 == 0 or self.death_time_level() == 0:
            return
        row = self.tables.get('BuffTable', self.settings.deathTimeBuffId)
        if row.classType != 'DeathTime':
            raise UnsupportedBattleMechanism(f'DeathTime table {row.id}: {row.classType}')
        self.check_effect(row)
        definition = EffectDefinition(row, EffectParameters.from_table(row), -1)
        for team in ('red', 'blue'):
            for target in self.grids[team]:
                if target is not None and not target.is_dead() and not any(
                        e.row.classType == 'DeathTime' for e in target.effects):
                    self.apply(target, target, definition)

    def death_time_damage_bonus(self, target):
        """E5D/F2F: the global level multiplies the design MagicValue."""
        effect = next((e for e in target.effects if e.row.classType == 'DeathTime'), None)
        return self.death_time_level() * effect.row.magicValue if effect is not None else 0.0

    def area_program(self, row):
        """1237/1070: field rows use standalone, unmodified child parameters.

        Field effects use the same class dispatcher as ordinary effects. The
        first field's duration controls the single active global field.
        """
        programs = []
        if row.buffValue <= 0:
            raise UnsupportedBattleMechanism(f'Area {row.id}: missing duration source')
        for key in (row.buffValue, row.magicValue):
            if key <= 0:
                continue
            field = self.tables.get('BattleFieldBuffTable', int(key))
            child = self.tables.get('BuffTable', field.buffID)
            if field.teamType not in (0, 1, 2):
                raise UnsupportedBattleMechanism(f'Area teamType {field.teamType}')
            if child.buffMakerType != 5 or child.buffTurn <= 0:
                raise UnsupportedBattleMechanism(f'Area child {child.id}: {child.classType}/{child.buffMakerType}')
            self.check_effect(child)
            programs.append((field.teamType, EffectDefinition(child, EffectParameters.from_table(child), -1)))
        return programs

    def refresh_area(self, first_team):
        """1167/1237/E91: remove field-made buffs before each reapplication."""
        ordered = [u for team in ('blue', 'red') for u in self.grids[team] if u is not None]
        for team in (first_team, self.enemy(first_team)):
            for target in self.grids[team]:
                if target is not None:
                    for e in list(target.effects):
                        if e.row.buffMakerType == 5:
                            self.remove(target, e)
        active = next((u for u in ordered if not u.is_dead() and u.area_buff_id > 0), None)
        if active is None:
            return
        row = self.tables.get('BuffTable', active.area_buff_id)
        programs = self.area_program(row)
        # 12FE/12FF intentionally do not filter dead units for the age lookup.
        elapsed = next((u.area_elapsed for u in ordered if u.area_buff_id > 0 and u.area_elapsed > 0), 0)
        if elapsed >= programs[0][1].row.buffTurn:
            self.event('area_expired', buff=row.id, elapsed=elapsed)
            return
        for team_type, definition in programs:
            teams = ((first_team, self.enemy(first_team)) if team_type == 0 else
                     (active.area_creator_team,) if team_type == 1 else
                     (self.enemy(active.area_creator_team),))
            for team in teams:
                for target in self.grids[team]:
                    if target is not None:
                        # BattleMath 1140: each recipient creates its own buff.
                        self.apply(target, target, definition)

    def prepare(self, name):
        """Active1046 selection, then BOTH teams'1167/11EB reservations.

        Display selection accumulates temporary reservations to test later
        queue entries. Machine12C7 independently rechecks BLUE and charges
        live costs, including retained reservations on the inactive team.
        """
        resource = TeamSP(self.sp[name].current, self.sp[name].maximum)
        for u in self.action_order(name):
            #104F/E69 refuses a second selection while CostumeId is set.
            #Interrupted reservations retain the existing queue position.
            if u.is_dead() or u.char_type == 3 or u.selected_skill is not None:
                continue
            queue = u.source.available_costumes
            costume = queue[u.costume_index]
            entries = u.source.deck.costume_seq
            #1118's empty-queue PvP fallback leaves the default burst at0;
            #owned maximum breakthrough is not an automatic selection.
            burst = min(entries[u.costume_index].burst_level, costume.burst_level) if entries else 0
            config, definitions = self.program(u, costume, burst)
            sp_delta = dynamic_sp_adjustment(u.effects, self.turn, self.settings) if any(
                e.row.classType == 'SpReduction' for e in u.effects) else 0
            config = with_dynamic_modifiers(config, sp_adjustment=sp_delta,
                cooldown_decrease=dynamic_cooldown_decrease(u.effects, costume.id,
                    u.skill_state.last_used, u.cooldown_recorded))
            u.skill_state.buff_parent_subtypes = u.parent_subtypes
            # 104F/E7F: the original costume remains the skill identity.
            # Transformation changes its design and bypasses cooldown/SP;
            # 1118 reserves zero regular and burst SP while it is active.
            u.skill_state.special_skills={e.transformation_costume for e in u.effects if e.row.classType=='Transformation'}
            available = resource.current - resource.reserved - resource.reserved_burst
            if skill_ready(u.skill_state, config.action, self.turn, available):
                u.selected_skill = (costume, config, definitions)
                u.skill_state.current_costume = costume.id
                u.costume_burst_levels[costume.id] = burst
                u.attack_type = self.tables.get('CostumeTable', costume.id).attackType
                u.attack_move_type = self.tables.get('CostumeTable', costume.id).attackMoveType
                if entries:
                    u.costume_index = (u.costume_index + 1) % len(entries)
                if costume.id not in u.skill_state.special_skills:
                    resource.reserve(config.action.charged_sp - config.action.burst_sp, config.action.burst_sp)
                u.spent_sp = config.action.charged_sp
            self.event('prepare', team=name, char=u.char_id,
                       costume=costume.id if u.selected_skill else 0,
                       queue_index=u.costume_index, available_sp=available)
        for team in ('red', 'blue'):
            resource = self.sp[team]
            for u in self.grids[team]:
                if u is None or u.is_dead() or 1 in u.parent_subtypes or not u.selected_skill:
                    continue
                costume, _, definitions = u.selected_skill
                config, _ = self.program(u, costume, u.current_burst_level)
                delta = dynamic_sp_adjustment(u.effects, self.turn, self.settings) if any(
                    e.row.classType == 'SpReduction' for e in u.effects) else 0
                config = with_dynamic_modifiers(config, sp_adjustment=delta,
                    cooldown_decrease=dynamic_cooldown_decrease(u.effects, costume.id,
                        u.skill_state.last_used, u.cooldown_recorded))
                u.skill_state.buff_parent_subtypes = u.parent_subtypes
                u.skill_state.special_skills = {e.transformation_costume for e in u.effects
                                                if e.row.classType == 'Transformation'}
                if team == 'blue' and not skill_ready(u.skill_state, config.action,
                        self.turn, resource.current - resource.reserved - resource.reserved_burst):
                    #12C7 clears only CostumeId; E68's live refund is not run.
                    u.selected_skill = None
                    continue
                u.selected_skill = (costume, config, definitions)
                if costume.id not in u.skill_state.special_skills:
                    resource.reserve(config.action.charged_sp - config.action.burst_sp,
                                     config.action.burst_sp)
                u.spent_sp = config.action.charged_sp
                resource.flush()
        #1167 explicitly flushes both teams once more, resetting last_burst.
        for team in ('red', 'blue'):
            resource = self.sp[team]
            resource.flush()
            self.event('sp', team=team, value=resource.current, reason='skill reservations')
        for team in ('red', 'blue'):
            resource = self.sp[team]
            recipient, charge = assign_remaining_sp(self.action_order(team), resource.current)
            if recipient is not None and charge:
                self.change_sp(team, -charge, 'remaining SP skill')

    def start_priority_skills(self):
        """Opening A59/A68/12C1 phase, before normal queue reservations.

        BLUE then RED, each in action sequence; selected costume first, then
        enhancement descending and costume ID ascending. Roots are applied
        directly to the caster, as in 12C1. This is not a normal action: no
        queue advance, action-turn stamp, hit/chain pass or end-turn tick.
        """
        if getattr(self, 'priority_initialized', False):
            return
        self.priority_initialized = True
        for team in ('blue', 'red'):
            for actor in self.action_order(team):
                if actor.is_dead():
                    continue
                choices = getattr(self, 'priority_choices', {}).get((team, actor.identity), ())
                choices = sorted(choices, key=lambda choice: (
                    choice[0].id != actor.skill_state.current_costume,
                    -choice[0].level, choice[0].id))
                for costume, burst in choices:
                    config, definitions = self.program(actor, costume, burst)
                    delta = dynamic_sp_adjustment(actor.effects, self.turn, self.settings)
                    config = with_dynamic_modifiers(config, sp_adjustment=delta,
                        cooldown_decrease=dynamic_cooldown_decrease(actor.effects, costume.id,
                            actor.skill_state.last_used, actor.cooldown_recorded))
                    actor.skill_state.buff_parent_subtypes = actor.parent_subtypes
                    actor.skill_state.special_skills = {e.transformation_costume for e in actor.effects
                                                        if e.row.classType == 'Transformation'}
                    if not skill_ready(actor.skill_state, config.action, self.turn, self.sp[team].current):
                        self.event('priority_unavailable', team=team, char=actor.char_id, costume=costume.id)
                        continue
                    actor.skill_state.current_costume = costume.id
                    actor.costume_burst_levels[costume.id] = burst
                    row = self.tables.get('CostumeTable', costume.id)
                    actor.attack_type, actor.attack_move_type = row.attackType, row.attackMoveType
                    actor.selected_skill = (costume, config, definitions)
                    for definition in definitions:
                        self.apply(actor, actor, definition)
                    # 12C1 calculates the live cost AFTER effect creation.
                    charged, _ = self.program(actor, costume, burst)
                    charged = with_dynamic_modifiers(charged,
                        sp_adjustment=dynamic_sp_adjustment(actor.effects, self.turn, self.settings),
                        cooldown_decrease=0).action
                    self.sp[team].reserve(charged.charged_sp - charged.burst_sp, charged.burst_sp)
                    self.sp[team].flush()
                    self.record_selected_skill(actor)
                    actor.selected_skill = None
                    self.event('priority_skill', team=team, char=actor.char_id,
                               costume=costume.id, burst=burst, sp=self.sp[team].current)

    def action_order(self, team):
        """PlayData action list, distinct from stable roster and grid order."""
        return sorted((u for u in self.teams[team] if u.char_id != 0
                       and u.char_type != 3 and not getattr(u, 'action_sequence_removed', False)),
                      key=lambda u: u.sequence)

    def targets(self, actor, *, owner_effect=None, enemy_targets=None):
        if actor.selected_skill:
            config = actor.selected_skill[1]
            shape, count = config.attack_range, config.attack_range_count
        else:
            costume = self.tables.get('CostumeTable', actor.skill_state.current_costume)
            shape, count = costume.attackRange, costume.attackRangeCount
        if owner_effect is not None:
            grid = self.grids[actor.team]
            indices = owner_target_indices(grid, actor, owner_effect.buffApplyType,
                shape, count, red=actor.team == 'red',
                battle_area=owner_effect.classType == 'BattleAreaBuff')
            recipients = [grid[i] for i in indices if grid[i] is not None]
            if actor.char_type != 3:
                for visit, index in enumerate(indices):
                    if grid[index] is not None:
                        grid[index].target_role = 'main' if visit == 0 else 'sub'
            self.set_target_counts(actor, recipients,
                self.targets(actor) if enemy_targets is None else enemy_targets)
            return recipients
        else:
            grid = self.grids[self.enemy(actor.team)]
            costume = self.tables.get('CostumeTable', actor.skill_state.current_costume)
            target_type = costume.targetType
            main_type = main_value = 0
            if actor.selected_skill:
                selected = actor.selected_skill[0]
                selected_row = self.tables.get('CostumeTable', selected.id)
                sk = self.tables.get('SkillTable', (selected_row.skillGroupId, selected.level))
                target_type = sk.targetType
                main_type, main_value = sk.mainTargetType, getattr(sk, 'mainTargetValue', 0)
            center = select_main_target(grid, actor.position % 3,
                target_type=target_type, main_target_type=main_type,
                main_target_value=main_value, sequence_limit=len(self.teams[self.enemy(actor.team)]))
        if center < 0:
            self.set_target_counts(actor, (), ())
            return []
        indices = [center] if count <= 0 else range_indices(center, shape, count, red=actor.team == 'red')
        for visit, index in enumerate(indices):
            if grid[index] is not None:
                grid[index].target_role = 'main' if visit == 0 else 'sub'
        recipients = [grid[i] for i in indices if grid[i] is not None]
        self.set_target_counts(actor, recipients, recipients)
        return recipients

    @staticmethod
    def set_target_counts(actor, recipients, enemy_targets):
        """109F: broadcast the live enemy-list count to this recipient list."""
        count = sum(not unit.is_dead() for unit in enemy_targets)
        actor.action_enemy_count = count
        live_count = sum(not unit.is_dead() for unit in recipients)
        for unit in recipients:
            unit.action_enemy_count = count
            if actor.char_type != 3:
                unit.range_live_count = live_count

    def change_sp(self, team, delta, reason):
        resource = self.sp[team]
        resource.current = max(0, min(resource.maximum, resource.current + delta))
        self.event('sp', team=team, value=resource.current, reason=reason)

    def cancel_reserved_skill(self, target):
        """E72/E68: stun/silence refund the live cost and unused SP charge.

        CostumeId is the reservation; clearing it does not undo the current
        costume used for ordinary attacks. E68 computes the cost at cancellation
        rather than returning the amount originally reserved in prepare.
        """
        if target.selected_skill is None:
            return
        refund = self.current_sp_cost(target) + target.remaining_sp
        target.remaining_sp = 0
        target.selected_skill = None
        self.change_sp(target.team, refund, 'skill reservation cancelled')

    def record_selected_skill(self, actor):
        """EAB: shared by normal action completion and CoolTimeChange 1450."""
        if actor.selected_skill is None:
            return
        _, config, definitions = actor.selected_skill
        record_skill_use(actor.skill_state, config.action, self.turn,
            burst_cooldown_decrease=config.burst_cooldown_decrease,
            skip_once=any(e.row.classType == 'Transformation'
                and e.row.id in [d.row.id for d in definitions] and e.elapsed != 0
                for e in actor.effects), cooldown_buff_consumed=False)

    def adjust_stats(self, target, effect, sign):
        for stat, value, relative in stat_contributions(effect):
            accumulator = target.relative if relative else target.additive
            accumulator[stat] = accumulator.get(stat, 0.0) + sign * value

    def remove(self, target, effect):
        if effect not in target.effects:
            return
        if effect.row.classType in ('StatBuff', 'BloodBlessing'):
            self.adjust_stats(target, effect, -1)
        if effect.row.classType == 'DeathTime':
            self.change_death_time_stats(target, effect, -effect.death_time_stacks)
        target.effects.remove(effect)
        if effect.row.classType == 'Aura':
            pending = getattr(self, 'deferred_aura_removals', None)
            if pending is None:
                pending = self.deferred_aura_removals = []
            pending.extend(aura_expiry_removals(effect, self.teams[target.team]))
        if effect.row.classType == 'AttackTypeChange':
            # 1457 clears the pointer; an older override is not restored.
            target.attack_override = None
        target.hidden = 6 in target.parent_subtypes
        self.event('effect_end', char=target.char_id, team=target.team, buff=effect.row.id)

    def cleanup(self, target):
        for e in list(target.effects):
            if e.expired:
                self.remove(target, e)
                if target.is_dead():
                    break

    def settle_death(self, target):
        """EC5/ECB: resolve after an effect/hit, never inside the HP write.

        Ordinary corpse effects survive the HP write, then EC4 clears them at
        the action/turn-effect boundary. EC8 clears them before revival.
        """
        if not target.is_dead() or target.char_id == 0:
            return False
        identity = target.char_id
        revived = resolve_death(self, target)
        if not revived:
            #ECB -> FB1: confirm each death before reselecting targets/actors.
            renumber_actions(self, target.team)
        if not revived and not getattr(target, 'death_reported', False):
            self.event('death', char=identity, team=target.team)
            target.death_reported = True
        if revived:
            target.death_reported = False
        return revived

    def apply(self, actor, target, definition, target_count=None):
        if target.is_dead() and definition.row.classType not in ('Summon', 'DeathZone'):
            return
        if definition.row.classType == 'Aura' and actor is not target:
            return
        if definition.conditional is not None and condition_matches(definition.condition, target, attacker=actor):
            self.event('conditional_replace', team=target.team, char=target.char_id,
                       parent=definition.row.id, child=definition.conditional.row.id)
            definition = definition.conditional
        row = definition.row
        if row.classType == 'BuffParent' and row.subType == 5:
            # 1376: the EFFECT marker returns before native registration.
            return
        immunity = effect_immunity(self.tables, target, row) if (target.innate_immunity or any(
            x.row.classType == 'Immune' for x in target.effects)) else 0
        if immunity == 2:
            self.event('immune', char=target.char_id, team=target.team, buff=row.id)
            return
        # 1075/E86: an already active Transformation is never reapplied or
        # refreshed by repeat uses of its skill, regardless of its creator.
        if any(x.row.classType=='Transformation' and x.row.id==row.id for x in target.effects):
            return
        if target_count is None:
            target_count = target.range_live_count
        e = EffectState(row, definition.parameters, actor, target_count=target_count,
                        creator_buff_count=sum(x.row.buffType == 0 and x.row.buffMakerType == 0 for x in actor.effects),
                        definition=definition, activation_turn=self.turn + 1)
        e.movement_immune = immunity == 1
        for change in target.effects:
            if change.row.classType == 'BuffTurnChange' and duration_change_applies(change, e, target):
                e.duration_adjustment += int(change.parameters.value)
        self.event('effect_start', actor=actor.char_id, char=target.char_id, team=target.team,
                   buff=row.id, value=e.value)
        if apply_special_effect(self, target, e):
            self.settle_death(target)
            return
        if row.classType == 'BuffGroupCheckAddBuff':
            for request in buff_group_check_applications(target, e, self.teams):
                self.apply(request.creator, request.target,
                    self.recreate_child(e, request.creator, parent_burst=False), request.target_count)
        if row.classType == 'BattleAreaBuff':
            # 1454/1232/12F5: setting a field resets ALL living units' ages.
            for units in self.teams.values():
                for unit in units:
                    if not unit.is_dead():
                        unit.area_buff_id = row.id
                        unit.area_creator_team = actor.team
                        unit.area_elapsed = 0
            self.event('area_start', buff=row.id, creator_team=actor.team)
            self.refresh_area(target.team)
            return
        if e.instant:
            self.execute(target, e)
            self.settle_death(target)
            return
        previous = next((x for x in target.effects if x.row.id == row.id and x.creator is actor), None)
        if previous:
            if e.stackable:
                if row.classType in ('StatBuff', 'BloodBlessing'):
                    self.adjust_stats(target, previous, -1)
                previous.refresh(e.parameters.overlap)
                if row.classType in ('StatBuff', 'BloodBlessing'):
                    self.adjust_stats(target, previous, 1)
                if row.classType == 'EnergyGuard':
                    self.initialize_energy(target, previous)
                return
            self.remove(target, previous)
        old_max = target.max_hp()
        if row.classType == 'StatBuff':
            self.adjust_stats(target, e, 1)
        target.effects.append(e)
        if row.classType == 'BuffParent' and row.subType in (1, 4):
            self.cancel_reserved_skill(target)
        if row.classType == 'Aura':
            if actor.source is not None:
                costume = self.current_costume_source(actor)
                burst = definition.source_burst_level if definition.source_burst_level >= 0 else actor.current_burst_level
                cfg, _ = self.program(actor, costume, burst)
                e.aura_range = cfg.attack_range, cfg.attack_range_count
            elif actor.selected_skill:
                cfg = actor.selected_skill[1]
                e.aura_range = cfg.attack_range, cfg.attack_range_count
            else:
                cfg, _ = self.program(actor, self.current_costume_source(actor),
                                      getattr(actor, 'current_burst_level', 0))
                e.aura_range = cfg.attack_range, cfg.attack_range_count
            self.refresh_auras(target.team)
        if row.classType == 'AttackTypeChange':
            target.attack_override = e
        elif row.classType == 'BuffTurnChange':
            for other in target.effects:
                if duration_change_applies(e, other, target):
                    other.duration_adjustment += int(e.parameters.value)
        elif row.classType == 'InitialCoolTime':
            target.skill_state.last_used.clear()
            target.cooldown_recorded.clear()
        elif row.classType == 'CoolTimeChange' and row.subType == 2:
            remember_cooldown_decrease(target.effects, target.skill_state.last_used, target.cooldown_recorded)
        elif row.classType == 'Immune' and row.subType == 1:
            group, excluded = int(e.parameters.value), int(e.parameters.magic)
            for other in list(target.effects):
                if other is e or other.row.buffMakerType != 0 or (excluded > 0 and excluded in other.row.buffGroup):
                    continue
                if immune_group_matches(self.tables, group, other.row):
                    self.remove(target, other)
        elif row.classType == 'Pressure':
            target.hp = min(target.get_stat(2), target.max_hp())
        if row.classType == 'DeathTime':
            # 13E1 uses turn parity, including units created on an even turn.
            e.elapsed = 0 if self.turn % 2 else 1
            self.change_death_time_stats(target, e, self.death_time_level())
            self.event('death_time', team=target.team, char=target.char_id,
                       buff=row.id, level=self.death_time_level())
        if row.classType=='Transformation':
            # 141C stores the OWNER's current costume, not BuffValue (a design).
            e.transformation_costume=target.skill_state.current_costume
            child = self.recreate_child(e, target, parent_burst=True)
            if child is not None:
                # 141C: the OWNER creates the child on itself, not the caster.
                self.apply(target, target, child)
        if row.classType == 'EnergyGuard':
            self.initialize_energy(target, e)
        if row.classType == 'StatBuff' and row.statType == 1 and old_max > 0:
            target.heal(max(0, target.max_hp() - old_max))
        if row.classType == 'BloodBlessing':
            self.adjust_stats(target, e, 1)
            if target is actor:
                cost = as_long(min(self.settings.HpMaxLimit, target.get_stat(2)) * row.magicValue)
                self.hurt(actor, target, cost, row.id, False, bypass_energy=True)
        target.hidden = 6 in target.parent_subtypes
        self.settle_death(target)

    def refresh_auras(self, team=None):
        for name in ((team,) if team else ('blue','red')):
            grid = self.grids[name]
            for owner in list(grid):
                if owner is None or owner.is_dead():
                    continue
                for effect in list(owner.effects):
                    if effect.row.classType != 'Aura':
                        continue
                    shape, count = effect.aura_range
                    recipients = [grid[i] for i in range_indices(owner.position, shape, count,
                        red=name == 'red') if grid[i] is not None]
                    dispatch_aura_update(aura_update(owner, effect, grid, recipients),
                        apply=self.apply, remove=self.remove)

    def clear_corpse_effects(self, units):
        """EC4/EA4: settled corpses lose effects at the native boundary."""
        for target in units:
            if target is None or not target.is_dead() or not target.effects:
                continue
            for effect in list(target.effects):
                self.remove(target, effect)
            target.area_buff_id = 0
            target.area_creator_team = ''
            target.area_elapsed = 0

    def flush_deferred(self, actor=None, *, action_end=True):
        """1080 repeat tail, or1260's narrower ordered action tail.

        Death callbacks precede enemy aura refresh and E75. At action end,
        1241 also clears corpses and dead summons before those aura callbacks.
        The actor's aura refresh follows enemy E75; its queued removals remain
        for an owner-root or turn boundary, as in the original engine.
        """
        finish_deferred_deaths(self, clear_summons=False)
        teams = ((actor.team, self.enemy(actor.team)) if actor is not None else
                 ('blue', 'red'))
        if action_end:
            for team in teams:
                self.clear_corpse_effects(self.grids[team])
            clear_dead_summons(self)
        if actor is None:
            for team in teams:
                self.refresh_auras(team)
            self.flush_effect_removals(teams)
        else:
            enemy = self.enemy(actor.team)
            self.refresh_auras(enemy)
            self.flush_effect_removals((enemy,))
            if action_end:
                self.refresh_auras(actor.team)

    def flush_effect_removals(self, teams=('red', 'blue')):
        """123F/E75: drain selected recipients without refreshing auras.

        This boundary is narrower than action completion: it neither creates
        fresh aura children nor performs another deferred-death action batch.
        E75 drains each recipient's pending list in insertion order.
        """
        pending = getattr(self, 'deferred_aura_removals', ())
        for team in teams:
            for target in self.grids[team]:
                if target is not None:
                    for recipient, effect in pending:
                        if recipient is target:
                            self.remove(target, effect)
        self.deferred_aura_removals = [(target, effect) for target, effect in pending
                                       if target.team not in teams]

    def special_initialize_unit(self, unit):
        if self.death_time_level() > 0:
            row = self.tables.get('BuffTable', self.settings.deathTimeBuffId)
            self.apply(unit, unit, EffectDefinition(row, EffectParameters.from_table(row), -1))
        if hasattr(self, 'grids'):
            self.refresh_auras(unit.team)
            self.refresh_area(unit.team)

    def special_additional_damage(self, target, effect, critical):
        return self.additional_damage(target, effect, critical)

    def child_definition(self, effect, buff_id=None):
        buff_id = effect.row.AddBuffId if buff_id is None else buff_id
        if not buff_id:
            return None
        definition = effect.definition
        if definition is not None:
            for child in (definition.additional, definition.conditional):
                if child is not None and child.row.id == buff_id:
                    return child
        row = self.tables.get('BuffTable', buff_id)
        return EffectDefinition(row, EffectParameters.from_table(row), -1)

    def current_costume_source(self, actor, costume_id=None):
        costume_id = actor.skill_state.current_costume if costume_id is None else costume_id
        priorities = getattr(self, 'priority_choices', {}).get((actor.team, actor.identity), ())
        choices = (*actor.source.available_costumes, *(costume for costume, _ in priorities))
        return next((costume for costume in choices
                     if costume.id == costume_id), actor.source.costume)

    def recreate_child(self, effect, creator, *, parent_burst):
        """1365/136E: child construction re-reads its actual creator's records.

        141C inherits the parent breakthrough but uses the owner's costume;
        145A/1426 select the new creator's current costume and breakthrough.
        A graph resolved for another creator cannot supply these modifiers.
        """
        child = self.child_definition(effect)
        if child is None or creator.source is None:
            return child
        costume = self.current_costume_source(creator)
        origin = effect.definition
        burst = (origin.source_burst_level if parent_burst and origin is not None
                 and origin.source_burst_level >= 0 else getattr(creator, 'current_burst_level', 0))
        if (creator is effect.creator and child.source_costume_id == costume.id
                and child.source_burst_level == burst):
            return child
        return resolve_effect_definition(self.tables, child.row.id, costume=costume,
            burst_level=burst, shared_potential=getattr(self, 'shared_potential', {}).get(
                (creator.team, costume.inven_index, costume.id)))

    def additional_damage(self, target, effect, critical=False):
        """138C: numeric child contribution, not a second applied effect.

        The DotDamage child intentionally multiplies its value twice. The
        original IL does this too; flattening AddBuff would change both this
        arithmetic and the random stream.
        """
        child = self.child_definition(effect)
        if child is None or effect.row.classType not in ('DotDamage', 'Vampire', 'SelfDestruction'):
            return 0
        row, p, actor = child.row, child.parameters, effect.creator
        if row.classType == 'Vampire':
            raw = target.get_stat(2)
            if row.statType in (1,2):
                raw = min(self.settings.HpMaxLimit, raw)
            amount, _ = self.damage(actor, target, int(raw) * p.value, dtype='true', raw_result=True)
            self.heal_unit(actor, as_long(amount * p.magic), actor, row.id)
            return amount
        if row.classType != 'DotDamage':
            return 0
        owner = actor if row.ownerType == 0 else target
        raw = owner.get_stat(row.statType)
        if row.statType in (1,2):
            raw = max(0, min(self.settings.HpMaxLimit, raw))
        raw *= p.value
        raw *= (p.value + p.magic * effect.target_count if row.subType in (10,11,12)
                else p.value * effect.target_count if row.subType in (20,21,22) else p.value)
        dtype = ('normal', 'true', 'pure')[row.subType % 10] if row.subType in (0,1,2,10,11,12,20,21,22) else 'normal'
        return self.damage(actor, target, raw, dtype=dtype,
            buff_groups=row.buffGroup if dtype != 'true' else None, forced_critical=critical, raw_result=True)[0]

    def current_sp_cost(self, actor):
        costume = self.current_costume_source(actor)
        config, _ = self.program(actor, costume, actor.current_burst_level)
        delta = dynamic_sp_adjustment(actor.effects, self.turn, self.settings) if any(
            e.row.classType == 'SpReduction' for e in actor.effects) else 0
        return with_dynamic_modifiers(config, sp_adjustment=delta, cooldown_decrease=0).action.charged_sp

    def heal_unit(self, target, amount, actor, buff_id, critical=False):
        if target.is_dead():
            return
        before = target.get_stat(2)
        target.heal(amount)
        self.event('heal', actor=actor.char_id, char=target.char_id, team=target.team,
                   amount=amount, before=before, after=target.get_stat(2), critical=critical)

    def critical(self, actor, target=None):
        probability = actor.get_stat(7)
        if target is not None and (actor.element, target.element) in ((0, 1), (1, 2), (2, 0), (3, 4), (4, 3)):
            probability *= self.settings.strongElementEffect
        decision = critical_decision(self.rng, probability, actor.critical_mode)
        actor.critical_mode = decision.next_mode
        return decision.active

    def enhanced(self, actor, target, *, normal=False, dtype='normal', dot=False, wounded=False):
        value = 0.0
        for e in actor.effects:
            if e.row.classType != 'EnhancedDamage':
                continue
            kind, threshold = e.row.subType, e.parameters.magic
            # 0x06000EA1 deliberately supplies the TARGET attack type.
            conditions = {0: True, 1: target.attack_type == 0, 2: target.attack_type == 1,
                3: target.chain >= threshold, 4: target.chain <= threshold,
                6: any(int(threshold) in x.row.buffGroup for x in target.effects),
                7: dtype == 'true', 8: dtype == 'pure',
                9: getattr(actor, 'attack_move_type', 0) == 0,
                10: getattr(actor, 'attack_move_type', 0) == 1,
                11: target.get_stat(2) / target.max_hp() >= threshold,
                12: target.get_stat(2) / target.max_hp() <= threshold,
                13: getattr(actor, 'action_repeat_count', 1) == threshold,
                14: normal, 15: wounded, 16: dot}
            if kind == 5:
                active = target.chain % threshold == 0
            elif kind in conditions:
                active = conditions[kind]
            else:
                raise UnsupportedBattleMechanism(f'EnhancedDamage subtype {kind}')
            if active:
                value += e.value
        return value

    def vulnerability(self, actor, target, buff_groups):
        value = 0.0
        for e in target.effects:
            if e.row.classType != 'Vulnerable':
                continue
            kind = e.row.subType
            elements = {3:1, 4:0, 5:2, 6:4, 7:3}
            active = (kind == 0 or (kind in (1,2) and actor.attack_type == kind-1)
                or (kind in elements and actor.element == elements[kind])
                or (kind == 8 and actor.is_summon)
                or (kind == 9 and buff_groups is not None and int(e.row.magicValue) in buff_groups))
            if active:
                value += e.value
        return value

    def initialize_energy(self, target, e):
        owner = e.creator if e.row.ownerType == 0 else target
        raw = owner.get_stat(e.row.statType)
        if e.row.statType in (1,2):
            raw = max(0, min(self.settings.HpMaxLimit, raw))
        e.energy = e.max_energy = as_long(raw * e.value)
        self.event('energy', team=target.team, char=target.char_id, buff=e.row.id, remaining=e.energy)

    def damage(self, actor, target, raw, *, dtype='normal', normal=False, dot=False, buff_groups=None, wounded=False,
               forced_critical=None, raw_result=False):
        if actor.attack_override is not None:
            dtype = ('normal', 'true', 'pure')[actor.attack_override.row.subType]
        strong = (actor.element, target.element) in ((0, 1), (1, 2), (2, 0), (3, 4), (4, 3))
        weak = (target.element, actor.element) in ((0, 1), (1, 2), (2, 0))
        element = actor.get_stat(9) if strong else -target.get_stat(10) if weak else 0.0
        # 108F -> 1094(true): true damage skips the entire Vulnerable lookup,
        # including unconditional/type/element entries, but retains Enhanced.
        category = 1.0 if dtype == 'true' else 1.0 + self.vulnerability(actor, target, buff_groups)
        category += self.enhanced(actor, target, normal=normal, dtype=dtype, dot=dot, wounded=wounded)
        chain = chain_multiplier(actor, target, self.settings)
        crit = (self.critical(actor, target) if forced_critical is None else forced_critical) if dtype != 'true' else False
        if dtype == 'normal':
            barrier = 1.0
            for e in target.effects:
                if e.row.classType == 'Barrier' and e.row.subType in (0, actor.attack_type + 1):
                    barrier *= 1.0 - e.value
            factors = NormalDamageFactors(raw, crit, actor.get_stat(8), target.get_stat(5 + actor.attack_type),
                barrier, category, True, element, chain, self.death_time_damage_bonus(target), None, None, None,
                self.settings.minAttackDamage)
            amount = normal_damage(factors).damage
        else:
            amount = raw if dtype == 'true' else client_truncate(raw, 0)
            if crit:
                amount += amount * actor.get_stat(8)
            amount = client_truncate(amount + amount * element, 0)
            amount = client_truncate(amount * category, 0) * chain
            # 1090 applies DeathTime after chain; 108F (true damage) omits it.
            bonus = self.death_time_damage_bonus(target) if dtype == 'pure' else 0.0
            if bonus > 0:
                amount = client_truncate(amount * (1.0 + bonus), 0)
            amount = max(amount, self.settings.minAttackDamage)
        return (amount if raw_result else as_long(amount)), crit

    def hurt(self, actor, target, damage, buff_id, crit, *, bypass_energy=False, event_type='damage'):
        if target.is_dead():
            return
        before = target.get_stat(2)
        reactive = []
        if event_type not in ('wounded', 'dot', 'knockback_crash', 'dodge'):
            for spec in reactive_damage_specs(target):
                calculated, rcrit = self.damage(spec.creator, target, spec.raw_damage,
                    buff_groups=spec.buff_groups, raw_result=True)
                extra = reactive_damage_amount(spec, calculated)
                reactive.append((spec, extra, rcrit))
        # C4B/1091 builds the payload (including reactive critical rolls) before
        # EC1/E7B checks its primary creator's attack type. An immune payload
        # never touches shields, last-damage accumulation or HP.
        if (actor is not None and actor.skill_state.current_costume != 0
                and actor.attack_type + 7 in target.parent_subtypes):
            self.event('damage_immune', actor=actor.char_id, target=target.char_id,
                       team=target.team, buff=buff_id, attack_type=actor.attack_type,
                       damage=0, before=before, after=before)
            return
        hp_damage = damage + sum(extra for _, extra, _ in reactive)
        target.last_damage += hp_damage
        # EC1's protected object predicate is later than accumulated incoming
        # damage, but earlier than EDA shields and the HP write.
        protected = target.char_type in (8, 9)
        if protected:
            hp_damage = 0
        elif not bypass_energy:
            for shield in list(target.effects):
                if shield.row.classType != 'EnergyGuard' or hp_damage <= 0:
                    continue
                absorbed = min(hp_damage, shield.energy)
                hp_damage -= absorbed
                shield.energy -= absorbed
                self.event('energy', team=target.team, char=target.char_id,
                           buff=shield.row.id, remaining=shield.energy, absorbed=absorbed)
            # EDA removes every expired shield before returning to EC1, even
            # when the last absorber reduced this payload to zero.
            for shield in list(target.effects):
                if shield.row.classType == 'EnergyGuard' and shield.expired:
                    self.remove(target, shield)
        # BattleUnit 0x06000E55 clamps the stored HP as well as its getter.
        target.hp = max(0, before - hp_damage)
        self.event('damage', actor=actor.char_id, target=target.char_id, team=target.team,
                   actor_team=actor.team, costume=actor.skill_state.current_costume,
                   buff=buff_id, damage=damage, hp_damage=hp_damage,
                   before=before, after=target.get_stat(2), critical=crit)
        for spec, extra, rcrit in reactive:
            self.event('reactive_damage', actor=spec.creator.char_id, target=target.char_id,
                team=target.team, actor_team=spec.creator.team,
                costume=spec.creator.skill_state.current_costume,
                buff=spec.effect.row.id, damage=extra, critical=rcrit)

    def execute(self, target, e):
        e.tick()
        row, actor = e.row, e.creator
        if execute_special_effect(self, target, e):
            return
        if row.classType == 'DeathTime':
            # 13E2: a separate end-of-turn pass, after all ordinary effects.
            if e.elapsed >= 2:
                e.elapsed = 0
                self.change_death_time_stats(target, e, 1)
                self.event('death_time_increment', team=target.team, char=target.char_id,
                           buff=row.id, applied_stacks=e.death_time_stacks)
            e.after_execute()
        elif row.classType == 'DotDamage':
            owner = actor if row.ownerType == 0 else target
            raw = owner.get_stat(row.statType)
            if row.statType in (1, 2):
                raw = max(0, min(self.settings.HpMaxLimit, raw))
            subtype = row.subType
            if subtype in (10, 11, 12):
                multiplier = e.value + e.magic * e.target_count
            elif subtype in (20, 21, 22):
                multiplier = e.value * e.target_count
            elif subtype in (30, 31, 32):
                multiplier = e.value + e.magic * e.creator_buff_count
            elif subtype == 40:
                multiplier = e.value + e.magic * getattr(actor, 'remaining_sp', 0)
            elif subtype in (60,61,62):
                multiplier = e.value + e.magic * self.current_sp_cost(actor)
            elif subtype == 70:
                multiplier = e.value + e.magic * sum(x.row.buffMakerType == 0 and x.row.buffType == 1 for x in target.effects)
            elif subtype in (80,81,82,90,91,92):
                owner = target if subtype < 90 else actor
                group_count = sum(x.stacks for x in owner.effects
                    if x.row.buffMakerType == 0 and int(row.magicValue) in x.row.buffGroup)
                multiplier = e.value * group_count
            else:
                multiplier = e.value
            raw *= multiplier
            if subtype in (51,52,53):
                raw += as_long(e.magic * sum(x.energy or 0 for x in actor.effects if x.row.classType == 'EnergyGuard'))
            if subtype in (60,61,62):
                raw = as_long(raw)
            # 13D9 dispatches explicit labels, not subtype % 10. In particular
            # 41/42 and 90..92 use NORMAL despite their trailing digit.
            dtype = ('true' if subtype in (1,11,21,31,52,61,81) else
                     'pure' if subtype in (2,12,22,32,53,62,82) else 'normal')
            amount, crit = self.damage(actor, target, raw, dtype=dtype,
                                       dot=e.duration > 0,
                                       buff_groups=row.buffGroup if dtype != 'true' else None, raw_result=True)
            amount += self.additional_damage(target, e, crit)
            self.hurt(actor, target, as_long(amount), row.id, crit, bypass_energy=dtype == 'pure',
                event_type='dot' if e.duration > 0 else 'damage')
        elif row.classType == 'Vampire':
            raw = target.get_stat(2)
            if row.statType in (1,2):
                raw = min(self.settings.HpMaxLimit, raw)
            amount, _ = self.damage(actor, target, int(raw) * e.parameters.value, dtype='true', raw_result=True)
            healing = as_long(as_long(amount) * e.parameters.magic)
            amount += self.additional_damage(target, e, False)
            self.hurt(actor, target, as_long(amount), row.id, False, bypass_energy=True)
            self.heal_unit(actor, healing, actor, row.id)
        elif row.classType == 'Heal':
            owner = actor if row.ownerType == 0 else target
            raw = owner.get_stat(row.statType)
            if row.statType in (1, 2):
                raw = max(0, min(self.settings.HpMaxLimit, raw))
            raw *= e.value
            crit = self.critical(actor)
            if crit:
                raw += raw * actor.get_stat(8)
            amount = as_long(raw)
            self.heal_unit(target, amount, actor, row.id, crit)
        elif row.classType == 'EnergyGuard':
            if e.magic > 0:
                owner = actor if row.ownerType == 0 else target
                raw = owner.get_stat(row.statType)
                if row.statType in (1,2):
                    raw = max(0, min(self.settings.HpMaxLimit, raw))
                e.energy = min(e.max_energy, e.energy + as_long(raw * e.magic))
            e.after_execute()
        elif row.classType == 'SkillPointBuff':
            if row.subType == 0:
                self.change_sp(target.team, int(e.parameters.value), str(row.id))
            else:
                self.change_sp(actor.team, int(e.parameters.value), str(row.id))
                self.change_sp(target.team, -int(e.parameters.magic), str(row.id))
        elif row.classType == 'BuffGroupCancel':
            for other in list(target.effects):
                r = other.row
                if r.buffCountType in (2, 3) or r.buffMakerType == 5:
                    continue
                if row.subType == 0:
                    cancel = int(e.parameters.value) in r.buffGroup
                elif int(e.parameters.magic) in r.buffGroup:
                    cancel = False
                elif row.subType in (1, 2, 3, 6):
                    cancel = (row.subType == 3 or (row.subType == 1 and r.buffType == 0)
                        or (row.subType == 2 and r.buffType == 1)
                        or (row.subType == 6 and r.buffMakerType == 0 and r.buffType == 1))
                else:
                    raise UnsupportedBattleMechanism(f'Cancel subtype {row.subType}')
                if cancel:
                    self.remove(target, other)
        elif row.classType == 'CoolTimeChange' and row.subType != 2:
            if actor.selected_skill is not None:
                self.record_selected_skill(actor)
                actor.cooldown_recorded_early = True
            change_cooldown(target, row.subType, int(e.value), target.action_enemy_count)
        elif row.classType == 'ContentAddBuff':
            # 1460: all three content providers return zero outside roguelike.
            pass
        elif row.classType == 'InitialCoolTime':
            target.skill_state.last_used.clear()
            target.cooldown_recorded.clear()
        elif row.classType == 'BuffTurnChange' and e.instant:
            for other in target.effects:
                if duration_change_applies(e, other, target):
                    other.duration_adjustment += int(e.parameters.value)
        elif row.classType not in ('StatBuff', 'BloodBlessing', 'EnhancedDamage', 'Barrier', 'BuffParent', 'Vulnerable', 'Transformation', 'Dodge', 'WoundedAddBuff',
                'AttackTypeChange', 'BuffTurnChange', 'ChainBonusBuff', 'ChainBuff', 'ChainKeeperBuff', 'ChainLimit',
                'CoolTimeChange', 'Immune', 'InitialCoolTime', 'Pressure', 'SpReduction', 'Revival',
                'Aura', 'ChainAddBuff', 'BuffGroupCheckAddBuff', 'HitCountReactiveBuff'):
            raise UnsupportedBattleMechanism(row.classType)
        if row.classType in ('DotDamage', 'Heal', 'Vampire'):
            e.after_execute()

    def hit(self, actor, target):
        self.settle_death(target)
        # Explicit processor 107B/115D: surviving recipients react after ALL
        # effects of this hit, before hit counters/chain. Counter damage does
        # not recursively trigger another wounded callback.
        if not target.is_dead():
            for e in list(target.effects):
                if e.row.classType != 'WoundedAddBuff':
                    continue
                kind = e.row.subType
                if kind in (1,2) and getattr(actor, 'attack_move_type', 0) != kind - 1:
                    continue
                if kind in (3,4) and actor.attack_type != kind - 3:
                    continue
                scope = int(e.row.magicValue)
                recipients = ([actor] if scope == 0 else [e.creator] if scope == 1 else
                    [u for u in self.teams[e.creator.team]] if scope == 2 else self.teams[actor.team])
                if e.value != 0 and scope in (0,3):
                    for recipient in list(recipients):
                        if recipient.is_dead():
                            continue
                        if kind in (10,11,12):
                            raw = target.last_damage
                            dtype = ('normal','true','pure')[kind - 10]
                        else:
                            owner = target if e.row.ownerType == 0 else recipient
                            raw = owner.get_stat(e.row.statType)
                            if e.row.statType in (1,2):
                                raw = max(0, min(self.settings.HpMaxLimit, raw))
                            dtype = 'normal'
                        amount, crit = self.damage(target, recipient, raw * e.value, dtype=dtype,
                            buff_groups=e.row.buffGroup if dtype != 'true' else None, wounded=True)
                        self.event('counter', actor=target.char_id, target=recipient.char_id, buff=e.row.id)
                        self.hurt(e.creator, recipient, amount, e.row.id, crit, bypass_energy=kind == 12, event_type='wounded')
                        self.settle_death(recipient)
                child = self.child_definition(e)
                if child is not None:
                    for recipient in list(recipients):
                        self.apply(e.creator, recipient, child)
        for e in list(target.effects):
            e.on_hit()
        self.cleanup(target)
        self.increment_chain(actor, target)

    def increment_chain(self, actor, target, *, record_gain=True):
        context = getattr(self, '_hit_context', None)
        if context is not None:
            if getattr(target, '_chain_context', None) == context:
                return 0
            target._chain_context = context
        before = target.chain
        target.chain = min(self.settings.chainMaxCount, chain_limit(actor),
            target.chain + 1 + max(0, chain_addition(actor, target)))
        if record_gain:
            actor.action_chain_gain = max(getattr(actor, 'action_chain_gain', 0), target.chain - before)
        return target.chain - before

    def dispatch_chain_children(self, actor, gain):
        for effect in list(actor.effects):
            if effect.row.classType == 'ChainAddBuff':
                for request in chain_add_applications(actor, effect, gain):
                    self.apply(request.creator, request.target,
                        self.recreate_child(effect, request.creator, parent_burst=False), request.target_count)

    def special_knockback_chain(self, actor, target):
        gain = self.increment_chain(actor, target, record_gain=False)
        self.dispatch_chain_children(actor, gain)

    def dodges(self, actor, target):
        """E9C/E9D, explicit normal 107B and skill 115D: before damage/crit.

        Each skill repeat rolls separately, skips ALL target effects and hit
        counters on success, and consumes no RNG at probability 0 or >= 1.
        Unsupported ignore-dodge skill classes still fail at program loading.
        """
        if 9 in target.parent_subtypes:
            return False
        if actor.selected_skill and any(d.row.classType == 'SelfDestruction' or
                (d.row.classType == 'BuffParent' and d.row.subType == 9)
                for d in actor.selected_skill[2]):
            return False
        effects = [e for e in target.effects if e.row.classType == 'Dodge']
        rate = sum(e.dodge_rate for e in effects)
        if rate <= 0:
            return False
        draw = self.rng.next_int(0, 100) if rate < 1 else None
        active = draw is None or rate * 100.0 >= draw
        self.event('dodge_roll', actor=actor.char_id, target=target.char_id,
                   team=target.team, rate=rate, draw=draw, success=active)
        if active:
            for e in effects:
                e.on_dodge()
            self.cleanup(target)
        return active

    def act(self, actor):
        actor.action_chain_gain = 0
        skill_interrupted = False
        targets = self.targets(actor)
        # 109E/109F: roles follow ordered range expansion, including dead
        # occupied slots; the first slot is the main target, never reselected
        # after a repeat kills it.
        actor.last_action_turn = self.turn
        if 1 in actor.parent_subtypes:
            self.event('stun', char=actor.char_id, team=actor.team)
            return
        self.event('action', char=actor.char_id, team=actor.team,
                   costume=actor.selected_skill[0].id if actor.selected_skill else 0,
                   targets=[t.char_id for t in targets])
        if actor.selected_skill:
            costume, config, definitions = actor.selected_skill
            actor.action_repeat_count = config.repeat_count
            actor.action_enemy_count = sum(not u.is_dead() for u in targets)
            for definition in definitions:
                if definition.row.buffApplyType:
                    owner_targets = self.targets(actor, owner_effect=definition.row, enemy_targets=targets)
                    count = sum(not u.is_dead() for u in owner_targets)
                    for target in owner_targets:
                        self.apply(actor, target, definition, count)
                    if hasattr(self, 'grids'):
                        self.flush_effect_removals((actor.team,))
            enemy_effects = [d for d in definitions if d.row.buffApplyType == 0]
            self.defer_special_deaths = False
            if any(d.row.classType == 'KnockBack' for d in definitions):
                costume_row = self.tables.get('CostumeTable', costume.id)
                original_skill = self.tables.get('SkillTable', (costume_row.skillGroupId, costume.level))
                self.defer_special_deaths = original_skill.repeatCount == 1
            count = sum(not u.is_dead() for u in targets)
            actor.revival_interrupted = False
            for repeat in range(config.repeat_count if enemy_effects else 0):
                actor.critical_mode = CriticalMode.CHECK
                if actor.revival_interrupted:
                    actor.revival_interrupted = False
                    skill_interrupted = True
                    break
                if actor.is_dead() and not actor.self_destructing:
                    skill_interrupted = True
                    break
                actor.action_chain_gain = 0
                for visit, target in enumerate(targets):
                    if self.dodges(actor, target):
                        continue
                    self._hit_context = (self.turn, actor.identity, repeat, visit)
                    target.last_damage = 0
                    for definition in enemy_effects:
                        self.apply(actor, target, definition, count)
                    self.hit(actor, target)
                self.dispatch_chain_children(actor, actor.action_chain_gain)
                if hasattr(self, 'grids'):
                    self.flush_deferred(actor, action_end=False)
            # Original1080 returns immediately on an interrupted repeat. It
            # skips107F, including critical reset, cooldown recording and
            # reservation release;1260 still runs its outer action cleanup.
            if not skill_interrupted:
                actor.critical_mode = CriticalMode.NONE
                if not actor.cooldown_recorded_early:
                    self.record_selected_skill(actor)
                actor.cooldown_recorded_early = False
        else:
            actor.action_repeat_count = 1
            actor.action_enemy_count = sum(not u.is_dead() for u in targets)
            for visit, target in enumerate(targets):
                if target.is_dead():
                    continue
                if self.dodges(actor, target):
                    continue
                self._hit_context = (self.turn, actor.identity, -1, visit)
                target.last_damage = 0
                raw = actor.get_stat(3 + actor.attack_type)
                amount, crit = self.damage(actor, target, raw, normal=True)
                self.hurt(actor, target, amount, 0, crit)
                self.hit(actor, target)
            for e in actor.effects:
                e.on_normal_attack()
            self.cleanup(actor)
            ct = self.tables.get('CostumeTable', actor.skill_state.current_costume)
            self.change_sp(actor.team, ct.spAttackAddCount, 'normal attack')
        self._hit_context = None
        if not actor.selected_skill:
            self.dispatch_chain_children(actor, actor.action_chain_gain)
        if not skill_interrupted:
            actor.selected_skill = None
        actor.self_destructing = False
        if hasattr(self, 'grids'):
            self.flush_deferred(actor)

    def winner(self):
        # 11F2: blue defeat has precedence for simultaneous annihilation.
        if all(u.is_dead() for u in self.teams['blue'] if counts_for_victory(u)):
            return 'red'
        if all(u.is_dead() for u in self.teams['red'] if counts_for_victory(u)):
            return 'blue'
        return None

    def run(self, *, max_turns=200):
        """max_turns is a watchdog, NEVER a rule for assigning a winner."""
        self.start_priority_skills()
        while self.turn <= max_turns:
            # Engine 0x0600131A synchronizes BOTH teams at each turn start;
            # BattleUnit 0x06000D65 resets chains in absence of KeepChain.
            # KeepChain is not in SUPPORTED, so it cannot be silently dropped.
            for units in self.teams.values():
                for unit in units:
                    #1317 excludes dead display units before131A/D65.
                    if not unit.is_dead():
                        reset_chain(unit)
                    unit.death_time_level = self.death_time_level()
            name = 'blue' if self.turn % 2 else 'red'
            self.refresh_area(name)
            self.prepare(name)
            self.start_death_time()
            index = 0
            while True:
                actor, index = next_actor(self.action_order(name), self.turn, index)
                if actor is None:
                    break
                self.act(actor)
                if self.winner():
                    break
            # Machine125E skips125F after an action has decided the result,
            # but still completes E75, SP addition and turn advancement.
            if not self.winner():
                # 125F -> 11EE: reset BOTH teams before RED's first DOT can
                # consult a BLUE creator's cached critical decision.
                for team in ('red', 'blue'):
                    for unit in self.grids[team]:
                        if unit is not None:
                            unit.critical_mode = CriticalMode.NONE
                for team in ('red', 'blue'):
                    for unit in self.grids[team]:
                        if unit is None or unit.is_dead():
                            continue
                        unit.area_elapsed += 1  # E92, before effect ticks.
                        for effect in list(unit.effects):
                            if effect not in unit.effects:
                                continue
                            if effect.row.classType == 'DeathTime':
                                continue
                            self.execute(unit, effect)
                            self.settle_death(unit)
                            if unit.is_dead():
                                self.clear_corpse_effects((unit,))
                                break
                        self.cleanup(unit)
                # 11EF -> 1241/1243 releases newly dead spawn slots before
                # the zone counters and the separate DeathTime pass.
                for team in (name, self.enemy(name)):
                    self.clear_corpse_effects(self.grids[team])
                clear_dead_summons(self)
                tick_death_zones(self)
                # 125F/123C/E94: RED then BLUE, after ordinary effects.
                for team in ('red', 'blue'):
                    for unit in self.grids[team]:
                        if unit is not None and not unit.is_dead():
                            for effect in list(unit.effects):
                                if effect.row.classType == 'DeathTime':
                                    self.execute(unit, effect)
                clear_dead_summons(self)
            self.flush_effect_removals()
            for team in ('red', 'blue'):
                self.change_sp(team, self.settings.spTurnAddPvPCount, 'turn boundary')
            self.turn += 1
            if self.winner():
                return self.outcome()
        raise RuntimeError('Battle watchdog exceeded without a computed winner')

    def outcome(self):
        return BattleOutcome(self.winner(), self.turn,
            tuple(u.char_id for u in self.teams['blue'] if u.is_dead()),
            tuple(u.char_id for u in self.teams['red'] if u.is_dead()),
            tuple((name, u.char_id, u.get_stat(2)) for name in ('blue', 'red') for u in self.teams[name]),
            self.rng.draws)
