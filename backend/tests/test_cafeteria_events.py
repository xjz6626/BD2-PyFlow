"""Offline replay of the two 2.40.16 cafeteria income receipts."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from assistant_daily_rewards import cafeteria_details
from assistant_event_recovery import reconcile_received, verify_collection_proof
from assistant_service import AssistantService
from captured_api import CapturedAPI, ProtocolMismatch
from game_catalog import NameCatalog
from game_workflows import WorkflowFailure
from webui import READ_ONLY


SAMPLES = json.loads((Path(__file__).parent / 'fixtures/cafeteria_2_40_16.json').read_text('utf-8'))


class Client:
    state_context = {}
    login_context = {}

    def __init__(self, values):
        self.values = list(values)
        self.calls = []

    def send_request(self, path, request, response_type, **kwargs):
        self.calls.append(path)
        name, value = self.values.pop(0)
        if path != '/' + name or kwargs['retries'] != 1:
            raise AssertionError((path, name, kwargs))
        if isinstance(value, Exception):
            raise value
        return value


class CafeteriaEventsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalog = NameCatalog()

    def original(self, sample):
        return [(r['path'][1:], getattr(pb, r['path'][1:] + 'Response').FromString(
            bytes.fromhex(r['response_hex']))) for r in sample['rows']]

    def postqueries(self, sample):
        original = self.original(sample)
        post = pb.CafeteriaInfoResponse()
        post.CopyFrom(original[0][1])
        receipt = original[-1][1]
        post.cafeteria_info.reward_receipt_time = receipt.reward_receipt_time
        post.cafeteria_info.daily_npc_reward_currency_count = receipt.daily_npc_reward_currency_count
        threshold = next(iter(self.catalog.tables.rows('CafeteriaDefaultTable').values())).cafeteriaNoteConditionValue
        notes = pb.CafeteriaRegularCostumeNoteInfoResponse(regular_costume_info=[
            dict(costume_id=post.cafeteria_info.daily_regular_costume_id[0], serve_count=threshold)])
        return [('CafeteriaInfo', post), ('CafeteriaInfo', post), ('CafeteriaRegularCostumeNoteInfo', notes)]

    def evidence(self, directory, values):
        rows = []
        for i, (name, response) in enumerate(values):
            prefix = str(i)
            (directory / (prefix + '.request.private.pb')).write_bytes(getattr(pb, name + 'Request')().SerializeToString())
            (directory / (prefix + '.response.private.pb')).write_bytes(response.SerializeToString())
            rows.append(dict(path='/' + name, prefix=prefix, status='returned', decoded=True,
                             transport=dict(http_status=200, error_type=0)))
        (directory / 'ledger.private.json').write_text(json.dumps(rows), encoding='utf-8')
        return rows

    def test_real_receipts_execute_income_regular_and_notebook_postchecks(self):
        for sample in SAMPLES:
            with self.subTest(source=sample['source']):
                original = self.original(sample)
                queries = self.postqueries(sample)
                post, notes = queries[-2][1], queries[-1][1]
                waiting = cafeteria_details(post, notes, self.catalog.tables)['waiting']
                regular = pb.CafeteriaInfoResponse()
                regular.CopyFrom(post)
                regular.cafeteria_info.rewarded_daily_regular_costume_id.extend(waiting)
                received = pb.CafeteriaRegularCostumeNoteInfoResponse()
                received.CopyFrom(notes)
                received.regular_costume_info[0].is_received_reward = True
                values = original + queries + [
                    ('CafeteriaRegularCostumeInteractionAllReward', pb.CafeteriaRegularCostumeInteractionAllRewardResponse(rewarded_costume_id=waiting)),
                    ('CafeteriaInfo', regular), ('CafeteriaRegularCostumeNoteInfo', notes),
                    ('CafeteriaRegularCostumeNoteAllReward', pb.CafeteriaRegularCostumeNoteAllRewardResponse(reward_received_costume_id=[notes.regular_costume_info[0].costume_id])),
                    ('CafeteriaRegularCostumeNoteInfo', received)]
                client = Client(values)
                service = AssistantService(CapturedAPI(client), self.catalog)
                service.run('cafeteria', {})
                self.assertEqual(service.completed, ['cafeteria_income', 'cafeteria_regular', 'cafeteria_notes'])
                self.assertFalse(service.pending)
                self.assertFalse(client.values)
                self.assertEqual(client.calls.count('/CafeteriaCumulativeReward'), 1)
                self.assertEqual(original[-1][1].daily_npc_reward_currency_count, 20)

    def test_real_receipts_recover_with_unclaimed_regular_and_notebook_rewards(self):
        for sample in SAMPLES:
            with self.subTest(source=sample['source']), tempfile.TemporaryDirectory() as temp:
                directory = Path(temp)
                rows = []
                for i, row in enumerate(sample['rows']):
                    prefix = str(i)
                    for kind in ('request', 'response'):
                        (directory / (prefix + '.' + kind + '.private.pb')).write_bytes(bytes.fromhex(row[kind + '_hex']))
                    rows.append(dict(path=row['path'], prefix=prefix, status=row['status'],
                                     decoded=row['decoded'], transport=row['transport']))
                (directory / 'ledger.private.json').write_text(json.dumps(rows), encoding='utf-8')
                queries = self.postqueries(sample)
                client = Client(queries)
                result = reconcile_received(CapturedAPI(client), dict(name='cafeteria', evidence=str(directory)), self.catalog, READ_ONLY)
                self.assertTrue(result['resolved'])
                self.assertEqual(result['completed'], ['cafeteria_income'])
                self.assertEqual(result['mutation_requests_sent'], 0)
                self.assertTrue(result['result']['regular']['waiting'])
                self.assertTrue(result['result']['regular']['note_ready'])
                self.assertEqual(client.calls, ['/' + n for n, _ in queries])
                recovery = directory / 'recovery'
                recovery.mkdir()
                recovered = self.evidence(recovery, queries)
                proof = verify_collection_proof(directory, rows, recovery, recovered, 'cafeteria')
                self.assertTrue(all(proof.values()))

    def test_income_still_requires_advanced_postquery_time(self):
        for recovering in (False, True):
            with self.subTest(recovering=recovering), tempfile.TemporaryDirectory() as temp:
                original = self.original(SAMPLES[0])
                values = [('CafeteriaInfo', original[0][1])]
                client = Client(values if recovering else original + values)
                if recovering:
                    directory = Path(temp)
                    self.evidence(directory, original)
                    run = lambda: reconcile_received(CapturedAPI(client), dict(name='cafeteria', evidence=str(directory)), self.catalog, READ_ONLY)
                else:
                    service = AssistantService(CapturedAPI(client), self.catalog)
                    run = lambda: service.run('cafeteria', {})
                with self.assertRaisesRegex(WorkflowFailure, 'Cafeteria receipt time post-state'):
                    run()
                self.assertEqual(client.calls[-1], '/CafeteriaInfo')
                self.assertEqual(client.calls.count('/CafeteriaCumulativeReward'), 0 if recovering else 1)

    def test_income_postquery_errors_are_propagated(self):
        client = Client(self.original(SAMPLES[0]) + [('CafeteriaInfo', RuntimeError('postquery unavailable'))])
        service = AssistantService(CapturedAPI(client), self.catalog)
        with self.assertRaisesRegex(WorkflowFailure, 'CafeteriaCumulativeReward post-state query') as raised:
            service.run('cafeteria', {})
        self.assertEqual(str(raised.exception.__cause__), 'postquery unavailable')
        self.assertTrue(service.pending)
        self.assertFalse(service.completed)

    def test_unrecognized_fields_still_fail_strict_parsing(self):
        payload = bytes.fromhex(SAMPLES[0]['rows'][-1]['response_hex']) + b'\x20\x01'
        with self.assertRaisesRegex(ProtocolMismatch, 'unknown-field'):
            CapturedAPI(None).parse_response('CafeteriaCumulativeReward', payload)


if __name__ == '__main__':
    unittest.main()
