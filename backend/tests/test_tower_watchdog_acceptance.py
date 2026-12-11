"""Offline acceptance cannot turn explicit abandonment into a finished battle."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from backend.tests import test_field_watchdog_cancellation as source
from backend.tests import test_tower_acceptance_recovery as acceptance
from battle_engine.initialization import INITIALIZATION_PROOF
from webui import READ_ONLY
import protos_pb2 as pb

G=acceptance.G


class RecordedService(source.Service):
    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs);self.rows=[]

    def record(self,name,request,response):
        directory=self.api.client.directory
        index=len(self.rows)+1;prefix=f'{index:03d}-{name}'
        request.seq=2000+index
        (directory/(prefix+'.request.private.pb')).write_bytes(request.SerializeToString())
        (directory/(prefix+'.response.private.pb')).write_bytes(response.SerializeToString())
        self.rows.append(dict(path='/'+name,prefix=prefix,status='returned',decoded=True,
            transport=dict(path='/'+name,request_seq=request.seq,http_status=200,error_type=0)))
        source.save(directory/'ledger.private.json',self.rows)

    def read(self,name,**params):
        result=super().read(name,**params)
        self.record(name,getattr(pb,name+'Request')(**params),result)
        return result

    def mutation(self,name,*,request):
        result=super().mutation(name,request=request)
        copy=getattr(pb,name+'Request')();copy.CopyFrom(request)
        self.record(name,copy,result)
        return result


class TowerWatchdogAcceptanceTests(unittest.TestCase):
    def setUp(self):
        guard=patch('socket.socket',side_effect=AssertionError('Offline acceptance cannot access the game'))
        guard.start();self.addCleanup(guard.stop)

    def create(self,root):
        case,baselines=source.fixture(root/'original')
        directory=root/'acceptance';directory.mkdir()
        label='permanent-tower-20-pack-context-one'
        source.save(directory/(label+'-summary.private.json'),dict(name='tower_battle',job_id='original',state='failed',evidence=case['evidence']))
        source.save(directory/(label+'-job.private.json'),dict(name='tower_battle',id='original',state='failed',evidence=case['evidence']))
        source.save(directory/(label+'-submission.private.json'),dict(name='tower_battle',job_id='original',parameters=case['parameters']))
        terminal=pb.BattleVerifyStateResponse(state=3,team_type=2,
            blue_char_info=[dict(unique_index=1,id=100,inven_index=10,hp=0)],
            red_char_info=[dict(unique_index=2,id=200,hp=10)])
        service=RecordedService(root/'cancel',baselines,terminal=terminal)
        result=source.cancel_permanent(service,case)
        source.save(directory/'cancel-job.private.json',dict(name='permanent_cancel',id='cancel',state='succeeded',
            evidence=str(root/'cancel'),result=result))
        source.save(directory/'cancel-summary.private.json',dict(name='permanent_cancel',job_id='cancel',state='succeeded',
            evidence=str(root/'cancel'),business_mutation_requests=1,recovery=False,reconciliation_required=False,failed_requests=[]))
        source.save(directory/'cancel-submission.private.json',dict(name='permanent_cancel',job_id='cancel',parameters={}))
        return directory,label,service

    def test_exact_terminal_cancel_is_cleanup_and_never_a_completed_battle(self):
        with tempfile.TemporaryDirectory()as temp:
            root=Path(temp);directory,label,_=self.create(root);before=source.hashes(root/'original')
            proof=G.tower_watchdog_cleanup(directory,root,label,READ_ONLY)
            self.assertTrue(proof['cancelled']);self.assertTrue(proof['resolved'])
            self.assertFalse(proof['battle_completed']);self.assertFalse(proof['stage_completed'])
            self.assertIsNone(proof['battle_result']);self.assertEqual(proof['recognition_http_requests'],0)
            with self.assertRaisesRegex(AssertionError,'no exact successful original resume'):
                G.tower_battle_completed(directory,root,label,READ_ONLY)
            self.assertEqual(before,source.hashes(root/'original'))

    def test_changed_source_claim_poststate_or_non_cancel_job_is_never_accepted(self):
        for change in('source','claim','progress','exit','count','completed','wrong_job','unbound'):
            with self.subTest(change=change),tempfile.TemporaryDirectory()as temp:
                root=Path(temp);directory,label,service=self.create(root)
                proofpath=root/'cancel/permanent-tower-cancellation.private.json'
                proof=json.loads(proofpath.read_text('utf8'))
                if change=='source':proof['source_sha256']['native-input.private.json']='changed';source.save(proofpath,proof)
                elif change=='claim':
                    path=Path(proof['cancellation_evidence'])/'cancel-claim.private.json'
                    value=json.loads(path.read_text('utf8'));value['source']='ordinary_exit';source.save(path,value)
                elif change in('progress','exit'):
                    name='EvilCastleTowerInfo'if change=='progress'else'BattleExit'
                    row=next(r for r in reversed(service.rows)if r['path']=='/'+name)
                    value=pb.EvilCastleTowerInfoResponse()if change=='progress'else pb.BattleExitRequest(seq=row['transport']['request_seq'])
                    kind='response'if change=='progress'else'request'
                    (root/'cancel'/(row['prefix']+'.'+kind+'.private.pb')).write_bytes(value.SerializeToString())
                elif change=='count':
                    path=directory/'cancel-summary.private.json';value=json.loads(path.read_text('utf8'))
                    value['business_mutation_requests']=0;source.save(path,value)
                else:
                    path=directory/'cancel-job.private.json';value=json.loads(path.read_text('utf8'))
                    if change=='completed':value['result']['battle_completed']=True
                    elif change=='wrong_job':value['name']='permanent_resume'
                    else:value['result']['original_evidence']=str(root/'another')
                    source.save(path,value)
                with self.assertRaises((AssertionError,ValueError)):
                    G.tower_watchdog_cleanup(directory,root,label,READ_ONLY)

    def test_corrected_source_entry_label_requires_actual_initialization_proof(self):
        for proven in(False,True):
            with self.subTest(proven=proven),tempfile.TemporaryDirectory()as temp:
                root=Path(temp)
                directory,label,original,recovery=acceptance.TowerAcceptanceTests().settled_resume(root,False)
                newlabel='permanent-tower-16-source-playing-one'
                for ending in('summary','submission','job'):
                    (directory/(label+'-'+ending+'.private.json')).rename(directory/(newlabel+'-'+ending+'.private.json'))
                if proven:
                    path=recovery/'native-boundary.private.json';value=json.loads(path.read_text('utf8'))
                    value['source_initialization']=dict(INITIALIZATION_PROOF);source.save(path,value)
                    path=original/'permanent-terminal-source-link.private.json';value=json.loads(path.read_text('utf8'))
                    value['boundary_sha256']=hashlib.sha256((recovery/'native-boundary.private.json').read_bytes()).hexdigest();source.save(path,value)
                    result=G.tower_battle_completed(directory,root,newlabel,READ_ONLY)
                    self.assertTrue(result['battle_completed']);self.assertTrue(result['lost'])
                else:
                    with self.assertRaisesRegex(AssertionError,'playing-flag getter proof'):
                        G.tower_battle_completed(directory,root,newlabel,READ_ONLY)


if __name__=='__main__':unittest.main()
