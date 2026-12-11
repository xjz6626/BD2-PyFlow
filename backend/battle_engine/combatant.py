"""Live ordinary-PvP attributes, HP and status (BattleUnit 0x06000E50..53).

No Unity object or captured outcome is accepted. Unsupported states must be
rejected by the effect dispatcher before they can reach this model.
"""
from dataclasses import dataclass, field

from .damage import CriticalMode
from .numeric import client_round, client_truncate
from .targeting import ActionUnit


@dataclass
class Combatant(ActionUnit):
    source: object = None
    team: str = ''
    position: int = 0
    base: tuple = ()
    settings: object = None
    attack_type: int = 0
    attack_move_type: int = 0
    action_repeat_count: int = 1
    action_enemy_count: int = 0
    range_live_count: int = 0
    element: int = 0
    effects: list = field(default_factory=list)
    additive: dict = field(default_factory=dict)
    relative: dict = field(default_factory=dict)
    chain: int = 0
    critical_mode: CriticalMode = CriticalMode.NONE
    skill_state: object = None
    selected_skill: object = None
    costume_index: int = 0
    area_buff_id: int = 0
    area_creator_team: str = ''
    area_elapsed: int = 0
    target_role: str = ''
    sequence: int = 0
    char_type: int = 0
    is_summon: bool = False
    summon_creator: object = None
    innate_immunity: int = 0
    attack_override: object = None
    cooldown_recorded: dict = field(default_factory=dict)
    costume_burst_levels: dict = field(default_factory=dict)
    last_damage: int = 0
    spent_sp: int = 0
    remaining_sp: int = 0
    cooldown_recorded_early: bool = False
    self_destructing: bool = False
    death_time_level: int | None = None

    @property
    def current_burst_level(self):
        # D79: fresh ordinary PvP has no recorded entries; missing means zero.
        return self.costume_burst_levels.get(self.skill_state.current_costume, 0)

    def buff_stat(self, stat, *, relative=False):
        """E51: Pressure recomputes positive and negative GetStat values.

        The client deliberately uses the same recomputed value in both calls
        when Pressure is present; the normal accumulator selector is bypassed.
        DeathTime's GetStat uses the global level, which can advance before
        its end-turn accumulator update.
        """
        pressure = [e for e in self.effects if e.row.classType == 'Pressure']
        if not pressure:
            return (self.relative if relative else self.additive).get(stat, 0.0)
        from .effects import stat_contributions
        positive = negative = 0.0
        for effect in self.effects:
            if effect.row.classType == 'ElementBuff':
                value = effect.value if self.char_id and self.element == effect.row.subType else 0.0
                positive += max(0.0, value)
                negative += min(0.0, value)
                continue
            if effect.row.classType == 'DeathTime' and stat in (3,4):
                level = effect.death_time_stacks if self.death_time_level is None else self.death_time_level
                value = effect.parameters.value * level
                positive += max(0.0, value)
                negative += min(0.0, value)
                continue
            if effect.row.classType not in ('StatBuff', 'BloodBlessing'):
                continue
            if effect.row.classType == 'BloodBlessing' and effect.row.statType == 1:
                continue
            for key, value, _ in stat_contributions(effect):
                if key == stat:
                    if value > 0:
                        positive += value
                    elif value < 0:
                        negative += value
        amount = sum(e.value for e in pressure if e.row.statType in (0, stat))
        return positive * max(0.0, 1.0 - amount) + negative

    def get_stat(self, stat, *, uncapped=False):
        if stat == 1:
            return self.max_hp()
        if stat == 2:
            return max(0, int(client_truncate(self.hp, 0)))
        index = stat - 2
        if stat not in range(3, 11):
            raise ValueError('Unknown battle stat')
        base = self.base[index]
        add = self.buff_stat(stat)
        settings = self.settings
        if stat in (3, 4):
            if self.attack_type != stat - 3:
                return 0.0
            value = int(client_truncate((base + add) * (1.0 + self.buff_stat(stat, relative=True)), 0))
            return float(max(settings.AtkMin, min(settings.AtkMax, value)))
        if stat in (5, 6):
            return max(settings.DefMin, min(settings.DefMax, base + add))
        if stat == 7:
            return max(settings.CriMin, base + add if uncapped else min(settings.CriMax, base + add))
        if stat == 8:
            overflow = client_round(max(settings.CriMin, self.get_stat(7, uncapped=True) - settings.CriMax)
                                    * settings.CriRatio, 4)
            return max(settings.CriDMin, min(settings.CriDMax, base + add + overflow))
        if stat == 10 and self.element >= 3:
            return 0.0
        return max(0.0, base + add)

    def max_hp(self):
        return int(client_truncate(max(0.0, self.base[0] * (1.0 + self.buff_stat(1, relative=True))), 0))

    def heal(self, amount):
        self.hp = min(self.max_hp(), self.get_stat(2) + amount)

    @property
    def parent_subtypes(self):
        return {e.row.subType for e in self.effects if e.row.classType == 'BuffParent'}

