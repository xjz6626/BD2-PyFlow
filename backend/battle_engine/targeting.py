"""Normal PvP grid primitives, ported from BattleMath 0x0600108B/9D/A4-A7.

Grid slots are never compacted: empty/dead slots retain their original index.
Range expansion deliberately retains dead slots and original visit order; the
effect executor, not geometry, decides whether each slot can receive an effect.
"""
from dataclasses import dataclass


class UnsupportedBattleMechanism(NotImplementedError):
    pass


@dataclass
class ActionUnit:
    identity: int
    hp: float
    last_action_turn: int = 0
    action_block: int = 0
    hidden: bool = False
    char_id: int = 1
    death_protected: bool = False
    linked_death_protected: bool = False

    def is_dead(self):
        # BattleUnit 0x06000EB0; zero HP alone does not imply death.
        return self.char_id == 0 or (not self.death_protected and
                                    not self.linked_death_protected and self.hp <= 0)


def next_actor(sequence, turn, action_index):
    """Select without marking acted; 0x06001260 marks after target preparation."""
    for unit in sequence:
        if unit.last_action_turn < turn and not unit.is_dead() and unit.action_block == 0:
            return unit, action_index + 1
    return None, action_index


def main_target(grid, column, *, skip=False):
    """0x060010A4-A7: preferred column, right before left, hidden fallback.

For skip, one eligible unit in a column is still selected; searching other
columns for a second unit would change the client's target.
"""
    if len(grid) != 12 or column not in range(3):
        raise ValueError('Normal PvP requires twelve slots and column 0..2')
    columns = [column]
    for distance in range(1, 3):
        if column + distance < 3:
            columns.append(column + distance)
        if column - distance >= 0:
            columns.append(column - distance)
    for include_hidden in (False, True):
        for candidate in columns:
            first = -1
            for index in range(candidate, 12, 3):
                unit = grid[index]
                if unit is None or unit.is_dead() or (unit.hidden and not include_hidden):
                    continue
                if not skip or first != -1:
                    return index
                first = index
            if first != -1:
                return first
    return -1


def _sequence(unit, index):
    """Use the deck action sequence; grid order is only a standalone fallback."""
    return getattr(unit, 'sequence', index + 1)


def select_main_target(grid, column, *, target_type=0, main_target_type=0,
                       main_target_value=0, sequence_limit=None):
    """BattleMath 1086/10A2/10A3/10EE, for an ordinary 3x4 enemy grid.

    Runtime must set ``unit.sequence`` from deck action order (not position).
    Fixed targeting deliberately bypasses living/hidden/status selection.
    Focus/taunt choose the smallest sequence; the last grid slot wins a tie.
    """
    if len(grid) != 12 or column not in range(3):
        raise ValueError('Normal PvP requires twelve slots and column 0..2')
    if target_type not in (0, 1):
        raise UnsupportedBattleMechanism(f'TargetType {target_type}')
    if main_target_type not in (0, 1):
        raise UnsupportedBattleMechanism(f'MainTargetType {main_target_type}')
    if main_target_type == 1:
        if main_target_value not in range(12):
            raise ValueError('Fixed main target outside ordinary PvP grid')
        return main_target_value
    for subtype in (3, 2):
        limit = len(grid) if sequence_limit is None else sequence_limit
        result = -1
        for index, unit in enumerate(grid):
            if unit is None or unit.is_dead():
                continue
            if subtype in getattr(unit, 'parent_subtypes', ()) and _sequence(unit, index) <= limit:
                result, limit = index, _sequence(unit, index)
        if result != -1:
            return result
    return main_target(grid, column, skip=target_type == 1)


def next_turn_owner(grid, actor):
    """108A: next living action sequence, wrapping; ties use lower grid index."""
    actor_index = next((i for i, unit in enumerate(grid) if unit is actor),
                       getattr(actor, 'position', 0))
    sequence = _sequence(actor, actor_index)
    living = [(i, unit) for i, unit in enumerate(grid)
              if unit is not None and unit.char_id > 0 and not unit.is_dead()]
    following = [(i, unit) for i, unit in living if _sequence(unit, i) > sequence]
    candidates = following or living
    return min(candidates, key=lambda item: (_sequence(item[1], item[0]), item[0]))[1] if candidates else actor


def owner_target_indices(grid, actor, apply_type, kind=0, count=0, *, red=False,
                         battle_area=False):
    """109D owner dispatch; returns occupied AND empty/dead grid slots.

    ``BAT_OWNER_NEXT_TURN`` is 4. Ordinary PvP has no raid-part special case.
    The caller retains original range roles before filtering empty slots.
    """
    if len(grid) != 12:
        raise ValueError('Normal PvP requires twelve slots')
    center = next((i for i, unit in enumerate(grid) if unit is actor),
                  getattr(actor, 'position', 0))
    if apply_type == 4:
        owner = next_turn_owner(grid, actor)
        return [next((i for i, unit in enumerate(grid) if unit is owner), center)]
    if battle_area or apply_type == 1:
        return list(range(12))
    if apply_type == 2:
        return [center]
    if apply_type == 3:
        return range_indices(center, kind, count, red=red)
    raise UnsupportedBattleMechanism(f'Owner BuffApplyType {apply_type}')


def validate_range_configuration(kind, count):
    """Validate geometry support without creating a grid or target."""
    if count < 0:
        raise ValueError('Invalid grid index or range count')
    if kind not in range(37):
        raise UnsupportedBattleMechanism(f'Attack range shape {kind}')


def range_indices(main, kind, count, *, red=False):
    """Resolved range only: callers must apply potential/breakthrough first.

0x0600109D geometry and 0x060010A1 horizontal mirroring. All installed
shape codes 0..36 are supported; unknown future codes raise explicitly.
Duplicates, replacement lists, and original grid access errors are retained.
"""
    if main not in range(12) or count < 0:
        raise ValueError('Invalid grid index or range count')
    if red:
        kind = {7: 8, 8: 7, 9: 10, 10: 9, 14: 15, 15: 14,
                17: 18, 18: 17, 23: 24, 24: 23}.get(kind, kind)
    validate_range_configuration(kind, count)
    result = [main]
    column = main % 3

    def add(row_delta, column_delta):
        row, col = main // 3 + row_delta, column + column_delta
        if 0 <= row < 4 and 0 <= col < 3:
            result.append(row * 3 + col)

    def raw(index):
        # A few client branches check only one bound. Preserve their exception
        # instead of letting Python's negative indexing silently wrap a slot.
        if index not in range(12):
            raise IndexError('Client attack range accessed a slot outside the grid')
        result.append(index)

    def row_offsets(row_delta, radius, *, omit_main=True, omit_center=False):
        row = main // 3 + row_delta
        if not 0 <= row < 4:
            return
        for col_delta in range(-radius, radius + 1):
            index = row * 3 + column + col_delta
            if (not 0 <= column + col_delta < 3 or
                    (omit_main and index == main) or (omit_center and col_delta == 0)):
                continue
            raw(index)

    if kind == 6:
        result.extend(index for index in range(12) if index != main)
    elif kind == 12:
        for offset in ((0, 1), (0, -1), (1, 0), (-1, 0),
                       (1, -1), (1, 1), (-1, -1), (-1, 1)):
            add(*offset)
    elif kind == 25:
        for row in range(count + 1):
            for col in range(-count, count + 1):
                if row or col:
                    add(row, col)
    elif kind in (14, 15):
        add(1, -1 if kind == 14 else 1)
        for index in range(count):
            candidate = main + (2 - index) * 3
            if candidate < 12:
                raw(candidate)
    elif kind == 16:
        for col_sign in (-1, 1):
            for distance in range(1, count + 1):
                add(distance, col_sign * distance)
    elif kind in (17, 18):
        add(1, 0)
        add(0, -1 if kind == 17 else 1)
    elif kind == 19:
        for row in range(1, count + 1):
            row_offsets(row, row)
    elif kind == 21:
        for row in range(count + 1):
            row_offsets(row, count - row)
        for row in range(1, count + 1):
            row_offsets(-row, count - row)
    elif kind == 22:
        for row in (0, 1, 2, -1, -2):
            row_offsets(row, 1)
    elif kind in (23, 24):
        sign = 1 if kind == 23 else -1
        for distance in range(1, count + 1):
            add(distance, sign * distance)
        for distance in range(1, count + 1):
            add(-distance, -sign * distance)
    elif kind == 26:
        # Unlike 25 this excludes the center of BOTH rows, not only main.
        for row in (0, -1):
            row_offsets(row, count, omit_center=True)
    elif kind == 27:
        result.clear()
        for distance in range(count):
            columns = (0,) if distance == 0 else (-distance, distance)
            for col_delta in columns:
                if 0 <= column + col_delta < 3:
                    for row in range(main // 3, 4):
                        raw(row * 3 + column + col_delta)
    elif kind == 28:
        result[:] = range(0, 12, 2)
    elif kind == 29:
        for row in range(count + 2):
            row_offsets(row, count)
    elif kind == 30:
        for offset in ((1, -1), (1, 1), (-1, -1), (-1, 1)):
            add(*offset)
        for index in range(max(1, count)):
            distance = 2 - index
            candidate = main + distance
            if candidate < main + 3 - column:
                raw(candidate)
            candidate = main - distance
            if candidate >= main - column:
                raw(candidate)
            candidate = main - 3 * distance
            if candidate >= 0:
                raw(candidate)
    elif kind == 31:
        for row in range(1, (3 if count == 1 else 4) + 1):
            if row % 2 == 0:
                add(row, 0)
            else:
                add(row, -1)
                add(row, 1)
            if count == 2 and row % 2 == 0:
                add(row, -2)
                add(row, 2)
    elif kind == 32:
        for distance in range(1, count + 1):
            for offset in ((distance, -distance), (distance, distance),
                           (-distance, -distance), (-distance, distance)):
                add(*offset)
        for distance in range(1, count + 1):
            add(distance, 0)
            add(-distance, 0)
    elif kind == 33:
        for row in range(count * 2 + 1):
            row_offsets(row, count - abs(count - row))
    elif kind == 34:
        for distance in (1, 2):
            add(0, distance)
            add(0, -distance)
        for offset in ((1, -1), (1, 1), (-1, -1), (-1, 1)):
            add(*offset)
    elif kind == 35:
        add(1, 0)
        for row in (2, 3):
            add(row, 0)
            add(row, -1)
            add(row, 1)
    elif kind == 36:
        for col in (0, -1, 1):
            add(1, col)
        for row in (2, 3):
            for col in (0, -2, 2):
                add(row, col)
    elif kind == 20:
        # The installed client's switch intentionally has no case 20.
        pass
    elif kind == 13:
        for distance in range(1, count + 1):
            add(distance, 0)
            add(0, distance)
            add(0, -distance)
            if distance == 2:
                add(1, 1)
                add(1, -1)
    else:
        # Case 4 is a do/while in the client, including for zero count.
        for distance in range(1, max(1, count) + 1 if kind == 4 else count + 1):
            offsets = {
                0: (), 1: ((distance, 0),),
                2: ((0, distance), (0, -distance)),
                3: ((distance, 0), (-distance, 0)),
                4: ((0, distance), (0, -distance), (distance, 0), (-distance, 0)),
                5: ((distance, -distance), (distance, distance),
                    (-distance, -distance), (-distance, distance)),
                7: ((0, -distance),), 8: ((0, distance),),
                9: ((distance, -distance),), 10: ((distance, distance),),
                11: ((-distance, 0),),
            }
            for offset in offsets[kind]:
                add(*offset)
    return result
