"""Monster-hunt state rules, separate from action/damage execution.

Source: 2.38.11 1168,1202..1213, E4F..E56, EFD..F00 and 3AC5/3AC8.
The turn controller must call these transitions at the original client
boundaries. This object alone is not a battle calculator or result provider.
"""
from dataclasses import dataclass, replace
import math

from .inputs import clone
from .numeric import client_truncate
from .pve_rules import RuleUnit, mh_condition, mh_skill_ready, monster_hunt_stats, enemy_stats, validate_deck
from .targeting import UnsupportedBattleMechanism


@dataclass(frozen=True)
class HuntSkill:
    part_id: int
    costume_id: int
    conditional: bool


class MonsterHuntChange:
    """1190..1195/1214..1218/EFA armor-break transitions.

    The action controller calls ``try_trigger`` only after the original
    attack/skill tail. Reaching ChangeCount and actually changing are distinct:
    1215 promotes the count on the following turn, before its actions.
    """
    def __init__(self, row):
        self.row = clone(row)
        if row.changeCount < 1 or not math.isfinite(row.changeDamageTakenRate):
            raise ValueError('Invalid current MH change configuration')
        size = len(row.conditionTarget)
        if not size or any(len(getattr(row, name)) != size for name in ('conditionType', 'conditionValue')):
            raise ValueError('Incomplete current MH change conditions')
        if any(target not in (0, 2, 3) for target in row.conditionTarget):
            raise UnsupportedBattleMechanism('MH change only resolves any-parts/player targets (1218)')
        self.count = 0
        self.armed = True
        self.action_indices = []

    @property
    def pending(self):
        return self.count == self.row.changeCount

    @property
    def changed(self):
        return self.count > self.row.changeCount

    @property
    def damage_multiplier(self):
        return 1.0 + self.row.changeDamageTakenRate if self.changed else 1.0

    def matches(self, red, blue, *, turn, blue_sp):
        # 1217/12DD use OR, independently of skill ConditionListType.
        for target, kind, value in zip(self.row.conditionTarget, self.row.conditionType, self.row.conditionValue):
            units = (tuple(u for u in red if u.char_id > 0 and not u.dead) if target == 2 else
                     tuple(blue) if target == 3 else ())
            if mh_condition(kind, value, units, turn=turn, blue_sp=blue_sp):
                return True
        return False

    def try_trigger(self, red, blue, *, turn, blue_sp, action_index, display=False):
        if type(action_index) is not int or action_index < 0:
            raise ValueError('A current nonnegative action index is required')
        if display or not self.armed or self.count >= self.row.changeCount:
            return False
        if not self.matches(red, blue, turn=turn, blue_sp=blue_sp):
            return False
        self.count = min(self.count + 1, self.row.changeCount)
        self.armed = False
        self.action_indices.append(action_index)
        return True

    def begin_turn(self):
        # 1262 clears this per-turn list; 125E/1215 then commits the change.
        self.action_indices.clear()
        if self.pending:
            self.count = self.row.changeCount + 1
            return True
        return False

    def finish_turn(self, turn):
        if type(turn) is not int or turn < 1:
            raise ValueError('A positive original turn number is required')
        if turn % max(1, self.row.throttleScope) == 0:
            self.armed = True

    def snapshot(self):
        return dict(monster_id=self.row.id, count=self.count, armed=self.armed,
                    action_indices=list(self.action_indices))

    def restore(self, saved):
        count, armed, indices = (saved.get(name) for name in ('count', 'armed', 'action_indices'))
        if (saved.get('monster_id') != self.row.id or type(count) is not int or
                not 0 <= count <= self.row.changeCount + 1 or type(armed) is not bool or
                not isinstance(indices, list) or any(type(i) is not int or i < 0 for i in indices)):
            raise ValueError('Invalid MH change checkpoint')
        self.count, self.armed, self.action_indices = count, armed, list(indices)


class MonsterHuntMechanics:
    def __init__(self, tables, hunt, deck, level):
        validate_deck(deck)
        if deck.id != hunt.battleDeckId:
            raise ValueError('Monster-hunt rules require their own current battle deck')
        self.hunt = clone(hunt)
        self.parts = tuple(clone(r) for r in sorted(tables.rows('MonsterHuntPartsTable').values(), key=lambda r: r.id)
                           if r.groupId == hunt.partsGroupId)
        bodies = [p for p in self.parts if p.parentCharId > 0 and p.type == 0]
        if len(bodies) != 1:
            raise ValueError('Current MH parts must identify exactly one body')
        self.body = bodies[0]
        if len({p.id for p in self.parts}) != len(self.parts):
            raise ValueError('Duplicate current MH part identity')
        self.linked = tuple(p for p in self.parts if p.parentCharId > 0)
        if len({p.bossBodyPosition for p in self.linked}) != len(self.linked):
            raise ValueError('Duplicate current MH body/part position')
        for p in self.linked:
            if p.bossBodyPosition not in deck.position:
                raise ValueError('Current MH part is absent from the selected deck')
        slot = list(deck.position).index(self.body.bossBodyPosition)
        self.stats = monster_hunt_stats(tables, hunt, level, enemy_stats(tables, deck, slot))
        self.max_hp = self.hp = self.stats.hp
        self.condition_rows = {}
        for p in self.parts:
            if p.conditionId:
                self.condition_rows[p.conditionId] = tables.get('MonsterHuntSkillConditionTable', p.conditionId)
        if hunt.id in tables.rows('MonsterHuntChangeTable'):
            # This mechanic changes damage and action boundaries; it cannot
            # be omitted by a caller which only implements ordinary hunts.
            self.change = tables.get('MonsterHuntChangeTable', hunt.id)
        else:
            self.change = None
        self.used = {p.id: 0 for p in self.parts if p.useCostume > 0}
        self.critical_active = False

    def set_current_hp(self, value):
        """Set computed body HP. All linked parts observe the same health."""
        if type(value) is not int or not 0 <= value <= self.max_hp:
            raise ValueError('MH body HP must be a computed integer within its maximum')
        self.hp = value

    def project_health(self, red):
        """E52/E53/E54: body and parts share current and maximum HP."""
        positions = {p.bossBodyPosition for p in self.linked}
        return tuple(replace(u, hp=self.hp, max_hp=self.max_hp,
                             is_body=u.position == self.body.bossBodyPosition)
                     if u.position in positions else u for u in red)

    def targets(self, target, condition_id, red, blue):
        """1212: specific part is looked up by its CONDITION, not row ID."""
        if target == 1:
            matches = [p for p in self.parts if p.conditionId == condition_id]
            if len(matches) != 1:
                raise ValueError('MH part condition must resolve to exactly one current position')
            return tuple(u for u in red if u.position == matches[0].bossBodyPosition)
        if target == 2:
            return tuple(u for u in red if u.char_id > 0 and not u.dead)
        if target == 3:
            return tuple(blue)
        if target == 0:
            return ()
        raise UnsupportedBattleMechanism(f'Unported MH condition target {target}')

    def select_special_skill(self, red, blue, *, turn, blue_sp):
        """120D: first ready conditional row wins; selection does NOT spend it."""
        red = self.project_health(red)
        for part in self.parts:
            if part.useCostume <= 0 or part.conditionId <= 0:
                continue
            row = self.condition_rows[part.conditionId]
            if mh_skill_ready(row, lambda target, condition, kind: self.targets(target, condition, red, blue),
                              used_count=self.used[part.id], turn=turn, blue_sp=blue_sp):
                return HuntSkill(part.id, part.useCostume, True)
        return None

    def normal_skill(self):
        """F00/120D: least-used nonconditional row, stable original ID ties."""
        candidates = [p for p in self.parts if p.useCostume > 0 and p.conditionId <= 0]
        if not candidates:
            return None
        part = min(candidates, key=lambda p: self.used[p.id])
        return HuntSkill(part.id, part.useCostume, False)

    def record_skill_use(self, skill):
        if not isinstance(skill, HuntSkill):
            raise TypeError('A selected current MH skill is required')
        part = next((p for p in self.parts if p.id == skill.part_id), None)
        if part is None or part.useCostume != skill.costume_id or bool(part.conditionId) != skill.conditional:
            raise ValueError('Selected MH skill does not belong to the current part')
        if part.conditionId:
            row = self.condition_rows[part.conditionId]
            if row.limitType and self.used[part.id] >= row.limitValue:
                raise ValueError('Cannot execute an already exhausted MH skill')
        self.used[part.id] += 1

    def next_team(self):
        """1206/EFE: reset only TEAM uses and global guaranteed-critical state.

        Ordinary and BATTLE-limited uses survive. The caller also preserves
        the native unit cooldown and boss state; those are not stored here.
        """
        for part in self.parts:
            row = self.condition_rows.get(part.conditionId)
            if part.useCostume > 0 and row is not None and row.limitType == 1:
                self.used[part.id] = 0
        self.critical_active = False

    def reset_weakness(self):
        """1202/125E: called on the RED -> BLUE boundary and on team change."""
        self.critical_active = False

    def observe_chain(self, position, accumulated_chain, *, commit=True):
        """1204/1205: global READY -> ACTIVE only for an actual weak part.

        Call during the source chain synchronization, before critical choice.
        Once ACTIVE, later attacks keep that state until the controller resets
        it; it is deliberately not recomputed from each target's chain value.
        """
        if type(accumulated_chain) is not int or accumulated_chain < 0:
            raise ValueError('Current accumulated chain must be nonnegative')
        weak = any(p.bossBodyPosition == position and p.weakDmgValue > 0 for p in self.parts)
        ready = weak and accumulated_chain >= self.hunt.fixCriticalChain
        if ready and commit:
            self.critical_active = True
        return ready

    def weak_multiplier(self, position):
        """BattleMath: truncate(1 + WeakDmgValue), not an invented percent."""
        part = next((p for p in self.parts if p.bossBodyPosition == position), None)
        value = part.weakDmgValue if part is not None else 0.0
        if not math.isfinite(value) or value < 0:
            raise ValueError('Invalid current MH weak damage modifier')
        return client_truncate(1.0 + value, 0) if value > 0 else 1.0

    def require_change_executor(self, executor):
        if self.change is not None and not callable(executor):
            raise UnsupportedBattleMechanism(f'MH {self.hunt.id} requires its change-state executor')

    def snapshot(self):
        return dict(monster_id=self.hunt.id, max_hp=self.max_hp, hp=self.hp,
                    used={str(k): v for k, v in self.used.items()}, critical_active=self.critical_active)

    def restore(self, saved):
        """Restore only computed state for this exact current table binding."""
        if (saved.get('monster_id'), saved.get('max_hp')) != (self.hunt.id, self.max_hp):
            raise ValueError('MH checkpoint belongs to a different monster/level')
        counts = saved.get('used')
        if not isinstance(counts, dict) or set(counts) != {str(k) for k in self.used}:
            raise ValueError('MH checkpoint skill roster changed')
        if any(type(v) is not int or v < 0 for v in counts.values()) or type(saved.get('critical_active')) is not bool:
            raise ValueError('Invalid MH checkpoint counters')
        hp = saved.get('hp')
        if type(hp) is not int or not 0 <= hp <= self.max_hp:
            raise ValueError('Invalid MH checkpoint health')
        self.used = {int(k): v for k, v in counts.items()}
        self.hp = hp
        self.critical_active = saved['critical_active']
