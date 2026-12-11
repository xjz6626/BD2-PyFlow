"""Client passive combat rules (E51/E9B/EA0, 1063, 1449).

These functions contain no game I/O or outcome inputs. Their callers retain
the normal effect lifecycle; an immunity against movement must not suppress
the damage portion of a knockback.
"""
from .numeric import client_truncate


def immune_group_matches(tables, group_id, row):
    """1063: return 0 none, 1 movement only, 2 complete effect immunity."""
    if group_id <= 0 or row.buffCountType in (2, 3):
        return 0
    group = tables.rows('BuffImmuneGroupTable').get(group_id)
    if group is None:
        return 0
    arrays = (group.buffClassType, group.buffSubType, group.buffGroupType)
    if len({len(x) for x in arrays}) != 1:
        raise ValueError('BuffImmuneGroup parallel array length mismatch')
    cancel = row.classType == 'BuffGroupCancel'
    for kind, subtype, buff_group in zip(*arrays):
        if (kind == row.classType and ((not cancel and subtype == 0) or subtype == row.subType)
                and ((not cancel and buff_group == 0) or buff_group in row.buffGroup)):
            return 1 if row.classType == 'KnockBack' else 2
    return 0


def effect_immunity(tables, target, row):
    """E70/F16: innate costume immunity first, then live Immune buffs."""
    innate = getattr(target, 'innate_immunity', 0)
    result = immune_group_matches(tables, innate, row) if innate else 0
    if result:
        return result
    for effect in target.effects:
        if effect.row.classType == 'Immune':
            result = immune_group_matches(tables, int(effect.parameters.value), row)
            if result:
                return result
    return 0


def duration_change_applies(change, other, target):
    """144C: only ordinary maker/count zero effects can change duration."""
    row = other.row
    if row.buffMakerType != 0 or row.buffCountType != 0:
        return False
    kind = change.row.subType
    if kind == 0:
        return row.buffType != 1 and other.creator is target
    if kind == 1:
        return row.buffType != 1
    if kind == 2:
        return row.buffType != 0 and other.creator is change.creator
    return row.buffType != 0 if kind == 3 else True


def chain_addition(actor, target):
    """E9B/F4B/F4C: truncate each independently before summation."""
    return sum(int(client_truncate(e.value, 0)) for owner, kind in ((actor, 0), (target, 1))
               for e in owner.effects if e.row.classType == 'ChainBuff' and e.row.subType == kind)


def chain_limit(target):
    return min((max(0, int(e.parameters.value) - 1) for e in target.effects
                if e.row.classType == 'ChainLimit'), default=2147483647)


def chain_multiplier(actor, target, settings):
    """E9F: ATTACK bonus on attacker, HIT bonus on recipient."""
    bonus = sum(e.value for owner, excluded in ((target, 0), (actor, 1))
                for e in owner.effects if e.row.classType == 'ChainBonusBuff'
                and e.row.subType != excluded)
    return 1.0 + target.chain * (settings.chainDamageValue + bonus)


def reset_chain(target):
    """D65: a keeper caps existing chain, never creates chain."""
    keepers = [e for e in target.effects if e.row.classType == 'ChainKeeperBuff']
    target.chain = min(target.chain, sum(int(client_truncate(e.value, 0)) for e in keepers)) if keepers else 0


def change_cooldown(target, subtype, value, repeat_count=1):
    """E8C/F17: history turns shift; zero removes history and its peak."""
    state = target.skill_state
    if subtype not in (0,1,10,11):
        return
    if not state.last_used:
        return
    if value == 0 and subtype in (1,11):
        state.last_used.clear()
        getattr(target, 'cooldown_recorded', {}).clear()
        return
    keys = ([state.current_costume] if subtype in (0, 10) else list(state.last_used))
    factor = 1 if subtype in (10, 11) else repeat_count
    for key in keys:
        if key not in state.last_used:
            continue
        if value == 0:
            state.last_used.pop(key, None)
            getattr(target, 'cooldown_recorded', {}).pop(key, None)
        else:
            state.last_used[key] += int(value) * factor
