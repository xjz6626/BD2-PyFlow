"""V2 effect parameters and counters, independent of Unity and presentation.

Evidence: BuffParent 0x0600134E..85; BattleUnit 0x06000F76..7A.
BuffCountType is a counter policy, not a duration in rounds. In particular,
hit-count and attack-count buffs must not tick down at every turn boundary.
"""
from dataclasses import dataclass

from .targeting import UnsupportedBattleMechanism


@dataclass(frozen=True)
class EffectParameters:
    value: float
    magic: float
    turns: int
    overlap: int
    reduce: int
    maximum: int

    @classmethod
    def from_table(cls, row):
        return cls(row.buffValue, row.magicValue, row.buffTurn,
                   row.overLapCount, row.overLapRedeucePerTurn, row.overLapMax)

    def plus(self, other):
        # Preserve the client's per-field addition order (no rounded sums).
        return EffectParameters(*(a + b for a, b in zip(vars(self).values(), vars(other).values())))


ZERO_PARAMETERS = EffectParameters(0.0, 0.0, 0, 0, 0, 0)


def potential_parameters(tables, row, index, nodes, *, child=''):
    """0x06000F76..7A: a copy of the base row plus matching node deltas.

    Node orders are ZERO based. AddBuffId/ConditionAddBuffId use separate
    orders and separate values; they do not inherit the parent's delta.
    """
    result = EffectParameters.from_table(row)
    fields = {
        '': ('modifyBuffOrder', 'modifyBuffValue', 'modifyBuffMagicValue', 'modifyBuffTurn'),
        'add': ('addBuffModifyBuffOrder', 'addBuffModifyBuffValue', 'addBuffModifyBuffMagicValue', 'addBuffModifyBuffTurn'),
        'condition': ('conditionAddBuffModifyBuffOrder', 'conditionAddBuffModifyBuffValue',
                      'conditionAddBuffModifyBuffMagicValue', 'conditionAddBuffModifyBuffTurn'),
    }
    if child not in fields:
        raise ValueError('Unknown effect child channel')
    names = fields[child]
    for node in nodes:
        if node.nodeType == 4:
            # Descriptor validation is deliberate: a schema drift must fail.
            if not all(n in node.DESCRIPTOR.fields_by_name for n in names):
                raise UnsupportedBattleMechanism('Effect node descriptor differs: ' + child)
            if getattr(node, names[0]) == index:
                result = result.plus(EffectParameters(*(getattr(node, n) for n in names[1:]), 0, 0, 0))
    return result


@dataclass
class EffectState:
    """Live counters for one applied effect; actual dispatch belongs to runtime.

    A stack refresh adds one application (not one stack), caps the *remaining*
    stack count, and resets elapsed ticks. Keep consumed stacks independently.
    """
    row: object
    parameters: EffectParameters
    creator: object = None
    elapsed: int = 0
    added: int = 0
    consumed: int = 0
    duration_adjustment: int = 0
    target_count: int = 0
    creator_buff_count: int = 0
    energy: int | None = None
    max_energy: int | None = None
    transformation_costume: int | None = None
    dodge_successes: int = 0
    death_time_stacks: int = 0
    definition: object = None
    activation_turn: int = 0

    @property
    def dodge_rate(self):
        """13AC uses the design row's values, not the generic stack value."""
        value = self.row.buffValue
        if self.row.subType == 0:
            value -= self.dodge_successes * self.row.magicValue
        elif self.row.subType == 1 and self.dodge_successes >= self.duration:
            value = 0.0
        return max(0.0, value)

    def on_dodge(self):
        # E9C/13A8: all active Dodge buffs receive the successful roll.
        # The explicit battle processor then calls 13A8(false); only the
        # success-count subtype advances its generic expiry counter there.
        self.dodge_successes += 1
        if self.row.subType == 1:
            self.elapsed += 1

    @property
    def stackable(self):
        return self.parameters.maximum > 0

    @property
    def remaining_stacks(self):
        return self.parameters.overlap + self.added - self.consumed

    @property
    def stacks(self):
        return max(1, min(max(1, self.parameters.maximum), self.remaining_stacks))

    @property
    def value(self):
        return self.parameters.value * (self.stacks if self.stackable else 1)

    @property
    def magic(self):
        return self.parameters.magic * (self.stacks if self.stackable else 1)

    @property
    def duration(self):
        turns = self.parameters.turns
        return max(1, turns + self.duration_adjustment) if turns > 0 else turns

    @property
    def instant(self):
        # Uses the original table duration, NOT the modified duration.
        return self.row.classType == 'KnockBack' or (self.row.buffCountType < 2 and self.row.buffTurn == 0)

    @property
    def expired(self):
        if self.row.classType == 'EnergyGuard':
            if self.row.subType == 0 and self.energy is not None and self.energy <= 0:
                return True
            if self.row.subType == 1:
                return False
        # Count types 2 (permanent) and 3 are excluded even at duration zero.
        return self.row.buffCountType not in (2, 3) and (
            self.elapsed >= self.duration or (self.stackable and self.remaining_stacks <= 0))

    def refresh(self, amount):
        if self.remaining_stacks + amount > self.parameters.maximum:
            amount = self.parameters.maximum - self.remaining_stacks
        self.added += amount
        self.elapsed = 0

    def tick(self):
        if self.row.buffCountType in (0, 2):
            self.elapsed += 1

    def after_execute(self):
        if self.stackable:
            self.consumed += self.parameters.reduce

    def on_hit(self):
        if self.row.buffCountType == 1:
            self.elapsed += 1

    def on_normal_attack(self):
        if self.row.buffCountType == 5:
            self.elapsed += 1


# Buff stat identifiers (not the unrelated CharStatType numeric enum).
STAT_COMPONENTS = {
    1: ((1, 'value'),), 3: ((3, 'value'),), 4: ((4, 'value'),),
    5: ((5, 'value'),), 6: ((6, 'value'),), 7: ((7, 'value'),),
    8: ((8, 'value'),), 9: ((9, 'value'),), 10: ((10, 'value'),),
    11: ((9, 'value'), (7, 'magic')), 12: ((3, 'value'), (4, 'magic')),
    13: ((3, 'value'), (9, 'magic')), 14: ((5, 'value'), (6, 'magic')),
}


def stat_contributions(effect):
    """0x06001387: HP/ATK/MATK are relative, the rest additive."""
    if effect.row.statType not in STAT_COMPONENTS:
        raise UnsupportedBattleMechanism(f'StatBuff statType={effect.row.statType}')
    return [(stat, getattr(effect, attr), stat in (1, 3, 4))
            for stat, attr in STAT_COMPONENTS[effect.row.statType]]


@dataclass(frozen=True)
class EffectDefinition:
    row: object
    parameters: EffectParameters
    index: int
    conditional: object = None
    condition: object = None
    additional: object = None
    source_costume_id: int = 0
    source_burst_level: int = -1


def burst_parameters(tables, costume, index, burst_level, *, child=''):
    """30DF/312D/F7E: descending levels, sum deltas before adding the base.

    ModifyValue is protobuf float, then promoted to double. Integer channels
    truncate each float separately. Zero padding is ignored by Enum.IsDefined.
    """
    result = [0.0, 0.0, 0, 0, 0, 0]
    channel = {'': 10, 'add': 20, 'condition': 30}[child]
    for level in range(burst_level, 0, -1):
        row = tables.rows('CostumeBurstTable').get((costume.id, level))
        if row is None:
            continue
        if not len(row.buffOrder) == len(row.modifyValue) == len(row.valueType):
            raise ValueError('Breakthrough parallel array length mismatch')
        for kind, order, value in zip(row.valueType, row.buffOrder, row.modifyValue):
            # 312D Enum.IsDefined: unknown/zero padding is ignored.
            if order == index and channel <= kind <= channel + 5:
                offset = kind - channel
                result[offset] += value if offset < 2 else int(value)
    return EffectParameters(*result)


def resolve_effects(tables, costume, *, active_node_ids, burst_level):
    """Build a skill's actual ordered effect program, including potential inserts.

    0x06000EDE: modify the ORIGINAL skill buff indices before inserting nodes.
    Added/conditional children are resolved separately, not flattened/executed
    unconditionally. Breakthrough deltas are a separate channel.
    """
    # Kept here as the stable runtime entry point; the graph resolver also
    # offers shared modifier records for a unit's complete costume inventory.
    from .effect_graph import resolve_effect_graph
    program = resolve_effect_graph(tables, costume,
        active_node_ids=active_node_ids, burst_level=burst_level)
    return program.roots, program.by_id
