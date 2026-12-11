"""Authorization diagnostics use synthetic bodies only, never real accounts."""
from io import BytesIO
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from auth_diagnostics import AuthLog, event, sanitize, response_code
from neon_auth import JsonTransport, LoginError, NeonAuthClient
from test_neon_auth import PROTOCOL

TRACE = 'a'*24
OTHER = 'b'*24
PRIVATE = 'SYNTHETIC-PRIVATE-CREDENTIAL-DO-NOT-LOG'


class DiagnosticTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.log = AuthLog(self.root/'logs')

    def disk(self):
        return ''.join(path.read_text('utf-8') for path in self.log.path.parent.glob('*.jsonl'))

    def test_only_allowlisted_values_can_reach_disk_or_exports(self):
        self.log.emit(TRACE, PRIVATE, 'google', 'request_failed', endpoint='firebase_lookup',
            http_status=403, official_code='API_KEY_HTTP_REFERRER_BLOCKED',
            code='authorization_rejected', error_type='HTTPError', duration_ms=12,
            body=PRIVATE, cookie=PRIVATE, email=PRIVATE, exception=PRIVATE)
        self.log.emit(TRACE, PRIVATE, 'google', 'request_failed', endpoint=PRIVATE,
            code=PRIVATE, official_code=PRIVATE, error_type=PRIVATE, http_status=True, url=PRIVATE)
        raw = self.disk()
        self.assertNotIn(PRIVATE, raw)
        rows = self.log.recent(PRIVATE)
        self.assertEqual(rows[0]['http_status'], 403)
        self.assertEqual(rows[0]['official_code'], 'API_KEY_HTTP_REFERRER_BLOCKED')
        self.assertEqual(rows[1]['official_code'], 'UNKNOWN')
        self.assertNotIn('http_status', rows[1])
        self.assertNotIn('browser_hash', json.dumps(rows))
        self.assertNotIn(PRIVATE, json.dumps(rows))

    def test_restart_and_browser_filters_keep_traces_separate(self):
        self.log.emit(TRACE, 'browser-a', 'google', 'authorization_started')
        self.log.emit(OTHER, 'browser-b', 'apple', 'authorization_started')
        restored = AuthLog(self.root/'logs')
        self.assertEqual([r['trace_id'] for r in restored.recent('browser-a')], [TRACE])
        self.assertEqual([r['trace_id'] for r in restored.recent('browser-b')], [OTHER])
        self.assertEqual(len(restored.recent()), 2)

    def test_rotation_bounds_both_files_and_reloads_the_retained_events(self):
        with patch('auth_diagnostics.MAX_FILE_BYTES', 1200):
            for _ in range(18):
                self.log.emit(TRACE, 'browser', 'google', 'request_started', endpoint='firebase_lookup')
            self.assertTrue(self.log.previous.is_file())
            self.assertLessEqual(self.log.path.stat().st_size, 1200)
            self.assertLessEqual(self.log.previous.stat().st_size, 1200)
            restored = AuthLog(self.root/'logs').recent()
            self.assertGreater(len(restored), 0)
            self.assertLess(len(restored), 18)

    def test_disk_failure_preserves_memory_without_failing_authorization(self):
        blocked = self.root/'not-a-directory'
        blocked.write_text('existing file', 'utf-8')
        sink = AuthLog(blocked)
        sink.emit(TRACE, 'browser', 'google', 'authorization_started')
        self.assertFalse(sink.persistent)
        self.assertEqual(len(sink.recent()), 1)
        self.assertEqual(blocked.read_text('utf-8'), 'existing file')

    def test_corrupt_or_manipulated_persistent_records_are_sanitized_again(self):
        self.log.emit(TRACE, 'browser', 'google', 'authorization_started')
        row = json.loads(self.log.path.read_text('utf-8'))
        row.update(endpoint=PRIVATE, code=PRIVATE, body=PRIVATE, official_code=PRIVATE)
        self.log.path.write_text('not json\n'+json.dumps(row)+'\n'+json.dumps({'stage':[]})+'\n', 'utf-8')
        result = AuthLog(self.root/'logs').recent()
        self.assertEqual(len(result), 1)
        self.assertNotIn(PRIVATE, json.dumps(result))
        self.assertIsNone(sanitize({'stage':{}}))
        self.assertEqual(response_code({'error':{'status':[]}}), '')

    def test_scopes_do_not_leak_to_unrelated_operations(self):
        event('request_started', endpoint='firebase_lookup')
        with self.log.scope(TRACE, 'browser', 'google'):
            event('request_started', endpoint='firebase_lookup')
        event('request_failed', endpoint='firebase_refresh')
        self.assertEqual(len(self.log.recent()), 1)

    def test_neon_error_wrapper_does_not_misreport_default_success_code(self):
        self.assertEqual(response_code({'result_code':'000','value':{
            'code':'FAIL','error':PRIVATE,'message':PRIVATE}}), 'FAIL')
        self.assertEqual(response_code({'result_code':'000','value':{
            'code':PRIVATE,'error':PRIVATE}}), 'UNKNOWN')
        self.assertEqual(response_code({'result_code':'000','value':{'access_token':PRIVATE}}), '000')


class TransportDiagnosticTests(unittest.TestCase):
    def setUp(self):
        DiagnosticTests.setUp(self)
        self.transport = JsonTransport()
        self.transport.opener = Mock()

    disk = DiagnosticTests.disk

    def reject(self, status, value):
        raw = value if isinstance(value, bytes) else json.dumps(value).encode()
        self.transport.opener.open.side_effect = HTTPError('https://private.invalid/?key='+PRIVATE,
            status, PRIVATE, {'Set-Cookie':PRIVATE}, BytesIO(raw))

    def call(self, url='https://identitytoolkit.googleapis.com/v1/accounts:lookup?key='+PRIVATE):
        with self.log.scope(TRACE, 'browser', 'google'):
            with self.assertRaises(LoginError) as caught:
                self.transport(url, data={'idToken':PRIVATE}, headers={'Authorization':PRIVATE})
        self.assertEqual(self.transport.opener.open.call_count, 1)
        self.assertNotIn(PRIVATE, str(caught.exception))
        self.assertNotIn(PRIVATE, self.disk())
        return caught.exception, self.log.recent()

    def test_http_error_retains_the_failing_step_status_and_public_official_reason(self):
        self.reject(403, {'error':{'message':PRIVATE, 'details':[
            {'reason':'API_KEY_HTTP_REFERRER_BLOCKED','metadata':{'consumer':PRIVATE}}]}})
        error, rows = self.call()
        self.assertEqual(error.diagnostics['http_status'], 403)
        self.assertEqual(rows[-1]['endpoint'], 'firebase_lookup')
        self.assertEqual(rows[-1]['official_code'], 'API_KEY_HTTP_REFERRER_BLOCKED')
        self.assertIn('HTTP 403', str(error))
        self.assertIn('维护者', str(error))
        self.assertNotIn('验证码', str(error))

    def test_expired_identity_has_an_authentication_specific_message(self):
        self.reject(400, {'error':{'message':'INVALID_ID_TOKEN : '+PRIVATE}})
        error, rows = self.call()
        self.assertIn('身份授权已失效', str(error))
        self.assertEqual(rows[-1]['official_code'], 'INVALID_ID_TOKEN')

    def test_unknown_codes_html_and_oversized_error_bodies_never_get_logged(self):
        for body in ({'result_code':PRIVATE}, PRIVATE.encode(), b'X'*20000):
            with self.subTest(body_type=type(body).__name__):
                self.transport.opener.reset_mock()
                self.reject(502, body)
                error, rows = self.call('https://www.neonapi.com/api/accounts/v3/weblogin/account')
                self.assertEqual(rows[-1]['http_status'], 502)
                self.assertEqual(rows[-1]['endpoint'], 'neon_account')

    def test_rate_limiting_and_network_errors_are_single_send(self):
        self.reject(429, {'error':{'message':PRIVATE}})
        error, _ = self.call()
        self.assertEqual(error.code, 'rate_limited')
        self.transport.opener.reset_mock()
        self.transport.opener.open.side_effect = URLError(PRIVATE)
        error, rows = self.call()
        self.assertEqual(error.code, 'network_error')
        self.assertEqual(rows[-1]['error_type'], 'URLError')

    def test_observed_neon_404_error_wrapper_is_not_accepted_or_blames_google(self):
        self.reject(404, {'result_code':'000','result_msg':PRIVATE,'value':{
            'code':'FAIL','error':PRIVATE,'message':PRIVATE}})
        error, rows = self.call('https://www.neonapi.com/api/accounts/v3/weblogin/login/webtoken')
        self.assertEqual(error.code, 'authorization_endpoint_unavailable')
        self.assertEqual(rows[-1]['official_code'], 'FAIL')
        self.assertEqual(rows[-1]['http_status'], 404)
        self.assertIn('接口', str(error))
        self.assertIn('不能解决', str(error))
        self.assertNotIn('官方代码 000', str(error))

    def test_404_with_token_is_still_rejected_without_retry(self):
        self.reject(404, {'result_code':'000','value':{'access_token':PRIVATE}})
        error, _ = self.call('https://www.neonapi.com/api/accounts/v3/firebase/login')
        self.assertEqual(error.code, 'authorization_endpoint_unavailable')

    def test_native_firebase_and_email_routes_have_distinct_diagnostics(self):
        for path, endpoint in (('/api/accounts/v3/firebase/login','neon_firebase'),
                ('/api/accounts/v3/weblogin/login/emailpincode','neon_email_login')):
            with self.subTest(endpoint=endpoint):
                self.transport.opener.reset_mock()
                self.reject(400, {'result_code':'121','value':None})
                _, rows = self.call('https://www.neonapi.com'+path)
                self.assertEqual(rows[-1]['endpoint'], endpoint)
                self.assertEqual(rows[-1]['official_code'], '121')

    def test_success_and_business_failure_keep_only_status_and_enum(self):
        response = Mock(status=200, headers={})
        response.read.return_value = json.dumps({'result_code':'INVALID_TOKEN','value':PRIVATE}).encode()
        self.transport.opener.open.return_value.__enter__ = Mock(return_value=response)
        self.transport.opener.open.return_value.__exit__ = Mock(return_value=False)
        with self.log.scope(TRACE, 'browser', 'google'):
            result = self.transport('https://www.neonapi.com/api/accounts/v3/weblogin/account', data={'provider_user_jwt':PRIVATE})
        self.assertEqual(result['value'], PRIVATE)
        rows = self.log.recent()
        self.assertEqual(rows[-1]['stage'], 'request_completed')
        self.assertEqual(rows[-1]['http_status'], 200)
        self.assertEqual(rows[-1]['official_code'], 'INVALID_TOKEN')
        self.assertNotIn(PRIVATE, self.disk())

    def test_native_game_login_http_errors_have_their_own_endpoint(self):
        self.reject(503, b'not json '+PRIVATE.encode())
        client = NeonAuthClient(transport=self.transport, protocol=PROTOCOL)
        with self.log.scope(TRACE, 'browser', 'google'):
            with self.assertRaises(LoginError) as caught:
                client.game_login(PRIVATE, version={'app_version':'2.39.10','bundle_version':'20261118162058'})
        self.assertEqual(caught.exception.diagnostics['endpoint'], 'game_login')
        self.assertEqual(self.log.recent()[-1]['http_status'], 503)
        self.assertNotIn(PRIVATE, self.disk())


if __name__ == '__main__': unittest.main()
