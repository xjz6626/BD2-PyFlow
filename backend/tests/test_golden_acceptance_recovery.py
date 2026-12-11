"""Exact original golden completion recognition, no resubmission or HTTP."""
from copy import deepcopy
import importlib.util
import json
from pathlib import Path
import shutil
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock,patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb


class GoldenAcceptanceRecoveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root=Path(__file__).resolve().parents[2]
        script=root/'local-validation/2026-11-17/todo-completion/accept-permanent.py'
        cls.fixtures=script.parent/'authorized-real-acceptance'
        if not script.is_file()or not(cls.fixtures/'golden-original-seven-costume-resume-job.private.json').is_file():
            raise unittest.SkipTest('Finite real golden evidence absent')
        spec=importlib.util.spec_from_file_location('offline_golden_acceptance',script)
        cls.module=importlib.util.module_from_spec(spec)
        with patch('requests.sessions.Session.request',side_effect=AssertionError('Never HTTP in acceptance recognition')):
            spec.loader.exec_module(cls.module)
        cls.catalog=cls.module.NameCatalog();cls.workspace=root

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.directory=self.root/'results';self.directory.mkdir()
        self.label='permanent-golden-one';self.proof_label='completed-original'
        self.original=self.read(self.fixtures/(self.label+'-summary.private.json'))
        self.submission=self.read(self.fixtures/(self.label+'-submission.private.json'))
        self.proof=self.read(self.fixtures/'golden-original-seven-costume-resume-job.private.json')
        self.summary=self.read(self.fixtures/'golden-original-seven-costume-resume-summary.private.json')
        self.submitted=self.read(self.fixtures/'golden-original-seven-costume-resume-submission.private.json')
        shutil.copytree((self.workspace/self.original['evidence']).resolve(),self.root/'original')
        shutil.copytree((self.workspace/self.proof['evidence']).resolve(),self.root/'recovery')
        self.original['evidence']='original';self.proof['evidence']='recovery';self.summary['evidence']='recovery'
        self.proof['result']['original_evidence']=str(self.root/'original')
        self.api=NS(ROOT=self.root,DIRECTORY=self.directory,READ_ONLY=self.module.A.READ_ONLY,
            save=self.save,run=Mock(side_effect=AssertionError('Never reissue an acceptance label')))
        self.patch=patch.object(self.module,'A',self.api);self.patch.start();self.addCleanup(self.patch.stop)
        self.save(self.label+'-summary.private.json',self.original)
        self.save(self.label+'-submission.private.json',self.submission)
        self.save_proof()

    def read(self,path):return json.loads(path.read_text('utf8'))
    def save(self,name,value):(self.directory/name).write_text(json.dumps(value),'utf8')
    def save_proof(self):
        self.save(self.proof_label+'-job.private.json',self.proof)
        self.save(self.proof_label+'-summary.private.json',self.summary)
        self.save(self.proof_label+'-submission.private.json',self.submitted)
    def done(self):
        with patch('requests.sessions.Session.request',side_effect=AssertionError('Never HTTP in recognition')):
            return self.module.golden_battle_completed(self.catalog)

    def test_exact_successful_original_resume_completes_with_failed_summary_preserved(self):
        old=(self.directory/(self.label+'-summary.private.json')).read_bytes()
        self.assertTrue(self.done())
        note=self.read(self.directory/(self.label+'-recovered-proof.private.json'))
        self.assertEqual(note['original_job_id'],self.original['job_id'])
        self.assertEqual(note['recovery_job_id'],self.proof['id'])
        self.assertEqual(note['recognition_http_requests'],0)
        self.assertTrue(all(note['checks'].values()))
        self.assertEqual((self.directory/(self.label+'-summary.private.json')).read_bytes(),old)
        self.api.run.assert_not_called()

    def test_golden_stage_returns_before_sync_configuration_or_new_battle(self):
        with patch.object(self.module.C,'panel',side_effect=AssertionError('No new sync after exact completion')),\
                patch.object(self.module.C,'go',side_effect=AssertionError('Never another match')):
            self.module.golden(self.catalog)

    def test_wrong_original_wrong_job_failed_transport_and_extra_start_are_rejected(self):
        original_proof=deepcopy(self.proof);original_summary=deepcopy(self.summary);original_submitted=deepcopy(self.submitted)
        for kind in ('evidence','job','failed','unresolved','transport','start','budget','operation'):
            self.proof=deepcopy(original_proof);self.summary=deepcopy(original_summary);self.submitted=deepcopy(original_submitted)
            if kind=='evidence':self.proof['result']['original_evidence']=str(self.root/'other-original')
            elif kind=='job':self.summary['job_id']='another-job'
            elif kind=='failed':self.proof['state']='failed'
            elif kind=='unresolved':self.proof['result']['resolved']=False
            elif kind=='transport':self.proof['requests'][0]['error_type']=3
            elif kind=='start':self.proof['requests'].insert(0,dict(path='/ColosseumBattleStart',http_status=200,error_type=0,decoded=True))
            elif kind=='budget':self.summary['business_mutation_requests']=3
            else:self.submitted['name']='arena_resume'
            self.save_proof()
            with self.subTest(kind=kind),self.assertRaises(AssertionError):self.done()
        self.api.run.assert_not_called()

    def test_typed_post_vp_drift_is_not_replaced_by_a_success_summary(self):
        directory=self.root/'recovery';path=next(directory.glob('*-ColosseumUserInfo.response.private.pb'))
        message=pb.ColosseumUserInfoResponse.FromString(path.read_bytes());message.base_info.vp+=1
        path.write_bytes(message.SerializeToString())
        with self.assertRaisesRegex(AssertionError,'postchecks'):self.done()
        self.api.run.assert_not_called()

    def test_missing_original_start_receipt_never_recognizes_or_submits(self):
        (self.root/'original'/'permanent-002-ColosseumBattleStart-response.private.pb').unlink()
        with self.assertRaisesRegex(AssertionError,'typed receipt'):self.done()
        self.api.run.assert_not_called()


if __name__=='__main__':unittest.main()
