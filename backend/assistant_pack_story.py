"""Report current cartridge story stages and turn in server-ready objectives."""
import hashlib
import json

from assistant_daily_rewards import checked
from routine_design import PackDesign


STORY_PACK_KINDS = {0: 'main', 1000: 'main', 1: 'character', 6: 'event'}


def _story_kind(definition, pack):
    if definition is None or (definition.buyPrice > 0 and not pack.is_buy):
        return None
    return STORY_PACK_KINDS.get(definition.packType)


def _active_stage(service, pack, state):
    try:
        table = service.tables.rows('QuestTable'+str(pack.id))
    except (KeyError, ValueError):
        return None, None
    by_id = {r.id: r for r in table.values() if r.type == 0 and r.packId == pack.id}
    active = [q for q in state.quest_info if q.id in by_id and q.pack_id in (0, pack.id)
              and q.id not in state.clear_quest_ids]
    if len(active) != 1:
        return None, None
    quest = active[0]
    return quest, by_id[quest.id]


def _fingerprint(pack, quest, position):
    return hashlib.sha256(pack.SerializeToString(deterministic=True) + b'\0' +
                          quest.SerializeToString(deterministic=True) + b'\0' + position.encode()).hexdigest()


def _stage(service, pack, info):
    quest, row = _active_stage(service, pack, info)
    if quest is None:
        return None
    try:
        map_id = json.loads(info.position)['MapId']
    except (ValueError, TypeError, KeyError):
        map_id = None
    # The capture's main-story combat stage increments value. Collection
    # conditions use the server-recorded distinct objects.
    current = len(set(quest.object_id)) if row.conditionType in (2, 9, 18) else quest.value
    verified_condition = row.conditionType in (1, 2, 3, 9, 18, 19)
    ready = bool(verified_condition and row.conditionCount > 0 and current >= row.conditionCount
                 and not info.has_active_battle and not pack.is_retry and map_id == row.mapId)
    try:
        title = PackDesign(service.tables, pack.id).text('QuestTextTable', row.questNameQuestTextId)
    except (KeyError, ValueError):
        title = ''
    reason = ('服务器已记录该阶段目标完成' if ready else '仍有进行中的战斗' if info.has_active_battle
              else '请在游戏内完成当前阶段目标并停留在任务地图')
    return dict(id=quest.id, name=title or f'剧情阶段 {quest.id}', current=current, target=row.conditionCount,
                map_id=row.mapId, ready=ready, reason=reason, expected=_fingerprint(pack, quest, info.position))


def _difficulty_progress(packs, pack):
    levels = {row.quest_level: row for row in packs.quest_level_info
              if row.pack_id == pack.id and row.quest_opt == pack.quest_opt}
    result = []
    for index, label in enumerate(('普通', '困难', '超困难')):
        row = levels.get(index)
        result.append(dict(label=label, current=pack.quest_level == index,
                           complete=row.is_level_complete if row is not None else index == 0 and pack.is_pack_complete))
    return result


def pack_story_panel(service, packs, selected_id=None):
    definitions = service.tables.rows('PackTable')
    current = selected_id or getattr(service.api.client, 'current_pack_id', None)
    rows = []
    for pack in packs.pack_info:
        kind = _story_kind(definitions.get(pack.id), pack)
        if kind is None:
            continue
        rows.append(dict(id=pack.id, name=service.catalog.lookup('pack', pack.id)['display_name'],
                         kind=kind, cleared=pack.clear_quest_count, complete=pack.is_pack_complete, retry=pack.is_retry))
    selected = next((r for r in rows if r['id'] == current), None)
    if selected is None and selected_id is not None:
        return dict(packs=rows, selected=None, reason='当前账号没有可查询的所选卡带。')
    if selected is None:
        selected = next((r for r in rows if not r['complete'] and not r['retry']), None)
    if selected is not None:
        from assistant_pack_quick import quick_options
        pack = next(p for p in packs.pack_info if p.id == selected['id'])
        selected['difficulties'] = _difficulty_progress(packs, pack)
        selected['quick'] = quick_options(service.tables, packs, pack)
        selected['stage'] = _stage(service, pack, service.read('PackInGameInfo', pack_id=pack.id))
    return dict(packs=rows, selected=selected)


def finish_story_stage(service, params):
    ident = params['pack_id']
    packs = service.read('PackInfo')
    pack = next((p for p in packs.pack_info if p.id == ident), None)
    definition = service.tables.rows('PackTable').get(ident)
    if pack is None or _story_kind(definition, pack) is None:
        raise ValueError('当前没有可核对的所选剧情卡带。')
    info = service.read('PackInGameInfo', pack_id=ident)
    stage = _stage(service, pack, info)
    if stage is None or not stage['ready'] or stage['id'] != params['quest_id'] or stage['expected'] != params['expected']:
        raise ValueError('所选阶段或地图已变化，或者服务器尚未确认目标完成。请刷新。')
    quest, row = _active_stage(service, pack, info)
    receipt = service.mutation('QuestClear', pack_id=ident, quest_id=quest.id,
                               quest_opt=quest.quest_opt, is_quick_play=False)
    after = service.read('PackInGameInfo', pack_id=ident)
    checked(receipt.clear_quest_id == quest.id and quest.id in after.clear_quest_ids
            and not after.has_active_battle, '所选卡带剧情交付后查')
    if row.nextQuestId:
        checked(receipt.quest_info.id == row.nextQuestId and
                any(x.id == row.nextQuestId and x.pack_id in (0, ident) for x in after.quest_info),
                '下一剧情阶段与服务器进度一致')
    return service.verified('pack_story_clear', service.export(dict(response=receipt, pack=ident, stage=quest.id,
                            next_stage=receipt.quest_info.id)), ['story_turn_in_and_current_progress_confirmed'])


def jam_options(service, rows=None):
    result = []
    event = service.tables.rows('PackJamEventTable').get(0)
    if event is None or event.rewardCount <= 0:
        return result
    definitions = service.tables.rows('PackTable')
    if rows is None:
        rows = definitions
    for ident in rows:
        pack = definitions.get(ident)
        if pack is None or pack.packType not in (12, 13):
            continue
        preview = service.read('PackPreviewInfo', pack_id=ident)
        result.append(dict(id=ident, name=service.catalog.lookup('pack', ident)['display_name'],
                           claimed=preview.is_pack_event_reward))
    return result


def claim_pack_jam(service, params):
    ident = params['pack_id']
    rows = jam_options(service, [ident])
    if not rows or rows[0]['claimed']:
        raise ValueError('当前卡带没有待领的突发事件奖励。')
    receipt = service.mutation('PackJamEvent', pack_id=ident)
    after = service.read('PackPreviewInfo', pack_id=ident)
    event = service.tables.rows('PackJamEventTable')[0]
    checked(receipt.HasField('pack_event_reward') and receipt.pack_event_reward.item_count > 0
            and (receipt.pack_event_reward.type, receipt.pack_event_reward.item_id, receipt.pack_event_reward.item_count)
            == (event.rewardType, event.rewardId, event.rewardCount)
            and after.is_pack_event_reward, '卡带突发事件奖励回执及已领取标记')
    return service.verified('pack_jam_claim', service.export(dict(response=receipt, pack=ident)),
                            ['pack_event_reward_and_claim_flag_confirmed'])
