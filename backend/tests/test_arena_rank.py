"""Offline arena rank boundaries, real design groups, and missing observations."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest

from google.protobuf.json_format import MessageToDict

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from arena_rank import arena_rank_progress
from game_catalog import default_tables
import protos_pb2 as pb


class RankTables:
    def __init__(self):
        self.data = {'PvpSeasonTable': {}, 'PvpRankTable': {}, 'LocalTextTable': {}}
        # Intentionally gapped IDs ensure next rank means the previous row.
        for group, gate in ((1, 2100), (2, 2300), (3, 2300)):
            self.data['PvpSeasonTable'][group] = dict(id=group, season=group)
            for rank_id, vp, ranking, name in (
                    (1, gate, 1, '卫冕者'), (3, gate, 100, '大师'),
                    (7, gate, 0, '钻石I'), (11, gate - 100, 0, '钻石II'),
                    (29, 1000, 0, '青铜')):
                text_id = group * 100 + rank_id
                self.data['PvpRankTable'][group, rank_id] = dict(
                    id=rank_id, groupId=group, vp=vp, pvpRanking=ranking,
                    rankNameLocalTextId=text_id, rankGroupId=rank_id)
                self.data['LocalTextTable'][text_id] = dict(text_cn=name)

    def rows(self, name, *, package=None):
        if name == 'LocalTextTable' and package != 'Proto.Design.common':
            raise AssertionError('Only common localization is authoritative')
        return self.data[name]


def observed(vp=2050, ranking=0, season=1):
    return {'PvpBattleUserInfo': {'base_info': {'vp': vp, 'rank': ranking}},
            'ScheduleInfo': {'schedule_info': [
                {'content_id': 2, 'current_season': {'season': 999}},
                {'content_id': 1, 'current_season': {'season': season}}]}}


class ArenaRankTests(unittest.TestCase):
    def setUp(self):
        self.tables = RankTables()

    def rank(self, vp=2050, ranking=0, season=1, **kwargs):
        return arena_rank_progress(self.tables, observed(vp, ranking, season), **kwargs)

    def test_vp_tier_name_and_points_to_next_tier(self):
        result = self.rank()
        self.assertTrue(result['available'])
        self.assertEqual(result['current']['name'], '钻石II')
        self.assertEqual(result['next']['name'], '钻石I')
        self.assertEqual(result['next']['vp_threshold'], 2100)
        self.assertEqual(result['next']['points_needed'], 50)
        self.assertIn('2100 VP（还差 50 分）', result['label'])

    def test_next_rank_uses_adjacent_row_not_id_minus_one(self):
        result = self.rank(1000)
        self.assertEqual(result['current']['id'], 29)
        self.assertEqual(result['next']['id'], 11)

    def test_vp_threshold_is_inclusive(self):
        below, exact = self.rank(2099), self.rank(2100)
        self.assertEqual(below['current']['id'], 11)
        self.assertEqual(below['next']['points_needed'], 1)
        self.assertEqual(exact['current']['id'], 7)

    def test_high_vp_alone_cannot_grant_a_ranking_tier(self):
        for ranking in (0, -1, 101, 100000):
            with self.subTest(ranking=ranking):
                self.assertEqual(self.rank(9000, ranking)['current']['id'], 7)

    def test_ranking_alone_cannot_bypass_the_vp_gate(self):
        result = self.rank(2099, 1)
        self.assertEqual(result['current']['id'], 11)
        self.assertEqual(result['next']['points_needed'], 1)

    def test_ranking_boundary_is_inclusive(self):
        self.assertEqual(self.rank(2100, 100)['current']['id'], 3)
        self.assertEqual(self.rank(2100, 101)['current']['id'], 7)

    def test_rank_gate_matches_clients_shared_gate_not_each_rows_vp(self):
        # 0x06003D0B gates using the LAST ranking row, then selects by rank.
        self.tables.data['PvpRankTable'][1, 1]['vp'] = 9999
        self.assertEqual(self.rank(2100, 1)['current']['id'], 1)

    def test_rank_requirement_remains_when_vp_is_already_met(self):
        result = self.rank(2150, 150)
        self.assertEqual(result['next']['points_needed'], 0)
        self.assertEqual(result['next']['ranking_max'], 100)
        self.assertEqual(result['next']['ranking_needed'], 50)
        self.assertFalse(result['next']['ranking_satisfied'])
        self.assertIn('2100 VP + 排名前 100', result['label'])
        self.assertIn('VP 已达标', result['label'])
        self.assertIn('还需提升 50 名', result['label'])

    def test_unknown_ranking_does_not_invent_a_position(self):
        result = self.rank(2100)
        self.assertIsNone(result['leaderboard_position'])
        self.assertIsNone(result['next']['ranking_needed'])
        self.assertIsNone(result['next']['ranking_satisfied'])
        self.assertIn('排名待确认', result['label'])

    def test_champion_has_no_next_tier(self):
        result = self.rank(2100, 1)
        self.assertEqual(result['current']['name'], '卫冕者')
        self.assertIsNone(result['next'])
        self.assertIn('已达最高段位', result['label'])

    def test_season_selects_correct_design_group(self):
        for season, group, rank_id in ((0, 1, 7), (1, 1, 7), (2, 2, 11),
                                      (3, 3, 11), (9000, 3, 11)):
            with self.subTest(season=season):
                result = self.rank(2250, season=season)
                self.assertTrue(result['available'])
                self.assertEqual(result['season_group_id'], group)
                self.assertEqual(result['current']['id'], rank_id)

    def test_table_change_season_is_not_the_current_season(self):
        responses = observed(2250, season=1)
        responses['PvpBattleUserInfo']['pvp_table_change_season'] = 9999
        result = arena_rank_progress(self.tables, responses)
        self.assertEqual(result['season'], 1)
        self.assertEqual(result['season_group_id'], 1)

    def test_server_clock_cannot_replace_the_current_season_observation(self):
        for now in (None, 0, 1999999999, {'server_time': '1999999999'}):
            with self.subTest(now=now):
                result = self.rank(2250, season=1, server_now=now)
                self.assertEqual(result['season_group_id'], 1)
        responses = observed()
        del responses['ScheduleInfo']
        result = arena_rank_progress(self.tables, responses, 1999999999)
        self.assertFalse(result['available'])
        self.assertIsNone(result['current'])

    def test_missing_current_season_is_not_explicit_zero_season(self):
        for value in (None, {}, 0, {'season': -1}, {'season': True}):
            with self.subTest(value=value):
                responses = observed()
                responses['ScheduleInfo']['schedule_info'][1]['current_season'] = value
                result = arena_rank_progress(self.tables, responses)
                self.assertFalse(result['available'])
        self.assertTrue(self.rank(season=0)['available'])

    def test_ambiguous_or_wrong_content_schedule_is_not_used(self):
        for entries in ([], [{'content_id': 2, 'current_season': {'season': 1}}],
                        [observed()['ScheduleInfo']['schedule_info'][1]] * 2):
            with self.subTest(entries=entries):
                responses = observed()
                responses['ScheduleInfo']['schedule_info'] = entries
                self.assertFalse(arena_rank_progress(self.tables, responses)['available'])

    def test_missing_vp_does_not_invent_zero_vp(self):
        for user in (None, {}, {'base_info': {}}, {'base_info': {'vp': None}},
                     {'base_info': {'vp': False}}):
            with self.subTest(user=user):
                responses = observed()
                responses['PvpBattleUserInfo'] = user
                result = arena_rank_progress(self.tables, responses)
                self.assertFalse(result['available'])
                self.assertIsNone(result['current'])
        self.assertTrue(self.rank(0)['available'])

    def test_absent_protobuf_submessages_are_missing_observations(self):
        responses = observed()
        responses['PvpBattleUserInfo'] = pb.PvpBattleUserInfoResponse()
        self.assertFalse(arena_rank_progress(self.tables, responses)['available'])
        responses = observed()
        responses['ScheduleInfo'] = pb.ScheduleInfoResponse(
            schedule_info=[pb.ScheduleDBInfo(content_id=1)])
        self.assertFalse(arena_rank_progress(self.tables, responses)['available'])

    def test_present_zero_valued_protobuf_messages_are_valid_observations(self):
        responses = {
            'PvpBattleUserInfo': pb.PvpBattleUserInfoResponse(
                base_info=pb.PvpBattleUserBaseInfo(vp=0, rank=0)),
            'ScheduleInfo': pb.ScheduleInfoResponse(schedule_info=[
                pb.ScheduleDBInfo(content_id=1, current_season=pb.SeasonInfo(season=0))])}
        result = arena_rank_progress(self.tables, responses)
        self.assertTrue(result['available'])
        self.assertEqual((result['vp'], result['season'], result['season_group_id']), (0, 0, 1))

    def test_protobuf_and_explicit_json_export_agree(self):
        responses = {
            'PvpBattleUserInfo': pb.PvpBattleUserInfoResponse(
                base_info=pb.PvpBattleUserBaseInfo(vp=2350, rank=150)),
            'ScheduleInfo': pb.ScheduleInfoResponse(schedule_info=[
                pb.ScheduleDBInfo(content_id=1, current_season=pb.SeasonInfo(season=3))])}
        exported = {key: MessageToDict(value, preserving_proto_field_name=True,
                                      always_print_fields_with_no_presence=True)
                    for key, value in responses.items()}
        self.assertEqual(arena_rank_progress(self.tables, responses),
                         arena_rank_progress(self.tables, exported))

    def test_common_localization_language_fallback_and_unresolved_name(self):
        texts = self.tables.data['LocalTextTable']
        texts[111] = dict(text_cn='', text_tw='鑽石II', text_en='Dia II')
        self.assertEqual(self.rank()['current']['name'], '鑽石II')
        texts[111] = dict(text_en='Dia II')
        self.assertEqual(self.rank()['current']['name'], 'Dia II')
        texts.pop(111)
        result = self.rank()
        self.assertTrue(result['available'])
        self.assertFalse(result['current']['name_resolved'])
        self.assertEqual(result['current']['name'], '未解析段位 #11')

    def test_missing_design_groups_fail_explicitly(self):
        for table in ('PvpSeasonTable', 'PvpRankTable'):
            with self.subTest(table=table):
                tables = RankTables()
                tables.data[table].clear()
                result = arena_rank_progress(tables, observed())
                self.assertFalse(result['available'])

    def test_input_observations_and_designs_remain_unchanged(self):
        responses = observed()
        before_responses, before_designs = deepcopy(responses), deepcopy(self.tables.data)
        arena_rank_progress(self.tables, responses)
        self.assertEqual(before_responses, responses)
        self.assertEqual(before_designs, self.tables.data)


class InstalledArenaRankTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            cls.tables = default_tables()
        except FileNotFoundError as exc:
            raise unittest.SkipTest('Installed design data unavailable') from exc

    def test_all_real_groups_vp_boundaries_and_next_thresholds(self):
        checked = 0
        for group in (1, 2, 3):
            rows = sorted((row for row in self.tables.rows('PvpRankTable').values()
                           if row.groupId == group), key=lambda row: row.id)
            ordinary = [row for row in rows if row.pvpRanking == 0]
            for index, row in enumerate(ordinary):
                for vp in (row.vp - 1, row.vp, row.vp + 1):
                    with self.subTest(group=group, tier=row.id, vp=vp):
                        result = arena_rank_progress(self.tables, observed(vp, 0, group))
                        expected = next((candidate for candidate in ordinary if vp >= candidate.vp), ordinary[-1])
                        self.assertTrue(result['available'])
                        self.assertEqual(result['current']['id'], expected.id)
                        self.assertTrue(result['current']['name_resolved'])
                        self.assertEqual(result['next']['points_needed'],
                                         max(0, result['next']['vp_threshold'] - vp))
                        checked += 1
        self.assertEqual(checked, 135)

    def test_all_real_ranking_boundaries_require_vp_and_position(self):
        for group in (1, 2, 3):
            rows = sorted((row for row in self.tables.rows('PvpRankTable').values()
                           if row.groupId == group), key=lambda row: row.id)
            ranked = [row for row in rows if row.pvpRanking > 0]
            gate = ranked[-1].vp
            for row in ranked:
                for ranking in (row.pvpRanking, row.pvpRanking + 1):
                    with self.subTest(group=group, tier=row.id, ranking=ranking):
                        low = arena_rank_progress(self.tables, observed(gate - 1, ranking, group))
                        self.assertIsNone(low['current']['ranking_max'])
                        enough = arena_rank_progress(self.tables, observed(gate, ranking, group))
                        expected = next((tier for tier in ranked if ranking <= tier.pvpRanking),
                                        next(tier for tier in rows if tier.pvpRanking == 0))
                        self.assertEqual(enough['current']['id'], expected.id)
                        if enough['next'] and enough['next']['ranking_max']:
                            self.assertIn('排名前', enough['label'])

    def test_current_actual_design_name_examples(self):
        cases = [(1000, 0, '青铜', 1050), (1817, 0, '白金I', 1900),
                 (1950, 0, '红宝石II', 2000), (2300, 5001, '钻石I', 2300),
                 (2300, 5000, '蓝宝石III', 2300), (2400, 1, '卫冕者', None)]
        for vp, ranking, name, threshold in cases:
            with self.subTest(vp=vp, ranking=ranking):
                result = arena_rank_progress(self.tables, observed(vp, ranking, 3))
                self.assertEqual(result['current']['name'], name)
                self.assertEqual(result['next']['vp_threshold'] if result['next'] else None, threshold)


if __name__ == '__main__':
    unittest.main()
