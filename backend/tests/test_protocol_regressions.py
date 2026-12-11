"""Offline regressions checked against descriptors extracted from the real client."""
import contextlib
import base64
import io
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from Crypto.Cipher import AES
from Crypto.Util.Padding import unpad

import requests
from google.protobuf import descriptor_pb2, descriptor_pool, message_factory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import api_client
import gacha_module
import login_module
import main
import mission_module
import protos_pb2 as pb


def client_pool():
    source = descriptor_pb2.FileDescriptorSet.FromString(
        Path(__file__).with_name('fixtures').joinpath('client-2.38.11-core.pb').read_bytes())
    pool = descriptor_pool.DescriptorPool()
    pending = list(source.file)
    while pending:
        remaining = []
        for file in pending:
            try: pool.Add(file)
            except Exception: remaining.append(file)
        if len(remaining) == len(pending): raise ValueError('Invalid fixture dependencies')
        pending = remaining
    return pool


POOL = client_pool()
def client_message(name, **fields):
    return message_factory.GetMessageClass(POOL.FindMessageTypeByName('proto.net.' + name))(**fields)


class FakeInventoryAPI:
    def __init__(self, count):
        self.calls = []
        self.inventory = client_message('ItemInfoResponse')
        self.inventory.item_info.add(inven_index=123456789, id=1000, type=8, count=count)

    def send_request(self, endpoint=None, request_proto=None, response_proto_class=None, **kwargs):
        self.calls.append((endpoint, request_proto.SerializeToString()))
        if endpoint == '/ItemInfo':
            return pb.ItemInfoResponse.FromString(self.inventory.SerializeToString())
        return pb.GachaBuyResponse()


class ProtocolRegressionTests(unittest.TestCase):
    def test_current_inventory_count_is_wire_field_four(self):
        api = FakeInventoryAPI(12)
        decoded = pb.ItemInfoResponse.FromString(api.inventory.SerializeToString())
        self.assertEqual(decoded.item_info[0].item_count, 12)
        self.assertEqual(decoded.item_info[0].type, 8)
        self.assertEqual(decoded.item_info[0].item_unique_id, 123456789)

    def test_ticket_single_uses_current_owned_ticket(self):
        api = FakeInventoryAPI(12)
        self.assertIsNotNone(gacha_module.perform_ticket_single_pull(api, 10100151))
        endpoint, raw = api.calls[-1]
        request = client_message('GachaBuyRequest').FromString(raw)
        self.assertEqual((endpoint, request.id, request.buy_type), ('/GachaBuy', 10100151, 1))
        self.assertEqual([(t.inven_index,t.id,t.type,t.count) for t in request.use_gacha_ticket_info],
                         [(123456789,1000,8,1)])

    def test_ticket_ten_uses_distinct_product_and_buy_type_one(self):
        api = FakeInventoryAPI(12)
        self.assertIsNotNone(gacha_module.perform_ticket_ten_pull(api, 10100151))
        request = client_message('GachaBuyRequest').FromString(api.calls[-1][1])
        self.assertEqual((request.id,request.buy_type), (11000151,1))
        self.assertEqual(sum(t.count for t in request.use_gacha_ticket_info),10)

    def test_insufficient_tickets_do_not_send_purchase(self):
        api = FakeInventoryAPI(9)
        self.assertIsNone(gacha_module.perform_ticket_ten_pull(api,10100151))
        self.assertEqual([endpoint for endpoint,_ in api.calls],['/ItemInfo'])

    def test_unverified_pool_does_not_send_purchase(self):
        api = FakeInventoryAPI(12)
        self.assertIsNone(gacha_module.perform_ticket_single_pull(api,987654321))
        self.assertEqual(api.calls,[])

    def test_log_request_sequence_and_time_match_real_client(self):
        request=pb.GachaLogRequest(seq=123,last_log_time=456)
        actual=client_message('GachaLogRequest').FromString(request.SerializeToString())
        self.assertEqual((actual.seq,actual.last_log_time),(123,456))

    def test_daily_and_weekly_group_types(self):
        api=Mock()
        for fn,group_type,group_id in [(mission_module.claim_all_daily_rewards_public,0,1),
                                       (mission_module.claim_all_weekly_rewards_public,1,2)]:
            fn(api)
            request=client_message('MissionClearRequest').FromString(api.send_request.call_args.args[1].SerializeToString())
            self.assertEqual((request.group_type,request.group_id,request.is_all),(group_type,group_id,True))

    def test_mutation_timeout_is_not_automatically_retried(self):
        api=api_client.APIClient('D'*16,'dummy-cookie')
        with patch.object(api_client.requests,'put',side_effect=requests.Timeout('test timeout')) as put:
            self.assertIsNone(api.send_request('/GachaBuy',pb.GachaBuyRequest(),pb.GachaBuyResponse))
            self.assertEqual(put.call_count,1)

    def test_batch_and_following_request_sequences_never_go_backwards(self):
        response = Mock(status_code=200)
        key = 'D'*16
        with patch.object(api_client.time, 'time', return_value=1000):
            api = api_client.APIClient(key, 'dummy-cookie')
            response.json.return_value=[]
            with patch.object(api_client.requests, 'put', return_value=response) as put:
                api.send_batch_request([{'path':'/DeckInfo','requestData':base64.b64encode(pb.DeckInfoRequest(seq=9999).SerializeToString()).decode()}])
                body=put.call_args.kwargs['data']
                batch=json.loads(unpad(AES.new(key.encode(),AES.MODE_CBC,bytes(16)).decrypt(base64.b64decode(body)),16))
                batch_sequence=pb.DeckInfoRequest.FromString(base64.b64decode(batch[0]['requestData'])).seq
                response.json.return_value={'errorType':0,'data':login_module.encrypt_data(pb.DeckInfoResponse().SerializeToString(),key)}
                api.send_request('/DeckInfo',pb.DeckInfoRequest(seq=1),pb.DeckInfoResponse)
                next_sequence=pb.DeckInfoRequest.FromString(login_module.decrypt_data(put.call_args.kwargs['data'],key)).seq
        self.assertGreater(batch_sequence,1000)
        self.assertGreater(next_sequence,batch_sequence)

    def test_original_login_uses_current_environment_fields(self):
        response_proto=pb.LoginUserResponse()
        response_proto.user_info.user_key='D'*16
        response_proto.user_info.owner_index=123
        response=Mock(headers={'Set-Cookie':'dummy-cookie'})
        response.json.return_value={'errorType':0,'data':login_module.encrypt_data(response_proto.SerializeToString(),login_module.FIXED_KEY)}
        with patch.object(login_module.requests,'put',return_value=response) as put:
            key,cookie=login_module.perform_game_login('dummy-token')
            request=client_message('LoginUserRequest').FromString(
                login_module.decrypt_data(put.call_args.kwargs['data'],login_module.FIXED_KEY))
        self.assertTrue(request.env_info.is_live)
        self.assertTrue(request.env_info.use_sdk)
        self.assertEqual((key,cookie),('D'*16,'dummy-cookie'))

    def test_claim_all_menu_has_valid_mission_calls(self):
        names=['claim_all_mail','claim_cafeteria_reward','claim_dispatch_rewards','claim_total_war_reward',
               'reset_dispatches','claim_all_daily_rewards_public','claim_all_weekly_rewards_public',
               'claim_all_battle_passes_auto']
        with contextlib.ExitStack() as stack, contextlib.redirect_stdout(io.StringIO()):
            mocks={name:stack.enter_context(patch.object(main,name,return_value=None)) for name in names}
            main.claim_all_rewards(Mock())
        for name in names:self.assertEqual(mocks[name].call_count,1,name)


if __name__ == '__main__': unittest.main()
