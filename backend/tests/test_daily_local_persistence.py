"""Windows file replacement races and zero-send arena startup recovery."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from assistant_daily import DailyExecutionFailure, _save, load_daily_checkpoint, run_daily
from durable_file import replace_file
from game_catalog import NameCatalog
from test_daily_resources_v2 import LocalDailyV2, parameters


def sharing_error(code=5):
    failure = PermissionError('synthetic local file sharing error')
    failure.winerror = code
    return failure


class LocalReplacementTests(unittest.TestCase):
    def test_temporary_windows_denial_retries_only_the_local_replace(self):
        with tempfile.TemporaryDirectory() as d:
            source = Path(d)/'pending.tmp'; target = Path(d)/'pending.json'
            source.write_text('new'); target.write_text('old')
            original = Path.replace; calls = []
            def replace(path, destination):
                calls.append(str(path))
                if len(calls) == 1:
                    self.assertEqual(target.read_text(), 'old')
                    raise sharing_error()
                return original(path, destination)
            with patch.object(Path, 'replace', replace), patch('durable_file.time.sleep') as sleep:
                replace_file(source, target)
            self.assertEqual(target.read_text(), 'new')
            self.assertEqual(len(calls), 2); sleep.assert_called_once_with(.02)

    def test_permanent_windows_denial_is_bounded_and_preserves_both_files(self):
        with tempfile.TemporaryDirectory() as d:
            source = Path(d)/'pending.tmp'; target = Path(d)/'pending.json'
            source.write_text('new'); target.write_text('old')
            with patch.object(Path, 'replace', side_effect=sharing_error(32)) as replace, patch('durable_file.time.sleep'):
                with self.assertRaises(PermissionError):replace_file(source, target)
            self.assertEqual(replace.call_count, 6)
            self.assertEqual(source.read_text(), 'new'); self.assertEqual(target.read_text(), 'old')

    def test_non_windows_or_unrelated_errors_are_not_retried(self):
        for failure in (PermissionError('ordinary permission'), OSError('disk error')):
            with self.subTest(failure=type(failure).__name__), patch.object(Path, 'replace', side_effect=failure) as replace, patch('durable_file.time.sleep') as sleep:
                with self.assertRaises(type(failure)):replace_file(Path('source'), Path('target'))
                replace.assert_called_once(); sleep.assert_not_called()


class ArenaStartupPersistenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.catalog = NameCatalog()

    def interrupted(self, root):
        first = LocalDailyV2(root/'original', self.catalog, arena=3)
        def start(index, *args):
            if index == 2:raise sharing_error()
        first.api.client.arena_match_started = start
        p = parameters('arena', 'daily')
        with self.assertRaises(DailyExecutionFailure):run_daily(first, p)
        return first, p

    def test_callback_failure_keeps_completed_match_and_clears_unstarted_child(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); first, p = self.interrupted(root)
            checkpoint = load_daily_checkpoint(root/'original'); step = checkpoint['steps'][0]
            self.assertEqual(step['status'], 'partial')
            self.assertIsNone(step['arena_state']['current'])
            self.assertEqual(checkpoint['budget']['free_arena_tickets_spent'], 1)
            self.assertFalse(first.pending)
            second = LocalDailyV2(root/'resume', self.catalog, arena=2)
            result = run_daily(second, p, resume_from=root/'original')
            self.assertEqual(result['summary']['free_arena_tickets_spent'], 3)
            self.assertEqual(second.executed, [('arena', dict(tickets=1)), ('arena', dict(tickets=1)), ('daily', {})])

    def test_legacy_partial_startup_is_repaired_only_from_its_empty_journal(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); first, p = self.interrupted(root)
            checkpoint = load_daily_checkpoint(root/'original'); step = checkpoint['steps'][0]
            reset = step['unstarted_child_resets'].pop()
            step['arena_state']['current'] = dict(index=2, evidence=reset['evidence'], tickets=1,
                                                 root_ledger_start=step['operation_start'])
            _save(checkpoint)
            second = LocalDailyV2(root/'resume', self.catalog, arena=2)
            result = run_daily(second, p, resume_from=root/'original')
            self.assertEqual(result['summary']['free_arena_tickets_spent'], 3)
            self.assertEqual(len(result['steps'][0]['arena_state']['completed']), 3)
            self.assertIsNone(result['steps'][0]['arena_state']['current'])


if __name__ == '__main__':unittest.main()
