"""Remaining-SP skill reservation, client Engine 11F3/12CC and Unit EE3/F86.

Call after the ordinary skill reservations have been charged, once per team in
RED then BLUE order during turn initialization (1167). This step precedes any
actor action. It uses the prepared root buff list, including potential/burst
inserts, but does not inspect conditional or AddBuff child programs.
"""


def is_remaining_sp_skill(definitions):
    """EE3/F86 detect exactly DotDamage 40; 41/42 do not qualify."""
    return any(row.classType == 'DotDamage' and row.subType == 40
               for definition in definitions
               for row in (getattr(definition, 'row', definition),))


def assign_remaining_sp(sequence, remaining_sp):
    """Return ``(recipient, charge)``; assign all SP to first prepared match.

    Uses supplied action sequence, not grid order. Writes ``remaining_sp`` on
    the recipient (Unit.DF9), even when zero. Caller subtracts returned charge
    from the team resource. Non-recipients keep their previous stored value,
    matching the original callback; normal reserve cancellation clears it.
    """
    for actor in sequence:
        selected = getattr(actor, 'selected_skill', None)
        if selected is not None and is_remaining_sp_skill(selected[2]):
            actor.remaining_sp = remaining_sp
            return actor, max(0, remaining_sp)
    return None, 0
