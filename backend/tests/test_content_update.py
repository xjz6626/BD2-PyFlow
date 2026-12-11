"""The updater must observe a healthy new process before reporting success."""
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock,patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import runtime_content as rt
import content_update as update
from game_catalog import NameCatalog
from webui import WebController,create_app


class ContentDeploymentTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        for name,value in (('STORE',self.root),('POINTER',self.root/'active.private.json')):
            p=patch.object(rt,name,value);p.start();self.addCleanup(p.stop)
        self.job='a'*16
        self.server=dict(port=8772,listen_host='0.0.0.0',instance='old-process',process_id=12345)
        self.previous=dict(candidate='b'*16,manifest_sha256='b'*64)
        self.target=dict(candidate='c'*16,manifest_sha256='c'*64,previous=self.previous)
        self.history=self.root/'history.private.json'
        update.write(rt.POINTER,self.target)
        self.spawner=patch.object(update.subprocess,'Popen',return_value=NS(pid=23456)).start()
        self.addCleanup(patch.stopall)
        self.manifest=dict(id='c'*16,app_version='2.39.10',bundle_version='20261118162058')

    def arm(self):
        with patch.object(rt,'verify_bundle',return_value=(self.root,self.manifest)):
            return update.arm(job_id=self.job,history=self.history,server=self.server,
                              previous=self.previous,validation='prepared')

    def session(self,*,fail_target=False,fail_rollback=False):
        session=Mock()
        self.restarts=[]
        loaded_pointer=self.previous
        def restart(args,**kw):
            nonlocal loaded_pointer
            self.assertNotEqual(kw['stdout'],update.subprocess.PIPE)
            self.assertFalse(kw['stdout'].closed)
            self.restarts.append(args)
            loaded_pointer=rt.read_pointer()
            return NS(returncode=0,stdout=b'')
        def get(url,**kw):
            pointer=rt.read_pointer()
            new=bool(self.restarts)
            wrong=(loaded_pointer==self.target and fail_target or loaded_pointer==self.previous and fail_rollback)
            meta=dict(source_changed=False,service_instance='new-process' if new else 'old-process',
                process_id=23456 if new else 12345,
                loaded_content=dict(candidate=None if wrong else loaded_pointer['candidate'],
                                    manifest_sha256=loaded_pointer['manifest_sha256']))
            state=dict(active=None,background_active=None,content_adapter=dict(active=pointer['candidate'],
                restart_required=wrong or loaded_pointer!=pointer))
            response=Mock();response.json.return_value=meta if url.endswith('/api/meta') else state
            return response
        session.get.side_effect=get
        clock=iter(range(0,10000,10))
        return session,restart,lambda:next(clock)

    def run_worker(self,**kw):
        session,restart,clock=self.session(**kw)
        with patch('requests.Session',return_value=session),patch.object(update.subprocess,'run',side_effect=restart), \
             patch.object(update.shutil,'which',return_value='pwsh'),patch.object(update.time,'sleep'), \
             patch.object(update.time,'monotonic',side_effect=clock):
            update.run_worker(self.job)
        session.close.assert_called_once()
        self.assertFalse(session.trust_env)
        return update.read()

    def test_handoff_is_pending_and_success_requires_restarted_loaded_process(self):
        self.arm()
        self.assertEqual(update.public_status()['stage'],'armed')
        self.assertTrue(update.public_status()['pending'])
        self.assertNotIn('server',update.public_status())
        self.assertNotIn('previous_pointer',update.public_status())
        self.assertIsNone(update.public_status(self.root/'other-history.json'))
        update.release(self.job)
        result=self.run_worker()
        self.assertEqual(result['stage'],'succeeded')
        self.assertEqual(len(self.restarts),1)
        self.assertEqual(self.restarts[0][-2:],['-ExpectedProcessId','12345'])
        self.assertEqual(rt.read_pointer(),self.target)

    def test_failed_loaded_target_restores_previous_pointer_and_restarts_it(self):
        self.arm();update.release(self.job)
        result=self.run_worker(fail_target=True)
        self.assertEqual(result['stage'],'failed')
        self.assertTrue(result['rollback_loaded'])
        self.assertEqual(rt.read_pointer(),self.previous)
        self.assertEqual(len(self.restarts),2)

    def test_failed_rollback_is_not_reported_as_loaded(self):
        self.arm();update.release(self.job)
        result=self.run_worker(fail_target=True,fail_rollback=True)
        self.assertEqual(result['stage'],'failed')
        self.assertFalse(result['rollback_loaded'])
        self.assertFalse(update.public_status()['pending'])

    def test_cannot_start_worker_or_repeat_pending_update(self):
        with patch.object(update.subprocess,'Popen',side_effect=OSError('private diagnostic')):
            with self.assertRaises(ValueError):self.arm()
        self.assertEqual(rt.read_pointer(),self.previous)
        self.assertEqual(update.read()['stage'],'failed')
        update.write(rt.POINTER,self.target)
        self.arm()
        with patch.object(update.shutil,'which',return_value='pwsh'):
            with self.assertRaisesRegex(ValueError,'上一项'):update.ensure_available(self.server)
        self.assertNotIn('private diagnostic',str(update.public_status()))

    def test_interrupted_parent_handoff_restores_previous_version(self):
        self.arm() # Never release: the parent did not durably finish its job.
        result=self.run_worker()
        self.assertEqual(result['stage'],'failed')
        self.assertTrue(result['rollback_loaded'])
        self.assertEqual(rt.read_pointer(),self.previous)

    def test_modified_pointer_is_never_overwritten_by_rollback(self):
        unexpected=dict(candidate='d'*16)
        update.write(rt.POINTER,unexpected)
        with self.assertRaises(ValueError):update.restore_pointer(self.target,self.previous)
        self.assertEqual(rt.read_pointer(),unexpected)

    def test_loaded_checks_candidate_manifest_source_and_restart_state(self):
        meta=dict(source_changed=False,loaded_content=dict(candidate='c'*16,manifest_sha256='c'*64))
        state=dict(content_adapter=dict(active='c'*16,restart_required=False))
        self.assertTrue(update.loaded(meta,state,self.target))
        meta['loaded_content']['manifest_sha256']='wrong'
        self.assertFalse(update.loaded(meta,state,self.target))
        meta['loaded_content']['manifest_sha256']='c'*64
        meta['source_changed']=True
        self.assertFalse(update.loaded(meta,state,self.target))

    def test_webui_scan_apply_handoff_blocks_actions_until_new_process_confirms_loading(self):
        import re
        import content_adapter as adapter
        from game_catalog import NameCatalog
        from webui import WebController,create_app
        update.write(rt.POINTER,self.previous)
        connector=Mock(side_effect=AssertionError('Local update cannot open account connector'))
        controller=WebController(NameCatalog(),connector=connector,evidence=self.root/'controller')
        self.addCleanup(controller.close)
        with patch.object(rt,'active_bundle',return_value=None), \
             patch.object(rt,'restart_required',side_effect=lambda:rt.read_pointer()!=self.previous):
            client=create_app(controller,restart_port=18772).test_client()
            token=re.search(r'name="bd2-csrf" content="([^"]+)"',client.get('/').text)[1]
            headers={'X-BD2-CSRF':token}
            def activate(ident):
                self.assertEqual(ident,self.target['candidate'])
                update.write(rt.POINTER,self.target)
                return dict(candidate=ident,restart_required=True)
            report=dict(id=self.target['candidate'],status='ready',ready=True,validation='prepared')
            with patch.object(adapter,'scan',return_value=report) as scan, \
                 patch.object(adapter,'activate',side_effect=activate), \
                 patch.object(rt,'verify_bundle',return_value=(self.root,self.manifest)):
                response=client.post('/api/run',json=dict(kind='workflow',name='content_update',parameters={}),headers=headers)
                self.assertEqual(response.status_code,202)
                controller.pool.submit(lambda:None).result(timeout=15)
            ident=response.json['id']
            job=controller.jobs[ident]
            self.assertEqual(job['state'],'restarting')
            self.assertNotIn('finished_at',job)
            self.assertEqual(update.read()['stage'],'restarting')
            self.assertEqual(update.read()['previous_pointer'],self.previous)
            self.assertEqual(scan.call_count,1)
            self.assertIsNone(controller.active)
            self.assertTrue(controller.content_deployment_pending())
            self.assertEqual(client.post('/api/run',json=dict(kind='workflow',name='content_update',parameters={}),headers=headers).status_code,409)
            value=update.read();value.update(stage='succeeded',finished_at=update.now(),validation='loaded')
            update.write(update.record_path(),value)
            controller.refresh_content_deployment()
            self.assertEqual(job['state'],'restarting') # Old process cannot declare itself upgraded.
            controller.restart_context['instance']='confirmed-new-process'
            with patch.object(rt,'active_bundle',return_value=dict(manifest=self.manifest)), \
                 patch.object(rt,'restart_required',return_value=False):
                controller.refresh_content_deployment()
            self.assertEqual(job['state'],'succeeded')
            self.assertTrue(job['result']['data']['loaded'])
        connector.assert_not_called()


if __name__=='__main__':unittest.main()
