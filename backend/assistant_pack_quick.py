"""Official quick-quest workflow for first clears after normal difficulty."""
import json

import protos_pb2 as pb
from arena_batch import arena_match_scope
from assistant_daily_rewards import checked
from assistant_event_presets import enemy_elements, prepare_team
from assistant_exploration import _near, _position
from assistant_healing import heal_if_needed
from assistant_pack_story import _story_kind
from assistant_permanent_combat import run_field_battle
from battle_engine.permanent import FieldPlan, validate_field_host
from exploration_rules import World
from game_workflows import WorkflowPrecondition, arena_idle


DIFFICULTIES = {1: '困难', 2: '超困难'}
BATTLE_CONDITIONS = {1, 3}


def _levels(packs, pack_id):
    rows = [r for r in packs.quest_level_info if r.pack_id == pack_id and r.quest_opt == 0]
    levels = {r.quest_level: r for r in rows}
    if len(rows) != len(levels):
        raise ValueError('服务器返回了重复的卡带难度进度，请同步后重试。')
    return levels


def quick_options(tables, packs, pack):
    levels = _levels(packs, pack.id)
    remaining = [level for level in DIFFICULTIES
                 if level not in levels or not levels[level].is_level_complete]
    reason = ''
    if not pack.is_pack_complete:
        reason = '普通通关后可快速挑战困难和超困难。'
    elif not remaining:
        reason = '困难和超困难均已通关。'
    elif pack.is_retry or pack.quest_opt != 0:
        reason = '当前卡带有重玩或其他剧情选项，请先退出该状态。'
    elif any((pack.id, level) not in tables.rows('QuestDifficultyTable') for level in remaining):
        reason = '当前卡带缺少所需的难度配置。'
    return dict(available=not reason, remaining=[DIFFICULTIES[level] for level in remaining], reason=reason)


def _snapshot(service, pack_id):
    packs = service.read('PackInfo')
    matches = [p for p in packs.pack_info if p.id == pack_id]
    if len(matches) != 1 or _story_kind(service.tables.rows('PackTable').get(pack_id), matches[0]) is None:
        raise ValueError('当前账号没有可挑战的所选剧情卡带。')
    pack = matches[0]
    if not pack.is_pack_complete or pack.is_retry or pack.quest_opt != 0:
        raise ValueError('请先通关普通，并退出重玩或其他剧情选项。')
    info = service.read('PackInGameInfo', pack_id=pack_id)
    if info.has_active_battle:
        raise WorkflowPrecondition('所选卡带还有进行中的战斗，请先处理当前战斗。')
    return pack, _levels(packs, pack_id), info


def _chain(tables, pack_id):
    rows = {q.id: q for q in tables.rows('QuestTable'+str(pack_id)).values()
            if q.packId == pack_id and q.type == 0}
    sequence = {}
    ident = 1
    while ident:
        row = rows.get(ident)
        if row is None or ident in sequence or row.nextQuestId < 0:
            raise ValueError('当前版本的卡带阶段顺序无法确认。')
        sequence[ident] = row
        ident = row.nextQuestId
    return sequence


def _quest(info, rows, pack_id, level):
    current = [q for q in info.quest_info if q.id in rows and q.pack_id in (0, pack_id)
               and q.quest_level == level and q.quest_opt == 0]
    if len(current) > 1:
        raise ValueError('当前难度有多条进行中的主线阶段，请先核对卡带状态。')
    return current[0] if current else None


def _encounter(world, row):
    # QuicklyQuestUI resolves the field monster by its authored quest range.
    # The scripted encounter takes the first deck in that monster definition.
    monsters = world.design.rows('FieldMonsterTable')
    candidates = [m for m in monsters.values() if row.id in m.questRange]
    if len(candidates) != 1 or candidates[0].phaseBattleGroupId or not candidates[0].battleDeckId:
        raise ValueError(f'剧情阶段 {row.id} 的敌方队列无法唯一确认。')
    monster = candidates[0]
    world.scenes.object(world.pack_id, row.mapId, 'monster', monster.id)
    deck_id = monster.battleDeckId[0]
    deck = world.design.rows('BattleDeckTable').get(deck_id)
    if deck is None or deck.id != deck_id:
        raise ValueError(f'剧情阶段 {row.id} 缺少敌方队伍配置。')
    enemy_elements(world.tables, deck)
    return FieldPlan(pb.QUEST, deck_id, world.pack_id, 0, monster.id), deck


def _enter_map(service, world, pack, info, target):
    current = _position(info.position)
    if current['MapId'] == target:
        return
    for gate in world.path(current['MapId'], target, pack, info):
        current.update(MapId=gate['map_id'], PlayerPosition=gate['position'])
        for key, value in current.items():
            if 'colleague' in key.lower() and isinstance(value, list):
                current[key] = gate['colleagues']
        service.mutation('SaveUserPosition', pack_id=pack.id,
                         pack_position=json.dumps(current, separators=(',', ':')))
        after = service.read('PackInGameInfo', pack_id=pack.id)
        observed = _position(after.position)
        checked(observed['MapId'] == gate['map_id'] and _near(observed['PlayerPosition'], gate['position'])
                and not after.has_active_battle,
                '剧情地图切换后查')
        service.verified('pack_story_map', {}, ['selected_story_map_confirmed'])
        current = observed


def _play(service, world, pack, info, row, level, encounter, battle_index):
    plan, deck = encounter
    with arena_match_scope(service.api, battle_index, prefix='pack-story-battle'):
        selection = prepare_team(service, plan, deck)
        if selection['changed']:
            service.verified('pack_story_team', selection, ['owned_counter_preset_confirmed'])
        service.progress(level-1, 2, f'{DIFFICULTIES[level]} · 阶段 {row.id} · {selection["name"] or "克制预设"}', 'running')
        _enter_map(service, world, pack, info, row.mapId)
        chars = service.read('CharInfo')
        team = service.read('DeckInfo')
        heal_if_needed(service, chars, [r.char_inven_index for r in team.deck_info if r.position >= 0])

        def postcheck(ended):
            after = service.read('PackInGameInfo', pack_id=pack.id)
            return dict(verified=not after.has_active_battle, checks={'story_battle_ended':True})

        outcome = run_field_battle(service, plan, postcheck, stop_between_rounds=False)
        if outcome['response']['battle_result'] != 1:
            raise ValueError(f'{DIFFICULTIES[level]}第 {row.id} 阶段战斗失败，进度已保留。')


def run(service, params):
    from assistant_service import Stopped

    pack_id = params['pack_id']
    pack, levels, info = _snapshot(service, pack_id)
    remaining = [level for level in DIFFICULTIES if level not in levels or not levels[level].is_level_complete]
    if not remaining:
        return dict(summary='所选卡带困难和超困难均已通关。')
    configured = service.tables.rows('QuestDifficultyTable')
    if any((pack_id, level) not in configured for level in remaining):
        raise ValueError('所选卡带的困难或超困难配置缺失。')
    rows = _chain(service.tables, pack_id)
    world = World(service.tables, pack_id)
    encounters = {row.id: _encounter(world, row) for row in rows.values()
                  if row.conditionType in BATTLE_CONDITIONS}
    validate_field_host()
    if not arena_idle(service.read('BattleVerifyState')):
        raise WorkflowPrecondition('存在进行中的战斗，请先处理当前战斗。')

    fights = cleared = 0
    for level in remaining:
        label = DIFFICULTIES[level]
        progress = levels.get(level)
        if progress is not None and progress.is_level_complete:
            continue
        if service.stopped():
            raise Stopped()
        if level == 2 and (1 not in levels or not levels[1].is_level_complete):
            raise ValueError('服务器尚未确认困难通关，超困难暂未解锁。')

        marker = progress.clear_quest if progress is not None else 0
        ident = rows[marker].nextQuestId if marker in rows else 0 if marker else 1
        quest = _quest(info, rows, pack_id, level)
        if not ident or (quest is not None and quest.id != ident):
            raise ValueError('服务器难度进度无法和当前剧情阶段对应。')
        if quest is None:
            service.progress(level-1, 2, f'开始{label} · 阶段 {ident}', 'running')
            receipt = service.mutation('QuestAccept', pack_id=pack_id, quest_id=ident,
                                       quest_level=level, quest_opt=0, is_retry=False, is_battle_skip=False)
            pack, levels, info = _snapshot(service, pack_id)
            quest = _quest(info, rows, pack_id, level)
            checked(receipt.quest_info.id == ident and receipt.quest_info.quest_level == level
                    and quest is not None and quest.id == ident, '卡带难度开始后查')
            service.verified('pack_story_accept', {}, ['selected_difficulty_started'])

        for _ in rows:
            if service.stopped():
                raise Stopped()
            row = rows[quest.id]
            if row.id in encounters:
                fights += 1
                _play(service, world, pack, info, row, level, encounters[row.id], fights)
            service.progress(level-1, 2, f'{label} · 交付阶段 {row.id}', 'running')
            receipt = service.mutation('QuestClear', pack_id=pack_id, quest_id=row.id, quest_opt=0, is_quick_play=True)
            pack, levels, info = _snapshot(service, pack_id)
            updated = levels.get(level)
            quest = _quest(info, rows, pack_id, level)
            checked(receipt.clear_quest_id == row.id and updated is not None and updated.clear_quest == row.id
                    and updated.is_level_complete == (not row.nextQuestId)
                    and (not row.nextQuestId or (quest is not None and quest.id == row.nextQuestId)),
                    '快速剧情阶段与难度进度后查')
            service.verified('pack_story_step', {}, ['selected_story_stage_confirmed'])
            cleared += 1
            if updated.is_level_complete:
                service.progress(level, 2, f'{label}已通关', 'completed')
                break
        else:
            raise ValueError(f'{label}阶段链没有到达通关标记。')
    return dict(summary=f'所选卡带困难和超困难均已通关。完成 {fights} 场战斗，交付 {cleared} 个阶段。',
                fights=fights, cleared=cleared)
