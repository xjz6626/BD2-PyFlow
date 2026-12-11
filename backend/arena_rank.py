"""Read-only arena rank presentation from the client's current design tables.

The installed client's rank selector is 0x06003D0B, its season-to-table
selector is 0x06003D11, and its next-rank selector is 0x06003D0A.  A rank
number in PvpBattleUserInfo is the leaderboard position, never a rank ID.
The season comes from ScheduleInfo(content_id=1), never the computer clock
or PvpBattleUserInfo.pvp_table_change_season.
"""
from collections.abc import Mapping
from contextlib import closing
from functools import lru_cache
import sqlite3

from google.protobuf import message_factory


def _field(value, name, default=None):
    return value.get(name, default) if isinstance(value, Mapping) else getattr(value, name, default)


def _message(value, name):
    """Do not mistake an absent protobuf child for a present empty message."""
    if isinstance(value, Mapping):
        result = value.get(name)
        return result if isinstance(result, Mapping) else None
    if value is None:
        return None
    has_field = getattr(value, 'HasField', None)
    if callable(has_field):
        try:
            if not has_field(name):
                return None
        except ValueError:
            return None
    result = getattr(value, name, None)
    return result if result is not None and not isinstance(result, (str, int, float, bool)) else None


def _integer(value):
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        try:
            return int(value)
        except ValueError:
            pass
    return None


def _unavailable(reason, missing_state=()):
    return dict(available=False, current=None, next=None, label='段位暂未确认',
                reason=reason, missing_state=list(missing_state), season=None,
                season_group_id=None)


@lru_cache(maxsize=4)
def _common_texts(tables):
    """Use only the common text database; pack-local text IDs collide."""
    databases = getattr(tables, 'databases', None)
    if databases is None:
        # Small, explicit table providers used by offline tests.
        return tables.rows('LocalTextTable', package='Proto.Design.common')
    paths = databases.get('NameTextTable', ())
    if len(paths) != 1:
        raise ValueError('Common text database is ambiguous')
    cls = message_factory.GetMessageClass(
        tables.pool.FindMessageTypeByName('Proto.Design.common.LocalTextTable'))
    with closing(sqlite3.connect(paths[0].as_uri() + '?mode=ro', uri=True)) as connection:
        return {int(key): cls.FromString(blob) for key, blob in
                connection.execute('SELECT id, ProtoBuf FROM LocalTextTable')}


def _rank_info(row, texts):
    text_id = int(_field(row, 'rankNameLocalTextId'))
    text = texts.get(text_id)
    name, language = None, None
    if text is not None:
        for field in ('text_cn', 'text_tw', 'text_en', 'text'):
            value = str(_field(text, field, '') or '').strip()
            if value:
                name, language = value, field
                break
    rank_id = int(_field(row, 'id'))
    ranking = int(_field(row, 'pvpRanking', 0))
    return dict(id=rank_id, name=name or f'未解析段位 #{rank_id}',
                name_resolved=name is not None, language=language,
                text_id=text_id, vp_threshold=int(_field(row, 'vp')),
                ranking_max=ranking if ranking > 0 else None,
                rank_group_id=int(_field(row, 'rankGroupId', 0)),
                icon_sprite_name=_field(row, 'iconSpriteName', ''))


def _select_rank(rows, vp, ranking):
    """Follow 0x06003D0B, including its shared gate for ranking tiers."""
    ranking_rows = [row for row in rows if int(_field(row, 'pvpRanking', 0)) > 0]
    if (ranking_rows and ranking > 0
            and ranking <= int(_field(ranking_rows[-1], 'pvpRanking'))
            and vp >= int(_field(ranking_rows[-1], 'vp'))):
        for row in ranking_rows[:-1]:
            if ranking <= int(_field(row, 'pvpRanking')):
                return row
        return ranking_rows[-1]
    for row in rows:
        if int(_field(row, 'pvpRanking', 0)) <= 0 and vp >= int(_field(row, 'vp')):
            return row
    return rows[-1]


def _progress_label(current, next_rank, ranking):
    if next_rank is None:
        return current['name'] + ' · 已达最高段位'
    points = next_rank['points_needed']
    label = (f"{current['name']} · 下一段 {next_rank['name']}："
             f"{next_rank['vp_threshold']} VP")
    if next_rank['ranking_max'] is None:
        return label + f'（还差 {points} 分）'
    label += f" + 排名前 {next_rank['ranking_max']}"
    point_detail = f'还差 {points} 分' if points else 'VP 已达标'
    if ranking <= 0:
        rank_detail = '排名待确认'
    elif next_rank['ranking_needed']:
        rank_detail = f"当前第 {ranking} 名，还需提升 {next_rank['ranking_needed']} 名"
    else:
        rank_detail = f'当前第 {ranking} 名，排名已达标'
    return label + f'（{point_detail}；{rank_detail}）'


def arena_rank_progress(tables, response, server_now=None):
    """Return JSON-safe rank/next-rank data from an observed responses map.

    ``response`` contains PvpBattleUserInfo and ScheduleInfo protobufs (or
    explicit dictionaries).  ``server_now`` is accepted for panel callers;
    it cannot replace the server's season observation.  At a season boundary
    the client refreshes ScheduleInfo instead of deriving a season locally.
    No game request, account mutation, or current-clock lookup happens here.
    """
    user = _field(response, 'PvpBattleUserInfo')
    base = _message(user, 'base_info')
    vp = _integer(_field(base, 'vp'))
    if base is None or vp is None:
        return _unavailable('缺少竞技场 VP 观测。', ['PvpBattleUserInfo.base_info.vp'])
    ranking = _integer(_field(base, 'rank'))
    # Missing/zero leaderboard positions cannot grant a ranking-based tier.
    ranking = ranking if ranking is not None and ranking > 0 else 0
    schedule = _field(response, 'ScheduleInfo')
    entries = [entry for entry in (_field(schedule, 'schedule_info', ()) or ())
               if _integer(_field(entry, 'content_id')) == 1]
    if len(entries) != 1:
        return _unavailable('缺少唯一的竞技场服务器赛季观测。', ['ScheduleInfo.content_id=1'])
    current_season = _message(entries[0], 'current_season')
    season = _integer(_field(current_season, 'season'))
    if current_season is None or season is None or season < 0:
        return _unavailable('竞技场当前赛季尚未确认。', ['ScheduleInfo.current_season.season'])
    try:
        # RawDataManager returns both tables in ascending ID order.
        seasons = sorted(tables.rows('PvpSeasonTable').values(), key=lambda row: int(_field(row, 'id')))
        if not seasons:
            return _unavailable('当前客户端缺少竞技场赛季表。', ['PvpSeasonTable'])
        group = 1
        for row in reversed(seasons):
            if season >= int(_field(row, 'season')):
                group = int(_field(row, 'id'))
                break
        rows = sorted((row for row in tables.rows('PvpRankTable').values()
                       if int(_field(row, 'groupId')) == group),
                      key=lambda row: int(_field(row, 'id')))
        if not rows:
            return _unavailable(f'当前客户端缺少竞技场段位表组 {group}。', ['PvpRankTable'])
        selected = _select_rank(rows, vp, ranking)
        current_index = next(index for index, row in enumerate(rows)
                             if int(_field(row, 'id')) == int(_field(selected, 'id')))
        texts = _common_texts(tables)
        current = _rank_info(selected, texts)
        next_rank = (_rank_info(rows[current_index - 1], texts)
                     if current_index > 0 and current['id'] != 1 else None)
    except (KeyError, ValueError, TypeError, AttributeError, sqlite3.Error) as exc:
        return _unavailable(f'竞技场段位表读取失败：{exc}', ['PvpRankTable/LocalTextTable'])
    if next_rank is not None:
        maximum = next_rank['ranking_max']
        next_rank.update(points_needed=max(0, next_rank['vp_threshold'] - vp),
                         ranking_needed=max(0, ranking - maximum) if maximum and ranking > 0 else None,
                         ranking_satisfied=(ranking <= maximum if ranking > 0 else None) if maximum else True)
    return dict(available=True, current=current, next=next_rank,
                label=_progress_label(current, next_rank, ranking),
                vp=vp, leaderboard_position=ranking if ranking > 0 else None,
                season=season, season_group_id=group,
                season_source='ScheduleInfo.schedule_info[content_id=1].current_season.season',
                reason='', missing_state=[])
