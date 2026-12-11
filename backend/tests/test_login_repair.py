"""Offline login regressions: no real credentials, registry writes or sockets."""
import importlib.util
import json
from pathlib import Path
import re
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import requests
import protos_pb2 as pb
from game_catalog import DATA, NameCatalog
from game_workflows import WorkflowFailure
from login_support import client_access_token, login_credential, login_failure_details
from relationship_cli import connect
from webui import WebController, create_app


class LoginCredentialTests(unittest.TestCase):
    def registry(self, values):
        key = Mock()
        key.__enter__ = Mock(return_value=key)
        key.__exit__ = Mock(return_value=False)
        def query(_, name):
            if name not in values:
                raise FileNotFoundError(name)
            return values[name]
        return NS(HKEY_CURRENT_USER=1, REG_BINARY=3, REG_SZ=1,
                  OpenKey=Mock(return_value=key), QueryValueEx=Mock(side_effect=query))

    def test_reads_only_known_game_sdk_value_and_decodes_unity_utf8(self):
        registry = self.registry({'neon_access_token_h1862384816': (b'unit-native\x00', 3)})
        self.assertEqual(client_access_token(registry), 'unit-native')
        registry.OpenKey.assert_called_once_with(1, r'Software\Gamfs\BrownDust II')
        self.assertEqual(registry.QueryValueEx.call_count, 1)

    def test_missing_invalid_or_unreadable_client_cache_does_not_modify_it(self):
        for values in ({}, {'neon_access_token_h1862384816': (b'\xff', 3)},
                       {'neon_access_token_h1862384816': (b'\x00', 3)},
                       {'neon_access_token_h1862384816': ('bad\nvalue', 1)}):
            with self.subTest(values=bool(values)):
                self.assertIsNone(client_access_token(self.registry(values)))
        registry = self.registry({})
        registry.OpenKey.side_effect = PermissionError()
        self.assertIsNone(client_access_token(registry))

    def test_default_rereads_current_client_credential_each_time(self):
        with patch('login_support.client_access_token', side_effect=['unit-one', 'unit-two']) as read:
            self.assertEqual(login_credential(legacy='old'), ('unit-one', 'game_client'))
            self.assertEqual(login_credential(legacy='old'), ('unit-two', 'game_client'))
            self.assertEqual(read.call_count, 2)

    def test_explicit_credential_wins_and_missing_client_preserves_legacy_compatibility(self):
        with patch('login_support.client_access_token', return_value=None) as read:
            self.assertEqual(login_credential('unit-explicit', legacy='old'), ('unit-explicit', 'explicit'))
            read.assert_not_called()
            self.assertEqual(login_credential(legacy='old'), ('old', 'legacy_config'))

    def test_diagnostics_distinguish_expiry_tls_and_other_business_rejection(self):
        expired = login_failure_details(dict(http_status=200, error_type=-15, credential_source='game_client',
                                             error_message='not-public-value'))
        self.assertEqual(expired['category'], 'business_rejected')
        self.assertIn('已过期', expired['message'])
        self.assertNotIn('not-public-value', expired['message'])
        self.assertIn('SSLError', login_failure_details(dict(failure_type='SSLError'))['message'])
        self.assertIn('-11', login_failure_details(dict(http_status=200, error_type=-11))['message'])


class LoginTransportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path = Path(__file__).resolve().parents[1] / 'login_module.example.py'
        spec = importlib.util.spec_from_file_location('login_example_under_test', path)
        cls.login = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.login)
        cls.login.FIXED_KEY = '0' * 32  # Synthetic test key, never a game credential.

    def test_default_login_sends_latest_sdk_credential_and_one_request(self):
        module = self.login
        wire = pb.LoginUserResponse(user_info=pb.UserDBInfo(owner_index=42, user_key='unit-session'))
        response = Mock(status_code=200, headers={'Set-Cookie': 'unit-cookie'})
        response.json.return_value = dict(errorType=0, data=module.encrypt_data(wire.SerializeToString(), module.FIXED_KEY))
        with patch('login_support.client_access_token', return_value='unit-native'), patch.object(module.requests, 'put', return_value=response) as send:
            self.assertEqual(module.perform_game_login(), ('unit-session', 'unit-cookie'))
            sent = pb.LoginUserRequest.FromString(module.decrypt_data(send.call_args.kwargs['data'], module.FIXED_KEY))
            self.assertEqual(sent.access_token, 'unit-native')
            self.assertEqual(module.perform_game_login.last_result['credential_source'], 'game_client')
            self.assertEqual(send.call_count, 1)
            self.assertNotIn('unit-native', json.dumps(module.perform_game_login.last_result))
            self.assertEqual(send.call_args.args[0], 'https://api.bd2.pmang.cloud/LoginUser')
            self.assertNotIn('verify', send.call_args.kwargs)

    def test_rejected_or_tls_failed_login_never_retries_or_retains_prior_success(self):
        module = self.login
        response = Mock(status_code=200, headers={})
        response.json.return_value = dict(errorType=-15)
        with patch.object(module.requests, 'put', return_value=response) as send:
            self.assertEqual(module.perform_game_login('unit-explicit'), (None, None))
            self.assertEqual(module.perform_game_login.last_result['error_type'], -15)
            self.assertIsNone(module.perform_game_login.last_response)
            self.assertIsNone(module.perform_game_login.last_owner_index)
            self.assertEqual(send.call_count, 1)
        with patch.object(module.requests, 'put', side_effect=requests.exceptions.SSLError('not-public-value')) as send:
            self.assertEqual(module.perform_game_login('unit-explicit'), (None, None))
            self.assertEqual(module.perform_game_login.last_result['failure_type'], 'SSLError')
            self.assertNotIn('not-public-value', json.dumps(module.perform_game_login.last_result))
            self.assertEqual(send.call_count, 1)


class LoginConnectorTests(unittest.TestCase):
    def test_failure_preserves_previous_session_and_propagates_safe_diagnostics(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cache = root / 'session.private.json'
            previous = json.dumps(dict(user_key='unit-old-key', session_cookie='unit-old-cookie', timestamp=1)).encode()
            cache.write_bytes(previous)
            login = Mock(return_value=(None, None))
            login.last_result = dict(path='/LoginUser', http_status=200, error_type=-15, credential_source='game_client')
            with patch('config.SESSION_CACHE_FILE', str(cache)), patch('login_module.perform_game_login', login):
                with self.assertRaises(WorkflowFailure) as raised:
                    connect(root / 'attempt', refresh=True)
            login.assert_called_once_with()
            self.assertEqual(raised.exception.diagnostics['error_type'], -15)
            self.assertEqual(cache.read_bytes(), previous)
            self.assertEqual(json.loads((root / 'attempt/login-failure.private.json').read_text())['error_type'], -15)


@unittest.skipUnless((DATA / 'current-design-protocol.pb').exists(), 'Local design snapshot required')
class LoginWebTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalog = NameCatalog()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.connector = Mock()
        self.controller = WebController(self.catalog, self.connector, Path(self.temp.name))
        self.controller.logged_in_at = 'old-session'
        self.client = create_app(self.controller).test_client()
        self.host = {'Host': '127.0.0.1:8765'}
        html = self.client.get('/', headers=self.host).text
        csrf = re.search(r'name="bd2-csrf" content="([^"]+)"', html).group(1)
        self.headers = {**self.host, 'X-BD2-CSRF': csrf}

    def tearDown(self):
        self.controller.close()
        self.temp.cleanup()

    def run_login(self):
        response = self.client.post('/api/run', json=dict(kind='action', name='login', parameters={}), headers=self.headers)
        self.assertEqual(response.status_code, 202)
        self.controller.pool.submit(lambda: None).result(timeout=10)
        return list(self.controller.jobs.values())[-1]

    def test_expired_login_is_business_rejected_not_success_from_cached_session(self):
        self.connector.side_effect = WorkflowFailure('Current login refresh', diagnostics=dict(
            path='/LoginUser', http_status=200, error_type=-15, credential_source='game_client', error_message='not-public-value'))
        job = self.run_login()
        self.assertEqual(job['state'], 'failed')
        self.assertEqual(job['failure_category'], 'business_rejected')
        self.assertIn('已过期', job['error'])
        self.assertFalse(job['login_established'])
        self.assertFalse(job['reconciliation_required'])
        self.assertEqual(job['requests'][0]['error_type'], -15)
        self.assertEqual(job['network_requests_sent'], 1)
        self.assertEqual(job['mutation_requests_sent'], 0)
        self.assertNotIn('not-public-value', json.dumps(job))
        self.assertEqual(self.controller.logged_in_at, 'old-session')
        self.assertEqual(self.connector.call_count, 1)

    def test_tls_failure_has_specific_message_and_no_retry(self):
        self.connector.side_effect = WorkflowFailure('Current login refresh', diagnostics=dict(
            path='/LoginUser', failure_type='SSLError', transport_error=True))
        job = self.run_login()
        self.assertIn('TLS', job['error'])
        self.assertFalse(job['login_established'])
        self.assertEqual(self.connector.call_count, 1)
        self.assertEqual(job['mutation_requests_sent'], 0)

    def test_login_success_then_attendance_failure_still_records_this_login_as_established(self):
        user = pb.UserDBInfo(owner_index=42, user_key='unit-key')
        client = NS(user_key='unit-key', session_cookie='unit-cookie', owner_index=42,
                    rows=[], login_response=pb.LoginUserResponse(user_info=user),
                    reward_responses=[], last_result={}, save=Mock(), close=Mock())
        self.connector.return_value = NS(client=client, call=Mock(return_value=None)), user
        self.controller.attach_cache = Mock()
        job = self.run_login()
        self.assertEqual(job['state'], 'failed')
        self.assertTrue(job['login_established'])
        self.assertEqual(self.connector.call_count, 1)


if __name__ == '__main__':
    unittest.main()
