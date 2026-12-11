"""Resolved normal-PvP skill readiness, ordering, SP, and cooldown history.

Inputs explicitly contain post-potential/post-burst costs and cooldowns. This
module must not be fed raw SkillTable values as a substitute for resolution.
Effect creation and full turn initialization are still separate work.
"""
from dataclasses import dataclass, field
from .targeting import UnsupportedBattleMechanism


@dataclass(frozen=True)
class ResolvedSkill:
    costume_id: int
    level: int
    cooldown: int
    eligibility_sp: int
    charged_sp: int
    burst_sp: int
    use_rate: float


@dataclass
class SkillState:
    current_costume: int
    last_used: dict = field(default_factory=dict)
    buff_parent_subtypes: set = field(default_factory=set)
    disabled: bool = False
    special_skills: set = field(default_factory=set)


def skill_ready(state, skill, turn, available_sp, *, unity_roll=None):
    """BattleMath 0x0600104F/4E/45; normal PvP, no reserve mode.

SkillUseRate uses UnityEngine.Random, NOT the seeded BattleRandom. A
non-guaranteed rate therefore requires the caller's independently validated
Unity stream; silently consuming the battle PRNG would desync critical hits.
"""
    if state.disabled:
        return False
    if state.buff_parent_subtypes & {1, 4}:
        return False
    if skill.costume_id not in state.special_skills:
        used = state.last_used.get(skill.costume_id)
        if skill.cooldown != 0 and used is not None and used + skill.cooldown > turn:
            return False
        if available_sp < skill.eligibility_sp:
            return False
    if unity_roll is None:
        if skill.use_rate * 100 >= 99:
            return True
        raise UnsupportedBattleMechanism('Non-guaranteed SkillUseRate requires Unity random stream')
    roll = unity_roll()
    if type(roll) is not int or not 0 <= roll < 100:
        raise ValueError('Unity integer roll must be 0..99')
    return skill.use_rate * 100 >= roll


def ordered_skills(state, skills):
    """SAT_PRIORITY_USE only (12C1, 12C3/12A0/12A1), NOT SAT_NORMAL.

    Normal PvP uses one position in the explicit costume queue (1046/1118).
    """
    return sorted(skills, key=lambda s: (s.costume_id != state.current_costume, -s.level, s.costume_id))


def record_skill_use(state, skill, turn, *, burst_cooldown_decrease,
                     skip_once, cooldown_buff_consumed):
    """0x06000EAB: history stores turn minus burst reduction, not a timer.

skip_once/cooldown_buff_consumed must come from the real buff executor.
"""
    if skip_once or cooldown_buff_consumed:
        return
    state.last_used[skill.costume_id] = turn - burst_cooldown_decrease


@dataclass
class TeamSP:
    current: int
    maximum: int
    reserved: int = 0
    reserved_burst: int = 0
    last_burst: int = 0

    def reserve(self, regular, burst):
        # Engine 0x060011F4: independently clamp both accumulators.
        self.reserved = min(self.maximum, max(0, self.reserved + regular))
        self.reserved_burst = min(self.maximum, max(0, self.reserved_burst + burst))

    def flush(self):
        # Engine 0x060011F5. Availability must be resolved before this call.
        self.last_burst = self.reserved_burst
        self.current = min(self.maximum, max(0, self.current - self.reserved - self.reserved_burst))
        self.reserved = self.reserved_burst = 0
