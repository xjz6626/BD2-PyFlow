"""Data compatibility must never silently authorize a new native battle host."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from battle_engine.compatibility import validate_client_compatibility
from battle_engine.native_pve import CLIENT_SHA


class NativeClientCompatibilityTests(unittest.TestCase):
    def test_unknown_source_is_not_promoted_by_a_readable_hash(self):
        result = validate_client_compatibility('f' * 64)
        self.assertFalse(result['ready'])
        self.assertEqual(result['status'], 'review_required')
        self.assertEqual(result['game_requests_sent'], 0)

    def test_invalid_source_fingerprint_is_rejected(self):
        for value in ('', '../worker.dll', 'x' * 64):
            with self.subTest(value=value), self.assertRaises(ValueError):
                validate_client_compatibility(value)

    def test_all_native_mode_validators_are_required(self):
        names = ['battle_engine.native_pve.validate_host', 'battle_engine.permanent.validate_field_host',
                 'battle_engine.roguelike.validate_roguelike_host', 'battle_engine.totalwar.validate_totalwar_host']
        from contextlib import ExitStack
        with ExitStack() as stack:
            checks = [stack.enter_context(patch(name, return_value={})) for name in names]
            self.assertTrue(validate_client_compatibility(CLIENT_SHA)['ready'])
            for check in checks:
                check.assert_called_once()
            checks[-1].side_effect = ValueError('audit mismatch')
            self.assertFalse(validate_client_compatibility(CLIENT_SHA)['ready'])

    def test_candidate_data_cannot_claim_a_different_source(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / 'client_data.json').write_text(json.dumps(dict(assembly_sha256='f' * 64)), 'utf-8')
            self.assertFalse(validate_client_compatibility(CLIENT_SHA, data_root=root)['ready'])


if __name__ == '__main__':
    unittest.main()
