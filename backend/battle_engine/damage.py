"""Normal-damage and critical decisions, preserving client operation order.

These functions consume *resolved* runtime factors. Resolving a skill's buff
graph/targets is a separate required layer, not implicitly assumed absent.
Evidence: 0x0600108E, 0x06001092/93; actual numeric helpers are parity tested.
"""
from dataclasses import dataclass
from enum import IntEnum
from .numeric import client_truncate, client_round
from .random import f32

class CriticalMode(IntEnum):
    NONE = 0
    CHECK = 1
    ACTIVE = 2
    DEACTIVE = 3

@dataclass(frozen=True)
class CriticalDecision:
    active: bool
    next_mode: CriticalMode
    rolled_value: float | None

def critical_decision(rng, probability, mode, *, forced=False):
    active = mode == CriticalMode.ACTIVE
    rolled = None
    if mode in (CriticalMode.NONE, CriticalMode.CHECK):
        active = forced
        if not active and probability > 0:
            # Client uses >=, and both the multiplication and constant are float.
            rolled = f32(f32(rng.next_int(0, 100)) * f32(.01))
            active = probability >= rolled
        if mode == CriticalMode.CHECK and not forced:
            mode = CriticalMode.ACTIVE if active else CriticalMode.DEACTIVE
    return CriticalDecision(active, mode, rolled)

@dataclass(frozen=True)
class NormalDamageFactors:
    raw_damage: float
    critical_active: bool
    critical_damage_rate: float
    defense: float
    vulnerability_multiplier: float
    category_multiplier: float
    apply_element: bool
    element_bonus: float
    additional_multiplier: float
    target_damage_bonus: float
    conditional_resonance_bonus: float | None
    actor_special_bonus: float | None
    target_special_multiplier: float | None
    minimum_damage: int

@dataclass(frozen=True)
class DamageResult:
    damage: float
    element_component: float
    stages: tuple

def normal_damage(factors):
    if factors.minimum_damage < 0:
        raise ValueError('Minimum damage must come from the active client table')
    stages = []
    damage = client_truncate(factors.raw_damage, 0)
    stages.append(('base', damage))
    if factors.critical_active:
        damage += damage * factors.critical_damage_rate
    stages.append(('critical', damage))
    damage *= client_round(max(0.0, 1.0 - factors.defense), 4)
    damage *= client_round(factors.vulnerability_multiplier, 4)
    damage = client_truncate(damage * client_round(factors.category_multiplier, 4), 0)
    stages.append(('defense_and_category', damage))
    # The source initializes this out parameter with pre-element damage when
    # the special actor branch skips the ordinary elemental calculation.
    element = damage
    if factors.apply_element:
        element = damage * client_round(factors.element_bonus, 4)
        damage = client_truncate(damage + element, 0)
    stages.append(('element', damage))
    damage *= factors.additional_multiplier
    if factors.target_damage_bonus > 0:
        damage = client_truncate(damage * (1.0 + factors.target_damage_bonus), 0)
    if factors.conditional_resonance_bonus is not None:
        damage = client_truncate(damage * (1.0 + factors.conditional_resonance_bonus), 0)
    if factors.actor_special_bonus is not None:
        damage *= 1.0 + factors.actor_special_bonus
    if factors.target_special_multiplier is not None:
        damage = client_truncate(damage * factors.target_special_multiplier, 0)
    stages.append(('final', max(damage, float(factors.minimum_damage))))
    return DamageResult(stages[-1][1], element, tuple(stages))
