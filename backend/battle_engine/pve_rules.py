"""Pure event/MH rules from the installed 2.38.11 client.

This module deliberately has no API client. It never accepts a desired winner,
captured BattleEnd payload, or a list of presumed survivors. Source anchors are
kept next to the rules so the networking adapter cannot substitute PvP rules.
"""
from dataclasses import astuple, dataclass
import math

from .numeric import client_round, client_truncate
from .stats import base_stats
from .targeting import UnsupportedBattleMechanism


@dataclass(frozen=True)
class MonsterStats:
    values: tuple
    hp: int
    health_multiplier: float
    attack_multiplier: float


def validate_deck(row):
    """F9E indexes all seven arrays by CharId; reject incomplete exports."""
    size = len(row.charId)
    if not size or any(len(getattr(row, f)) != size for f in
                       ('costumeId', 'costumeId2', 'level', 'position', 'sequence')):
        raise ValueError('Incomplete current BattleDeck arrays')
    if row.id <= 0 or any(n <= 0 for n in row.charId) or any(n <= 0 for n in row.costumeId):
        raise ValueError('Missing current monster or costume design identity')
    if any(p not in range(12) for p in row.position) or len(set(row.position)) != size:
        raise ValueError('PvE requires distinct positions in the original 3 × 4 grid')
    if any(n < 1 for n in row.level) or len(set(row.sequence)) != size:
        raise ValueError('Invalid current monster level/action sequence')
    if (not math.isfinite(row.damageRate) or not math.isfinite(row.healthRate)
            or row.damageRate <= 0 or row.healthRate <= 0):
        raise ValueError('Missing positive current monster scaling')
    return row


def enemy_stats(tables, deck, index):
    """F9E -> E57/E59/E5A: rates truncate at TWO places, not PvP caps."""
    validate_deck(deck)
    if type(index) is not int or not 0 <= index < len(deck.charId):
        raise ValueError('Monster slot absent from selected current deck')
    values = list(astuple(base_stats(tables, deck.charId[index], deck.level[index])))
    if deck.healthRate != 1:
        values[0] = client_truncate(values[0] * deck.healthRate, 2)
    if deck.damageRate != 1:
        for stat in (1, 2):
            values[stat] = client_truncate(values[stat] * deck.damageRate, 2)
    # base_stats retains percentage stats in the native initial-stat unit.
    for stat in range(3, 9):
        values[stat] = client_round(values[stat] * 0.009999999776482582, 4)
    return tuple(values)


def three_significant_hp(hp):
    """3AD7 uses integer division and keeps THREE significant decimal digits."""
    if type(hp) is not int or hp < 0:
        raise ValueError('Current computed monster HP must be nonnegative')
    power = max(0, len(str(hp)) - 3)
    unit = 10 ** power
    return hp // unit * unit


def monster_hunt_stats(tables, hunt, level, values):
    """3AD6: stage thresholds are strict >; attack addition is inside E59.

    .NET Math.Round(double) uses ties-to-even. E59 intentionally does not add
    LevelDamageAdd when the multiplier is exactly one. Keep that client edge
    case instead of silently 'fixing' it in this port.
    """
    if type(level) is not int or level < 1 or len(values) != 9:
        raise ValueError('A positive current MH level and all nine stats are required')
    if not all(math.isfinite(v) and v >= 0 for v in values):
        raise ValueError('All initial MH attributes must be finite and nonnegative')
    stage = ((hunt.stage3Ratio if level > hunt.stage3Level else hunt.stage2Ratio)
             if level > hunt.stage2Level else 1.0)
    health = 1.0 + (level - 1) * (hunt.levelUpHealthRate * .01) * math.pow(level, hunt.levelUpHealthSlope) * stage
    attack = 1.0 + (level - 1) * (hunt.levelUpDamageRate * .01) * math.pow(level, hunt.levelUpDamageSlope) * stage
    if not all(math.isfinite(v) and v > 0 for v in (health, attack)):
        raise ValueError('Invalid current MH scaling')
    extra = tables.rows('MonsterHuntBattleTable').get((hunt.id, level))
    result = list(values)
    if health != 1:
        result[0] = float(round(result[0] * health))
    if attack != 1:
        for stat in (1, 2):
            result[stat] = float(round(result[stat] * attack)) + (extra.levelDamageAdd if extra else 0)
    hp = three_significant_hp(max(0, int(client_truncate(result[0], 0))))
    hp += int(extra.levelHealthAdd) if extra else 0
    result[0] = max(0, hp)
    return MonsterStats(tuple(result), max(0, hp), health, attack)


@dataclass(frozen=True)
class RuleUnit:
    """Immutable computation facts, never a mutable UI/account record."""
    char_id: int
    unique_char_id: int
    element: int
    hp: int
    max_hp: int
    is_summon: bool = False
    accumulated_chain: int = 0
    previous_skill: int = 0
    buff_groups: tuple = ()
    protected_from_death: bool = False
    position: int = 0
    is_body: bool = False
    has_battle_character: bool = True

    @property
    def dead(self):
        return self.char_id == 0 or (self.hp <= 0 and not self.protected_from_death)


def survives(units, death_limit, char_id=0):
    """1053: the limit is exclusive, and a zero limit rejects any real unit."""
    for unit in units:
        if not unit.char_id or unit.is_summon:
            continue
        if char_id:
            if unit.char_id == char_id and unit.dead:
                return False
        else:
            if unit.dead:
                death_limit -= 1
            if death_limit <= 0:
                return False
    return True


def challenge_passed(kind, first, second, *, units, turn, blue_win, records):
    """1057/105A and 1051..105C; original row indices are the reward indices.

    Type 1 includes a dead party member; type 3 requires a living nonsummon.
    Type 4/5 count party elements, including dead nonsummons. Unknown future
    conditions raise rather than silently granting an extra challenge reward.
    """
    if kind == 1:
        return any(u.char_id and u.unique_char_id == first for u in units)
    if kind == 2:
        return first >= turn
    if kind == 3:
        return any(u.char_id and not u.is_summon and u.unique_char_id == first and not u.dead for u in units)
    if kind in (4, 5):
        count = sum(bool(u.char_id and not u.is_summon and u.element == first) for u in units)
        return count >= second if kind == 4 else count <= second
    if kind == 6:
        return first in records
    if kind == 7:
        return survives(units, first)
    if kind == 8:
        return blue_win
    raise UnsupportedBattleMechanism(f'Unported event challenge type {kind}')


def challenge_indices(deck, **facts):
    size = len(deck.bonusPointType)
    if any(len(getattr(deck, f)) != size for f in ('bonusPointValue1', 'bonusPointValue2')):
        raise ValueError('Incomplete current event challenge arrays')
    return [i for i, kind in enumerate(deck.bonusPointType)
            if challenge_passed(kind, deck.bonusPointValue1[i], deck.bonusPointValue2[i], **facts)]


def clear_result(deck, blue, red, *, turn, turn_end=False):
    """1050/11F2: normal annihilation is checked before special conditions.

    Returns the original BRT_NONE=0/BLUE_WIN=1/RED_WIN=2/CONDITION_FAIL=3.
    ``turn_end`` is supplied by the turn controller, never inferred from time.
    """
    if not any(u.char_id and not u.dead for u in blue):
        return 2
    if not any(u.char_id and not u.dead for u in red):
        return 1
    kind, value = deck.clearType, deck.clearTypeValue
    if kind == 1:
        return 0 if survives(blue, value) else 3
    if kind == 2:
        return 0 if survives(blue, 0, value) else 3
    if kind == 4:
        return 1 if any(u.char_id == value and u.dead for u in red) else 0
    if kind == 5:
        return 3 if turn_end and turn > value else 0
    if kind not in (0, 3):
        raise UnsupportedBattleMechanism(f'Unported event clear condition {kind}')
    return 0


def mh_condition(kind, value, units, *, turn, blue_sp):
    """1213: an empty target list fails even the SP/turn-only conditions."""
    if not units:
        return False
    live = [u for u in units if u.char_id and not u.dead]
    if kind == 1:
        return any(u.accumulated_chain >= value for u in live)
    if kind == 2:
        return any(int(value) in u.buff_groups for u in live)
    if kind == 3:
        bodies = [u for u in units if u.is_body]
        if len(bodies) > 1:
            raise ValueError('More than one MH body in a condition target set')
        u = next(iter(bodies), None)
        return bool(u is not None and not u.dead and u.max_hp > 0 and u.hp / u.max_hp <= value)
    if kind == 4:
        return sum(u.has_battle_character for u in live) <= value
    if kind == 5:
        return turn >= value
    if kind == 6:
        return any(u.previous_skill == int(value) for u in live)
    if kind == 7:
        return not any(int(value) in u.buff_groups for u in live)
    if kind == 8:
        return blue_sp >= int(value)
    if kind == 9:
        return blue_sp <= int(value)
    raise UnsupportedBattleMechanism(f'Unported MH skill condition {kind}')


def mh_skill_ready(row, target_resolver, *, used_count, turn, blue_sp):
    """120F..1212: per-team/season use limits and ordered AND/OR tests."""
    if row.limitType not in (0, 1, 2):
        raise UnsupportedBattleMechanism(f'Unported MH skill limit {row.limitType}')
    if row.conditionListType not in (0, 1):
        raise UnsupportedBattleMechanism(f'Unported MH condition list {row.conditionListType}')
    if type(used_count) is not int or used_count < 0:
        raise ValueError('Current computed MH skill use count must be nonnegative')
    if row.limitType and used_count >= row.limitValue:
        return False
    if not (len(row.conditionTarget) == len(row.conditionType) == len(row.conditionValue)):
        raise ValueError('Incomplete current MH condition arrays')
    checks = (mh_condition(kind, value, target_resolver(target, row.id, kind), turn=turn, blue_sp=blue_sp)
              for target, kind, value in zip(row.conditionTarget, row.conditionType, row.conditionValue))
    return all(checks) if row.conditionListType == 0 else any(checks)
