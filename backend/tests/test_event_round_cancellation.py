"""Offline raw/typed accepted-round abandonment; no game requests."""
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import protos_pb2 as pb
from assistant_event_round_cancellation import (
    PROOF, STABLE, OBSERVATIONS, event_round_cancellation_candidate,
    event_round_cancellation_status, load_event_round_cancellation,
    recover_event_round_cancellation, verify_event_round_cancellation)
from battle_engine.native_pve import encoded
from test_event_start_rejection import CONTEXT, Service, fixture, record, save


def round_fixture(root, *, polls=3):
    case, baseline, wallet, rows = fixture(root, pack_context=True)
    rows.pop()  # Replace the explicit rejection fixture with a success receipt.
    request = pb.BattleStartRequest.FromString((root/'combat-request-turn-1.private.pb').read_bytes())
    response = pb.BattleStartResponse(battle_random_seed=19,
        blue_char_info=request.blue_char_info, red_char_info=request.red_char_info)
    record(root, rows, 'BattleStart', request, response)
    raw = response.SerializeToString(deterministic=True)
    (root/'combat-received-turn-1.private.pb').write_bytes(raw)
    save(root/'native-boundary.private.json', dict(
        request_sha256=hashlib.sha256(request.SerializeToString(deterministic=True)).hexdigest(),
        response_sha256=hashlib.sha256(raw).hexdigest(), snapshot=dict(teams={})))
    context = json.loads((root/'combat-context.private.json').read_text('utf8'))
    context['pack_context'] = dict(pack_id=11006,
        pack_info=encoded(baseline['PackInfo']), field_objects=encoded(baseline['FieldObjectInfo']),
        field_traps=encoded(baseline['FieldTrapInfo']), pack_state=encoded(baseline['PackInGameInfo']))
    save(root/'combat-context.private.json', context)
    for _ in range(polls):
        record(root, rows, 'BattleVerifyState', pb.BattleVerifyStateRequest(),
               pb.BattleVerifyStateResponse(state=3))
    return case, baseline, wallet, rows


class EventRoundCancellationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.case, self.baseline, self.wallet, self.rows = round_fixture(self.root/'original')

    def service(self, name='cancel', **kwargs):
        return Service(self.root/name, self.baseline, self.wallet, **kwargs)

    def test_accepted_start_and_empty_poll_source_are_bound_without_classifying_rejection(self):
        bundle = load_event_round_cancellation(self.case['evidence'], CONTEXT)
        self.assertEqual(len(bundle['packets']), 24)
        for name in ('event_battle', 'daily_run', 'daily_resume'):
            with self.subTest(name=name):
                case = dict(self.case, name=name)
                self.assertTrue(event_round_cancellation_candidate(case))
                status = event_round_cancellation_status(case)
                self.assertFalse(status['rejected'])
                self.assertFalse(status['battle_completed'])
                self.assertTrue(status['can_cancel'])
        self.assertFalse(event_round_cancellation_candidate(dict(self.case, name='arena')))

    def test_read_only_check_retains_entry_then_cancel_sends_exactly_one_exit(self):
        hashes = load_event_round_cancellation(self.case['evidence'])['hashes']
        check = self.service('check', active=True)
        value = recover_event_round_cancellation(check, self.case)
        self.assertFalse(value['resolved'])
        self.assertTrue(value['cancellation_required'])
        self.assertFalse(value['rejected'])
        self.assertFalse(value['can_resume'])
        self.assertEqual(check.sent, [])
        service = self.service(active=True)
        value = recover_event_round_cancellation(service, self.case, cancel=True)
        verified = verify_event_round_cancellation(self.case['evidence'], service.api.client.directory, context=CONTEXT)
        self.assertTrue(value['resolved'])
        self.assertTrue(value['cancelled'])
        self.assertFalse(value['rejected'])
        self.assertFalse(value['battle_completed'])
        self.assertFalse(value['stage_completed'])
        self.assertIsNone(value['battle_result'])
        self.assertIsNone(value['result'])
        self.assertEqual(value['free_event_ap_spent'], 0)
        self.assertEqual(value['mutation_requests_sent'], 1)
        self.assertEqual(service.sent, [('BattleExit', pb.BattleExitRequest(is_resume_cancel=True))])
        self.assertEqual(len(service.rows), len(OBSERVATIONS)*2+1)
        self.assertNotIn('original_first_start_explicitly_rejected', value['checks'])
        self.assertTrue(value['checks']['original_first_start_acknowledged'])
        self.assertTrue(all(verified['checks'].values()))
        self.assertEqual(hashes, load_event_round_cancellation(self.case['evidence'])['hashes'])

    def test_acknowledged_cancel_recheck_never_sends_a_second_exit(self):
        first = self.service(active=True)
        recover_event_round_cancellation(first, self.case, cancel=True)
        second = self.service('recheck')
        value = recover_event_round_cancellation(second, self.case, cancel=True)
        self.assertTrue(value['resolved'])
        self.assertTrue(value['cancelled'])
        self.assertEqual(value['mutation_requests_sent'], 0)
        self.assertEqual(second.sent, [])
        self.assertEqual(len(second.rows), len(OBSERVATIONS))
        verify_event_round_cancellation(self.case['evidence'], second.api.client.directory)

    def test_inactive_entry_without_cancel_receipt_cannot_be_called_cancelled(self):
        service = self.service()
        value = recover_event_round_cancellation(service, self.case, cancel=True)
        self.assertFalse(value['resolved'])
        self.assertFalse(value['cancelled'])
        self.assertFalse(value['rejected'])
        self.assertEqual(service.sent, [])
        self.assertFalse((service.api.client.directory/PROOF).exists())

    def test_unknown_exit_queries_only_and_cannot_invent_a_successful_cancellation(self):
        first = self.service(active=True, failure='unknown')
        with self.assertRaises(TimeoutError):
            recover_event_round_cancellation(first, self.case, cancel=True)
        second = self.service('recheck')
        value = recover_event_round_cancellation(second, self.case, cancel=True)
        self.assertFalse(value['resolved'])
        self.assertFalse(value['cancelled'])
        self.assertTrue(value['cancellation_already_claimed'])
        self.assertEqual(len(first.sent), 1)
        self.assertEqual(second.sent, [])
        self.assertFalse((second.api.client.directory/PROOF).exists())

    def test_copy_or_postcheck_crashes_recover_successful_exit_without_resending(self):
        for failure in ('postcheck', 'receipt_copy'):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as directory:
                base = Path(directory)
                case, baseline, wallet, _ = round_fixture(base/'original')
                first = Service(base/'cancel', baseline, wallet, active=True, failure=failure)
                with self.assertRaises(TimeoutError):
                    recover_event_round_cancellation(first, case, cancel=True)
                second = Service(base/'recheck', baseline, wallet)
                value = recover_event_round_cancellation(second, case, cancel=True)
                self.assertTrue(value['resolved'])
                self.assertTrue(value['cancelled'])
                self.assertEqual(len(first.sent), 1)
                self.assertEqual(second.sent, [])

    def test_payment_progress_or_nonempty_current_battle_prevents_cancel(self):
        for change in ('payment', 'asset', 'progress', 'battle'):
            with self.subTest(change=change):
                service = self.service(change, active=True, change=change)
                with self.assertRaises(ValueError):
                    recover_event_round_cancellation(service, self.case, cancel=True)
                self.assertEqual(service.sent, [])

    def test_all_six_current_asset_and_deck_baselines_must_match(self):
        for route in STABLE:
            with self.subTest(route=route):
                service = self.service(route, active=True)
                # Unknown protobuf fields are retained too; no broad formatting
                # or partial dictionary comparison may hide asset drift.
                service.baseline = dict(self.baseline)
                service.baseline[route] = type(self.baseline[route]).FromString(
                    self.baseline[route].SerializeToString()+b'\xf8\x7f\x01')
                with self.assertRaises(ValueError):
                    recover_event_round_cancellation(service, self.case, cancel=True)
                self.assertEqual(service.sent, [])

    def test_nonempty_or_inprogress_original_poll_is_not_this_recovery_case(self):
        root = Path(self.case['evidence'])
        row = self.rows[-1]
        path = root/(row['prefix']+'.response.private.pb')
        original = path.read_bytes()
        for state in (pb.BattleVerifyStateResponse(state=1),
                      pb.BattleVerifyStateResponse(state=3, blue_char_info=[dict(id=1,hp=1)])):
            with self.subTest(state=state.state, nonempty=bool(state.blue_char_info)):
                path.write_bytes(state.SerializeToString(deterministic=True))
                with self.assertRaises(ValueError):
                    load_event_round_cancellation(root)
        path.write_bytes(original)

    def test_source_claim_receipt_input_pack_and_boundary_drift_are_rejected(self):
        root = Path(self.case['evidence'])
        paths = ['combat-send-turn-1.private.json', 'combat-received-turn-1.private.pb',
                 'native-input.private.json', 'native-boundary.private.json',
                 'combat-context.private.json']
        for name in paths:
            with self.subTest(name=name):
                path = root/name
                raw = path.read_bytes()
                if name.endswith('.pb'):
                    path.write_bytes(pb.BattleStartResponse(battle_random_seed=999).SerializeToString())
                else:
                    value = json.loads(raw)
                    if name.startswith('combat-send'):
                        value['request_sha256'] = 'wrong'
                    elif name.startswith('native-input'):
                        value['runtime']['mode'] = 999
                    elif name.startswith('native-boundary'):
                        value['response_sha256'] = 'wrong'
                    else:
                        value['pack_context']['pack_id'] = 999
                    save(path, value)
                with self.assertRaises(ValueError):
                    load_event_round_cancellation(root)
                path.write_bytes(raw)

    def test_later_round_or_end_exit_artifacts_cannot_use_first_round_cancellation(self):
        root = Path(self.case['evidence'])
        for name in ('combat-request-turn-2.private.pb', 'combat-received-end.private.pb',
                     'combat-request-exit.private.pb'):
            with self.subTest(name=name):
                path = root/name
                path.write_bytes(b'')
                with self.assertRaises(ValueError):
                    load_event_round_cancellation(root)
                path.unlink()

    def test_forged_result_flags_cannot_replace_raw_successful_cancel_proof(self):
        service = self.service(active=True)
        recover_event_round_cancellation(service, self.case, cancel=True)
        path = service.api.client.directory/PROOF
        proof = json.loads(path.read_text('utf8'))
        for key, value in (('rejected', True), ('battle_completed', True), ('cancelled', False),
                           ('battle_result', 1), ('free_event_ap_spent', 1)):
            with self.subTest(key=key):
                save(path, dict(proof, **{key: value}))
                with self.assertRaises(ValueError):
                    verify_event_round_cancellation(self.case['evidence'], service.api.client.directory)
        save(path, proof)

    def test_account_version_or_requested_stage_mismatch_never_sends(self):
        with self.assertRaises(ValueError):
            load_event_round_cancellation(self.case['evidence'], dict(CONTEXT, account='other'))
        service = self.service(active=True)
        for case in (dict(self.case, data_version='other'),
                     dict(self.case, parameters=dict(uid=1001, id=2))):
            with self.subTest(case=case):
                with self.assertRaises(ValueError):
                    recover_event_round_cancellation(service, case, cancel=True)
                self.assertEqual(service.sent, [])
                self.assertEqual(service.rows, [])


if __name__ == '__main__':
    unittest.main()
