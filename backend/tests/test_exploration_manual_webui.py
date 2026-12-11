"""Managed WebController routes remain bounded and correctly typed as writes."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock,patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from assistant_recovery import recovery_descriptor
from assistant_routine_tasks import routine_case
from game_catalog import NameCatalog
from webui import WebController,READ_ONLY


class ManualExplorationWebUITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.catalog=NameCatalog()
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.connector=Mock(side_effect=AssertionError('Unexpected game connection'))
        self.c=WebController(self.catalog,self.connector,Path(self.temp.name));self.addCleanup(self.c.close)
        self.params=dict(quest_id=100041,pack_id=1,expected='a'*64)
    def test_preview_is_offline_exact_and_warns_about_position(self):
        value=self.c.prepare('workflow','exploration_quest',self.params)
        self.assertTrue(value['mutation']);self.assertEqual(value['network_requests_sent'],0)
        self.assertEqual(value['parameters'],self.params);self.assertIn('链尾停止',value['note']);self.assertIn('保留结束位置',value['note'])
        self.connector.assert_not_called()
    def test_manual_resume_is_an_explicit_write_allowed_through_its_original_lock(self):
        self.c.pending_case=dict(name='exploration_quest',evidence=self.temp.name)
        self.c.reconciliation_required=True;self.c.logged_in_at='offline'
        value=self.c.prepare('action','exploration_quest_resume',{})
        self.assertTrue(value['mutation']);self.assertEqual(value['network_requests_sent'],0)
        with patch.object(self.c.pool,'submit')as submit:
            job=self.c.submit(value['intent']);self.assertEqual(job['state'],'running');submit.assert_called_once()
        self.connector.assert_not_called()
    def test_resume_cannot_bypass_an_unrelated_pending_operation(self):
        self.c.pending_case=dict(name='shop_buy',evidence=self.temp.name);self.c.reconciliation_required=True
        with self.assertRaisesRegex(ValueError,'没有可继续'):self.c.prepare('action','exploration_quest_resume',{})
        self.connector.assert_not_called()
    def test_prepared_resume_cannot_continue_a_different_later_pending_chain(self):
        self.c.pending_case=dict(name='exploration_quest',evidence=self.temp.name,parameters=self.params)
        self.c.reconciliation_required=True;self.c.logged_in_at='offline'
        value=self.c.prepare('action','exploration_quest_resume',{})
        self.c.pending_case={**self.c.pending_case,'evidence':self.temp.name+'-different'}
        with patch.object(self.c.pool,'submit')as submit,self.assertRaisesRegex(ValueError,'记录已变化'):
            self.c.submit(value['intent'])
        submit.assert_not_called();self.connector.assert_not_called()
    def test_check_and_resume_do_not_relabel_quest_mutations_as_readonly(self):
        check=self.c.prepare('action','routine_check',{})
        self.assertFalse(check['mutation']);self.assertNotIn('QuestAccept',READ_ONLY);self.assertNotIn('QuestUpdate',READ_ONLY)
        self.assertNotIn('QuestClear',READ_ONLY);self.assertNotIn('SaveUserPosition',READ_ONLY)
        self.assertEqual(self.c.normalize_action('exploration_quest_resume',{}),{})
        with self.assertRaises(ValueError):self.c.normalize_action('exploration_quest_resume',{'quest_value':1})
    def test_descriptor_exposes_exact_manual_continue_action_for_nonbattle_record(self):
        directory=Path(self.temp.name);(directory/'ledger.private.json').write_text('[]',encoding='utf8')
        case=dict(name='exploration_quest',evidence=self.temp.name,parameters=self.params)
        canonical,rows,boundary=routine_case(case)
        self.assertEqual(canonical['name'],'exploration_quest');self.assertEqual(rows,[]);self.assertIsNone(boundary)
        value=recovery_descriptor(case,READ_ONLY)
        self.assertEqual(value['action'],'routine_check');self.assertTrue(value['can_resume']);self.assertEqual(value['resume_action'],'exploration_quest_resume')
    def test_readonly_check_preserves_original_manual_record_until_chain_continuation(self):
        case=dict(name='exploration_quest',evidence=self.temp.name,parameters=self.params)
        self.c.pending_case=case;self.c.reconciliation_required=True
        with patch.object(self.c,'recovery',return_value=dict(operation='routine_tasks')),patch('webui.AssistantService'),patch(
                'assistant_routine_tasks.reconcile_routine',return_value=dict(resolved=True,incomplete=True,remaining=2)):
            result=self.c.reconcile_routine(Mock())
        self.assertTrue(result['continuation_required']);self.assertEqual(self.c.pending_case,case);self.assertTrue(self.c.reconciliation_required)
        self.connector.assert_not_called()
    def test_completed_manual_check_releases_only_after_final_chain_state_is_verified(self):
        self.c.pending_case=dict(name='exploration_quest',evidence=self.temp.name,parameters=self.params)
        self.c.reconciliation_required=True
        with patch.object(self.c,'recovery',return_value=dict(operation='routine_tasks')),patch('webui.AssistantService'),patch(
                'assistant_routine_tasks.reconcile_routine',return_value=dict(resolved=True,incomplete=False,remaining=0)):
            self.c.reconcile_routine(Mock())
        self.assertIsNone(self.c.pending_case);self.assertFalse(self.c.reconciliation_required);self.connector.assert_not_called()


if __name__=='__main__':unittest.main()
