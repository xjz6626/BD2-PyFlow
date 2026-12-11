"""Finite pair acceptance defaults stay offline and labels cannot resend."""
from copy import deepcopy
import importlib.util
import io
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock,patch


class FieldComboAcceptanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        script=Path(__file__).resolve().parents[2]/'local-validation/2026-11-17/todo-completion/accept-field-research-combo.py'
        if not script.is_file():raise unittest.SkipTest('Finite combination script absent')
        spec=importlib.util.spec_from_file_location('offline_field_combo_acceptance',script);cls.module=importlib.util.module_from_spec(spec)
        with patch('requests.sessions.Session.request',side_effect=AssertionError('Import never sends HTTP')):spec.loader.exec_module(cls.module)
    def panel(self):
        return dict(stale=False,field_talents=dict(available=True,wallet_refresh_available=True,pack_id=1,map_id=123,expected='a'*64,
            research=[dict(id=202,type=1,combo_available=True),dict(id=201,type=1,combo_available=True),dict(id=1,type=0)],
            characters=[dict(index='9007199254740995',class_type=6,cost=3,available=True),
                dict(index='9007199254740993',class_type=6,cost=2,available=True),dict(index='1',class_type=4,cost=1,available=True)]))
    def parameters(self):return self.module.selection(self.panel())[0]
    def job(self):
        p=self.parameters()
        return dict(id='original-combo',name='field_research_talent',state='succeeded',requests=[dict(path='/'+name,http_status=200,error_type=0,decoded=True)for name in ('SaveUserPosition','TalentSkillUse','ServerNowTime','FieldObjectResearch')],
            result=dict(resolved=True,partial=False,incomplete=False,class_type=6,character=p['character'],researched=p['object_id'],catalyst_cost=p['catalyst_budget'],
                completed_goals=['activation','selected_research'],goals_incomplete=[],investigation_effect=dict(receipt_activated=True),
                verification=dict(level='business_postconditions',checks=['single_activation','fixed_target','original_deadline','exact_combined_inventory'])))
    def test_default_and_describe_never_load_live_helpers_or_call_http(self):
        with patch.object(self.module,'helpers',side_effect=AssertionError('No live helper import by default')),patch('requests.sessions.Session.request',side_effect=AssertionError('No HTTP')):
            with patch('sys.stdout',new_callable=io.StringIO):
                self.assertEqual(self.module.main([])['http_requests'],0)
                self.assertEqual(self.module.main(['--describe'])['http_requests'],0)
    def test_selection_uses_current_map_one_real_special_point_and_exact_lowest_cost(self):
        result,reason=self.module.selection(self.panel())
        self.assertIsNone(reason);self.assertEqual(result,dict(character='9007199254740993',pack_id=1,map_id=123,object_id=201,catalyst_budget=2,reserve_catalyst=0,expected='a'*64))
    def test_missing_eligibility_never_guesses_another_map_or_reactivates(self):
        for kind in ('stale','wallet','point','character','snapshot'):
            panel=self.panel();options=panel['field_talents']
            if kind=='stale':panel['stale']=True
            elif kind=='wallet':options['wallet_refresh_available']=False
            elif kind=='point':options['research']=[]
            elif kind=='character':options['characters']=[dict(index='1',class_type=6,cost=2,available=False)]
            else:options['expected']='invalid'
            with self.subTest(kind=kind):
                value,reason=self.module.selection(panel);self.assertIsNone(value);self.assertTrue(reason)
    def test_successful_partial_or_repeated_or_unknown_response_is_not_complete(self):
        for kind in ('partial','extra_activation','wrong_target','http','cost'):
            job=self.job()
            if kind=='partial':job['result']['partial']=True
            elif kind=='extra_activation':job['requests'].append(dict(path='/TalentSkillUse',http_status=200,error_type=0,decoded=True))
            elif kind=='wrong_target':job['result']['researched']+=1
            elif kind=='http':job['requests'][0]['error_type']=3
            else:job['result']['catalyst_cost']+=1
            with self.subTest(kind=kind),self.assertRaises(AssertionError):self.module.completed_job(job,self.parameters(),{'ServerNowTime'})
    def test_original_label_recognition_never_resubmits_and_partial_label_blocks(self):
        with tempfile.TemporaryDirectory()as directory:
            root=Path(directory);api=NS(DIRECTORY=root,READ_ONLY={'ServerNowTime'},run=Mock(side_effect=AssertionError('Never resend')))
            def save(suffix,value):(root/(self.module.LABEL+suffix)).write_text(json.dumps(value),'utf8')
            save('-submission.private.json',dict(name='field_research_talent',job_id='original-combo',parameters=self.parameters()))
            save('-summary.private.json',dict(name='field_research_talent',job_id='original-combo',state='succeeded'))
            save('-job.private.json',self.job())
            self.assertEqual(self.module.prior(api)['state'],'already_completed')
            job=self.job();job['result']['partial']=True;save('-job.private.json',job)
            with self.assertRaises(AssertionError):self.module.prior(api)
            api.run.assert_not_called()
    def test_existing_skipped_label_is_reused_without_another_sync(self):
        with tempfile.TemporaryDirectory()as directory:
            root=Path(directory);value=dict(state='skipped',reason='当前地图无特殊点',business_mutation_requests=0)
            (root/(self.module.LABEL+'-skip.private.json')).write_text(json.dumps(value),'utf8')
            api=NS(DIRECTORY=root,run=Mock(side_effect=AssertionError('Never resend')))
            self.assertEqual(self.module.prior(api),value);api.run.assert_not_called()

    def wrapped_job(self):
        job=self.job();job['result']=dict(completed_mutations=['field_research_talent'],data=job['result'],validation='Original workflow completion')
        return job
    def test_exact_direct_envelope_and_flat_result_prove_the_same_single_pair(self):
        expected=self.module.completed_job(self.job(),self.parameters(),{'ServerNowTime'})
        self.assertEqual(self.module.completed_job(self.wrapped_job(),self.parameters(),{'ServerNowTime'}),expected)
    def test_malformed_nested_hybrid_and_unknown_envelopes_are_rejected(self):
        valid=self.job()['result'];wrapped=self.wrapped_job()['result']
        values=[None,[],dict(data=valid),dict(result=valid),dict(wrapped,unknown=True),dict(wrapped,data=[]),
            dict(wrapped,completed_mutations='field_research_talent'),dict(wrapped,validation=[]),
            dict(wrapped,verification=valid['verification']),dict(wrapped,data=wrapped),dict(valid,data=valid)]
        for value in values:
            job=self.job();job['result']=value
            with self.subTest(value=value),self.assertRaises(AssertionError):self.module.completed_job(job,self.parameters(),{'ServerNowTime'})
    def test_direct_envelope_does_not_hide_partial_missing_checks_or_repeated_activation(self):
        for kind in('partial','incomplete','resolved','checks','check_type','effect','extra_activation','wrong_target','cost'):
            job=self.wrapped_job();data=job['result']['data']
            if kind=='partial':data['partial']=True
            elif kind=='incomplete':data['incomplete']=True
            elif kind=='resolved':data['resolved']=False
            elif kind=='checks':data['verification']['checks']=[]
            elif kind=='check_type':data['verification']['checks']=['single_activation','fixed_target','original_deadline','exact_combined_inventory',False]
            elif kind=='effect':data['investigation_effect']='unchecked'
            elif kind=='extra_activation':job['requests'].append(dict(path='/TalentSkillUse',http_status=200,error_type=0,decoded=True))
            elif kind=='wrong_target':data['researched']+=1
            else:data['catalyst_cost']+=1
            with self.subTest(kind=kind),self.assertRaises(AssertionError):self.module.completed_job(job,self.parameters(),{'ServerNowTime'})
    def test_wrapped_original_label_is_recognized_without_sync_or_send(self):
        with tempfile.TemporaryDirectory()as directory:
            root=Path(directory);api=NS(DIRECTORY=root,READ_ONLY={'ServerNowTime'},run=Mock(side_effect=AssertionError('Never reactivate')))
            for kind,value in(
                ('submission',dict(name='field_research_talent',job_id='original-combo',parameters=self.parameters())),
                ('summary',dict(name='field_research_talent',job_id='original-combo',state='succeeded')),
                ('job',self.wrapped_job())):
                (root/(self.module.LABEL+'-'+kind+'.private.json')).write_text(json.dumps(value),'utf8')
            with patch('requests.sessions.Session.request',side_effect=AssertionError('Recognition never sends HTTP')):
                result=self.module.prior(api)
            self.assertEqual(result['state'],'already_completed');self.assertEqual(result['activation_count'],1)
            api.run.assert_not_called()


if __name__=='__main__':unittest.main()
