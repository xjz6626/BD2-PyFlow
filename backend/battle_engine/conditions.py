"""Ordinary PvP BuffCondition predicates, BattleMath 0x06001076/1144..114A.

A match replaces the primary effect with ConditionAddBuffId. It does not run
both effects. Predicates use the target's live list, including effects pending
cleanup, exactly as the client does. No random stream is consumed.
"""
from .numeric import client_truncate
from .targeting import UnsupportedBattleMechanism


CONDITION_FIELDS = frozenset((
    'id', 'logicalType', 'buffGroup', 'element', 'attackType', 'mainTarget',
    'subTarget', 'chainMultiple', 'chainLess', 'chainMore', 'buffMore',
    'buffless', 'DebuffMore', 'Debuffless', 'buffId', 'buffOverLapCount'))


def validate_condition(row):
    """Accept every current-client predicate, reject unknown schema branches."""
    fields = row.DESCRIPTOR.fields if hasattr(row, 'DESCRIPTOR') else (
        field for field, _ in row.ListFields())
    extra = [field.name for field in fields if field.name not in CONDITION_FIELDS]
    if extra or row.logicalType not in (0, 1):
        raise UnsupportedBattleMechanism(f'BuffCondition {row.id}: unsupported predicates {extra}')


def chain_gain(target, attacker=None):
    """BattleUnit E9B/F4B/F4C: truncate EACH ChainBuff before adding it.

    Attacker subtype 0 increases chains dealt; target subtype 1 increases chains
    received. Runtime passes the attacker even for owner effects.
    """
    result = 0
    for unit, subtype in ((attacker, 0), (target, 1)):
        for effect in getattr(unit, 'effects', ()):
            if effect.row.classType == 'ChainBuff' and effect.row.subType == subtype:
                result += int(client_truncate(effect.value, 0))
    return result


def condition_matches(row, target, *, attacker=None, chain_bonus=None,
                      suppress_chain=False):
    """Evaluate all 16 fields with original AND/OR and empty-list semantics.

    ``chain_bonus`` can inject BattleUnit.E9B's exact result; by default it is
    calculated from ``attacker`` and target effects. ``suppress_chain`` is the
    client's final 1076 flag: active chain predicates always fail when true.
    Buffless/Debuffless deliberately fail on an empty effect list, and numeric
    thresholds below two fail. BuffId selects the first matching effect and
    additionally requires that effect to support stacking.
    """
    validate_condition(row)
    conjunction = row.logicalType == 1
    value = lambda name: getattr(row, name, 0)
    effects = getattr(target, 'effects', ())
    tests = []

    groups = getattr(row, 'buffGroup', ())
    group_tests = [any(group in effect.row.buffGroup for effect in effects)
                   for group in groups]
    tests.append((all(group_tests) if conjunction else any(group_tests))
                 if groups else conjunction)

    elements = getattr(row, 'element', ())
    has_character = getattr(target, 'char_id', 1) != 0
    element_tests = [has_character and getattr(target, 'element', None) == element
                     for element in elements]
    tests.append((all(element_tests) if conjunction else any(element_tests))
                 if elements else conjunction)

    attacks = getattr(row, 'attackType', ())
    state = getattr(target, 'skill_state', None)
    costume_present = state is None or getattr(state, 'current_costume', 0) != 0
    attack_tests = [costume_present and getattr(target, 'attack_type', None) == attack
                    for attack in attacks]
    attack_success = ((all(attack_tests) if conjunction else any(attack_tests))
                      if attacks else conjunction)
    # 1147 sets isSuccessAttackType (not isSuccessElement) on an empty slot.
    if elements and not has_character and not attacks:
        attack_success = False
    tests.append(attack_success)

    role = getattr(target, 'target_role', '')
    for field, expected in (('mainTarget', 'main'), ('subTarget', 'sub')):
        current = value(field)
        tests.append(current == 1 and role == expected if current else conjunction)

    bonus = chain_gain(target, attacker) if chain_bonus is None else chain_bonus
    chain = getattr(target, 'chain', 0) + 1 + bonus
    for field, predicate in (
            ('chainMultiple', lambda n: chain // n > 0 and chain % n == 0),
            ('chainLess', lambda n: chain <= n),
            ('chainMore', lambda n: chain >= n)):
        current = value(field)
        tests.append(current >= 2 and not suppress_chain and predicate(current)
                     if current else conjunction)

    buffs = sum(effect.row.buffMakerType == 0 and effect.row.buffType == 0
                for effect in effects)
    debuffs = sum(effect.row.buffMakerType == 0 and effect.row.buffType == 1
                  for effect in effects)
    for field, count, more in (('buffMore', buffs, True), ('buffless', buffs, False),
                               ('DebuffMore', debuffs, True), ('Debuffless', debuffs, False)):
        current = value(field)
        tests.append(bool(effects) and current >= 2 and
                     (count >= current if more else count <= current)
                     if current else conjunction)

    buff_id = value('buffId')
    if buff_id:
        effect = next((effect for effect in effects if effect.row.id == buff_id), None)
        tests.append(effect is not None and effect.stackable and
                     effect.stacks >= value('buffOverLapCount'))
    else:
        tests.append(conjunction)
    return all(tests) if conjunction else any(tests)
