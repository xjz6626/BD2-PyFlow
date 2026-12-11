"""PresetUse growth points, ported from the audited current client.

19379 -> 1956F -> 147E -> 147C -> 1479 (assembly SHA-256 in the
event-preset documentation). This is growth score, not simulated damage.
All coefficients come from the matching design data. No Unity scene, game
request, guessed power, captured score, or external tool is needed.
"""
import protos_pb2 as pb


ALGORITHM = 'client-preset-growth-v1'


def preset_power(tables, preset, messages):
    characters = {r.inven_index: r for r in messages['CharInfo'].char_info}
    equipment = {r.inven_index: r for r in messages['EquipInfo'].equip_info}
    costumes = list(messages['CostumeInfo'].costume_info)
    awakening = {r.unique_char_id: r for r in messages['CharAwakeInfo'].char_awake_info}
    coefficients = list(tables.rows('BattlePowerTable').values())
    if len(coefficients) != 1:
        raise ValueError('BattlePowerTable is not a singleton')
    coefficient = coefficients[0]
    members = []
    for member in preset.deck_info:
        if member.deck_base_info.position < 0:
            if member.deck_base_info.char_inven_index:
                raise ValueError('Inactive preset member is not empty')
            continue
        character = characters[member.deck_base_info.char_inven_index]
        design = tables.get('CharTable', character.id)
        owned = [r for r in costumes if
                 tables.get('CostumeTable', r.id).useUniqueCharId == design.uniqueCharId]
        skill = connection = public = 0
        for costume in owned:
            for node_id in costume.potential_id:
                # 14DC counts active nodes, including PvP-disabled nodes;
                # it ignores a missing design node, as the original does.
                node = tables.rows('CostumeNodeTable').get((costume.id, node_id))
                if node is None:
                    continue
                if node.nodeType == 1 and costume.id == character.connect_potential_costume:
                    connection += 1
                elif node.nodeType == 2:
                    public += 1
                elif 3 <= node.nodeType <= 7:
                    skill += 1
        awake = awakening.get(design.uniqueCharId, pb.CharAwakeDBInfo())
        values = dict(level=character.level, costumes=len(owned),
                      costume_levels=sum(r.level for r in owned),
                      skill_nodes=skill, connection_nodes=connection, public_nodes=public,
                      awake=int(awake.is_awake),
                      imprint_levels=awake.imprint_slot_1_level + awake.imprint_slot_2_level + awake.imprint_slot_3_level)
        coefficients_by_name = dict(level='levelValuePower', costumes='costumePower',
            costume_levels='costumeGradePower', skill_nodes='potentialSkillNodePower',
            connection_nodes='potentialConnectionNodePower', public_nodes='potentialPublicNodePower',
            awake='awakePower', imprint_levels='imprintGradePower')
        power = sum(value * getattr(coefficient, coefficients_by_name[name]) for name, value in values.items())
        gear = []
        for slot in member.equip_info:
            item = equipment.get(slot.equip_inven_index)
            if item is None:
                continue  # MatchEquipDBInfoList treats deleted equipment as empty.
            base = item.base_info
            row = tables.get('EquipmentTable', base.id)
            points = tables.get('EquipmentGrowthTable', (row.growthGroupId, base.level)).growthPoint
            # 147D8/19C5C stop at the first zero/out-of-range rank.
            for index, rank in enumerate(base.rank, 1):
                if rank == 0:
                    break
                ranks = tables.get('EquipmentRankTable', (row.rankGroupId, index)).growthPoint
                if rank < 0:
                    raise ValueError('Negative equipment rank')
                if rank > len(ranks):
                    break
                points += ranks[rank - 1]
            gear.append(dict(inventory=str(item.inven_index), power=points))
            power += points
        members.append(dict(inventory=str(character.inven_index), values=values, equipment=gear, power=power))
    total = sum(r['power'] for r in members)
    if not 0 < total <= 2147483647:
        raise ValueError('Preset growth score is outside the protocol range')
    return dict(algorithm=ALGORITHM, slot=preset.slot, power=total, members=members, network_requests=0)
