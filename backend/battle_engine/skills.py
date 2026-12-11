"""Skill configuration with potential/burst changes; no effect execution.

Evidence: skill-tables 0x06003EF2/F3/F5, 0x06003F09 and their closures.
Locked node filtering is supplied by the battle mode, never inferred here.
"""
from dataclasses import dataclass, replace
from .random import f32
from .actions import ResolvedSkill


@dataclass(frozen=True)
class SkillConfiguration:
    action: ResolvedSkill
    attack_range: int
    attack_range_count: int
    burst_cooldown_decrease: int
    repeat_count: int


def dynamic_sp_adjustment(effects, turn, settings):
    """EA2/1443/1447: unstacked SP values activate on the following turn."""
    total = 0
    for effect in effects:
        if effect.row.classType != 'SpReduction':
            continue
        if turn >= effect.activation_turn:
            total += int(effect.parameters.value)
    return min(settings.SpReductionMax, max(settings.SpReductionMin, total))


def dynamic_cooldown_decrease(effects, costume_id, last_used, recorded):
    """E88/E89: keep the greatest live/recorded reduction for used skills."""
    current = sum(int(effect.value) for effect in effects
                  if effect.row.classType == 'CoolTimeChange' and effect.row.subType == 2)
    return max(current, recorded.get(costume_id, current)) if costume_id in last_used else current


def remember_cooldown_decrease(effects, last_used, recorded):
    """E8A: retain a positive peak for each skill which already has history."""
    current = sum(int(effect.value) for effect in effects
                  if effect.row.classType == 'CoolTimeChange' and effect.row.subType == 2)
    if current > 0:
        for costume_id in last_used:
            recorded[costume_id] = max(current, recorded.get(costume_id, current))


def with_dynamic_modifiers(configuration, *, sp_adjustment, cooldown_decrease):
    """Recompute action-time cost/readiness without caching transient buffs.

    Pass a configuration resolved with zero dynamic modifiers. The underlying
    SP values are clamped before this adjustment; eligibility adds burst only
    after the second clamp (E65/E67/104F). Cooldown never falls below one when
    a positive dynamic reduction applies to a nonzero cooldown (3EF3).
    """
    action = configuration.action
    cooldown = action.cooldown
    if cooldown_decrease > 0 and cooldown > 0:
        cooldown = int(max(1.0, f32(cooldown - cooldown_decrease)))
    return replace(configuration, action=replace(action, cooldown=cooldown,
        charged_sp=max(0, action.charged_sp + sp_adjustment),
        eligibility_sp=max(0, action.eligibility_sp - action.burst_sp + sp_adjustment) + action.burst_sp))


def resolve_skill(tables, costume, *, active_node_ids, burst_level,
                  dynamic_sp_adjustment, dynamic_cooldown_decrease):
    """Explicit active nodes and dynamic modifiers prevent silent omissions.

The returned eligibility cost uses no burst in the underlying SP formula;
the caller adds burst SP, matching 0x0600104F. Charge cost includes burst
before clamping, matching 0x06000E65. These differ when reductions hit zero.
"""
    row = tables.get('CostumeTable', costume.id)
    skill = tables.get('SkillTable', (row.skillGroupId, costume.level))
    nodes = [tables.get('CostumeNodeTable', (costume.id, node)) for node in active_node_ids]
    bursts = []
    burst_rows = tables.rows('CostumeBurstTable') if burst_level else {}
    for level in range(1, burst_level + 1):
        # Missing levels are skipped by the client's null check.
        burst = burst_rows.get((costume.id, level))
        if burst is not None:
            bursts.append(burst)
    minus_sp = sum(n.spDecreaseValue for n in nodes if n.nodeType == 5)
    burst_sp = sum(b.spReqCount for b in bursts)
    burst_cd = sum(b.cooldownDecreaseValue for b in bursts)
    cooldown = int(max(0.0, f32(skill.cooldown - sum(n.cooldownDecreaseValue for n in nodes if n.nodeType == 6))))
    if dynamic_cooldown_decrease > 0 and cooldown > 0:
        cooldown = int(max(1.0, f32(cooldown - dynamic_cooldown_decrease)))
    cost = int(max(0.0, f32(skill.spReqCount + burst_sp - minus_sp)))
    charged = max(0, cost + dynamic_sp_adjustment)
    base_cost = int(max(0.0, f32(skill.spReqCount - minus_sp)))
    eligibility = max(0, base_cost + dynamic_sp_adjustment) + burst_sp
    kind, count = skill.attackRange, skill.attackRangeCount
    # 3F09 returns before node or breakthrough range overrides. Merely being
    # a BattleAreaBuff is insufficient: its positive BuffValue must resolve.
    area_range = False
    if skill.buffId:
        first = tables.get('BuffTable', skill.buffId[0])
        area_range = (first.classType == 'BattleAreaBuff' and first.buffValue > 0
                      and int(first.buffValue) in tables.rows('BattleFieldBuffTable'))
    for node in nodes:
        if node.nodeType == 7:
            kind, count = node.attackRange, node.attackRangeCount
            break
    for burst in bursts:
        if burst.modifyAttackRange != 0:
            kind, count = burst.modifyAttackRange, burst.modifyAttackRangeCount
            break
    if area_range:
        kind, count = 6, 1
    return SkillConfiguration(ResolvedSkill(costume.id, costume.level, cooldown,
                              eligibility, charged, burst_sp, skill.skillUseRate),
                              kind, count, burst_cd,
                              skill.repeatCount + sum(b.modifyRepeatCount for b in bursts))
