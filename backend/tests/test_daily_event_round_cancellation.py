"""An abandoned accepted round cannot count as a daily win or spend AP."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock,patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from assistant_daily import _save,load_daily_checkpoint,run_daily,resolve_daily_step,validate_daily_resume,_digest
from assistant_event_round_cancellation import recover_event_round_cancellation
from test_daily_event_start_rejection import local_events
from test_daily_resources_v2 import parameters
from test_event_round_cancellation import round_fixture
from test_event_start_rejection import Service,CONTEXT
from game_catalog import NameCatalog
from types import SimpleNamespace as NS
from webui import WebController


class DailyEventRoundCancellationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.catalog=NameCatalog()

    def setUp(self):
        temporary=tempfile.TemporaryDirectory();self.addCleanup(temporary.cleanup)
        self.root=Path(temporary.name);self.parent=self.root/'daily'
        initial=local_events(self.parent,self.catalog);initial.balances[30]=6
        initial.fill_stages(normal=14,hard=0)
        initial.stage_progress={({901:1000,902:1001}[u],g,i):deepcopy(v) for (u,g,i),v in initial.stage_progress.items()}
        for (uid,_,_),value in initial.stage_progress.items():value.event_uid=uid
        initial.stop_after='event_battle'
        run_daily(initial,parameters('home','daily_event_battle','daily'))
        self.progress=deepcopy(initial.stage_progress)
        cp=load_daily_checkpoint(self.parent)
        step=next(s for s in cp['steps']if s['name']=='daily_event_battle')
        self.source=self.parent/'event-battle-0002'
        self.case,self.baseline,self.wallet,rows=round_fixture(self.source)
        step['event_state'].update(current=dict(index=2,evidence=str(self.source),name='event_battle',
            parameters=dict(uid=1001,id=1),cost=1,mini_payment=None,root_ledger_start=len(initial.api.client.rows)),next_index=3)
        step['operation_start']=len(initial.api.client.rows)
        for row in rows:initial.api.client.rows.append(dict(row,prefix=self.source.name+'/'+row['prefix'],event_action_index=2))
        initial.save();step.update(status='uncertain',result=dict(error_type='WorkflowFailure'))
        step['result_hash']=_digest(step['result']);cp.update(status='reconciliation_required',phase=step['name']);_save(cp)
        self.case.update(name='daily_resume',daily_evidence=str(self.parent),daily_step=step['name'],daily_action='event_battle')
        self.original=deepcopy(cp)

    def test_cancelled_round_preserves_prior_work_and_resumes_fresh_with_remaining_ap(self):
        service=Service(self.root/'cancel',self.baseline,self.wallet,active=True)
        result=recover_event_round_cancellation(service,self.case,cancel=True)
        resolved=resolve_daily_step(self.parent,evidence=service.api.client.directory,outcome='completed',result=result,battle_source=str(self.source))
        cp=load_daily_checkpoint(self.parent);step=next(s for s in cp['steps']if s['name']=='daily_event_battle')
        self.assertEqual(resolved['outcome'],'cancelled')
        self.assertEqual(cp['budget'],self.original['budget'])
        self.assertEqual([r['index']for r in step['event_state']['completed']],[1])
        self.assertEqual([r['index']for r in step['event_state']['cancelled_children']],[2])
        self.assertNotIn('rejected_children',step['event_state'])
        self.assertEqual(step['event_state']['cancelled_children'][0]['spent'],0)
        self.assertIsNone(step['event_state']['current']);self.assertEqual(step['event_state']['next_index'],3)
        validate_daily_resume(cp,cp['parameters'],**CONTEXT)
        continuing=local_events(self.root/'continuing',self.catalog)
        continuing.stage_progress=self.progress;continuing.balances[30]=5
        result=run_daily(continuing,cp['parameters'],resume_from=self.parent)
        self.assertEqual(result['summary']['free_event_ap_spent'],6)
        self.assertEqual([p['id']for n,p in continuing.executed if n=='event_battle'],[1,2,3,4,5])
        self.assertTrue((self.root/'continuing'/'event-battle-0003').is_dir())
        self.assertNotIn('home',[n for n,p in continuing.executed])

    def test_webui_read_only_check_keeps_lock_until_source_cancel_proof_is_accounted(self):
        controller=WebController(self.catalog,connector=Mock(side_effect=AssertionError('No HTTP')),evidence=self.root/'ui')
        self.addCleanup(controller.close)
        controller.cache=NS(account=CONTEXT['account'],invalidate=Mock());controller.data_version=CONTEXT['data_version']
        pending=dict(self.case,parameters=self.original['parameters']);controller.persist_pending(pending)
        controller.reconciliation_required=True
        service=Service(self.root/'check',self.baseline,self.wallet,active=True)
        with patch('webui.AssistantService',return_value=service):result=controller.reconcile_combat(service.api)
        self.assertFalse(result['resolved']);self.assertTrue(controller.reconciliation_required)
        self.assertEqual(controller.pending_case,pending);self.assertEqual(service.sent,[])
        cancelled=Service(self.root/'cancel',self.baseline,self.wallet,active=True)
        recover_event_round_cancellation(cancelled,self.case,cancel=True)
        current=Service(self.root/'postcheck',self.baseline,self.wallet)
        with patch('webui.AssistantService',return_value=current):result=controller.reconcile_combat(current.api)
        self.assertTrue(result['resolved']);self.assertFalse(controller.reconciliation_required)
        self.assertIsNone(controller.pending_case);self.assertEqual(current.sent,[])
        self.assertEqual(result['daily_resolution']['outcome'],'cancelled')


if __name__=='__main__':unittest.main()
