import base64
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from captured_api import CapturedAPI, ROUTES, PreparedCall, ProtocolMismatch
from api_client import APIClient
from game_workflows import (MailFlow, BattleFlow, PvpFlow, EquipmentFlow, RewardFlow,
                            GrowthFlow, DatingFlow, RouletteFlow, material_selection, WorkflowFailure)
from account_inventory_module import InventorySnapshot
from login_module import encrypt_data, FIXED_KEY


class FakeClient:
    def __init__(self, responses):
        self.responses = iter(responses)
        self.calls = []
        self.last_result = {}

    def send_request(self, path, request, response_type, **kwargs):
        self.calls.append((path, request, kwargs))
        return next(self.responses)


class CapturedAPITests(unittest.TestCase):
    def test_nested_client_aliases_and_managed_sequence(self):
        api = CapturedAPI(Mock())
        call = api.build('GachaBuy', id=40, buy_type=1,
                         use_gacha_ticket_info=[{'inven_index': '123', 'id': 1106, 'type': 8, 'count': 1}])
        self.assertEqual(call.request.use_gacha_ticket_info[0].item_unique_id, 123)
        self.assertEqual(call.request.use_gacha_ticket_info[0].item_count, 1)
        with self.assertRaises(ValueError):
            api.build('GachaBuy', id=40, seq=999)
        with self.assertRaises(ValueError):
            api.build('MailInfo', misspelled_field=1)

    def test_invalid_or_wrongly_typed_mutation_does_not_send(self):
        client = Mock()
        api = CapturedAPI(client)
        for name, fields in [('MailOpen', {'inven_index': []}), ('EquipBreak', {'inven_index': [1, 1]}),
                             ('MiniGameRouletteInfo', {'event_schedule_id': []}),
                             ('HuntDispatch', {'count': 1}), ('GachaBuy', {'id': 1, 'buy_type': 0,
                               'use_gacha_ticket_info': [{'id': 1000, 'count': 1}]})]:
            with self.assertRaises(ValueError):
                api.call(name, **fields)
        with self.assertRaises(TypeError):
            api.execute(PreparedCall('MailInfo', pb.GachaInfoRequest()))
        client.send_request.assert_not_called()

    def test_unknown_response_fields_are_not_silently_accepted(self):
        with self.assertRaises(ProtocolMismatch):
            CapturedAPI(Mock()).parse_response('EquipBreak', b'\x78\x01')

    def test_public_wire_is_base64_without_aes(self):
        with tempfile.TemporaryDirectory() as directory:
            client = APIClient(None, None, allow_anonymous=True, sequence_store=Path(directory) / 'seq.db')
            api = CapturedAPI(client)
            response_type = pb.ServerNowTimeResponse
            payload = response_type().SerializeToString()
            response = Mock(status_code=200, headers={})
            response.json.return_value = {'errorType': 0, 'data': base64.b64encode(payload).decode()}
            with patch('api_client.requests.put', return_value=response) as put:
                self.assertIsInstance(api.session.server_now_time(), response_type)
            request = pb.ServerNowTimeRequest.FromString(base64.b64decode(put.call_args.kwargs['data']))
            self.assertGreater(request.seq, 0)
            with self.assertRaises(ValueError):
                api.mail.mail_info(select_count=1)

    def test_fixed_login_updates_session_for_following_requests(self):
        with tempfile.TemporaryDirectory() as directory:
            api = CapturedAPI.anonymous(sequence_store=Path(directory) / 'seq.db')
            body = pb.LoginUserResponse()
            body.user_info.user_key = 'D' * 32
            body.user_info.owner_index = 123
            response = Mock(status_code=200, headers={'Set-Cookie': 'new-test-cookie'})
            response.json.return_value = {'errorType': 0, 'data': encrypt_data(body.SerializeToString(), FIXED_KEY)}
            with patch('api_client.requests.put', return_value=response):
                api.session.login_user(access_token='test-token', version='2.38.11')
            self.assertEqual(api.client.user_key, 'D' * 32)
            self.assertEqual(api.client.session_cookie, 'new-test-cookie')

    def test_batch_rejects_paths_not_observed_in_batch(self):
        client = Mock()
        api = CapturedAPI(client)
        with self.assertRaises(ValueError):
            api.batch([api.build('MailOpen', inven_index=[1])])
        client.send_batch_request.assert_not_called()


class WorkflowTests(unittest.TestCase):
    @staticmethod
    def mail(index, **fields):
        return pb.MailDBInfo(inven_index=index, item_count=[1], **fields)

    def test_mail_pagination_uses_last_returned_cursor(self):
        client = FakeClient([pb.MailInfoResponse(mail_info=[self.mail(1), self.mail(2)], total_count=3),
                             pb.MailInfoResponse(mail_info=[self.mail(3)], total_count=3)])
        records, total = MailFlow(CapturedAPI(client)).inbox(page_size=2)
        self.assertEqual([mail.inven_index for mail in records], [1, 2, 3])
        self.assertEqual(client.calls[1][1].start_inven_index, 2)
        self.assertEqual(total, 3)

    def test_mail_claim_filters_open_expired_and_rechecks_state(self):
        before = pb.MailInfoResponse(mail_info=[self.mail(1), self.mail(2, is_open=True),
                                               self.mail(3, reward_expire_time=100)], total_count=3)
        after = pb.MailInfoResponse(mail_info=[self.mail(2, is_open=True), self.mail(3, reward_expire_time=100)], total_count=2)
        client = FakeClient([before, pb.MailOpenResponse(), after])
        receipt = MailFlow(CapturedAPI(client)).claim_all(now_ms=200)
        self.assertEqual(receipt.selected_indices, (1,))
        self.assertEqual([c[0] for c in client.calls], ['/MailInfo', '/MailOpen', '/MailInfo'])
        self.assertEqual(client.calls[1][2]['retries'], 1)

    def test_uncertain_mail_claim_queries_state_without_repeating_claim(self):
        client = FakeClient([pb.MailInfoResponse(mail_info=[self.mail(1)], total_count=1), None, pb.MailInfoResponse()])
        with self.assertRaises(WorkflowFailure) as caught:
            MailFlow(CapturedAPI(client)).claim_all()
        self.assertTrue(caught.exception.reconciliation_required)
        self.assertEqual([c[0] for c in client.calls], ['/MailInfo', '/MailOpen', '/MailInfo'])

    def test_mail_query_failure_is_not_empty_inbox(self):
        client = FakeClient([None])
        with self.assertRaises(WorkflowFailure):
            MailFlow(CapturedAPI(client)).claim_all()
        self.assertEqual([c[0] for c in client.calls], ['/MailInfo'])

    def test_successful_claim_with_failed_post_read_remains_reconciliation_required(self):
        client = FakeClient([pb.MailInfoResponse(mail_info=[self.mail(1)], total_count=1), pb.MailOpenResponse(), None])
        with self.assertRaises(WorkflowFailure) as caught:
            MailFlow(CapturedAPI(client)).claim_all()
        self.assertTrue(caught.exception.reconciliation_required)
        self.assertEqual(sum(c[0] == '/MailOpen' for c in client.calls), 1)

    def test_normal_battle_requires_current_computed_provider_and_matches_result(self):
        client = FakeClient([pb.BattleEnterResponse(), pb.SupporterBattleInfoResponse(), pb.BattleStartResponse(),
                             pb.BattleVerifyStateResponse(), pb.BattleEndResponse(battle_result=1)])
        run = BattleFlow(CapturedAPI(client)).run({'battle_mode': 17},
            lambda enter, supporter: {'battle_index': 123},
            lambda enter, start, state: {'battle_result': 1, 'pack_id': 123})
        self.assertEqual(run.end.battle_result, 1)
        self.assertEqual([c[0] for c in client.calls], ['/BattleEnter', '/SupporterBattleInfo', '/BattleStart',
                                                       '/BattleVerifyState', '/BattleEnd'])
        with self.assertRaises(TypeError):
            BattleFlow(CapturedAPI(Mock())).run({}, None, None)

    def test_pvp_uses_matching_not_normal_battle_start(self):
        active=pb.BattleVerifyStateResponse(state=3,team_type=1,blue_char_info=[pb.BattleCharDBInfo()],red_char_info=[pb.BattleCharDBInfo()])
        client = FakeClient([pb.BattleVerifyStateResponse(state=3),
                             pb.ChargeCostInfoResponse(cost_time_info=[dict(cost_item_info=dict(type=15,item_count=5))]),
                             pb.PvpBattleUserInfoResponse(engine_type=1),
                             pb.PvpBattleMatchingResponse(), active, active,
                             pb.PvpBattleEndResponse(battle_result=1), active, pb.BattleExitResponse(),
                             pb.BattleVerifyStateResponse(state=3),pb.PvpBattleUserInfoResponse(engine_type=1,base_info=dict(win_count=1)),
                             pb.ChargeCostInfoResponse(cost_time_info=[dict(cost_item_info=dict(type=15,item_count=0))])])
        PvpFlow(CapturedAPI(client)).run(5, lambda matching, state: {'battle_result': 1})
        self.assertEqual([c[0] for c in client.calls], ['/BattleVerifyState','/ChargeCostInfo','/PvpBattleUserInfo',
            '/PvpBattleMatching', '/BattleVerifyState','/BattleVerifyState', '/PvpBattleEnd','/BattleVerifyState', '/BattleExit',
            '/BattleVerifyState','/PvpBattleUserInfo','/ChargeCostInfo'])

    def test_uncertain_pvp_matching_queries_state_without_spending_again(self):
        client = FakeClient([pb.BattleVerifyStateResponse(state=3),
                             pb.ChargeCostInfoResponse(cost_time_info=[dict(cost_item_info=dict(type=15,item_count=5))]),
                             pb.PvpBattleUserInfoResponse(engine_type=1),None, pb.BattleVerifyStateResponse()])
        with self.assertRaises(WorkflowFailure) as caught:
            PvpFlow(CapturedAPI(client)).run(5, lambda matching, state: {'battle_result': 1})
        self.assertTrue(caught.exception.reconciliation_required)
        self.assertEqual([c[0] for c in client.calls], ['/BattleVerifyState','/ChargeCostInfo','/PvpBattleUserInfo',
                                                     '/PvpBattleMatching', '/BattleVerifyState'])

    def test_default_python_pvp_provider_installed_before_matching(self):
        provider=Mock(return_value={'battle_result':1,'end_inven_index':[123]})
        active=pb.BattleVerifyStateResponse(state=3,team_type=1,blue_char_info=[pb.BattleCharDBInfo()],red_char_info=[pb.BattleCharDBInfo()])
        client=FakeClient([pb.BattleVerifyStateResponse(state=3),pb.ChargeCostInfoResponse(cost_time_info=[pb.CostTimeDBInfo(cost_item_info=pb.ItemDBInfo(type=15,item_count=3))]),pb.PvpBattleUserInfoResponse(engine_type=1),
                          pb.PvpBattleMatchingResponse(),active,active,
                          pb.PvpBattleEndResponse(battle_result=1),active,pb.BattleExitResponse(),
                          pb.BattleVerifyStateResponse(state=3),pb.PvpBattleUserInfoResponse(engine_type=1,base_info=dict(win_count=1)),
                          pb.ChargeCostInfoResponse(cost_time_info=[dict(cost_item_info=dict(type=15,item_count=2))])])
        tables=object()
        with patch('battle_engine.provider.PythonPvpResultProvider.capture',return_value=provider) as capture:
            api=CapturedAPI(client)
            flow=PvpFlow(api,tables=tables)
            flow.run(1)
            capture.assert_called_once_with(tables,api)
        self.assertIs(flow.result_provider,provider)
        from battle_charge import SOURCE_CHARGE_TYPES
        self.assertEqual(list(client.calls[1][1].element_type),list(SOURCE_CHARGE_TYPES))
        self.assertEqual(list(client.calls[6][1].end_inven_index),[123])

    def test_python_pvp_refuses_to_overwrite_an_active_match(self):
        state=pb.BattleVerifyStateResponse(state=3,blue_char_info=[pb.BattleCharDBInfo()])
        client=FakeClient([state])
        with self.assertRaises(WorkflowFailure):
            PvpFlow(CapturedAPI(client),tables=object()).run(1)
        self.assertEqual([c[0] for c in client.calls],['/BattleVerifyState'])

    def test_equipment_batches_verify_removal_before_next_batch(self):
        snapshot = InventorySnapshot(pb.ItemInfoResponse(), pb.CharInfoResponse(), pb.CostumeInfoResponse(),
            pb.EquipInfoResponse(equip_info=[pb.EquipDBInfo(inven_index=i) for i in range(1, 102)]))
        client = FakeClient([pb.EquipBreakResponse(), pb.EquipInfoResponse(equip_info=[pb.EquipDBInfo(inven_index=101)]),
                             pb.EquipBreakResponse(), pb.EquipInfoResponse()])
        change = EquipmentFlow(CapturedAPI(client)).dismantle(snapshot, range(1, 102))
        self.assertEqual(len(change.responses), 2)
        self.assertEqual([len(c[1].inven_index) for c in client.calls if c[0] == '/EquipBreak'], [100, 1])
        self.assertEqual([c[0] for c in client.calls], ['/EquipBreak', '/EquipInfo', '/EquipBreak', '/EquipInfo'])

    def test_dispatch_uses_live_finished_ids_and_post_query(self):
        before = pb.DispatchInfoResponse(dispatch_info=[pb.DispatchDBInfo(id=7, server_now_time=100, end_time=99),
                                                       pb.DispatchDBInfo(id=8, server_now_time=100, end_time=101)])
        after = pb.DispatchInfoResponse(dispatch_info=[pb.DispatchDBInfo(id=8, server_now_time=100, end_time=101)])
        client = FakeClient([before, pb.DispatchRewardResponse(), after])
        RewardFlow(CapturedAPI(client)).completed_dispatches()
        self.assertEqual(list(client.calls[1][1].dispatch_id), [7])

    def test_materials_preserve_owned_type_id_and_selected_quantity(self):
        snapshot = InventorySnapshot(pb.ItemInfoResponse(item_info=[pb.ItemDBInfo(
            item_unique_id=5, item_id=1000, type=8, item_count=3)]), pb.CharInfoResponse(),
            pb.CostumeInfoResponse(), pb.EquipInfoResponse())
        selected = material_selection(snapshot, {5: 2})
        self.assertEqual((selected[0].item_unique_id, selected[0].item_id, selected[0].type, selected[0].item_count), (5, 1000, 8, 2))
        self.assertEqual(snapshot.items.item_info[0].item_count, 3)
        with self.assertRaises(ValueError):
            material_selection(snapshot, {5: 4})
        snapshot.items.item_info[0].keep_flag = 1
        with self.assertRaises(ValueError):
            material_selection(snapshot, {5: 1})

    def test_character_growth_uses_owned_materials_and_requeries_character(self):
        snapshot = InventorySnapshot(pb.ItemInfoResponse(item_info=[pb.ItemDBInfo(item_unique_id=5,
            item_id=1000, type=8, item_count=3)]), pb.CharInfoResponse(char_info=[pb.CharDBInfo(inven_index=1)]),
            pb.CostumeInfoResponse(), pb.EquipInfoResponse())
        client = FakeClient([pb.CharGrowthResponse(), pb.CharInfoResponse()])
        GrowthFlow(CapturedAPI(client)).grow(snapshot, 1, {5: 2})
        self.assertEqual([c[0] for c in client.calls], ['/CharGrowth', '/CharInfo'])
        self.assertEqual(client.calls[0][1].item_info[0].item_count, 2)

    def test_equipment_batch_rejects_double_assignment_before_send(self):
        snapshot = InventorySnapshot(pb.ItemInfoResponse(),
            pb.CharInfoResponse(char_info=[pb.CharDBInfo(inven_index=1), pb.CharDBInfo(inven_index=2)]),
            pb.CostumeInfoResponse(), pb.EquipInfoResponse(equip_info=[pb.EquipDBInfo(inven_index=7)]))
        client = FakeClient([])
        with self.assertRaises(ValueError):
            EquipmentFlow(CapturedAPI(client)).apply_batch(snapshot, {1: [7], 2: [7]})
        self.assertEqual(client.calls, [])

    def test_dating_uncertainty_stops_messages_and_reads_current_state(self):
        client = FakeClient([pb.DatingInfoResponse(), None, pb.DatingInfoResponse()])
        with self.assertRaises(WorkflowFailure):
            DatingFlow(CapturedAPI(client)).messages(1, [10, 11])
        self.assertEqual([c[0] for c in client.calls], ['/DatingInfo', '/DatingMessageUpdate', '/DatingInfo'])

    def test_roulette_requires_current_schedule_without_sending_draw(self):
        client = FakeClient([pb.MiniGameRouletteInfoResponse(roulette_info=[pb.MiniGameRouletteDBInfo(event_schedule_id=1)])])
        snapshot = InventorySnapshot(pb.ItemInfoResponse(), pb.CharInfoResponse(), pb.CostumeInfoResponse(), pb.EquipInfoResponse())
        with self.assertRaises(ValueError):
            RouletteFlow(CapturedAPI(client)).draw(snapshot, 999, 0, 1, {})
        self.assertEqual([c[0] for c in client.calls], ['/MiniGameRouletteInfo'])
        self.assertEqual(list(client.calls[0][1].event_schedule_id), [999])

    def test_roulette_queries_same_schedule_before_and_after_draw(self):
        info = pb.MiniGameRouletteInfoResponse(roulette_info=[pb.MiniGameRouletteDBInfo(event_schedule_id=1751)])
        client = FakeClient([info, pb.MiniGameRouletteDrawResponse(), info])
        snapshot = InventorySnapshot(pb.ItemInfoResponse(), pb.CharInfoResponse(), pb.CostumeInfoResponse(), pb.EquipInfoResponse())
        RouletteFlow(CapturedAPI(client)).draw(snapshot, 1751, 0, 1, {})
        self.assertEqual(list(client.calls[0][1].event_schedule_id), [1751])
        self.assertEqual(client.calls[1][1].event_schedule_id, 1751)
        self.assertEqual(list(client.calls[2][1].event_schedule_id), [1751])

    def test_mission_all_group_zero_matches_captured_client_semantics(self):
        client = FakeClient([pb.MissionInfoResponse(), pb.MissionClearResponse(), pb.MissionInfoResponse()])
        RewardFlow(CapturedAPI(client)).missions(0, 0)
        self.assertTrue(client.calls[1][1].is_all)
        self.assertEqual(client.calls[1][1].group_id, 0)
