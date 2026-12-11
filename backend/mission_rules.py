"""Current mission keys and reward thresholds shared by UI and workflows."""


def mission_index(tables):
    # MissionTable's physical key is (groupId, id), not a three-tuple.
    return {(r.groupType, r.groupId, r.id): r for r in tables.rows('MissionTable').values()}


def mission_sections(info, tables, group_type, catalog=None):
    # Client 06007A0F / 06007A64 counts received tasks (IsComplete), not
    # progress-ready tasks, and uses only the current MissionInfo list.
    completed = sum(m.group_type == group_type and m.is_complete for m in info.mission_info)
    claimed = {r.id for r in info.mission_section_reward_info if r.group_type == group_type}
    result = []
    for r in sorted(tables.rows('MissionSectionRewardTable').values(), key=lambda r: r.id):
        if r.groupType != group_type:
            continue
        result.append(dict(id=r.id, target=r.sectionValue, value=completed,
            remaining=max(0, r.sectionValue-completed),
            status='claimed' if r.id in claimed else 'claimable' if completed >= r.sectionValue else 'pending',
            reward=dict(type=r.rewardType, id=r.rewardId, count=r.rewardCount,
                        name=catalog.item(r.rewardType, r.rewardId)['display_name'] if catalog else None)))
    return result
