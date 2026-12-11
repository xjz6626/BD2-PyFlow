"""Offline integration of refused event starts, daily accounting and UI locks."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from test_daily_events import LocalEvents
from test_daily_resources_v2 import parameters
from test_event_start_rejection import CONTEXT, PROOF, Service, fixture, save
from assistant_daily import (_digest, _save, load_daily_checkpoint, run_daily,
                             validate_daily_resume, DailyPlanError)
from assistant_daily_events import resolve_event_step
from assistant_event_start_rejection import recover_event_start_rejection
from battle_engine.pve_resume import recovery_status
from game_catalog import NameCatalog
from types import SimpleNamespace as NS
from webui import WebController


def local_events(directory, catalog):
    """Use real daily adapters with two synthetic current event schedules."""
    service = LocalEvents(directory, catalog)
    service.api.client.state_context = dict(CONTEXT)
    for schedule in service.schedules.event_schedule_info:
        schedule.id = {901: 1000, 902: 1001}[schedule.id]
    for hub in service.hubs.event_hub_info:
        for setting in hub.setting_info:
            setting.event_uid[:] = [{901: 1000, 902: 1001}[uid] for uid in setting.event_uid]
    return service


class DailyEventStartRejectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalog = NameCatalog()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.parent = self.root / 'daily'
        initial = local_events(self.parent, self.catalog)
        initial.balances[30] = 6
        initial.fill_stages(normal=14, hard=0)
        initial.stage_progress = {
            ({901: 1000, 902: 1001}[uid], group, stage): type(value).FromString(
                value.SerializeToString())
            for (uid, group, stage), value in initial.stage_progress.items()
        }
        for (uid, _, _), value in initial.stage_progress.items():
            value.event_uid = uid
        initial.stop_after = 'event_battle'
        run_daily(initial, parameters('home', 'daily_event_battle', 'daily'))
        self.progress = deepcopy(initial.stage_progress)
        cp = load_daily_checkpoint(self.parent)
        step = next(s for s in cp['steps'] if s['name'] == 'daily_event_battle')
        self.assertEqual(step['event_ap_spent'], 1)
        self.assertEqual(step['event_state']['next_index'], 2)
        self.source = self.parent / 'event-battle-0002'
        self.case, self.baseline, self.wallet, rows = fixture(self.source)
        state = step['event_state']
        state['current'] = dict(index=2, evidence=str(self.source), name='event_battle',
                                parameters=dict(uid=1001, id=1), cost=1,
                                mini_payment=None, root_ledger_start=len(initial.api.client.rows))
        state['next_index'] = 3
        step['operation_start'] = len(initial.api.client.rows)
        for row in rows:
            initial.api.client.rows.append(dict(row, prefix=self.source.name + '/' + row['prefix'],
                                                event_action_index=2))
        initial.save()
        step.update(status='uncertain', result=dict(error_type='WorkflowFailure'))
        step['result_hash'] = _digest(step['result'])
        cp.update(status='reconciliation_required', phase='daily_event_battle')
        _save(cp)
        self.case.update(name='daily_resume', daily_evidence=str(self.parent),
                         daily_step='daily_event_battle', daily_action='event_battle')
        self.original_checkpoint = (self.parent / 'daily-checkpoint.private.json').read_bytes()
        self.original_cp = load_daily_checkpoint(self.parent)

    def service(self, name='check', **kwargs):
        return Service(self.root / name, self.baseline, self.wallet, **kwargs)

    def recover(self, name='check'):
        service = self.service(name)
        result = recover_event_start_rejection(service, self.case)
        self.assertTrue(result['resolved'])
        self.assertEqual(service.sent, [])
        return service, result

    def resolve(self, service, result):
        return resolve_event_step(load_daily_checkpoint(self.parent),
            evidence=service.api.client.directory, outcome='completed', result=result,
            battle_source=str(self.source))

    def test_refused_start_stays_out_of_completed_and_preserves_budget_and_cursor(self):
        service, result = self.recover()
        previous_step = next(s for s in self.original_cp['steps'] if s['name'] == 'daily_event_battle')
        resolution = self.resolve(service, result)
        cp = load_daily_checkpoint(self.parent)
        step = next(s for s in cp['steps'] if s['name'] == 'daily_event_battle')
        state = step['event_state']
        self.assertEqual(resolution['outcome'], 'rejected')
        self.assertEqual(cp['budget'], self.original_cp['budget'])
        self.assertEqual(cp['initial_free_resources'], self.original_cp['initial_free_resources'])
        self.assertEqual(step['event_ap_spent'], 1)
        self.assertEqual(state['completed'], previous_step['event_state']['completed'])
        self.assertEqual(state['next_index'], 3)
        self.assertIsNone(state['current'])
        self.assertEqual(len(state['rejected_children']), 1)
        rejected = state['rejected_children'][0]
        self.assertEqual((rejected['index'], rejected['outcome'], rejected['spent']), (2, 'rejected', 0))
        self.assertEqual(step['status'], 'partial')
        self.assertEqual(cp['status'], 'paused')
        self.assertEqual(next(s for s in cp['steps'] if s['name'] == 'home'),
                         next(s for s in self.original_cp['steps'] if s['name'] == 'home'))
        self.assertEqual(service.user.event_ap_free, 5)
        self.assertEqual(service.user.event_ap_stack, 0)
        validate_daily_resume(cp, cp['parameters'], **CONTEXT)

    def test_partial_resume_starts_a_fresh_child_and_uses_only_original_remaining_ap(self):
        service, result = self.recover()
        self.resolve(service, result)
        cp = load_daily_checkpoint(self.parent)
        resumed = local_events(self.root / 'continued', self.catalog)
        resumed.stage_progress = deepcopy(self.progress)
        resumed.balances[30] = 5
        value = run_daily(resumed, cp['parameters'], resume_from=self.parent)
        self.assertEqual(value['summary']['free_event_ap_budget'], 6)
        self.assertEqual(value['summary']['free_event_ap_spent'], 6)
        battles = [p for name, p in resumed.executed if name == 'event_battle']
        self.assertEqual([(p['uid'], p['id']) for p in battles], [(1001, i) for i in range(1, 6)])
        self.assertFalse(any(name == 'home' for name, _ in resumed.executed))
        self.assertFalse((self.root / 'continued' / 'event-battle-0002').exists())
        self.assertTrue((self.root / 'continued' / 'event-battle-0003').is_dir())
        final = load_daily_checkpoint(self.root / 'continued')
        step = next(s for s in final['steps'] if s['name'] == 'daily_event_battle')
        self.assertEqual([r['index'] for r in step['event_state']['completed']], [1, 3, 4, 5, 6, 7])
        self.assertEqual([r['index'] for r in step['event_state']['rejected_children']], [2])

    def test_forged_proof_cannot_save_or_clear_current_child(self):
        service, result = self.recover()
        path = service.api.client.directory / PROOF
        proof = json.loads(path.read_text('utf8'))
        for key, value in (('battle_completed', True), ('free_event_ap_spent', 1),
                           ('result', 1), ('resolved', False)):
            with self.subTest(key=key):
                changed = dict(proof, **{key: value})
                save(path, changed)
                with self.assertRaises((DailyPlanError, ValueError)):
                    self.resolve(service, result)
                self.assertEqual((self.parent / 'daily-checkpoint.private.json').read_bytes(),
                                 self.original_checkpoint)
        save(path, proof)

    def test_current_uid_mismatch_cannot_save_even_with_valid_raw_recovery(self):
        service, result = self.recover()
        cp = load_daily_checkpoint(self.parent)
        step = next(s for s in cp['steps'] if s['name'] == 'daily_event_battle')
        step['event_state']['current']['parameters']['uid'] = 999
        _save(cp)
        before = (self.parent / 'daily-checkpoint.private.json').read_bytes()
        with self.assertRaises(DailyPlanError):
            self.resolve(service, result)
        self.assertEqual((self.parent / 'daily-checkpoint.private.json').read_bytes(), before)

    def controller(self):
        controller = WebController(self.catalog, connector=Mock(side_effect=AssertionError('No HTTP')),
                                   evidence=self.root / 'ui')
        self.addCleanup(controller.close)
        controller.cache = NS(account=CONTEXT['account'], invalidate=Mock())
        controller.data_version = CONTEXT['data_version']
        controller.panels = {'events': {'stale': False}}
        controller.persist_pending(deepcopy(self.case))
        controller.reconciliation_required = True
        return controller

    def test_webui_unresolved_keeps_lock_and_original_daily_checkpoint(self):
        controller = self.controller()
        before = controller.pending_path.read_bytes()
        service = self.service(active=True)
        with patch('webui.AssistantService', return_value=service):
            result = controller.reconcile_combat(service.api)
        self.assertFalse(result['resolved'])
        self.assertTrue(result['cancellation_required'])
        self.assertEqual(service.sent, [])
        self.assertEqual(controller.pending_path.read_bytes(), before)
        self.assertEqual(controller.pending_case, self.case)
        self.assertTrue(controller.reconciliation_required)
        controller.cache.invalidate.assert_not_called()
        self.assertFalse(controller.panels['events']['stale'])
        self.assertEqual((self.parent / 'daily-checkpoint.private.json').read_bytes(), self.original_checkpoint)

    def test_webui_resolved_proof_updates_daily_then_releases_lock(self):
        controller = self.controller()
        # Production pending cases carry the complete daily settings here.
        controller.pending_case['parameters']=deepcopy(self.original_cp['parameters'])
        service = self.service()
        with patch('webui.AssistantService', return_value=service):
            result = controller.reconcile_combat(service.api)
        self.assertTrue(result['resolved'])
        self.assertEqual(result['daily_resolution']['outcome'], 'rejected')
        self.assertEqual(service.sent, [])
        self.assertIsNone(controller.pending_case)
        self.assertIsNone(json.loads(controller.pending_path.read_text('utf8')))
        self.assertFalse(controller.reconciliation_required)
        controller.cache.invalidate.assert_called_once()
        self.assertTrue(controller.panels['events']['stale'])
        cp = load_daily_checkpoint(self.parent)
        validate_daily_resume(cp, cp['parameters'], **CONTEXT)

    def test_webui_wrong_child_keeps_lock_before_any_recovery_send(self):
        controller = self.controller()
        cp = load_daily_checkpoint(self.parent)
        step = next(s for s in cp['steps'] if s['name'] == 'daily_event_battle')
        step['event_state']['current']['parameters']['uid'] = 999
        _save(cp)
        before = (self.parent / 'daily-checkpoint.private.json').read_bytes()
        pending = controller.pending_path.read_bytes()
        service = self.service()
        with patch('webui.AssistantService', return_value=service), self.assertRaises(ValueError):
            controller.reconcile_combat(service.api)
        self.assertEqual(service.sent, [])
        self.assertFalse(service.rows)
        self.assertFalse((service.api.client.directory / PROOF).is_file())
        self.assertEqual((self.parent / 'daily-checkpoint.private.json').read_bytes(), before)
        self.assertEqual(controller.pending_path.read_bytes(), pending)
        self.assertTrue(controller.reconciliation_required)
        self.assertIsNotNone(controller.pending_case)
        controller.cache.invalidate.assert_not_called()

    def test_bad_rejection_evidence_is_non_resumable_in_status_instead_of_raising(self):
        self.assertTrue(recovery_status(self.source)['can_resume'])
        ledger = self.source / 'ledger.private.json'
        row = json.loads(ledger.read_text('utf8'))[-1]
        raw_request = self.source / (row['prefix'] + '.request.private.pb')
        raw_request.write_bytes(b'\xff')
        value = recovery_status(self.source)
        self.assertFalse(value['can_resume'])
        self.assertTrue(value['reason'])


if __name__ == '__main__':
    unittest.main()
