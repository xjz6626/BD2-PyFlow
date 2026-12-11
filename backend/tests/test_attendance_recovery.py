"""Offline regression for a received sign-in followed by an obsolete stamp."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from assistant_event_recovery import reconcile_received, verify_collection_proof
from assistant_recovery import RecoveryCondition
from webui import READ_ONLY


class ReadAPI:
    def __init__(self, directory=None, **overrides):
        self.calls = []
        self.overrides = overrides
        self.client = NS()
        self.directory = directory
        self.rows = []

    def call(self, name, **parameters):
        if name not in ('AttendanceInfo', 'ServerNowTime', 'EventRewardHistory'):
            raise AssertionError('Recovery attempted a mutation: ' + name)
        self.calls.append(name)
        defaults = dict(AttendanceInfo=pb.AttendanceInfoResponse(),
                        ServerNowTime=pb.ServerNowTimeResponse(server_time=1100),
                        EventRewardHistory=pb.EventRewardHistoryResponse())
        response = self.overrides.get(name, defaults[name])
        if self.directory:
            record(self.directory, self.rows, name, response)
        return response


def record(directory, rows, name, response, request=None, *, http=200):
    prefix = str(len(rows))
    request = request if request is not None else getattr(pb, name + 'Request')()
    (directory / (prefix + '.request.private.pb')).write_bytes(request.SerializeToString())
    if response is not None:
        (directory / (prefix + '.response.private.pb')).write_bytes(response.SerializeToString())
    rows.append(dict(path='/' + name, prefix=prefix, status='returned', decoded=response is not None,
                     transport=dict(http_status=http, error_type=0 if http == 200 else None)))
    (directory / 'ledger.private.json').write_text(json.dumps(rows), encoding='utf-8')


def source(directory, rows=None):
    rows = [] if rows is None else rows
    values = [('EventScheduleInfo', pb.EventScheduleInfoResponse(event_schedule_info=[
                  dict(id=1, event_type=0, is_active=True, start_date=1, end_date=2000)])),
              ('ServerNowTime', pb.ServerNowTimeResponse(server_time=1000)),
              ('AttendanceInfo', pb.AttendanceInfoResponse()),
              ('EventRewardHistory', pb.EventRewardHistoryResponse(history_info=[
                  dict(event_schedule_id=1, event_group_id=3, reward_id=[1, 2, 3])])),
              ('Attendance', pb.AttendanceResponse(attendance_event_reward_obtain_info=[
                  dict(event_schedule_id=1, group_id=3, id=4)])),
              ('AttendanceInfo', pb.AttendanceInfoResponse()),
              ('ServerNowTime', pb.ServerNowTimeResponse(server_time=1001))]
    for name, response in values:
        record(directory, rows, name, response)
    record(directory, rows, 'EventReward', None,
           pb.EventRewardRequest(event_schedule_id=1, reward_group_id=3, reward_id=4), http=404)
    return rows


class AttendanceRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.directory = Path(self.temp.name)
        self.original = self.directory / 'original'
        self.original.mkdir()
        self.rows = source(self.original)
        self.case = dict(name='attendance', parameters={}, evidence=str(self.original))
        self.catalog = NS(tables=NS(rows=lambda name: {}))

    def tearDown(self):
        self.temp.cleanup()

    def reconcile(self, api=None, rows=None):
        return reconcile_received(api or ReadAPI(), self.case, self.catalog, READ_ONLY,
                                  rows=self.rows if rows is None else rows)

    def test_404_stamp_does_not_hide_successful_signin_or_resend_anything(self):
        original = {p.name: p.read_bytes() for p in self.original.iterdir()}
        api = ReadAPI()
        result = self.reconcile(api)
        self.assertTrue(result['resolved'])
        self.assertTrue(result['attendance_receipt_confirmed'])
        self.assertEqual(result['mutation_requests_sent'], 0)
        self.assertEqual(api.calls, ['AttendanceInfo', 'ServerNowTime', 'EventRewardHistory'])
        self.assertFalse(result['acknowledgement_status'][0]['recorded'])
        self.assertEqual(original, {p.name: p.read_bytes() for p in self.original.iterdir()})

    def test_current_record_can_confirm_stamp_without_fabricating_original_reply(self):
        result = self.reconcile(ReadAPI(EventRewardHistory=pb.EventRewardHistoryResponse(history_info=[
            dict(event_schedule_id=1, event_group_id=3, reward_id=[1, 2, 3, 4])])))
        self.assertTrue(result['acknowledgement_status'][0]['recorded'])
        self.assertFalse((self.original / '7.response.private.pb').exists())

    def test_missing_or_undecoded_attendance_receipt_keeps_lock_before_query(self):
        for missing in (False, True):
            rows = deepcopy(self.rows)
            if missing:
                receipt = self.original / '4.response.private.pb'
                saved = receipt.read_bytes()
                receipt.unlink()
            else:
                rows[4]['decoded'] = False
            api = ReadAPI()
            try:
                with self.assertRaises((RecoveryCondition, ValueError)):
                    self.reconcile(api, rows)
                self.assertEqual(api.calls, [])
            finally:
                if missing:
                    receipt.write_bytes(saved)

    def test_unrelated_mutation_or_wrong_acknowledgement_identity_keeps_lock(self):
        for index, field, value in [(4, 'path', '/GachaBuy'), (7, 'path', '/SquareReward')]:
            rows = deepcopy(self.rows)
            rows[index][field] = value
            api = ReadAPI()
            with self.assertRaises(RecoveryCondition):
                self.reconcile(api, rows)
            self.assertEqual(api.calls, [])
        (self.original / '7.request.private.pb').write_bytes(pb.EventRewardRequest(
            event_schedule_id=2, reward_group_id=3, reward_id=4).SerializeToString())
        with self.assertRaises(RecoveryCondition):
            self.reconcile()

    def test_duplicate_or_following_operations_after_unknown_acknowledgement_are_refused(self):
        for extra in (self.rows[7], self.rows[4], self.rows[6]):
            with self.assertRaises(RecoveryCondition):
                self.reconcile(rows=self.rows + [extra])

    def test_missing_original_postcheck_or_regressing_original_clock_is_refused(self):
        with self.assertRaises(RecoveryCondition):
            self.reconcile(rows=self.rows[:5] + self.rows[7:])
        (self.original / '6.response.private.pb').write_bytes(
            pb.ServerNowTimeResponse(server_time=999).SerializeToString())
        with self.assertRaises(RecoveryCondition):
            self.reconcile()

    def test_failed_current_queries_and_regressing_clock_keep_lock_without_resend(self):
        for name in ('AttendanceInfo', 'ServerNowTime', 'EventRewardHistory'):
            api = ReadAPI(**{name: None})
            with self.subTest(name=name), self.assertRaises(RecoveryCondition):
                self.reconcile(api)
            self.assertTrue(all(n in READ_ONLY for n in api.calls))
        with self.assertRaises(RecoveryCondition):
            self.reconcile(ReadAPI(ServerNowTime=pb.ServerNowTimeResponse(server_time=1000)))

    def test_regressing_nonempty_attendance_history_keeps_lock(self):
        for index, times in [(2, [900]), (5, [900, 1001])]:
            (self.original / (str(index) + '.response.private.pb')).write_bytes(
                pb.AttendanceInfoResponse(attendance_time=times).SerializeToString())
        with self.assertRaises(RecoveryCondition):
            self.reconcile(ReadAPI(AttendanceInfo=pb.AttendanceInfoResponse(attendance_time=[800])))

    def test_received_stamp_with_missing_postquery_can_also_be_rechecked_readonly(self):
        self.rows[7].update(decoded=True, transport=dict(http_status=200, error_type=0))
        (self.original / '7.response.private.pb').write_bytes(pb.EventRewardResponse().SerializeToString())
        self.assertTrue(self.reconcile()['resolved'])

    def test_offline_daily_proof_requires_complete_readonly_evidence(self):
        recovery = self.directory / 'recovery'
        recovery.mkdir()
        api = ReadAPI(recovery)
        self.reconcile(api)
        checks = verify_collection_proof(self.original, self.rows, recovery, api.rows, 'attendance')
        self.assertTrue(all(value is True for value in checks.values()))
        self.assertTrue(checks['display_acknowledgements_separated'])
        with self.assertRaises((RecoveryCondition, ValueError)):
            verify_collection_proof(self.original, self.rows, recovery, api.rows[:-1], 'attendance')


if __name__ == '__main__':
    unittest.main()
