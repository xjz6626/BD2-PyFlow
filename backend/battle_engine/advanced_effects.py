"""Lifecycle and dispatch for nested PvP effect programs.

Evidence: Aura 1397..13A2; ChainAddBuff 1423..1426 and BattleMath 107C;
BuffGroupCheckAddBuff 145A and BattleEngine 123A/1305..1308;
HitCountReactiveBuff 13DE/13DF and BattleMath 1091.

These functions deliberately accept explicit units/recipients. The runtime
owns grid selection, add/remove tracking, damage, and trace emission. Child
applications are native effect definitions, so their own condition/AddBuff
graphs survive. There is no universal "apply AddBuff after parent" rule.
"""
from dataclasses import dataclass

from .numeric import client_truncate
from .targeting import UnsupportedBattleMechanism


@dataclass(frozen=True)
class ChildApplication:
    creator: object
    target: object
    definition: object
    target_count: int | None = None


@dataclass(frozen=True)
class AuraUpdate:
    applications: tuple
    removals: tuple
    clear_suppressed: tuple
    operations: tuple = ()


@dataclass(frozen=True)
class ReactiveDamage:
    creator: object
    target: object
    effect: object
    raw_damage: float
    multiplier: float
    buff_groups: tuple


def _additional(effect):
    if not effect.row.AddBuffId:
        return None
    definition = effect.definition
    if definition is None or definition.additional is None:
        raise UnsupportedBattleMechanism(f'Unresolved additional effect {effect.row.id}/{effect.row.AddBuffId}')
    return definition.additional


def aura_update(owner, effect, allies, recipients):
    """1399/139E: synchronize one aura against the owner's whole team.

    Recipients come from the skill range captured on Aura start (1397), using
    owner's current grid position, include-owner targeting, and ignore stealth.
    Existing children are checked by ID only, across creators. Out-of-range
    units lose the first matching ID; subtype=1 skips the owner without removing
    an existing child there. Suppressed aura IDs are cleared for every occupied
    ally before coverage is checked, including allies who are currently dead.
    """
    child = _additional(effect)
    if child is None:
        return AuraUpdate((), (), ())
    recipients = tuple(recipients)
    applications, removals, clear, operations = [], [], [], []
    for unit in allies:
        if unit is None or not unit.char_id:
            continue
        clear.append((unit, effect.row.id))
        operations.append(('clear', unit, effect.row.id))
        covered = any(unit is candidate for candidate in recipients)
        existing = next((candidate for candidate in unit.effects
                         if candidate.row.id == effect.row.AddBuffId), None)
        if covered:
            if effect.row.subType == 1 and unit is owner:
                continue
            if existing is None:
                application = ChildApplication(owner, unit, child)
                applications.append(application)
                operations.append(('apply', application))
        elif existing is not None:
            removals.append((unit, existing))
            operations.append(('remove', unit, existing))
    return AuraUpdate(tuple(applications), tuple(removals), tuple(clear), tuple(operations))


def aura_expiry_removals(effect, allies):
    """1398/139A/13A2: queue all same-ID children for deferred removal.

    The original calls BattleUnit E76 here, unlike immediate E74 for leaving
    the range. The runtime must process the returned removals with its deferred
    effect-removal pass rather than expiring every child of a shared creator.
    """
    child_id = effect.row.AddBuffId
    if not child_id:
        return ()
    return tuple((unit, candidate) for unit in allies
                 if unit is not None and unit.char_id
                 for candidate in unit.effects if candidate.row.id == child_id)


def chain_add_applications(owner, effect, chain_gain):
    """107C/1426: emit children for max target chain gain in one repeat.

    Call once after each skill repeat's targets, or once after a normal attack:
    the client passes the greatest target chain gain, not the target count. The
    selector uses the original design MagicValue, not modified/stack values.
    """
    if chain_gain <= 0 or owner is None or owner.is_dead():
        return ()
    if int(effect.row.magicValue) != 0:
        return ()
    child = _additional(effect)
    if child is None:
        return ()
    return tuple(ChildApplication(effect.creator, owner, child) for _ in range(chain_gain))


def buff_group_unit_count(units, group):
    """123A/1305..08: count living units with any skill-made group match.

    A unit with several matching buffs contributes one, and stack counts and
    BuffType do not affect the count. Empty or dead units contribute zero.
    """
    return sum(1 for unit in units if unit is not None and unit.char_id and not unit.is_dead()
               and any(candidate.row.buffMakerType == 0 and group in candidate.row.buffGroup
                       for candidate in unit.effects))


def buff_group_check_applications(owner, effect, teams):
    """145A: evaluate once on parent start, then emit child owner -> owner.

    Team selector is relative to the recipient, not the original caster:
    0=both, 1=recipient's team, 2=opponents. Values use unstacked resolved fields.
    """
    if owner is None or owner.is_dead():
        return ()
    child = _additional(effect)
    if child is None:
        return ()
    selector = int(effect.parameters.magic)
    if selector == 0:
        units = [unit for name in ('blue', 'red') for unit in teams[name]]
    elif selector == 1:
        units = teams[owner.team]
    elif selector == 2:
        units = teams['red' if owner.team == 'blue' else 'blue']
    else:
        # 123A selects no team for enum values outside NONE/BLUE/RED.
        units = ()
    count = buff_group_unit_count(units, int(effect.parameters.value))
    return tuple(ChildApplication(owner, owner, child) for _ in range(count))


def reactive_damage_specs(target):
    """1091: one independent normal-damage calculation per reactive effect.

    HitCountReactiveBuff is damage, not an AddBuff trigger. Parent subtypes
    7/8 prohibit physical/magic attacks respectively. The caller calculates
    normal damage with raw_damage and groups, with normal_attack=False and
    wounded=False, then multiplies by multiplier BEFORE integer truncation.
    No HP stat clamp is applied in this source method.
    """
    result = []
    for effect in target.effects:
        if effect.row.classType != 'HitCountReactiveBuff':
            continue
        creator = effect.creator
        if creator is None:
            raise UnsupportedBattleMechanism(f'Reactive effect {effect.row.id} has no creator')
        if 7 + creator.attack_type in target.parent_subtypes:
            continue
        result.append(ReactiveDamage(creator, target, effect,
            creator.get_stat(effect.row.statType), effect.value, tuple(effect.row.buffGroup)))
    return tuple(result)


def reactive_damage_amount(specification, calculated_normal_damage):
    """1091: truncate only after post-calculation multiplication."""
    return int(client_truncate(calculated_normal_damage * specification.multiplier, 0))


def dispatch_applications(applications, apply):
    """Execute a snapshot of child requests using the runtime's native apply."""
    for application in applications:
        apply(application.creator, application.target,
              application.definition, application.target_count)


def dispatch_aura_update(update, *, apply, remove, clear_suppressed=None):
    """Apply an AuraUpdate in the original per-team traversal order."""
    for operation in update.operations:
        if operation[0] == 'clear' and clear_suppressed is not None:
            clear_suppressed(operation[1], operation[2])
        elif operation[0] == 'remove':
            remove(operation[1], operation[2])
        elif operation[0] == 'apply':
            dispatch_applications((operation[1],), apply)
