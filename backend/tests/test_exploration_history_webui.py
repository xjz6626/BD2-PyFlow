"""Explicit historical exploration selection; zero sockets and no source writes."""
import hashlib
import json
from pathlib import Path
import socket
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock,patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from game_catalog import NameCatalog
from webui import WebController,AssistantCondition

LIVE=Path(__file__).resolve().parents[2]/'local-validation/2026-11-18/webui/live/20261118-060755-180870-b6c987a048bc7fc3'


class ExplorationHistoryWebUITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.catalog=NameCatalog()
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.directory=Path(self.temp.name);self.ident='b'*16
        self.original=self.directory/('20261118-060755-180870-'+self.ident);self.original.mkdir()
        self.child=self.original/'exploration-battle-0001';self.child.mkdir()
        self.connector=Mock(side_effect=AssertionError('Unexpected game connection'))
        self.c=WebController(self.catalog,self.connector,self.directory);self.addCleanup(self.c.close)
        self.c.cache=NS(account='offline-account',data={'wallet':{}},save=lambda:None,invalidate=lambda _:None);self.c.data_version='offline-version'
        self.c.logged_in_at='offline'
        self.parameters=dict(quest_id=100041,pack_id=1,expected='a'*64,
            hunting_limit=dict(stage_id=1,allowed_monster_ids=[204,205,206],max_battles=3,free_rice_cap=0,stacked_rice_cap=3))
        self.journal=dict(schema=1,operation='exploration_quest',account=self.c.cache.account,
            data_version=self.c.data_version,parameters=self.parameters,current=None,status='running',
            battle=dict(status='finished',evidence=str(self.child)))
        self.job=dict(id=self.ident,name='exploration_quest',state='failed',evidence=str(self.original),started_at='offline')
        self.c.jobs[self.ident]=self.job
        self.save()
        self.bound=patch('exploration_battle_recovery._bound',side_effect=lambda service,case:(case,self.journal,self.journal['battle'])).start()
        self.receipts=patch('exploration_battle_recovery._receipts',return_value=4).start()
        self.terminal=patch('assistant_exploration._battle_binding',return_value=dict(battle_result=1)).start()
        self.addCleanup(patch.stopall)
        patch.object(socket,'socket',side_effect=AssertionError('0 HTTP test')).start()
    def save(self):
        (self.original/'exploration-action.private.json').write_text(json.dumps(self.journal),'utf8')
        (self.original/'web-result.private.json').write_text(json.dumps(dict(state='failed',evidence=self.job['evidence'])),'utf8')
    def prepare(self):return self.c.prepare('action','exploration_quest_resume',dict(job_id=self.ident))
    def case(self):return dict(name='exploration_quest',kind='workflow',evidence=str(self.original),
        started_at='offline',parameters=self.parameters,account=self.c.cache.account,data_version=self.c.data_version)
    def test_explicit_history_selects_exact_original_and_freezes_original_budget(self):
        value=self.prepare();case,binding=self.c.exploration_resume_case(self.ident)
        self.assertEqual(case,self.case());self.assertEqual(value['exploration_job_binding'],binding)
        self.assertEqual(case['parameters']['hunting_limit']['stacked_rice_cap'],3)
        self.assertIsNone(self.c.pending_case);self.assertFalse(self.c.reconciliation_required)
        self.assertTrue(value['mutation']);self.assertEqual(value['network_requests_sent'],0)
        self.receipts.assert_called();self.terminal.assert_called();self.connector.assert_not_called()
    def test_unknown_wrong_kind_state_or_name_is_not_discovered_from_a_folder(self):
        for changes in (dict(id='c'*16),dict(name='shop_buy'),dict(state='succeeded'),dict(state='running'),dict(kind='route'),dict(resolved_by='c'*16)):
            with self.subTest(changes=changes):
                self.c.jobs[self.ident]=dict(self.job,**changes)
                with self.assertRaises(ValueError):self.prepare()
        self.c.jobs.clear()
        with self.assertRaises(ValueError):self.prepare()
        self.connector.assert_not_called()
    def test_no_path_budget_or_target_override_is_accepted(self):
        self.assertEqual(self.c.normalize_action('exploration_quest_resume',dict(job_id=self.ident)),dict(job_id=self.ident))
        for value in (dict(evidence=str(self.original)),dict(job_id=self.ident,stacked_rice_cap=4),
                      dict(job_id=self.ident,quest_id=100041),dict(job_id='../source'),dict(job_id=1)):
            with self.subTest(value=value),self.assertRaises(ValueError):self.c.normalize_action('exploration_quest_resume',value)
    def test_changed_account_version_parameters_or_failed_result_is_rejected(self):
        for key,value in (('account','other'),('data_version','other'),('current',dict(route='QuestUpdate'))):
            with self.subTest(key=key):
                old=self.journal[key];self.journal[key]=value;self.save()
                with self.assertRaises(ValueError):self.prepare()
                self.journal[key]=old
        self.save();self.job['parameters']=dict(self.parameters,hunting_limit=dict(self.parameters['hunting_limit'],stacked_rice_cap=4))
        with self.assertRaises(ValueError):self.prepare()
        self.job.pop('parameters');self.save()
        (self.original/'web-result.private.json').write_text(json.dumps(dict(state='succeeded',evidence=str(self.original))),'utf8')
        with self.assertRaises(ValueError):self.prepare()
        self.connector.assert_not_called()
    def test_wrong_job_directory_cannot_be_selected(self):
        for evidence in (str(self.directory),str(self.child),str(self.original)+'-other'):
            with self.subTest(evidence=evidence):
                self.job['evidence']=evidence
                with self.assertRaises(ValueError):self.prepare()
        self.connector.assert_not_called()
    def test_unrelated_pending_lock_cannot_be_bypassed(self):
        for case in (dict(name='shop_buy',evidence=str(self.original)),dict(self.case(),evidence=str(self.child)),
                     dict(self.case(),parameters=dict(self.parameters,pack_id=2))):
            with self.subTest(case=case):
                self.c.pending_case=case;self.c.reconciliation_required=True
                with self.assertRaises(ValueError):self.prepare()
        self.connector.assert_not_called()
    def test_missing_raw_receipts_or_terminal_proof_fails_before_prepare(self):
        for verifier in (self.bound,self.receipts,self.terminal):
            with self.subTest(verifier=verifier):
                previous=verifier.side_effect;verifier.side_effect=ValueError('Changed raw proof')
                with self.assertRaises(ValueError):self.prepare()
                verifier.side_effect=previous
        self.connector.assert_not_called()
    def test_prepared_original_hash_change_stops_before_scheduling(self):
        value=self.prepare();(self.child/'changed.private.json').write_text('{}','utf8')
        with patch.object(self.c.pool,'submit')as submit,self.assertRaisesRegex(ValueError,'证据已变化'):
            self.c.submit(value['intent'])
        submit.assert_not_called();self.connector.assert_not_called()
    def test_worker_rechecks_original_hash_before_connecting(self):
        value=self.prepare();(self.child/'changed.private.json').write_text('{}','utf8')
        self.c.jobs['worker']=dict(id='worker',started_at='offline')
        self.c._run('worker',value)
        self.assertEqual(self.c.jobs['worker']['state'],'failed');self.connector.assert_not_called()
        self.assertIsNone(self.c.pending_case)
    def test_worker_adopts_exact_original_before_connection_and_keeps_it_on_failure(self):
        value=self.prepare();self.c.jobs['worker']=dict(id='worker',started_at='offline')
        self.c._run('worker',value)
        self.connector.assert_called_once();self.assertEqual(self.c.pending_case,self.case())
        self.assertTrue(self.c.reconciliation_required)
        self.assertTrue(self.c.jobs['worker']['reconciliation_required'])
        self.assertEqual(json.loads(self.c.pending_path.read_text('utf8')),self.case())
    def test_finished_child_parent_failure_preserves_precise_case_even_without_assistant_pending(self):
        self.c.pending_case=self.case()
        self.assertTrue(self.c.preserve_exploration_battle_failure(self.original,NS(pending=False)))
        self.assertTrue(self.c.reconciliation_required);self.assertEqual(self.c.pending_case,self.case())
        self.assertEqual(json.loads(self.c.pending_path.read_text('utf8')),self.case())
    def test_resumed_new_parent_failure_keeps_new_205_case_and_original_three_rice_cap(self):
        value=self.prepare();self.c.jobs['worker']=dict(id='worker',started_at='offline')
        observed={}
        def connect(directory,**kwargs):
            directory.mkdir(parents=True)
            client=NS(directory=directory,rows=[],close=Mock(),save=Mock(),reward_responses=[])
            return NS(client=client,call=Mock(side_effect=AssertionError('No HTTP'))),None
        def resume(service,case):
            self.assertEqual(case,self.case());directory=service.api.client.directory
            journal=dict(self.journal,continuation=dict(evidence=str(self.original)),
                battle=dict(status='finished',evidence=str(directory/'exploration-battle-0001'),encounter=dict(monster_id=205)))
            (directory/'exploration-action.private.json').write_text(json.dumps(journal),'utf8')
            service.api.client.exploration_quest_started(self.parameters)
            service.api.client.rows.append(dict(path='/BattleEnd',status='returned',decoded=True,
                transport=dict(http_status=200,error_type=0)))
            observed.update(case=self.c.pending_case,directory=directory)
            self.assertFalse(service.pending)
            raise AssistantCondition('Parent postcheck after the completed 205 child')
        self.connector.side_effect=connect
        with patch('assistant_exploration.resume_quest',side_effect=resume):self.c._run('worker',value)
        self.assertEqual(self.c.jobs['worker']['state'],'failed')
        self.assertTrue(self.c.jobs['worker']['reconciliation_required']);self.assertTrue(self.c.reconciliation_required)
        self.assertEqual(self.c.pending_case,observed['case'])
        self.assertEqual(Path(self.c.pending_case['evidence']),observed['directory'])
        self.assertNotEqual(Path(self.c.pending_case['evidence']),self.original)
        self.assertEqual(self.c.pending_case['parameters']['hunting_limit']['stacked_rice_cap'],3)
        self.assertEqual(self.c.pending_case['resumed_from_job_id'],self.ident)
        self.assertNotIn('resolved_by',self.job)
        self.assertEqual(json.loads(self.c.pending_path.read_text('utf8')),self.c.pending_case)
    def test_success_closes_original_history_button_without_touching_original_evidence(self):
        value=self.prepare();self.c.jobs['worker']=dict(id='worker',started_at='offline')
        before={str(p):p.read_bytes()for p in self.original.rglob('*')if p.is_file()}
        def connect(directory,**kwargs):
            directory.mkdir(parents=True)
            return NS(client=NS(directory=directory,rows=[],close=Mock(),save=Mock(),reward_responses=[])),None
        self.connector.side_effect=connect
        with patch('assistant_exploration.resume_quest',return_value=dict(incomplete=False,resumed=True)):
            self.c._run('worker',value)
        self.assertEqual(self.c.jobs['worker']['state'],'succeeded')
        self.assertEqual(self.job['resolved_by'],'worker');self.assertEqual(self.c.jobs['worker']['resumed_from'],self.ident)
        self.assertIsNone(self.c.pending_case);self.assertFalse(self.c.reconciliation_required)
        self.assertEqual(before,{str(p):p.read_bytes()for p in self.original.rglob('*')if p.is_file()})
        with self.assertRaises(ValueError):self.prepare()
    def test_unfinished_or_different_parent_is_not_adopted(self):
        self.c.pending_case=self.case()
        for changes in (dict(operation='daily_explore'),dict(current=dict(route='QuestUpdate')),
                        dict(battle=dict(status='sending',evidence=str(self.child)))):
            with self.subTest(changes=changes):
                (self.original/'exploration-action.private.json').write_text(json.dumps(dict(self.journal,**changes)),'utf8')
                self.assertFalse(self.c.preserve_exploration_battle_failure(self.original,NS(pending=False)))


@unittest.skipUnless((LIVE/'exploration-action.private.json').is_file(),'Optional immutable actual b6 source')
class ActualExplorationHistoryBindingTests(unittest.TestCase):
    def test_actual_finished_204_binds_without_http_or_modifying_any_original_file(self):
        with tempfile.TemporaryDirectory()as temp,patch.object(socket,'socket',side_effect=AssertionError('0 HTTP audit')):
            catalog=NameCatalog();c=WebController(catalog,Mock(side_effect=AssertionError('No connection')),Path(temp))
            self.addCleanup(c.close)
            j=json.loads((LIVE/'exploration-action.private.json').read_text('utf8'))
            c.cache=NS(account=j['account']);c.data_version=j['data_version']
            result=json.loads((LIVE/'web-result.private.json').read_text('utf8'))
            ident='b6c987a048bc7fc3';c.jobs[ident]=dict(id=ident,name='exploration_quest',state='failed',evidence=result['evidence'],started_at='actual')
            def hashes():return {str(p.relative_to(LIVE)):hashlib.sha256(p.read_bytes()).hexdigest()for p in LIVE.rglob('*')if p.is_file()}
            before=hashes();case,binding=c.exploration_resume_case(ident)
            self.assertEqual(before,hashes());self.assertEqual(case['parameters'],j['parameters'])
            self.assertEqual(case['parameters']['hunting_limit']['stacked_rice_cap'],3)
            self.assertEqual(Path(case['evidence']),LIVE);self.assertEqual(len(binding),64)
            self.assertIsNone(c.pending_case)


if __name__=='__main__':unittest.main()
