"""Explicit original-battle cancellation stays bound to its pending case."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from assistant_recovery import recovery_descriptor
from game_catalog import NameCatalog
from webui import WebController, READ_ONLY
from webui_support import permanent_daily_outcome


class PermanentCancelWebUITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalog = NameCatalog()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.connector = Mock(side_effect=AssertionError('Unexpected game connection'))
        self.controller = WebController(self.catalog, self.connector, Path(self.temp.name))
        self.addCleanup(self.controller.close)
        self.case = dict(name='tower_battle', evidence=self.temp.name,
                         parameters=dict(mode=20, stage_index=39))

    def prepare_cancel(self):
        c = self.controller
        c.pending_case = dict(self.case)
        c.reconciliation_required = True
        c.logged_in_at = 'offline'
        with patch.object(c, 'recovery', return_value=dict(operation='permanent', can_cancel=True)):
            return c.prepare('action', 'permanent_cancel', {})

    def test_explicit_cancel_is_a_mutation_and_keeps_original_pending_case(self):
        value = self.prepare_cancel()
        self.assertTrue(value['mutation'])
        self.assertEqual(value['parameters'], {})
        self.assertEqual(value['network_requests_sent'], 0)
        self.assertIn('不结算胜利', value['note'])
        self.assertTrue(value['recovery_binding'])
        self.assertEqual(self.controller.pending_case, self.case)
        self.assertTrue(self.controller.reconciliation_required)
        self.assertNotIn('BattleExit', READ_ONLY)
        self.connector.assert_not_called()

    def test_no_case_and_unverified_or_unrelated_cases_cannot_prepare_cancel(self):
        for recovery in (None, dict(operation='permanent'),
                         dict(operation='permanent', can_cancel=False),
                         dict(operation='arena', can_cancel=True)):
            with self.subTest(recovery=recovery), patch.object(self.controller, 'recovery', return_value=recovery):
                with self.assertRaisesRegex(ValueError, '明确放弃条件'):
                    self.controller.prepare('action', 'permanent_cancel', {})
        self.connector.assert_not_called()

    def test_parameters_cannot_override_battle_identity_or_result(self):
        for parameters in (dict(evidence='other'), dict(battle_result=1), dict(force=True)):
            with self.subTest(parameters=parameters), self.assertRaises(ValueError):
                self.controller.normalize_action('permanent_cancel', parameters)
        self.connector.assert_not_called()

    def test_bound_cancel_can_submit_through_only_its_original_lock(self):
        value = self.prepare_cancel()
        with patch.object(self.controller.pool, 'submit') as submit:
            job = self.controller.submit(value['intent'])
        self.assertEqual(job['name'], 'permanent_cancel')
        self.assertEqual(job['state'], 'running')
        self.assertEqual(self.controller.pending_case, self.case)
        submit.assert_called_once()
        self.connector.assert_not_called()

    def test_a_different_later_case_invalidates_a_prepared_cancel(self):
        value = self.prepare_cancel()
        self.controller.pending_case = dict(self.case, evidence=self.temp.name + '-different')
        with patch.object(self.controller.pool, 'submit') as submit:
            with self.assertRaisesRegex(ValueError, '记录已变化'):
                self.controller.submit(value['intent'])
        submit.assert_not_called()
        self.connector.assert_not_called()

    def test_descriptor_exposes_cancel_as_a_separate_action(self):
        status = dict(can_resume=False, can_cancel=True, cancel_reason='原场达到本地监控边界。')
        with patch('assistant_permanent_recovery.permanent_recovery_status', return_value=status):
            value = recovery_descriptor(self.case, READ_ONLY)
        self.assertEqual(value['action'], 'permanent_check')
        self.assertEqual(value['resume_action'], 'permanent_resume')
        self.assertEqual(value['cancel_action'], 'permanent_cancel')
        self.assertIn('不结算胜利', value['cancel_label'])
        self.assertTrue(value['can_cancel'])
        self.connector.assert_not_called()

    def test_cancel_postcheck_is_skipped_from_every_permanent_entry(self):
        result=dict(resolved=True,cancelled=True,stage_completed=False,battle_completed=False,
            battle_result=None,checks=dict(exact_receipts=True,progress_unchanged=True))
        wrapped=dict(data=result,completed_mutations=['castle_cancel'],validation='Exact direct workflow result')
        for action in('permanent_cancel','permanent_check','permanent_resume'):
            for value in(result,wrapped):
                with self.subTest(action=action,wrapped=value is wrapped):
                    self.assertEqual(permanent_daily_outcome(action,value),'skipped')
        self.assertEqual(permanent_daily_outcome('permanent_check',dict(resolved=True,stage_completed=True)),'completed')

    def test_incomplete_conflicting_or_nonboolean_cancel_never_becomes_completed(self):
        result=dict(resolved=True,cancelled=True,stage_completed=False,battle_completed=False,
            battle_result=None,status='cancelled_rejected_boss',checks=dict(exact_receipts=True))
        for change in(dict(resolved=False),dict(cancelled=1),dict(stage_completed=True),
                dict(stage_completed=0),dict(battle_completed=True),dict(battle_completed=0),
                dict(battle_result=1),dict(stage_cleared=True),dict(defeated=True),dict(checks={}),
                dict(checks={'receipts':1}),dict(partial=True),dict(incomplete=True)):
            with self.subTest(change=change),self.assertRaises(ValueError):
                permanent_daily_outcome('permanent_check',dict(result,**change))
        for key in('resolved','cancelled','stage_completed','battle_completed','battle_result','checks'):
            value=dict(result);value.pop(key)
            for action in('permanent_cancel','permanent_check'):
                with self.subTest(missing=key,action=action),self.assertRaises(ValueError):
                    permanent_daily_outcome(action,value)

    def test_cancel_wrapper_is_exact_not_recursive_or_a_hybrid(self):
        result=dict(resolved=True,cancelled=True,stage_completed=False,battle_completed=False,
            battle_result=None,checks=dict(exact_receipts=True))
        wrapped=dict(data=result,completed_mutations=['castle_cancel'],validation='Exact direct result')
        values=[dict(data=result),dict(wrapped,unknown=True),dict(wrapped,resolved=True),
            dict(wrapped,completed_mutations='castle_cancel'),dict(wrapped,completed_mutations=[1]),
            dict(wrapped,validation=[]),dict(wrapped,data=wrapped)]
        for value in values:
            with self.subTest(value=value),self.assertRaises(ValueError):
                permanent_daily_outcome('permanent_check',value)


if __name__ == '__main__':
    unittest.main()
