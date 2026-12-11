"""Equipment display facts shared by the warehouse and its fixed salvage plans."""
import hashlib
import json


def equipment_fingerprint(equipment):
    # Exclude transient sort/new/book flags; include everything affecting selection.
    data = dict(index=str(equipment.inven_index), base=equipment.base_info.SerializeToString().hex(),
                owner=str(equipment.use_char), locked=equipment.lock_flag,
                keep=equipment.keep_flag, mark=equipment.mark)
    return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def equipment_score(equipment, row, tables):
    """Client 0x06003203/236/205/238; score is NOT the sum of rank indices.

    Each of the three upgrades indexes its own EquipmentRankTable.rankValue.
    GradeScoreIcon (0x0600C310) only displays the total after all are unlocked.
    """
    ranks = list(equipment.base_info.rank)
    parts = []
    for position, rank in enumerate(ranks, 1):
        table = tables.rows('EquipmentRankTable').get((row.rankGroupId, position))
        if rank == 0:
            parts.append(0)
        elif table is None or not 1 <= rank <= len(table.rankValue):
            return dict(score=None, score_complete=False, score_parts=[], score_reason='装备评分配置或品级索引不完整')
        else:
            parts.append(table.rankValue[rank - 1])
    return dict(score=sum(parts), score_complete=len(ranks) == 3 and all(r > 0 for r in ranks),
                score_parts=parts, score_reason='' if len(ranks) == 3 and all(r > 0 for r in ranks) else '强化尚未解锁全部三段品级')


def dismantle_reason(equipment):
    if equipment.use_char:
        return '穿戴中'
    if equipment.lock_flag:
        return '已锁定'
    if equipment.keep_flag:
        return '已保护'
    return ''
