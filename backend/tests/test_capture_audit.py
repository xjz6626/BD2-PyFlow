import base64
import gzip
import sys
import unittest
import runpy
from unittest.mock import Mock, patch
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from capture_audit import dechunk, resource_body, wire_issues, load_pool
from google.protobuf import message_factory
import login_module
import protos_pb2 as pb


class CaptureAuditTests(unittest.TestCase):
    def test_chunked_json_and_plain_json(self):
        self.assertEqual(dechunk(b'4;foo=bar\r\n{"er\r\n5\r\nror":\r\n2\r\n0}\r\n0\r\n\r\n'), b'{"error":0}')
        self.assertEqual(dechunk(b'{"error":0}'), b'{"error":0}')
        with self.assertRaises(ValueError):
            dechunk(b'5\r\nx\r\n0\r\n\r\n')

    def test_binary_resource_chunking_and_gzip(self):
        body = gzip.compress(b'{"errorType":0}')
        transfer = hex(len(body))[2:].encode() + b'\r\n' + body + b'\r\n0\r\n\r\n'
        reply = {'result': {'structuredContent': {'responseHeaders': {}}, 'content': [{'type': 'resource',
                 'resource': {'uri': 'fiddler://sessions/1/response-body', 'blob': base64.b64encode(transfer).decode()}}]}}
        self.assertEqual(resource_body(reply, 'response'), b'{"errorType":0}')

    def test_unknown_fields_are_reported_despite_protobuf_parse_success(self):
        payload = pb.EquipBreakRequest(inven_index=[123]).SerializeToString() + b'\x78\x01'
        parsed = pb.EquipBreakRequest.FromString(payload)
        self.assertEqual(list(parsed.inven_index), [123])
        self.assertEqual(wire_issues(payload, pb.EquipBreakRequest.DESCRIPTOR),
                         [{'field': '#15', 'issue': 'unknown-field', 'wire': 0}])

    def test_login_response_matches_client_and_retains_reward_and_flags(self):
        pool = load_pool(Path(__file__).parent / 'fixtures/client-2.38.11-login.pb')
        response_type = message_factory.GetMessageClass(pool.FindMessageTypeByName('proto.net.LoginUserResponse'))
        independent = response_type(accumulated_payment_amount=12.5, auto_translate_flag=1,
                                    global_chat_flag=1, visual_flag=2, needs_age_verification=True)
        independent.user_info.user_key = 'D' * 16
        independent.user_info.owner_index = 123
        independent.reward_info_bundle.item_info.add(inven_index=111, id=222, type=8, count=3)
        payload = independent.SerializeToString()
        self.assertTrue(wire_issues(payload, pb.PlatformLoginResponse.DESCRIPTOR))
        self.assertEqual(wire_issues(payload, pb.LoginUserResponse.DESCRIPTOR), [])
        response = Mock(headers={'Set-Cookie': 'test-cookie'})
        response.json.return_value = {'errorType': 0, 'data': login_module.encrypt_data(payload, login_module.FIXED_KEY)}
        with patch.object(login_module.requests, 'put', return_value=response):
            self.assertEqual(login_module.perform_game_login('test-token'), ('D' * 16, 'test-cookie'))
        actual = login_module.perform_game_login.last_response
        self.assertIsInstance(actual, pb.LoginUserResponse)
        self.assertEqual(actual.reward_info_bundle.item_info[0].item_count, 3)
        self.assertTrue(actual.needs_age_verification)
        self.assertEqual(actual.visual_flag, 2)

    def test_login_example_runs_with_current_field_names(self):
        scope = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'login_module.example.py'))
        fn = scope['perform_game_login']
        fn.__globals__['FIXED_KEY'] = 'Z' * 32
        independent = pb.LoginUserResponse()
        independent.user_info.user_key = 'D' * 16
        response = Mock(headers={'Set-Cookie': 'test-cookie'})
        response.json.return_value = {'errorType': 0, 'data': login_module.encrypt_data(independent.SerializeToString(), 'Z' * 32)}
        with patch.object(login_module.requests, 'put', return_value=response):
            self.assertEqual(fn('test-token'), ('D' * 16, 'test-cookie'))
