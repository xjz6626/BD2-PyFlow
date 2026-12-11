"""Official protocol shapes with synthetic identities; no real auth or email."""
import base64
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from neon_auth import NeonAuthClient, LoginError, load_protocol, encrypt_payload, decrypt_payload

PROTOCOL = dict(schema=1, app_id='5063', app_key='synthetic-application-key',
                app_secret='synthetic-application-secret', game_fixed_key='0123456789abcdef')
FIREBASE = dict(apiKey='synthetic-public-api-key', appId='synthetic-app-id',
                projectId='browndust2-839cf', authDomain='browndust2-839cf.firebaseapp.com')


class FakeTransport:
    def __init__(self, provider='google'):
        self.calls = []
        self.provider = provider
        self.error = None
        self.owner = 1001

    def __call__(self, url, **kwargs):
        self.calls.append((url, kwargs))
        if self.error: raise self.error
        if 'init.json' in url: return dict(FIREBASE)
        if '/v1/projects?' in url: return {'authorizedDomains': ['localhost']}
        if 'accounts:lookup' in url:
            providers = [] if self.provider == 'guest' else [dict(providerId=self.provider+'.com', rawId='provider-uid')]
            return {'users': [dict(localId='firebase-uid', providerUserInfo=providers)]}
        if 'securetoken.googleapis' in url:
            return dict(user_id='firebase-uid', id_token=identity_token(self.provider), refresh_token='renewed-refresh-token-000000')
        if url.endswith('/sendAuthEmail'): return dict(result_code='000', value='SUCCESS')
        if url.endswith(('/firebase/login', '/login/emailpincode')):
            return dict(result_code='000', value={'access_token': 'synthetic-neon-access-token'})
        raise AssertionError('Unexpected authorization endpoint')

    def maintenance(self, request):
        self.calls.append(('MaintenanceInfo', {}))
        value = pb.MaintenanceInfoResponse()
        value.market_info.version = '2.39.10'
        value.market_info.bundle_version = '20261118162058'
        return dict(errorType=0, data=base64.b64encode(value.SerializeToString()).decode())

    def game_login(self, wire, headers):
        request = pb.LoginUserRequest.FromString(decrypt_payload(wire, PROTOCOL['game_fixed_key']))
        self.calls.append(('LoginUser', {'request': request}))
        login = pb.LoginUserResponse()
        login.user_info.owner_index = self.owner
        login.user_info.user_key = 'synthetic-user-key'
        return dict(errorType=0, data=encrypt_payload(login.SerializeToString(), PROTOCOL['game_fixed_key'])), 'synthetic-cookie'


def identity_token(provider='google'):
    claim = dict(firebase={'sign_in_provider': 'anonymous' if provider == 'guest' else provider+'.com'})
    return 'synthetic.' + base64.urlsafe_b64encode(json.dumps(claim).encode()).decode().rstrip('=') + '.signature'


class NeonTests(unittest.TestCase):
    def setUp(self):
        self.transport = FakeTransport()
        self.client = NeonAuthClient(transport=self.transport, protocol=PROTOCOL, installation_id='installation-unique')

    def test_cipher_roundtrip(self):
        data = b'protobuf\x00\xff\x01'
        self.assertEqual(decrypt_payload(encrypt_payload(data, PROTOCOL['game_fixed_key']), PROTOCOL['game_fixed_key']), data)

    def test_public_config_matches_actual_official_auth_domain(self):
        self.assertEqual(self.client.firebase_config(), FIREBASE)
        self.assertEqual(self.client.authorized_domains(), ['localhost'])

    def test_google_apple_exchanges_use_verified_identity_and_exact_fields(self):
        for provider in ('google', 'apple'):
            with self.subTest(provider=provider):
                self.transport.provider = provider
                token, identity = self.client.firebase_login(identity_token(provider), provider)
                self.assertEqual(identity['uid'], 'firebase-uid')
                account = next(k for u, k in reversed(self.transport.calls) if u.endswith('/firebase/login'))
                self.assertEqual(account['data']['provider'], 'FIREBASE')
                self.assertEqual(account['data']['provider_user_srl'], 'firebase-uid')
                self.assertEqual(account['data']['provider_jwt'], identity_token(provider))
                self.assertEqual(account['headers']['x-neo-package-name'], 'neon.auth.firebase.'+provider)
                self.assertEqual(account['data']['device_cd'], 'WINDOWS')
                self.assertTrue(account['form'])
                self.assertTrue(all(account['data'][k] == 'N' for k in ('mob_svc_yn','privacy_yn','ad_yn','ad_night_yn')))
                self.assertNotIn('password', account['data'])
                self.assertFalse(any('/weblogin/account' in u or u.endswith('/webtoken') for u, _ in self.transport.calls))
                self.assertEqual(token, 'synthetic-neon-access-token')

    def test_provider_mismatch_never_reaches_neon(self):
        with self.assertRaises(LoginError): self.client.firebase_login(identity_token(), 'apple')
        self.assertFalse(any('neonapi' in url for url, _ in self.transport.calls))

    def test_guest_requires_anonymous_verified_identity(self):
        self.transport.provider = 'guest'
        token, _ = self.client.firebase_login(identity_token('guest'), 'guest')
        body = next(k['data'] for u, k in self.transport.calls if u.endswith('/firebase/login'))
        self.assertEqual(body['provider'], 'GUEST')
        self.assertNotIn('provider_user_srl', body)
        with self.assertRaises(LoginError): self.client.firebase_login(identity_token('google'), 'guest')

    def test_refresh_identity_mismatch_is_rejected(self):
        with self.assertRaises(LoginError): self.client.refresh_firebase('synthetic-refresh', 'someone-else')

    def test_email_uses_current_native_route_and_redeems_pin_once(self):
        self.client.send_email('user@example.test')
        token = self.client.email_login('user@example.test', '123456')
        code = next(k for u, k in self.transport.calls if u.endswith('/login/emailpincode'))
        self.assertEqual(code['data']['email'], 'user@example.test')
        self.assertEqual(code['data']['pin_number'], '123456')
        self.assertEqual(code['headers']['x-neo-package-name'], 'neon.auth.email')
        self.assertTrue(code['form'])
        self.assertEqual(token, 'synthetic-neon-access-token')
        self.assertEqual(sum(u.endswith('/login/emailpincode') for u, _ in self.transport.calls), 1)
        self.assertFalse(any('/web/emailpincode' in u or u.endswith('/webtoken') for u, _ in self.transport.calls))

    def test_missing_or_error_wrapped_game_authorization_never_reaches_game(self):
        for value in (None, {}, {'access_token': 123}, {'access_token': ''},
                      {'access_token': 'x'*16385}, {'code':'FAIL','error':'synthetic-error'}):
            with self.subTest(value_type=type(value).__name__):
                transport = FakeTransport()
                original = transport.__call__
                def exchange(url, **kwargs):
                    if url.endswith('/firebase/login'):
                        return {'result_code':'000','value':value}
                    return original(url, **kwargs)
                client = NeonAuthClient(transport=exchange, protocol=PROTOCOL)
                with self.assertRaises(LoginError): client.firebase_login(identity_token(), 'google')
                self.assertFalse(any(u == 'LoginUser' for u, _ in transport.calls))

    def test_invalid_email_or_code_never_sends(self):
        for email in ('bad', 'name@example.test\r\nBcc:someone', None):
            with self.assertRaises(LoginError): self.client.send_email(email)
        for code in ('12345', '12a456', 123456):
            with self.assertRaises(LoginError): self.client.email_login('a@example.test', code)
        self.assertEqual(self.transport.calls, [])

    def test_game_verification_only_maintenance_and_login(self):
        session, login = self.client.game_login('synthetic-access')
        self.assertEqual(session['owner_index'], '1001')
        self.assertEqual(login.user_info.owner_index, 1001)
        self.assertEqual([u for u, _ in self.transport.calls], ['MaintenanceInfo', 'LoginUser'])
        request = self.transport.calls[-1][1]['request']
        self.assertEqual(request.version, '2.39.10')
        self.assertFalse(any(u.endswith(('Attendance', 'JoinUser')) for u, _ in self.transport.calls))

    def test_protocol_manifest_rejects_personal_fields(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)/'protocol.json'
            path.write_text(json.dumps({**PROTOCOL, 'access_token': 'private'}), 'utf-8')
            with self.assertRaises(LoginError): load_protocol(path)
            path.write_text(json.dumps(PROTOCOL), 'utf-8')
            self.assertEqual(load_protocol(path), PROTOCOL)

    def test_unknown_providers_rejected_before_network(self):
        for provider in ('facebook','steam','password','qr'):
            with self.assertRaises(LoginError): self.client.firebase_login(identity_token(), provider)
        self.assertFalse(self.transport.calls)

    def test_expired_and_new_role_codes_are_distinct_and_never_join(self):
        for code,expected in ((-15,'authorization_expired'),(1,'role_required'),(77,'game_login_rejected')):
            with self.subTest(code=code):
                self.transport.game_login=lambda *args:({'errorType':code},'')
                with self.assertRaises(LoginError) as caught:self.client.game_login('synthetic-access')
                self.assertEqual(caught.exception.code,expected)
        self.assertFalse(any('JoinUser' in url for url,_ in self.transport.calls))

    def test_age_gate_is_not_bypassed_for_existing_role(self):
        login=pb.LoginUserResponse()
        login.user_info.owner_index=1001;login.user_info.user_key='synthetic-key'
        login.needs_age_verification=True
        self.transport.game_login=lambda *args:({'errorType':0,'data':encrypt_payload(login.SerializeToString(),PROTOCOL['game_fixed_key'])},'synthetic-cookie')
        with self.assertRaises(LoginError) as caught:self.client.game_login('synthetic-access')
        self.assertEqual(caught.exception.code,'age_verification_required')

    def test_linked_provider_does_not_override_actual_token_provider(self):
        self.transport.provider='apple'
        with self.assertRaises(LoginError):self.client.firebase_login(identity_token('google'),'apple')

    def test_malformed_token_is_safe(self):
        with self.assertRaises(LoginError):self.client.validate_firebase('malformed-but-long-enough','google')


if __name__ == '__main__': unittest.main()
