"""A lost event round reply can refresh and continue the existing daily budget."""
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch
from types import SimpleNamespace as NS

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from assistant_daily import load_daily_checkpoint, resolve_daily_step, validate_daily_resume, run_daily
from assistant_event_round_cancellation import recover_event_network_recovery
import test_daily_event_round_cancellation as original_tests
from test_daily_event_start_rejection import local_events
from test_event_network_recovery import network_fixture
from test_event_start_rejection import Service, CONTEXT
from webui import WebController


class DailyEventNetworkRecoveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        original_tests.DailyEventRoundCancellationTests.setUpClass.__func__(cls)

    def setUp(self):
        with patch('test_daily_event_round_cancellation.round_fixture', side_effect=network_fixture):
            original_tests.DailyEventRoundCancellationTests.setUp(self)

    def test_refresh_preserves_prior_work_budget_and_opens_a_fresh_remaining_stage(self):
        service=Service(self.root/'refresh',self.baseline,self.wallet,active=True)
        result=recover_event_network_recovery(service,self.case)
        resolved=resolve_daily_step(self.parent,evidence=service.api.client.directory,
            outcome='completed',result=result,battle_source=str(self.source))
        cp=load_daily_checkpoint(self.parent)
        step=next(s for s in cp['steps']if s['name']=='daily_event_battle')
        self.assertEqual(resolved['outcome'],'refreshed')
        self.assertEqual(cp['budget'],self.original['budget'])
        self.assertEqual([r['index']for r in step['event_state']['completed']],[1])
        self.assertEqual([r['index']for r in step['event_state']['refreshed_children']],[2])
        self.assertEqual(step['event_state']['refreshed_children'][0]['spent'],0)
        self.assertIsNone(step['event_state']['current'])
        validate_daily_resume(cp,cp['parameters'],**CONTEXT)
        continuing=local_events(self.root/'continuing',self.catalog)
        continuing.stage_progress=self.progress;continuing.balances[30]=5
        result=run_daily(continuing,cp['parameters'],resume_from=self.parent)
        self.assertEqual(result['summary']['free_event_ap_spent'],6)
        self.assertEqual([p['id']for n,p in continuing.executed if n=='event_battle'],[1,2,3,4,5])
        self.assertTrue((self.root/'continuing'/'event-battle-0003').is_dir())
        self.assertNotIn('home',[n for n,p in continuing.executed])

    def test_webui_refresh_cleans_entry_and_releases_original_daily_lock(self):
        controller=WebController(self.catalog,connector=Mock(side_effect=AssertionError('No HTTP')),evidence=self.root/'ui')
        self.addCleanup(controller.close)
        controller.cache=NS(account=CONTEXT['account'],invalidate=Mock())
        controller.data_version=CONTEXT['data_version']
        controller.persist_pending(dict(self.case,parameters=self.original['parameters']))
        controller.reconciliation_required=True
        preview=controller.prepare('action','combat_check',{})
        self.assertTrue(preview['mutation'])
        self.assertIn('recovery_binding',preview)
        self.assertIn('刷新',preview['label'])
        service=Service(self.root/'check',self.baseline,self.wallet,active=True)
        with patch('webui.AssistantService',return_value=service):
            result=controller.reconcile_combat(service.api)
        self.assertTrue(result['resolved'])
        self.assertFalse(controller.reconciliation_required)
        self.assertIsNone(controller.pending_case)
        self.assertEqual([n for n,p in service.sent],['BattleExit'])
        self.assertEqual(result['daily_resolution']['outcome'],'refreshed')


if __name__=='__main__':unittest.main()
