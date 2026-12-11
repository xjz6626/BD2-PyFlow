"""Offline cancellation audit binds typed, raw and public request sequences."""
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location('castle_cancellation_sequence_audit',
    ROOT/'local-validation/2026-11-17/todo-completion/accept-castle-cancellation-audit.py')
AUDIT = importlib.util.module_from_spec(SPEC);SPEC.loader.exec_module(AUDIT)


class CastleCancellationAcceptanceSequenceTests(unittest.TestCase):
    def fixture(self, root):
        rows = [];shown = []
        for index in (1, 2):
            seq = 100+index;prefix = f'{index:03d}-BattleVerifyState'
            (root/(prefix+'.request.private.pb')).write_bytes(pb.BattleVerifyStateRequest(seq=seq).SerializeToString())
            rows.append(dict(path='/BattleVerifyState', prefix=prefix, status='returned', decoded=True,
                transport=dict(path='/BattleVerifyState', request_seq=seq, http_status=200, error_type=0)))
            shown.append(dict(path='/BattleVerifyState', prefix=prefix, request_seq=seq,
                http_status=200, error_type=0, decoded=True))
        (root/'ledger.private.json').write_text(json.dumps(rows), 'utf8')
        return dict(root=root, job=dict(requests=shown)), rows

    def test_valid_distinct_sequences_are_bound_to_typed_requests(self):
        with tempfile.TemporaryDirectory() as temp:
            data, _ = self.fixture(Path(temp))
            self.assertEqual(AUDIT.transport_sequences(data), [101, 102])

    def test_typed_sequence_drift_or_public_identity_drift_is_rejected(self):
        for change in ('typed', 'public_sequence', 'public_prefix', 'public_path'):
            with self.subTest(change=change), tempfile.TemporaryDirectory() as temp:
                root=Path(temp);data, _ = self.fixture(root)
                if change == 'typed':
                    (root/'002-BattleVerifyState.request.private.pb').write_bytes(pb.BattleVerifyStateRequest(seq=999).SerializeToString())
                else:
                    key={'public_sequence':'request_seq','public_prefix':'prefix','public_path':'path'}[change]
                    data['job']['requests'][1][key] = 999 if key == 'request_seq' else 'different'
                with self.assertRaises(AssertionError):AUDIT.transport_sequences(data)

    def test_repeated_decreasing_boolean_or_nonpositive_sequences_are_rejected(self):
        for seq in (101, 100, 0, -1, True):
            with self.subTest(seq=seq), tempfile.TemporaryDirectory() as temp:
                root=Path(temp);data, rows = self.fixture(root)
                rows[1]['transport']['request_seq'] = seq
                data['job']['requests'][1]['request_seq'] = seq
                (root/'ledger.private.json').write_text(json.dumps(rows), 'utf8')
                with self.assertRaises(AssertionError):AUDIT.transport_sequences(data)


if __name__ == '__main__':unittest.main()
