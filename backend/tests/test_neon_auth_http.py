"""Exercise the real HTTP adapter; obsolete shop routes must never be used.

All identities, response bodies and cookies are synthetic. No network calls.
"""
import base64
from http.client import IncompleteRead
from io import BytesIO
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from auth_diagnostics import AuthLog
from neon_auth import JsonTransport, LoginError, NeonAuthClient, decrypt_payload, encrypt_payload
from test_neon_auth import FIREBASE, PROTOCOL, identity_token

VERSION = {'app_version': '2.39.10', 'bundle_version': '20261118162058'}


class Response(BytesIO):
    def __init__(self, value, *, cookie=None):
        super().__init__(json.dumps(value).encode())
        self.status = 200
        self.headers = {'Set-Cookie':cookie} if cookie else {}


class TruncatedResponse(Response):
    def read(self, size=-1):
        raise IncompleteRead(b'synthetic-private-partial-response')


class NativeLoginHttpTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.log = AuthLog(Path(self.temp.name)/'logs')
        self.transport = JsonTransport()
        self.transport.opener = Mock()
        self.transport.opener.open.side_effect = self.respond
        self.client = NeonAuthClient(transport=self.transport, protocol=PROTOCOL,
                                     installation_id='synthetic-installation')
        self.provider = 'google'
        self.paths = []
        self.exchange_error = None

    def respond(self, request, **kwargs):
        path = urlsplit(request.full_url).path
        self.paths.append(path)
        if path == '/__/firebase/init.json':
            return Response(FIREBASE)
        if path == '/v1/accounts:lookup':
            providers = [] if self.provider == 'guest' else [
                {'providerId':self.provider+'.com', 'rawId':'synthetic-provider-uid'}]
            return Response({'users':[{'localId':'synthetic-firebase-uid', 'providerUserInfo':providers}]})
        if path in ('/api/accounts/v3/firebase/login', '/api/accounts/v3/weblogin/login/emailpincode'):
            fields = {k:v[0] for k,v in parse_qs(request.data.decode(), keep_blank_values=True).items()}
            self.assertEqual(request.get_header('Content-type'), 'application/x-www-form-urlencoded')
            if path.endswith('/firebase/login'):
                self.assertEqual(fields['provider_jwt'], identity_token(self.provider))
                self.assertEqual(fields['provider'], 'GUEST' if self.provider == 'guest' else 'FIREBASE')
                if self.provider != 'guest':
                    self.assertEqual(fields['provider_user_srl'], 'synthetic-firebase-uid')
            else:
                self.assertEqual(fields['pin_number'], '123456')
            if self.exchange_error:
                status, value = self.exchange_error
                raise HTTPError(request.full_url, status, 'synthetic failure', {}, BytesIO(json.dumps(value).encode()))
            return Response({'result_code':'000','value':{'access_token':'synthetic-native-token'}})
        if path == '/MaintenanceInfo':
            value = pb.MaintenanceInfoResponse()
            value.market_info.version = '2.39.10'
            value.market_info.bundle_version = '20261118162058'
            return Response({'errorType':0,'data':base64.b64encode(value.SerializeToString()).decode()})
        if path == '/LoginUser':
            value = pb.LoginUserResponse()
            value.user_info.owner_index = 1001
            value.user_info.user_key = 'synthetic-session-key'
            return Response({'errorType':0, 'data':encrypt_payload(value.SerializeToString(), PROTOCOL['game_fixed_key'])},
                            cookie='synthetic-session-cookie')
        # Reproduce the observed old route's 404 / nominal-success envelope.
        if path.endswith('/webtoken'):
            raise HTTPError(request.full_url, 404, 'synthetic failure', {}, BytesIO(json.dumps({
                'result_code':'000','value':{'code':'FAIL','error':'synthetic-error'}}).encode()))
        raise AssertionError('Unexpected HTTP endpoint')

    def test_all_firebase_providers_use_one_native_exchange_then_readonly_role_verification(self):
        for provider in ('google','apple','guest'):
            with self.subTest(provider=provider):
                self.provider = provider
                self.paths.clear()
                with self.log.scope('a'*24, 'synthetic-browser', provider):
                    token, identity = self.client.firebase_login(identity_token(provider), provider)
                    session, _ = self.client.game_login(token)
                self.assertEqual(identity['uid'], 'synthetic-firebase-uid')
                self.assertEqual(session['owner_index'], '1001')
                self.assertEqual(self.paths.count('/api/accounts/v3/firebase/login'), 1)
                self.assertEqual(self.paths[-2:], ['/MaintenanceInfo','/LoginUser'])
                self.assertFalse(any('weblogin' in path for path in self.paths))
        rows = self.log.recent()
        self.assertTrue(any(r.get('endpoint') == 'neon_firebase' and r['stage'] == 'request_completed' for r in rows))
        for private in ('synthetic-native-token','synthetic-session-cookie','synthetic-session-key','synthetic-firebase-uid'):
            self.assertNotIn(private, self.log.path.read_text('utf-8'))

    def test_email_pin_goes_to_one_native_exchange_then_readonly_role_verification(self):
        with self.log.scope('b'*24, 'synthetic-browser', 'email'):
            token = self.client.email_login('synthetic@example.test','123456')
            session, _ = self.client.game_login(token)
        self.assertEqual(session['owner_index'], '1001')
        self.assertEqual(self.paths, ['/api/accounts/v3/weblogin/login/emailpincode','/MaintenanceInfo','/LoginUser'])
        self.assertNotIn('synthetic@example.test', self.log.path.read_text('utf-8'))
        self.assertNotIn('123456', self.log.path.read_text('utf-8'))

    def test_native_failure_stops_without_shop_fallback_or_game_calls(self):
        for status, body in ((404, {'result_code':'000','value':{'code':'FAIL','error':'synthetic-error'}}),
                             (429, {'result_code':'000','value':None}),
                             (403, {'result_code':'INVALID_TOKEN','value':None})):
            with self.subTest(status=status):
                self.paths.clear()
                self.exchange_error = status, body
                with self.assertRaises(LoginError):
                    self.client.firebase_login(identity_token(), 'google')
                self.assertEqual(self.paths.count('/api/accounts/v3/firebase/login'), 1)
                self.assertFalse(any('weblogin' in path or path in ('/LoginUser','/Attendance','/JoinUser') for path in self.paths))

    def test_saved_account_login_retries_one_truncated_response_with_a_fresh_sequence(self):
        def flaky(request, **kwargs):
            if self.transport.opener.open.call_count == 1:
                return TruncatedResponse({}, cookie='synthetic-discarded-cookie')
            return self.respond(request, **kwargs)

        self.transport.opener.open.side_effect = flaky
        with self.log.scope('c'*24, 'synthetic-browser', 'google'), patch('neon_auth.time.sleep') as delay:
            session, _ = self.client.game_login('synthetic-access', version=VERSION, retry_incomplete=True)
        delay.assert_called_once()
        self.assertEqual(session['session_cookie'], 'synthetic-session-cookie')
        requests = [call.args[0] for call in self.transport.opener.open.call_args_list]
        self.assertEqual([urlsplit(request.full_url).path for request in requests], ['/LoginUser']*2)
        messages = [pb.LoginUserRequest.FromString(decrypt_payload(request.data, PROTOCOL['game_fixed_key']))
                    for request in requests]
        self.assertGreater(messages[1].seq, messages[0].seq)
        rows = self.log.recent()
        self.assertEqual([row['stage'] for row in rows], ['request_started','request_failed','request_started','request_completed'])
        self.assertEqual(rows[1]['error_type'], 'IncompleteRead')
        self.assertNotIn('synthetic-private-partial-response', self.log.path.read_text('utf-8'))

    def test_login_stops_if_truncation_persists_and_new_authorization_is_single_send(self):
        for retry, count in ((False, 1), (True, 2)):
            with self.subTest(retry=retry):
                self.transport.opener.open.reset_mock()
                self.transport.opener.open.side_effect = lambda *args, **kwargs: TruncatedResponse({})
                with patch('neon_auth.time.sleep'), self.assertRaises(LoginError) as caught:
                    self.client.game_login('synthetic-access', version=VERSION, retry_incomplete=retry)
                self.assertEqual(self.transport.opener.open.call_count, count)
                self.assertEqual(caught.exception.code, 'game_connection_failed')
                self.assertEqual(caught.exception.diagnostics['error_type'], 'IncompleteRead')

    def test_incomplete_firebase_response_has_typed_diagnostic_and_no_replay(self):
        self.transport.opener.open.side_effect = [TruncatedResponse({})]
        with self.log.scope('d'*24, 'synthetic-browser', 'google'), self.assertRaises(LoginError) as caught:
            self.transport('https://securetoken.googleapis.com/v1/token', data={'refresh_token':'synthetic-token'})
        self.assertEqual(caught.exception.code, 'network_error')
        self.transport.opener.open.assert_called_once()
        self.assertEqual(self.log.recent()[-1]['endpoint'], 'firebase_refresh')
        self.assertEqual(self.log.recent()[-1]['error_type'], 'IncompleteRead')


if __name__ == '__main__': unittest.main()
