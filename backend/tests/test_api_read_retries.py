"""Offline safety and evidence contracts for bounded read-only transport retry."""
import base64
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import api_client
import protos_pb2 as pb
from captured_api import CapturedAPI
from relationship_journal import RelationshipJournalClient


def wire_response(message=None, *, status=200, error_type=0, content=None):
    response = requests.Response()
    response.status_code = status
    response._content = content if content is not None else json.dumps({
        'errorType': error_type, 'errorMessage': '',
        'data': base64.b64encode((message or pb.CharInfoResponse()).SerializeToString()).decode('ascii')
    }).encode('utf8')
    return response


class ReadRetryTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.transport = Mock()
        # Synthetic wire codec avoids local game-key dependencies. Every HTTP
        # request is mocked; the network guard also catches accidental fallbacks.
        self.addCleanup(patch.stopall)
        patch.object(api_client, 'encrypt_data', side_effect=lambda data, key: base64.b64encode(data).decode('ascii')).start()
        patch.object(api_client, 'decrypt_data', side_effect=lambda data, key: base64.b64decode(data, validate=True)).start()
        self.sleep = patch.object(api_client.time, 'sleep').start()
        patch.object(requests.sessions.Session, 'request', side_effect=AssertionError('Real network is forbidden')).start()
        self.client = self.new_client()

    def new_client(self):
        return api_client.APIClient('0' * 16, 'synthetic-cookie', sequence_store=self.root / 'sequences.sqlite3',
                                    http_transport=self.transport)

    def send(self, **kwargs):
        return self.client.send_request('/CharInfo', pb.CharInfoRequest(), pb.CharInfoResponse, **kwargs)

    def sent_sequences(self):
        return [pb.CharInfoRequest.FromString(base64.b64decode(call.kwargs['data'])).seq
                for call in self.transport.put.call_args_list]

    def test_read_timeout_recovers_with_fresh_sequence_and_clean_final_metadata(self):
        self.transport.put.side_effect = [requests.ReadTimeout('private-diagnostic'), wire_response()]
        self.assertIsInstance(self.send(), pb.CharInfoResponse)
        sequences = self.sent_sequences()
        self.assertEqual(len(sequences), 2)
        self.assertGreater(sequences[1], sequences[0])
        self.assertEqual(self.client.last_result['request_seq'], sequences[-1])
        self.assertEqual(self.client.last_result['attempt_count'], 2)
        self.assertEqual(self.client.last_result['http_status'], 200)
        self.assertTrue(self.client.last_result['decoded'])
        self.assertNotIn('transport_error', self.client.last_result)
        self.assertNotIn('response_error', self.client.last_result)
        self.sleep.assert_called_once_with(5)

    def test_transient_timeout_and_ordinary_connection_reset_retry(self):
        for error_type in (requests.Timeout, requests.ConnectTimeout, requests.ReadTimeout, requests.ConnectionError):
            with self.subTest(error=error_type.__name__):
                self.transport.put.reset_mock()
                self.transport.put.side_effect = [error_type('private-diagnostic'), wire_response()]
                self.assertIsNotNone(self.send())
                self.assertEqual(self.transport.put.call_count, 2)

    def test_exhaustion_is_bounded_even_when_a_caller_requests_many_attempts(self):
        self.transport.put.side_effect = requests.ReadTimeout('private-diagnostic')
        self.assertIsNone(self.send(retries=999, delay=99))
        self.assertEqual(self.transport.put.call_count, 3)
        self.assertEqual(self.sleep.call_count, 2)
        self.assertTrue(all(call.args == (5,) for call in self.sleep.call_args_list))
        self.assertEqual(len(set(self.sent_sequences())), 3)
        self.assertEqual(self.client.last_result['transport_error'], 'ReadTimeout')

    def test_direct_explicit_single_attempt_is_respected(self):
        self.transport.put.side_effect = requests.ReadTimeout('private-diagnostic')
        self.assertIsNone(self.send(retries=1))
        self.assertEqual(self.transport.put.call_count, 1)
        self.sleep.assert_not_called()

    def test_mutations_login_join_and_unknown_routes_never_retry_even_if_requested(self):
        for endpoint in ('/BattleStart', '/GachaBuy', '/EventReward', '/LoginUser', '/JoinUser', '/UnknownInfo'):
            with self.subTest(endpoint=endpoint):
                self.transport.put.reset_mock()
                self.transport.put.side_effect = requests.ReadTimeout('private-diagnostic')
                request_type = getattr(pb, endpoint[1:] + 'Request', pb.CharInfoRequest)
                response_type = getattr(pb, endpoint[1:] + 'Response', pb.CharInfoResponse)
                self.assertIsNone(self.client.send_request(endpoint, request_type(), response_type, retries=9))
                self.assertEqual(self.transport.put.call_count, 1)
        self.sleep.assert_not_called()

    def test_configuration_and_nontransient_transport_errors_do_not_retry(self):
        for error_type in (requests.exceptions.SSLError, requests.exceptions.ProxyError,
                           requests.exceptions.InvalidURL, requests.HTTPError, requests.RequestException):
            with self.subTest(error=error_type.__name__):
                self.transport.put.reset_mock()
                self.transport.put.side_effect = error_type('private-diagnostic')
                self.assertIsNone(self.send())
                self.assertEqual(self.transport.put.call_count, 1)

    def test_http_errors_are_not_retried_including_rate_limits_and_server_errors(self):
        for status in (400, 401, 403, 404, 429, 500, 503):
            with self.subTest(status=status):
                self.transport.put.reset_mock()
                self.transport.put.side_effect = None
                self.transport.put.return_value = wire_response(status=status)
                self.assertIsNone(self.send())
                self.assertEqual(self.transport.put.call_count, 1)
                self.assertEqual(self.client.last_result['http_status'], status)

    def test_business_and_json_or_protobuf_failures_do_not_retry(self):
        failures = [wire_response(error_type=10), wire_response(content=b'private-invalid-json'),
                    wire_response(content=json.dumps({'errorType': 0, 'data': base64.b64encode(b'\xff').decode()}).encode())]
        for response in failures:
            with self.subTest(content_length=len(response.content)):
                self.transport.put.reset_mock()
                self.transport.put.side_effect = None
                self.transport.put.return_value = response
                self.assertIsNone(self.send())
                self.assertEqual(self.transport.put.call_count, 1)

    def test_evidence_callbacks_cover_each_send_and_each_response_without_replaying_hook_failures(self):
        events = []
        self.client.on_prepared = lambda endpoint, request, payload: events.append(('prepared', request.seq))
        self.client.on_wire_response = lambda endpoint, response: events.append(('response', response.status_code))
        self.client.on_attempt_complete = lambda endpoint, meta: events.append(('complete', meta.copy()))
        self.transport.put.side_effect = [requests.ReadTimeout('private-diagnostic'), wire_response()]
        self.assertIsNotNone(self.send())
        self.assertEqual([event[0] for event in events], ['prepared', 'complete', 'prepared', 'response', 'complete'])
        self.assertEqual(events[1][1]['transport_error'], 'ReadTimeout')
        self.assertNotIn('transport_error', events[-1][1])
        self.transport.put.reset_mock()
        self.transport.put.side_effect = None
        self.transport.put.return_value = wire_response()
        self.client.on_wire_response = Mock(side_effect=requests.ReadTimeout('private-hook-failure'))
        self.assertIsNone(self.send())
        self.assertEqual(self.transport.put.call_count, 1)

    def test_prepared_evidence_failure_prevents_any_send(self):
        self.client.on_prepared = Mock(side_effect=OSError('private-path'))
        with self.assertRaises(OSError):
            self.send()
        self.transport.put.assert_not_called()

    def test_transport_diagnostic_text_is_never_logged(self):
        self.transport.put.side_effect = [requests.ReadTimeout('sensitive-cookie-and-url'), wire_response()]
        with self.assertLogs(level='WARNING') as logged:
            self.assertIsNotNone(self.send())
        self.assertNotIn('sensitive-cookie-and-url', '\n'.join(logged.output))
        self.assertIn('ReadTimeout', '\n'.join(logged.output))

    def test_mixed_batch_never_retries_a_mutation(self):
        self.transport.put.side_effect = requests.ReadTimeout('private-diagnostic')
        batch = [{'path': path, 'requestData': base64.b64encode(request.SerializeToString()).decode('ascii')}
                 for path, request in [('/CharInfo', pb.CharInfoRequest()), ('/GachaBuy', pb.GachaBuyRequest())]]
        self.assertIsNone(self.client.send_batch_request(batch, retries=9))
        self.assertEqual(self.transport.put.call_count, 1)

    def test_read_batch_uses_fresh_sequences_and_drops_old_failure_metadata(self):
        from Crypto.Cipher import AES
        from Crypto.Util.Padding import unpad
        self.transport.put.side_effect = [requests.ReadTimeout('private-diagnostic'), wire_response(content=b'[]')]
        batch = [{'path': '/CharInfo', 'requestData': base64.b64encode(pb.CharInfoRequest().SerializeToString()).decode('ascii')}]
        self.assertEqual(self.client.send_batch_request(batch), {})
        sequences = []
        for call in self.transport.put.call_args_list:
            raw = unpad(AES.new(b'0' * 16, AES.MODE_CBC, bytes(16)).decrypt(base64.b64decode(call.kwargs['data'])), 16)
            body = json.loads(raw)
            sequences.append(pb.CharInfoRequest.FromString(base64.b64decode(body[0]['requestData'])).seq)
        self.assertGreater(sequences[1], sequences[0])
        self.assertNotIn('transport_error', self.client.last_batch_result)
        self.assertEqual(self.client.last_batch_result['requests'][0]['seq'], sequences[-1])

    def test_read_batch_does_not_retry_http_or_business_rejections(self):
        for response in (wire_response(status=503), wire_response(content=b'[{"path":"/CharInfo","responseData":{"errorType":10}}]')):
            with self.subTest(status=response.status_code):
                self.transport.put.reset_mock()
                self.transport.put.side_effect = None
                self.transport.put.return_value = response
                batch = [{'path': '/CharInfo', 'requestData': base64.b64encode(pb.CharInfoRequest().SerializeToString()).decode('ascii')}]
                self.client.send_batch_request(batch)
                self.assertEqual(self.transport.put.call_count, 1)


class JournalReadRetryTests(unittest.TestCase):
    # Reuse setup helpers without re-running the low-level tests by inheritance.
    setUp = ReadRetryTests.setUp
    new_client = ReadRetryTests.new_client
    def journal(self):
        client = RelationshipJournalClient({'user_key': '0' * 16, 'session_cookie': 'synthetic-cookie'}, self.root / 'evidence')
        client._sequence_store = self.root / 'sequences.sqlite3'
        client.http_transport = self.transport
        self.addCleanup(client.close)
        return client

    def test_journal_captured_read_recovers_and_keeps_each_exact_wire_attempt(self):
        client = self.journal()
        observed = []

        def transport(url, *, data, **kwargs):
            ledger = json.loads(client.ledger.read_text('utf8'))
            row = ledger[-1]
            attempt = row['attempts'][-1]
            request = pb.CharInfoRequest.FromString(base64.b64decode(data))
            self.assertEqual(attempt['status'], 'pending')
            self.assertEqual(attempt['transport']['request_seq'], request.seq)
            self.assertEqual((client.directory / (attempt['prefix'] + '.wire-request.private.txt')).read_bytes(), data)
            observed.append(request.seq)
            if len(observed) == 1:
                raise requests.ReadTimeout('private-diagnostic')
            return wire_response()

        self.transport.put.side_effect = transport
        self.assertIsInstance(CapturedAPI(client).call('CharInfo'), pb.CharInfoResponse)
        self.assertEqual(len(client.rows), 1)
        row = client.rows[0]
        self.assertEqual(len(row['attempts']), 2)
        self.assertGreater(observed[1], observed[0])
        self.assertEqual(row['attempts'][0]['transport']['transport_error'], 'ReadTimeout')
        self.assertNotIn('transport_error', row['attempts'][1]['transport'])
        self.assertNotIn('transport_error', row['transport'])
        self.assertTrue(row['decoded'])
        self.assertEqual(row['transport']['request_seq'], observed[-1])
        final = pb.CharInfoRequest.FromString((client.directory / (row['prefix'] + '.request.private.pb')).read_bytes())
        self.assertEqual(final.seq, observed[-1])
        for index, attempt in enumerate(row['attempts']):
            request = pb.CharInfoRequest.FromString((client.directory / (attempt['prefix'] + '.request.private.pb')).read_bytes())
            self.assertEqual(request.seq, observed[index])
            self.assertEqual(attempt['status'], 'returned')
        self.assertFalse((client.directory / (row['attempts'][0]['prefix'] + '.wire-response.private.txt')).exists())
        self.assertEqual((client.directory / (row['attempts'][1]['prefix'] + '.wire-response.private.txt')).read_bytes(), wire_response().content)
        self.assertEqual(json.loads(client.ledger.read_text('utf8')), client.rows)

    def test_journal_exhaustion_keeps_all_failed_attempts_and_no_fake_response(self):
        client = self.journal()
        self.transport.put.side_effect = requests.ReadTimeout('private-diagnostic')
        self.assertIsNone(CapturedAPI(client).call('CharInfo'))
        row = client.rows[0]
        self.assertEqual(self.transport.put.call_count, 3)
        self.assertEqual(len(row['attempts']), 3)
        self.assertEqual(len({attempt['transport']['request_seq'] for attempt in row['attempts']}), 3)
        self.assertFalse(row['decoded'])
        self.assertEqual(row['transport']['transport_error'], 'ReadTimeout')
        self.assertFalse(list(client.directory.glob('*.wire-response.private.txt')))

    def test_journal_mutation_and_login_remain_single_send(self):
        client = self.journal()
        self.transport.put.side_effect = requests.ReadTimeout('private-diagnostic')
        for endpoint, request, response in [('/BattleStart', pb.BattleStartRequest(), pb.BattleStartResponse),
                                            ('/LoginUser', pb.LoginUserRequest(), pb.LoginUserResponse)]:
            with self.subTest(endpoint=endpoint):
                before = self.transport.put.call_count
                self.assertIsNone(client.send_request(endpoint, request, response, retries=99))
                self.assertEqual(self.transport.put.call_count - before, 1)
                self.assertEqual(len(client.rows[-1]['attempts']), 1)


if __name__ == '__main__':
    unittest.main()
