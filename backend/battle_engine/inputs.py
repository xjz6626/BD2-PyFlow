"""Freeze and validate actual PvP inputs without accepting a desired outcome."""
from dataclasses import dataclass
from google.protobuf.message import Message
from protos_pb2 import CostumeDBInfo

def clone(message):
    return type(message).FromString(message.SerializeToString())

class BattleInputError(ValueError):
    @property
    def public_message(self):
        # Only fixed, authored explanations may enter job responses. Unknown
        # input errors must not expose inventory identities or parser values.
        return {
            'Multiply assigned PvP equipment': '竞技场进攻阵容中有装备被重复分配，请检查竞技场独立配装。',
            'Deck references a character/costume absent from its current snapshot': '竞技场进攻阵容引用的角色或服装不在当前库存中，请检查并保存阵容。',
            'Duplicated active position or character': '竞技场进攻阵容存在重复站位或角色，请检查并保存阵容。',
        }.get(str(self), '竞技场队伍配置未通过本地校验，请检查角色、服装和独立配装。')

@dataclass(frozen=True)
class ActorSource:
    character: Message
    costume: Message
    equipment: tuple
    deck: Message
    connected_potential_costume: int
    available_costumes: tuple

@dataclass(frozen=True)
class TeamSource:
    actors: tuple
    inventory_costumes: tuple
    buffs: tuple
    awakening: tuple

def _index(records, field):
    result = {}
    for item in records:
        key = getattr(item, field)
        if key in result:
            raise BattleInputError('Duplicate input inventory index: ' + field)
        result[key] = item
    return result


def priority_skills(tables, actor, inventory_costumes):
    """Resolve enabled pre-battle skills independently of the normal queue.

    Client A68 accepts SAT_PRIORITY_USE (0), or a configured breakthrough
    which converts a normal skill. Inventory maximum is only a cap, never an
    instruction to enable a skill or its breakthrough automatically.
    """
    entries = getattr(actor.deck, 'priority_skill', ())
    if not entries:
        return ()
    by_index = _index(inventory_costumes, 'inven_index')
    unique = tables.get('CharTable', actor.character.id).uniqueCharId
    result, seen = [], set()
    for entry in entries:
        index = entry.costume_inven_index
        if index in seen:
            raise BattleInputError('Duplicate priority skill costume')
        seen.add(index)
        costume = by_index.get(index)
        if costume is None:
            raise BattleInputError('Missing priority skill costume')
        row = tables.get('CostumeTable', costume.id)
        if row.useUniqueCharId != unique:
            raise BattleInputError('Priority skill crosses character ownership')
        if entry.burst_level < 0:
            raise BattleInputError('Negative priority skill breakthrough')
        burst = min(entry.burst_level, costume.burst_level)
        skill = tables.get('SkillTable', (row.skillGroupId, costume.level))
        converted = False
        if skill.attackType != 0 and burst:
            bursts = tables.rows('CostumeBurstTable')
            converted = any(getattr(bursts.get((costume.id, level)), 'modifyAttackType', 0) == 1
                            for level in range(1, burst + 1))
        if skill.attackType != 0 and not converted:
            raise BattleInputError('Configured priority skill is not a priority-use skill')
        result.append((costume, burst))
    return tuple(result)

def team_source(tables, deck, characters, costumes, equipment, buffs, awakening, gear_overrides=(), *, opponent=False):
    characters = _index(characters, 'inven_index')
    costumes = _index(costumes, 'inven_index')
    equipment = _index(equipment, 'inven_index')
    overrides = _index(gear_overrides, 'char_inven_index')
    actors, positions, inventory_indices, used_gear = [], set(), set(), set()
    for entry in sorted(deck, key=lambda value: value.sequence):
        if entry.position < 0:
            continue
        if entry.position in positions or entry.char_inven_index in inventory_indices:
            raise BattleInputError('Duplicated active position or character')
        positions.add(entry.position)
        inventory_indices.add(entry.char_inven_index)
        character = characters.get(entry.char_inven_index)
        costume = costumes.get(entry.costume_inven_index)
        if character is None:
            raise BattleInputError('Deck references a character/costume absent from its current snapshot')
        char_table = tables.get('CharTable', character.id)
        if costume is None and opponent:
            # Client 2.40.16 0x06001023 -> 0x06000ED8: absent enemy
            # costume uses DefaultCostumeId with inventory index/skill level 0.
            costume = CostumeDBInfo(id=char_table.defaultCostumeId)
        if costume is None:
            raise BattleInputError('Deck references a character/costume absent from its current snapshot')
        costume_table = tables.get('CostumeTable', costume.id)
        if costume_table.useUniqueCharId != char_table.uniqueCharId:
            raise BattleInputError('Selected costume does not belong to this character')
        override = overrides.get(entry.char_inven_index)
        if override is not None:
            # Client EquipmentModule 0x060070D7 (EGT_PVP_OFFENSE/DEFENSE)
            # resolves each saved reference against the CURRENT inventory and
            # adds it only when lookup succeeds. Old preset references can
            # survive removal of the item; they contribute no equipment, and
            # must never fall back to the character's ordinary field gear.
            indices = [value.equip_inven_index for value in override.equip_info
                       if value.equip_inven_index and value.equip_inven_index in equipment]
            potential = override.connect_potential_costume
        else:
            indices = [value.inven_index for value in equipment.values() if value.use_char == entry.char_inven_index]
            potential = character.connect_potential_costume
        if len(set(indices)) != len(indices) or set(indices) & used_gear:
            raise BattleInputError('Multiply assigned PvP equipment')
        used_gear.update(indices)
        available = []
        # Sequence order is gameplay input and must not be sorted by costume ID.
        sequence = list(getattr(entry, 'costume_seq', []))
        for choice in sequence:
            candidate = costumes.get(choice.costume_inven_index)
            if candidate is None:
                raise BattleInputError('Missing selected costume sequence entry')
            candidate_table = tables.get('CostumeTable', candidate.id)
            if candidate_table.useUniqueCharId != char_table.uniqueCharId:
                raise BattleInputError('Costume sequence crosses character ownership')
            available.append(clone(candidate))
        if not available:
            available.append(clone(costume))
        actor = ActorSource(clone(character), clone(costume), tuple(clone(equipment[index]) for index in indices),
                            clone(entry), potential, tuple(available))
        priority_skills(tables, actor, tuple(costumes.values()))
        actors.append(actor)
    if not actors:
        raise BattleInputError('A real active team is required')
    return TeamSource(tuple(actors), tuple(clone(value) for value in costumes.values()),
                      tuple(clone(value) for value in buffs), tuple(clone(value) for value in awakening))

@dataclass(frozen=True)
class PvpInput:
    seed: int
    blue: TeamSource
    red: TeamSource

    @classmethod
    def from_messages(cls, tables, matching, deck, characters, costumes, equipment, awakening):
        if matching.DESCRIPTOR.name != 'PvpBattleMatchingResponse':
            raise BattleInputError('A current matching response is required')
        blue = team_source(tables, deck.attack_deck_info, characters.char_info, costumes.costume_info,
                           equipment.equip_info, matching.user_buff_stat_info, awakening.char_awake_info,
                           deck.attack_deck_item_info)
        red = team_source(tables, matching.enemy_deck_info, matching.enemy_char_info, matching.enemy_costume_info,
                          matching.enemy_equip_info, matching.enemy_buff_stat_info, matching.enemy_awake_info,
                          opponent=True)
        return cls(matching.battle_random_seed, blue, red)
