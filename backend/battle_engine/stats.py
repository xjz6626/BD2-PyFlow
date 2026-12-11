"""Table-backed base character attributes (before equipment/buffs).

Client token 0x06002F8B. These values alone are not a combat-ready character.
"""
from dataclasses import dataclass
from .numeric import client_truncate
from .numeric import client_round
from dataclasses import astuple

@dataclass(frozen=True)
class BaseStats:
    hp: float
    physical: float
    magic: float
    defense_percent: float
    magic_defense_percent: float
    critical_percent: float
    critical_damage_percent: float
    element_damage_percent: float
    element_resistance_percent: float

def base_stats(tables, character_id, level):
    if type(level) is not int or level < 1:
        raise ValueError('A current positive character level is required')
    character = tables.get('CharTable', character_id)
    growth = tables.get('CharGrowthTable', character.charGrowthId)
    level_row = tables.get('CharLevelTable', (growth.charLevelGroupId, level))
    values = [client_truncate(base * (1.0 + modifier), 0) for base, modifier in [
        (character.healthValue, level_row.health),
        (character.physicalPowerValue, level_row.physicalPower),
        (character.magicPowerValue, level_row.magicPower),
    ]]
    for base, modifier in [
        (character.physicalDefenseValue, level_row.physicalDefense),
        (character.magicDefenseValue, level_row.magicDefense),
        (character.criticalChanceValue, level_row.criticalChance),
        (character.criticalDamageRateValue, level_row.criticalDamageRate),
        (character.elementPowerValue, level_row.elementPowerValue),
        (character.elementDefenseValue, level_row.elementDefenseValue),
    ]:
        values.append(client_truncate(base + modifier, 4) * 100.0)
    return BaseStats(*values)

def initial_stats(tables, actor, team):
    """Resolve PvP equipment, collection, potential and awakening contributions.

    This is the initial pre-buff attribute layer. Runtime buff/cap/overflow
    critical adjustments must still run before dealing damage.
    """
    from .modifiers import (equipment_modifiers, pictorial_modifiers, potential_modifiers,
                            awakening_modifiers, combine_stat)
    character = tables.get('CharTable', actor.character.id)
    base = base_stats(tables, actor.character.id, actor.character.level)
    sources = [equipment_modifiers(tables, actor.equipment, character.element),
               pictorial_modifiers(team.buffs),
               potential_modifiers(tables, character.uniqueCharId, team.inventory_costumes,
                                   actor.connected_potential_costume, pvp=True),
               awakening_modifiers(tables, character.uniqueCharId,
                   next((x for x in team.awakening if x.unique_char_id == character.uniqueCharId), None))]
    settings = tables.get('BattleDefaultTable', 0)
    values = []
    for stat, value in enumerate(astuple(base), 1):
        combined = combine_stat(value, stat, [source[stat] for source in sources], settings.AtkMax)
        values.append(combined if stat <= 3 else client_round(combined * 0.009999999776482582, 4))
    return tuple(values)
