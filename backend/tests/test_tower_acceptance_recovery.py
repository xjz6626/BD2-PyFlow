"""Pure offline acceptance gate: cleaning an old rejection is not a tower win."""
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from backend.tests.test_tower_pack_recovery import fixture,Service,write_json
import protos_pb2 as pb
from assistant_field_rejection import recover_tower_start_rejection
from webui import READ_ONLY
from backend.tests import test_tower_source_verification as source_fixture

FILE=Path(__file__).resolve().parents[2]/'local-validation/2026-11-17/todo-completion/accept-tower-audit.py'
spec=importlib.util.spec_from_file_location('tower_gate_test',FILE)
G=importlib.util.module_from_spec(spec);spec.loader.exec_module(G)


class RecordedService(Service):
    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs);self.rows=[]
    def record(self,name,request,response):
        directory=self.api.client.directory
        index=len(self.rows)+1;prefix=f'{index:03d}-{name}'
        request.seq=100+index
        (directory/(prefix+'.request.private.pb')).write_bytes(request.SerializeToString())
        (directory/(prefix+'.response.private.pb')).write_bytes(response.SerializeToString())
        self.rows.append(dict(path='/'+name,prefix=prefix,status='returned',decoded=True,
            transport=dict(path='/'+name,request_seq=request.seq,http_status=200,error_type=0)))
        write_json(directory/'ledger.private.json',self.rows)
    def read(self,name,**params):
        result=super().read(name,**params)
        self.record(name,getattr(pb,name+'Request')(**params),result)
        return result
    def mutation(self,name,*,request):
        result=super().mutation(name,request=request)
        copy=getattr(pb,name+'Request')();copy.CopyFrom(request)
        self.record(name,copy,result)
        return result


class TowerAcceptanceTests(unittest.TestCase):
    def create(self,root,active=False):
        acceptance=root/'acceptance';acceptance.mkdir()
        case,baselines=fixture(root/'original')
        label='permanent-tower-16-one'
        original=dict(name='tower_battle',job_id='old',state='failed',evidence=case['evidence'])
        write_json(acceptance/(label+'-summary.private.json'),original)
        write_json(acceptance/(label+'-submission.private.json'),dict(name='tower_battle',job_id='old',parameters=case['parameters']))
        write_json(acceptance/(label+'-job.private.json'),dict(name='tower_battle',id='old',state='failed',evidence=case['evidence']))
        service=RecordedService(root/'recovery',baselines,active=active)
        result=recover_tower_start_rejection(service,case,cancel=active)
        name='permanent_resume'if active else'permanent_check';stem='cleanup'
        write_json(acceptance/(stem+'-job.private.json'),dict(name=name,id='check',state='succeeded',
            evidence=str(service.api.client.directory),result=result))
        write_json(acceptance/(stem+'-submission.private.json'),dict(name=name,job_id='check',parameters={}))
        write_json(acceptance/(stem+'-summary.private.json'),dict(name=name,job_id='check',state='succeeded',
            evidence=str(service.api.client.directory),business_mutation_requests=len(service.sent),
            recovery=False,reconciliation_required=False,failed_requests=[]))
        return acceptance,label,service

    def test_strict_cleanup_accepts_read_only_or_source_cancel_without_counting_win(self):
        for active in(False,True):
            with self.subTest(active=active),tempfile.TemporaryDirectory()as temp:
                root=Path(temp);directory,label,service=self.create(root,active)
                result=G.tower_rejection_cleanup(directory,root,label,READ_ONLY)
                self.assertFalse(result['stage_completed']);self.assertTrue(result['battle_not_started'])
                self.assertEqual(result['recognition_http_requests'],0)
                self.assertEqual(result['status'],'cancelled_not_started'if active else'rejected_no_effect')
                with self.assertRaisesRegex(AssertionError,'failed tower'):
                    G.tower_battle_completed(directory,root,label,READ_ONLY)

    def test_cleanup_rejects_changed_source_missing_postchecks_or_wrong_exit(self):
        for mode in('source','progress','exit','claim','count'):
            with self.subTest(mode=mode),tempfile.TemporaryDirectory()as temp:
                root=Path(temp);directory,label,service=self.create(root,True)
                proofpath=root/'recovery/permanent-tower-start-recovery.private.json'
                proof=json.loads(proofpath.read_text('utf8'))
                if mode=='source':proof['source_sha256']['native-input.private.json']='wrong';write_json(proofpath,proof)
                elif mode=='progress':
                    row=next(r for r in reversed(service.rows)if r['path']=='/EvilCastleTowerInfo')
                    (root/'recovery'/(row['prefix']+'.response.private.pb')).write_bytes(pb.EvilCastleTowerInfoResponse().SerializeToString())
                elif mode=='exit':
                    row=next(r for r in service.rows if r['path']=='/BattleExit')
                    (root/'recovery'/(row['prefix']+'.request.private.pb')).write_bytes(pb.BattleExitRequest(seq=row['transport']['request_seq']).SerializeToString())
                elif mode=='claim':
                    claimpath=Path(proof['cancellation_evidence'])/'cancel-claim.private.json'
                    claim=json.loads(claimpath.read_text('utf8'));claim['request_sha256']='wrong';write_json(claimpath,claim)
                else:
                    path=directory/'cleanup-summary.private.json';summary=json.loads(path.read_text('utf8'))
                    summary['business_mutation_requests']=0;write_json(path,summary)
                with self.assertRaises(AssertionError):G.tower_rejection_cleanup(directory,root,label,READ_ONLY)

    def test_fresh_label_remains_finite_and_incomplete_submission_is_never_reused(self):
        with tempfile.TemporaryDirectory()as temp:
            directory=Path(temp);label='permanent-tower-16-pack-context-one'
            self.assertFalse(G.tower_battle_completed(directory,directory,label,READ_ONLY))
            write_json(directory/(label+'-submission.private.json'),dict(name='tower_battle',job_id='missing'))
            with self.assertRaisesRegex(AssertionError,'terminal summary'):
                G.tower_battle_completed(directory,directory,label,READ_ONLY)

    def settled_resume(self,base,won=True):
        root,recovery,_=source_fixture.TowerSourceVerificationTests().source_terminal(base,won=won)
        directory=base/'acceptance';directory.mkdir();label='permanent-tower-16-pack-context-one'
        def record(target,actions,start):
            rows=[]
            for i,(name,request,response)in enumerate(actions,1):
                prefix=f'{i:03d}-{name}';request.seq=start+i
                (target/(prefix+'.request.private.pb')).write_bytes(request.SerializeToString())
                (target/(prefix+'.response.private.pb')).write_bytes(response.SerializeToString())
                rows.append(dict(path='/'+name,prefix=prefix,status='returned',decoded=True,
                    transport=dict(path='/'+name,request_seq=request.seq,http_status=200,error_type=0)))
            write_json(target/'ledger.private.json',rows)
        original=[];continued=[]
        for phase,name in(('enter','BattleEnter'),('turn-1','BattleStart'),('end','BattleEnd'),('exit','BattleExit')):
            request=getattr(pb,name+'Request').FromString((root/('combat-request-'+phase+'.private.pb')).read_bytes())
            response=getattr(pb,name+'Response').FromString((root/('combat-received-'+phase+'.private.pb')).read_bytes())
            (original if phase in('enter','turn-1')else continued).append((name,request,response))
        record(root,[('PackInGameInfo',pb.PackInGameInfoRequest(pack_id=3003),pb.PackInGameInfoResponse())]+original,100)
        after=pb.EvilCastleTowerInfoResponse(info=[dict(id=1,battle_mode=16)])if won else pb.EvilCastleTowerInfoResponse()
        record(recovery,continued+[
            ('EvilCastleTowerInfo',pb.EvilCastleTowerInfoRequest(),after),
            ('BattleVerifyState',pb.BattleVerifyStateRequest(),pb.BattleVerifyStateResponse(state=3))],200)
        write_json(directory/(label+'-summary.private.json'),dict(name='tower_battle',job_id='original-job',state='failed',evidence=str(root)))
        write_json(directory/(label+'-submission.private.json'),dict(name='tower_battle',job_id='original-job',parameters=dict(mode=16,stage_index=1)))
        write_json(directory/(label+'-job.private.json'),dict(name='tower_battle',id='original-job',state='failed',evidence=str(root)))
        write_json(directory/'resume-submission.private.json',dict(name='permanent_resume',job_id='resume-job',parameters={}))
        write_json(directory/'resume-summary.private.json',dict(name='permanent_resume',job_id='resume-job',state='succeeded',
            evidence=str(recovery),business_mutation_requests=2,recovery=False,reconciliation_required=False,failed_requests=[]))
        write_json(directory/'resume-job.private.json',dict(name='permanent_resume',id='resume-job',state='succeeded',evidence=str(recovery),
            result=dict(resumed=True,resolved=True,original_evidence=str(root),verified=True,
                verification=dict(level='business_postconditions',checks=['independent_tower_progress']))))
        return directory,label,root,recovery

    def test_same_failed_original_can_finish_once_by_resume_win_or_legal_loss(self):
        for won in(True,False):
            with self.subTest(won=won),tempfile.TemporaryDirectory()as temp:
                base=Path(temp);directory,label,original,_=self.settled_resume(base,won)
                before={p.name:p.read_bytes()for p in original.iterdir()if p.is_file()}
                proof=G.tower_battle_completed(directory,base,label,READ_ONLY)
                self.assertTrue(proof['battle_completed']);self.assertEqual(proof['stage_completed'],won)
                self.assertEqual(proof['lost'],not won);self.assertEqual(proof['original_job_id'],'original-job')
                self.assertEqual(before,{p.name:p.read_bytes()for p in original.iterdir()if p.is_file()})

    def test_resume_does_not_accept_unbound_job_repeated_enter_or_wrong_progress(self):
        for change in('other_original','repeated_enter','win_without_stage','loss_with_stage','unresolved'):
            with self.subTest(change=change),tempfile.TemporaryDirectory()as temp:
                base=Path(temp);directory,label,original,recovery=self.settled_resume(base,change!='loss_with_stage')
                jobpath=directory/'resume-job.private.json';job=json.loads(jobpath.read_text('utf8'))
                if change=='other_original':job['result']['original_evidence']=str(base/'another');write_json(jobpath,job)
                elif change=='unresolved':job['result']['resolved']=False;write_json(jobpath,job)
                elif change=='repeated_enter':
                    rows=json.loads((recovery/'ledger.private.json').read_text('utf8'));prefix='005-BattleEnter'
                    request=pb.BattleEnterRequest.FromString((original/'combat-request-enter.private.pb').read_bytes());request.seq=205
                    (recovery/(prefix+'.request.private.pb')).write_bytes(request.SerializeToString())
                    (recovery/(prefix+'.response.private.pb')).write_bytes((original/'combat-received-enter.private.pb').read_bytes())
                    rows.append(dict(path='/BattleEnter',prefix=prefix,status='returned',decoded=True,
                        transport=dict(path='/BattleEnter',request_seq=205,http_status=200,error_type=0)))
                    write_json(recovery/'ledger.private.json',rows)
                else:
                    value=pb.EvilCastleTowerInfoResponse()if change=='win_without_stage'else pb.EvilCastleTowerInfoResponse(info=[dict(id=1,battle_mode=16)])
                    (recovery/'003-EvilCastleTowerInfo.response.private.pb').write_bytes(value.SerializeToString())
                with self.assertRaises(AssertionError):G.tower_battle_completed(directory,base,label,READ_ONLY)

    def test_direct_workflow_envelope_accepts_a_real_settled_loss_without_replaying(self):
        with tempfile.TemporaryDirectory()as temp:
            base=Path(temp);directory,label,original,recovery=self.settled_resume(base,False)
            # Move the synthetic continuation's wire rows into the original
            # ledger to model one normal uninterrupted direct workflow.
            first=json.loads((original/'ledger.private.json').read_text('utf8'))
            second=json.loads((recovery/'ledger.private.json').read_text('utf8'))
            for row in second:
                old=row['prefix'];name=row['path'].lstrip('/');row['prefix']=f'{len(first)+1:03d}-{name}'
                for kind in('request','response'):
                    (original/(row['prefix']+'.'+kind+'.private.pb')).write_bytes((recovery/(old+'.'+kind+'.private.pb')).read_bytes())
                first.append(row)
            write_json(original/'ledger.private.json',first)
            result=dict(postcheck=dict(verified=True,checks=dict(previous_preserved=True,progress=True)),
                verification=dict(level='business_postconditions',checks=['previous_preserved','progress']))
            write_json(directory/(label+'-job.private.json'),dict(name='tower_battle',id='original-job',state='succeeded',evidence=str(original),
                result=dict(completed_mutations=['field_battle'],data=result,validation='workflow completed')))
            write_json(directory/(label+'-summary.private.json'),dict(name='tower_battle',job_id='original-job',state='succeeded',evidence=str(original),
                business_mutation_requests=4,recovery=False,reconciliation_required=False,failed_requests=[]))
            proof=G.tower_battle_completed(directory,base,label,READ_ONLY)
            self.assertTrue(proof['battle_completed']);self.assertTrue(proof['lost']);self.assertFalse(proof['stage_completed'])


if __name__=='__main__':unittest.main()
