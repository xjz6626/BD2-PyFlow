"""Offline finite acceptance recognizes only the exact successful original check."""
from copy import deepcopy
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock,patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb


class LifeAcceptanceRecoveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        script=Path(__file__).resolve().parents[2]/'local-validation/2026-11-17/todo-completion/accept-life.py'
        if not script.is_file():raise unittest.SkipTest('Local finite acceptance script is absent')
        spec=importlib.util.spec_from_file_location('offline_life_recovery',script)
        cls.module=importlib.util.module_from_spec(spec)
        with patch('requests.sessions.Session.request',side_effect=AssertionError('No HTTP in offline proof tests')):
            spec.loader.exec_module(cls.module)
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.directory=self.root/'results';self.directory.mkdir()
        self.evidence=self.root/'evidence';self.evidence.mkdir();self.label='original-investigation'
        def save(name,value):(self.directory/name).write_text(json.dumps(value),'utf8')
        self.api=NS(ROOT=self.root,DIRECTORY=self.directory,READ_ONLY={'PackInGameInfo'},save=save,
            run=Mock(side_effect=AssertionError('Never resend a failed operation')))
        self.patch=patch.object(self.module,'A',self.api);self.patch.start();self.addCleanup(self.patch.stop)
        self.original=dict(state='failed',name='field_talent',job_id='original',evidence='evidence')
        self.params=dict(character=10,pack_id=3009,map_id=30091,object_ids=[],catalyst_budget=2,
            reserve_catalyst=0,expected='a'*64)
        save(self.label+'-summary.private.json',self.original)
        save(self.label+'-submission.private.json',dict(name='field_talent',job_id='original',parameters=dict(self.params,character='10')))
        receipt=pb.TalentSkillUseResponse(is_success=True,talent_skill_info=dict(group_id=614,end_time=106000))
        (self.evidence/'field-talents.private.json').write_text(json.dumps(dict(parameters=self.params,actions=[dict(
            route='TalentSkillUse',status='verified',response=receipt.SerializeToString().hex(),
            context=dict(server_time=100000,plan=dict(class_type=6,group_id=614)))])),'utf8')
        self.proof=dict(id='check',name='field_talent_check',state='succeeded',
            requests=[dict(path='/PackInGameInfo',http_status=200,error_type=0,decoded=True,server_now_time=107000)],
            result=dict(resolved=True,incomplete=False,mutation_requests_sent=0,original_operation='field_talent',
                original_evidence=str(self.evidence),result=dict(resolved=True,class_type=6,
                    investigation_effect=dict(independently_observed_in_pack=False))))
        self.summary=dict(job_id='check',state='succeeded',business_mutation_requests=0)
    def write_proof(self,proof=None,summary=None):
        self.api.save('check-job.private.json',proof or self.proof)
        self.api.save('check-summary.private.json',summary or self.summary)
    def test_successful_original_check_completes_even_after_detection_expired(self):
        self.write_proof();self.assertTrue(self.module.done(self.label))
        note=json.loads((self.directory/(self.label+'-recovered-proof.private.json')).read_text('utf8'))
        self.assertTrue(note['effect_expired_naturally_at_check'])
        self.assertFalse(note['persistent_effect_independently_observed'])
        self.assertEqual(json.loads((self.directory/(self.label+'-summary.private.json')).read_text('utf8')),self.original)
        self.api.run.assert_not_called()
    def test_normalized_equal_indices_do_not_allow_different_original_parameters(self):
        self.write_proof()
        for changes in (dict(character='11'),dict(catalyst_budget=3),dict(object_ids=[1]),dict(expected='b'*64)):
            self.api.save(self.label+'-submission.private.json',dict(name='field_talent',job_id='original',parameters=dict(self.params,**changes)))
            with self.subTest(changes=changes),self.assertRaisesRegex(AssertionError,'evidence mismatch'):
                self.module.done(self.label)
        self.api.run.assert_not_called()
    def test_wrong_evidence_failed_check_business_mutation_or_transport_error_is_rejected(self):
        for kind in ('evidence','failed','mutation','transport','unresolved','operation'):
            proof=deepcopy(self.proof);summary=deepcopy(self.summary)
            if kind=='evidence':proof['result']['original_evidence']=str(self.root/'different')
            elif kind=='failed':proof['state']='failed'
            elif kind=='mutation':summary['business_mutation_requests']=1
            elif kind=='transport':proof['requests'][0]['error_type']=3
            elif kind=='unresolved':proof['result']['resolved']=False
            else:proof['name']='different_check'
            self.write_proof(proof,summary)
            with self.subTest(kind=kind),self.assertRaises(AssertionError):self.module.done(self.label)
        self.api.run.assert_not_called()


if __name__=='__main__':unittest.main()
