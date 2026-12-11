"""Source-statistics bridge must remain audited independently of wrappers."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from battle_engine.source_statistics import CONTRACT, FILES, validate_source_statistics

ROOT = Path(__file__).resolve().parents[2]


class SourceStatisticsTests(unittest.TestCase):
    def fixture(self, root):
        (root / 'tools').mkdir()
        value = dict(schema=1, contract=CONTRACT, observer='0x060007FC',
                     source_receiver='0x06000EC1 unchanged', source_import='0x06001287 unchanged')
        for key, name in FILES.items():
            shutil.copyfile(ROOT / 'tools' / name, root / 'tools' / name)
            value[key] = hashlib.sha256((root / 'tools' / name).read_bytes()).hexdigest()
        return dict(source_statistics=value)

    def test_all_three_helpers_are_pinned_and_each_drift_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            audit = self.fixture(root)
            self.assertEqual(validate_source_statistics(root, audit), audit['source_statistics'])
            for name in FILES.values():
                path = root / 'tools' / name
                previous = path.read_bytes()
                path.write_bytes(previous + b'\n// drift\n')
                with self.assertRaisesRegex(ValueError, 'helper changed'):
                    validate_source_statistics(root, audit)
                path.write_bytes(previous)

    def test_missing_or_changed_contract_is_not_accepted(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            audit = self.fixture(root)
            for key in ('schema', 'contract', 'observer', 'source_receiver', 'source_import'):
                changed = deepcopy(audit)
                changed['source_statistics'][key] = None
                with self.subTest(key=key), self.assertRaisesRegex(ValueError, 'absent or changed'):
                    validate_source_statistics(root, changed)
            for changed in ({}, {'source_statistics': None}):
                with self.assertRaisesRegex(ValueError, 'absent or changed'):
                    validate_source_statistics(root, changed)

    def test_each_host_rejects_helper_drift_before_reading_or_launching_worker(self):
        from battle_engine import native_pve, permanent, roguelike
        from game_workflows import WorkflowPrecondition
        for module, method, filename in (
                (native_pve, native_pve.validate_host, 'pve-rounds-host.json'),
                (permanent, permanent.validate_field_host, 'permanent-rounds-host.json'),
                (roguelike, roguelike.validate_roguelike_host, 'roguelike-rounds-host.json')):
            with self.subTest(host=filename), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                audit = {'source_statistics': {'schema': 1}}
                (root / filename).write_text(json.dumps(audit), 'utf8')
                # No worker, source-index, client or network is needed: a
                # failed helper guard must stop before any later host IO.
                prerequisite = 'validate_host' if module is permanent else 'validate_initialization_scripts'
                with patch.object(module, prerequisite, return_value={}), \
                     patch('battle_engine.source_statistics.validate_source_statistics',
                           side_effect=ValueError('changed helper')) as guard:
                    with self.assertRaises(WorkflowPrecondition):
                        method(root)
                    guard.assert_called_once_with(module.ROOT, audit)


if __name__ == '__main__':
    unittest.main()
