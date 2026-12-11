"""Exercise fish capture actions through the same public workflow entry points."""
from pathlib import Path
import json
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from assistant_service import AssistantService, AssistantCondition, QUERY_ROUTES, normalize, feature_registry
from assistant_event_recovery import reconcile_received
from assistant_pack_story import _difficulty_progress, _stage
from assistant_smelting import _checked_single_receipt
from captured_api import FISH_MANIFEST, CapturedAPI
from game_catalog import NameCatalog
from game_workflows import WorkflowFailure
from webui import READ_ONLY
import protos_pb2 as pb


class FishCaptureWorkflows(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalog = NameCatalog()

    def service(self, routes, wallets=()):
        api = Mock()
        api.client = SimpleNamespace(managed_refresh_wallet=Mock(side_effect=wallets))
        responses = {name: iter(value if isinstance(value, list) else [value]) for name, value in routes.items()}
        api.call.side_effect = lambda name, **_: next(responses[name])
        return AssistantService(api, self.catalog), api.call

    def test_every_new_route_is_typed_and_has_one_feature(self):
        pages = [name for page in feature_registry() for name in page['routes']]
        for route in FISH_MANIFEST['routes']:
            with self.subTest(route=route['name']):
                self.assertEqual(pages.count(route['name']), 1)
                self.assertEqual(CapturedAPI(None).parse_response(route['name'], b'').DESCRIPTOR.name, route['response'])
                self.assertEqual(route['name'] in READ_ONLY, route['name'] in (
                    'FishingShopBuyInfo', 'LifeInfo', 'LifeShopBuyInfo', 'SpineInteractionRewardInfo', 'MiniGameBoardInfo'))

    def test_rod_equipped_requires_current_ownership(self):
        info = pb.FishingInfoResponse(fish_info=dict(level=15, use_rod_inven_index=7), map_id=[1, 2])
        items = pb.FishingItemInfoResponse(rod_info=[dict(inven_index=7, id=1), dict(inven_index=8, id=2)])
        equipped = pb.FishingInfoResponse(fish_info=dict(level=15, use_rod_inven_index=8))
        svc, call = self.service({'FishingInfo': [info, equipped], 'FishingItemInfo': items,
                                 'FishingRodSet': pb.FishingRodSetResponse(equipped_rod_inven_index=8)})
        result = svc.run('fishing_rod_set', normalize('fishing_rod_set', {'rod': '8'}))
        self.assertEqual(result['rod'], '8')
        call.assert_any_call('FishingRodSet', rod_inven_index=8)
        svc, call = self.service({'FishingInfo': info, 'FishingItemInfo': items})
        with self.assertRaises(AssistantCondition):
            svc.run('fishing_rod_set', {'rod': 99})
        self.assertFalse(svc.mutation_started)

    def test_sell_keeps_locked_and_unselected_fish(self):
        info = pb.FishingInfoResponse(fish_info=dict(level=15))
        locked = dict(inven_index=20, id=1, is_lock=True)
        items = pb.FishingItemInfoResponse(fish_info=[dict(inven_index=10, id=2), locked])
        after = pb.FishingItemInfoResponse(fish_info=[locked])
        receipt = pb.FishingShopSellResponse(reward_info=dict(item_info=[dict(type=54, item_count=30)]))
        svc, call = self.service({'FishingInfo': info, 'FishingItemInfo': [items, after], 'FishingShopSell': receipt},
                                 [pb.UserDBInfo(fishing_coin=100), pb.UserDBInfo(fishing_coin=130)])
        self.assertEqual(svc.run('fishing_sell', normalize('fishing_sell', {'ids': ['10']}))['fishing_coin'], 30)
        call.assert_any_call('FishingShopSell', sell_item_info=[dict(inven_index=10, group_id=1, id=2, sell_count=1)])
        svc, _ = self.service({'FishingInfo': info, 'FishingItemInfo': items})
        with self.assertRaises(AssistantCondition):
            svc.run('fishing_sell', {'ids': [20]})
        self.assertFalse(svc.mutation_started)

    def test_buy_rechecks_price_and_independently_verifies_bait_delta(self):
        info = pb.FishingInfoResponse(fish_info=dict(level=15))
        before = pb.FishingItemInfoResponse(item_info=[dict(id=1, count=10)])
        after = pb.FishingItemInfoResponse(item_info=[dict(id=1, count=12)])
        routes = {'FishingInfo': info, 'FishingItemInfo': [before, after], 'FishingShopBuyInfo': pb.FishingShopBuyInfoResponse(),
                  'ServerNowTime': pb.ServerNowTimeResponse(server_time=1000), 'FishingShopBuy': pb.FishingShopBuyResponse()}
        svc, call = self.service(routes, [pb.UserDBInfo(fishing_coin=1000), pb.UserDBInfo(fishing_coin=400)])
        params = dict(group=1, id=15, count=2, price=300)
        self.assertEqual(svc.run('fishing_buy', params)['spent'], 600)
        call.assert_any_call('FishingShopBuy', group_id=1, id=15, buy_count=2,
                             use_item_info=[pb.ItemDBInfo(type=54, item_count=600)])
        svc, _ = self.service(routes)
        with self.assertRaises(AssistantCondition):
            svc.run('fishing_buy', dict(params, price=299))
        self.assertFalse(svc.mutation_started)

    def test_life_world_only_from_unassigned_state(self):
        world = next(iter(self.catalog.tables.rows('LifeWorldTable').values()))
        chunks = list(world.defaultChunkId)
        svc, _ = self.service({'LifeInfo': pb.LifeInfoResponse(),
                              'LifeWorldChoice': pb.LifeWorldChoiceResponse(chunk_id=chunks),
                              'LifeUserInfo': pb.LifeUserInfoResponse(life_user_info=dict(life_world_id=world.id, chunk_id=chunks))})
        self.assertEqual(svc.run('life_world_choose', {'world_id': world.id})['world'], world.id)
        svc, _ = self.service({'LifeInfo': pb.LifeInfoResponse(life_user_info=dict(life_world_id=world.id))})
        with self.assertRaises(AssistantCondition):
            svc.run('life_world_choose', {'world_id': world.id})

    def test_pack_stage_requires_real_progress_map_and_preview(self):
        pack = pb.PackDBInfo(id=2007)
        info = pb.PackInGameInfoResponse(quest_info=[dict(id=6, value=1)], position='{"MapId":20072}')
        after = pb.PackInGameInfoResponse(quest_info=[dict(id=7)], clear_quest_ids=[6])
        routes = {'PackInfo': pb.PackInfoResponse(pack_info=[pack]), 'PackInGameInfo': [info, after],
                  'QuestClear': pb.QuestClearResponse(clear_quest_id=6, quest_info=dict(id=7))}
        svc, call = self.service(routes)
        params = dict(pack_id=2007, quest_id=6, expected=_stage(svc, pack, info)['expected'])
        self.assertEqual(svc.run('pack_story_clear', params)['next_stage'], 7)
        call.assert_any_call('QuestClear', pack_id=2007, quest_id=6, quest_opt=0, is_quick_play=False)
        for changed in (dict(quest_info=[dict(id=6, value=0)], position='{"MapId":20072}'),
                        dict(quest_info=[dict(id=6, value=1)], position='{"MapId":20071}'),
                        dict(quest_info=[dict(id=6, value=1)], position='{"MapId":20072}', has_active_battle=True)):
            svc, _ = self.service(dict(routes, PackInGameInfo=pb.PackInGameInfoResponse(**changed)))
            with self.assertRaises(AssistantCondition):
                svc.run('pack_story_clear', params)
            self.assertFalse(svc.mutation_started)

    def test_adventure_shows_main_and_event_packs_with_scheduled_chapters(self):
        event_schedule = pb.EventScheduleDBInfo(id=31, event_type=pb.EVENT_STORY, event_id=1,
                                               event_sub_id=1, start_date=1, end_date=2000, is_active=True)
        routes = {name: getattr(pb, name+'Response')() for name in QUERY_ROUTES['adventure']}
        routes.update(PackInfo=pb.PackInfoResponse(pack_info=[dict(id=i) for i in (1, 21, 1001, 2007)]),
                      PackInGameInfo=pb.PackInGameInfoResponse(quest_info=[dict(id=6, value=1)],
                                                            position='{"MapId":20072}'),
                      ServerNowTime=pb.ServerNowTimeResponse(server_time=1000),
                      EventScheduleInfo=pb.EventScheduleInfoResponse(event_schedule_info=[event_schedule]),
                      PackEventStoryInfo=pb.PackEventStoryInfoResponse())
        svc, call = self.service(routes)
        panel = svc.run('panel', {'feature':'adventure', 'pack_id':2007})
        self.assertEqual({p['id']:p['kind'] for p in panel['pack_story']['packs']},
                         {1:'main', 21:'main', 1001:'character', 2007:'event'})
        self.assertTrue(panel['pack_story']['selected']['stage']['ready'])
        self.assertTrue(panel['event_pack_story']['stories'][0]['available'])
        call.assert_any_call('PackEventStoryInfo', event_uid=[31])
        self.assertFalse(svc.mutation_started)

    def test_main_story_advances_to_the_next_stage_after_verification(self):
        for pack_id in (1, 21):
            with self.subTest(pack_id=pack_id):
                row = next(r for r in self.catalog.tables.rows('QuestTable'+str(pack_id)).values()
                           if r.type == 0 and r.packId == pack_id and r.conditionType == 3 and r.nextQuestId)
                pack = pb.PackDBInfo(id=pack_id)
                info = pb.PackInGameInfoResponse(quest_info=[dict(id=row.id, value=row.conditionCount)],
                                               position=json.dumps(dict(MapId=row.mapId)))
                after = pb.PackInGameInfoResponse(quest_info=[dict(id=row.nextQuestId)], clear_quest_ids=[row.id])
                receipt = pb.QuestClearResponse(quest_info=dict(id=row.nextQuestId), clear_quest_id=row.id)
                svc, call = self.service({'PackInfo':pb.PackInfoResponse(pack_info=[pack]),
                                          'PackInGameInfo':[info, after], 'QuestClear':receipt})
                params = dict(pack_id=pack_id, quest_id=row.id, expected=_stage(svc, pack, info)['expected'])
                self.assertEqual(svc.run('pack_story_clear', params)['next_stage'], row.nextQuestId)
                self.assertEqual([c.args[0] for c in call.call_args_list].count('QuestClear'), 1)
                self.assertFalse(svc.pending)

    def test_story_difficulties_use_the_selected_pack_and_quest_option(self):
        pack = pb.PackDBInfo(id=2007, is_pack_complete=True, quest_level=1)
        packs = pb.PackInfoResponse(quest_level_info=[
            dict(pack_id=2007, quest_level=1, clear_quest=6),
            dict(pack_id=2007, quest_level=2, quest_opt=1, is_level_complete=True),
            dict(pack_id=1, quest_level=2, is_level_complete=True),
        ])
        levels = _difficulty_progress(packs, pack)
        self.assertEqual([level['label'] for level in levels], ['普通', '困难', '超困难'])
        self.assertEqual([level['complete'] for level in levels], [True, False, False])
        self.assertEqual([level['current'] for level in levels], [False, True, False])

    def test_quick_story_runs_original_chain_and_unlocks_the_next_difficulty(self):
        from assistant_pack_quick import _chain

        pack = 2007
        rows = _chain(self.catalog.tables, pack)
        for fail_final_check in (False, True):
            with self.subTest(fail_final_check=fail_final_check):
                state = dict(level=0, quest=0, markers={})
                send, fights = [], []

                def call(name, **params):
                    if name == 'PackInfo':
                        return pb.PackInfoResponse(pack_info=[dict(id=pack, is_pack_complete=True,
                                                                  quest_level=state['level'])],
                                                   quest_level_info=list(state['markers'].values()))
                    if name == 'PackInGameInfo':
                        return pb.PackInGameInfoResponse(quest_info=[dict(id=state['quest'], quest_level=state['level'])]
                                                        if state['quest'] else [])
                    if name == 'BattleVerifyState':
                        return pb.BattleVerifyStateResponse(state=3)
                    send.append((name, params))
                    if name == 'QuestAccept':
                        level = params['quest_level']
                        if level == 2:
                            self.assertTrue(state['markers'][1]['is_level_complete'])
                        self.assertEqual(params, dict(pack_id=pack, quest_id=1, quest_level=level,
                                                       quest_opt=0, is_retry=False, is_battle_skip=False))
                        state.update(level=level, quest=1)
                        return pb.QuestAcceptResponse(quest_info=dict(id=1, quest_level=level))
                    if name == 'QuestClear':
                        ident, level = state['quest'], state['level']
                        self.assertEqual(params, dict(pack_id=pack, quest_id=ident, quest_opt=0, is_quick_play=True))
                        state['quest'] = rows[ident].nextQuestId
                        state['markers'][level] = dict(pack_id=pack, quest_level=level, clear_quest=ident,
                                                      is_level_complete=not state['quest'] and not fail_final_check)
                        return pb.QuestClearResponse(clear_quest_id=ident)
                    self.fail(name)

                def play(service, world, pack_info, info, row, level, encounter, index):
                    plan, deck = encounter
                    self.assertEqual(plan.enter_parameters(), dict(battle_mode=pb.QUEST, battle_deck=deck.id,
                                     group_id=0, monster_id=row.magicValue[0], is_quest_quick_battle=True))
                    fights.append((level, row.id))

                svc, api_call = self.service({})
                api_call.side_effect = call
                with patch('assistant_pack_quick.validate_field_host'), patch('assistant_pack_quick._play', side_effect=play):
                    if fail_final_check:
                        with self.assertRaises(WorkflowFailure):
                            svc.run('pack_story_quick', {'pack_id':pack})
                        self.assertTrue(svc.pending)
                    else:
                        result = svc.run('pack_story_quick', {'pack_id':pack})
                        self.assertEqual(result['fights'], 16)
                        self.assertEqual(result['cleared'], 46)
                        self.assertFalse(svc.pending)
                self.assertEqual([p['quest_level'] for name, p in send if name == 'QuestAccept'],
                                 [1] if fail_final_check else [1, 2])
                self.assertEqual(len(fights), 8 if fail_final_check else 16)

    def test_inventory_open_and_costume_ticket_bound_to_stack_and_choice(self):
        i = 9007199254740993
        opened = pb.UseRandomBoxResponse(reward_info_bundle=dict(item_info=[dict(type=8, item_id=127, item_count=1)]))
        items = pb.ItemInfoResponse(item_info=[dict(item_unique_id=i, type=9, item_id=800118, item_count=2)])
        after = pb.ItemInfoResponse(item_info=[dict(item_unique_id=i, type=9, item_id=800118, item_count=1),
                                              dict(item_unique_id=20, type=8, item_id=127, item_count=1)])
        svc, call = self.service({'ServerNowTime': pb.ServerNowTimeResponse(server_time=100), 'ItemInfo': [items, after],
                                  'UseRandomBox': opened})
        params = normalize('inventory_use', dict(index=str(i), count=1, choice=0, type=9, id=800118))
        self.assertEqual(svc.run('inventory_use', params)['used'], 1)
        call.assert_any_call('UseRandomBox', inven_index=i, use_count=1)
        ticket = pb.ItemInfoResponse(item_info=[dict(item_unique_id=i, type=8, item_id=1504, item_count=1)])
        svc, _ = self.service({'ServerNowTime': pb.ServerNowTimeResponse(server_time=100), 'ItemInfo': ticket})
        with self.assertRaises(AssistantCondition):
            svc.run('inventory_use', dict(params, type=8, id=1504, choice=999999))
        self.assertFalse(svc.mutation_started)

    def test_board_payment_and_receipt_are_exact(self):
        board = next(r for r in self.catalog.tables.rows('MiniGameBoardTable').values() if r.itemType == 8)
        uid, now = 9001, 1000
        events = pb.EventScheduleInfoResponse(event_schedule_info=[dict(id=uid, event_id=board.id,
                    event_type=pb.EVENT_MINI_GAME_BOARD, is_active=True, start_date=1, end_date=now+1)])
        state = pb.MiniGameBoardDBInfo(event_schedule_id=uid, scaffold_group_id=board.scaffoldGroupId, scaffold_id=2)
        items = pb.ItemInfoResponse(item_info=[dict(item_unique_id=900, type=8, item_id=board.itemId, item_count=board.itemCount)])
        svc, call = self.service({'EventScheduleInfo': events, 'ServerNowTime': pb.ServerNowTimeResponse(server_time=now),
            'MiniGameBoardInfo': [pb.MiniGameBoardInfoResponse(), pb.MiniGameBoardInfoResponse(mini_game_board_info=[state])],
            'ItemInfo': [items, pb.ItemInfoResponse()],
            'MiniGameBoardPlay': pb.MiniGameBoardPlayResponse(mini_game_board_info=state, mini_game_controller_info=[dict(id=1, value=1)])})
        params = dict(uid=uid, cost=board.itemCount, cost_type=8, cost_id=board.itemId)
        self.assertEqual(svc.run('event_board_play', params)['position'], 2)
        call.assert_any_call('MiniGameBoardPlay', event_schedule_id=uid, consume_item=list(items.item_info))

    def test_single_smelting_uses_explicit_cost_and_preserves_failure_result(self):
        request = pb.EquipSmeltingRequest(inven_index=100, item_info=[dict(type=4, item_count=80)])
        response = pb.EquipSmeltingResponse(equip_info=dict(inven_index=100), result_type=pb.UPGRADE_FAIL,
                                           result_grade=[1, 1, 1])
        converted = _checked_single_receipt(response, request)
        self.assertEqual((converted.try_count, converted.success_count, converted.result_type), (1, 0, pb.UPGRADE_FAIL))
        self.assertEqual(list(converted.consume_item_info), list(request.item_info))
        response.result_type = pb.UPGRADE_STOP_NOT_ENOUGH
        with self.assertRaises(WorkflowFailure):
            _checked_single_receipt(response, request)

    def test_recovery_binds_original_rod_and_only_reads_current_state(self):
        before = pb.FishingInfoResponse(fish_info=dict(level=12, use_rod_inven_index=11))
        inventory = pb.FishingItemInfoResponse(rod_info=[dict(id=1, inven_index=11), dict(id=2, inven_index=12)])
        after = pb.FishingInfoResponse(fish_info=dict(level=12, use_rod_inven_index=12))
        receipt = pb.FishingRodSetResponse(equipped_rod_inven_index=12)
        with TemporaryDirectory() as directory:
            root, rows = Path(directory), []
            for prefix, route, req, resp in (
                ('001','FishingInfo',pb.FishingInfoRequest(seq=1),before),
                ('002','FishingItemInfo',pb.FishingItemInfoRequest(seq=2),inventory),
                ('003','FishingRodSet',pb.FishingRodSetRequest(seq=3,rod_inven_index=12),receipt),
            ):
                rows.append(dict(path='/'+route, prefix=prefix, status='returned', decoded=True,
                                 transport=dict(http_status=200,error_type=0)))
                (root/(prefix+'.request.private.pb')).write_bytes(req.SerializeToString())
                (root/(prefix+'.response.private.pb')).write_bytes(resp.SerializeToString())
            (root/'ledger.private.json').write_text(json.dumps(rows),encoding='utf8')
            api = Mock()
            api.call.return_value = after
            case = dict(name='fishing_rod_set',evidence=directory,parameters={'rod':12})
            result = reconcile_received(api,case,self.catalog,READ_ONLY)
            self.assertTrue(result['resolved'])
            self.assertEqual(result['mutation_requests_sent'],0)
            api.call.assert_called_once_with('FishingInfo',request=pb.FishingInfoRequest())


if __name__ == '__main__':
    unittest.main()
