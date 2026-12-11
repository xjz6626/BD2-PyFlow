"""Verify a real prepared bundle through local WebUI activation/restart/rollback.

The pointer lives in a temporary directory. The production pointer, running
service, login, account journals and all game resources are untouched.
"""
import argparse
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from unittest.mock import Mock,patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'backend'))


CHILD = r'''
import json,sys
from pathlib import Path
sys.path.insert(0,'backend')
import runtime_content as runtime
runtime.POINTER=Path(sys.argv[1])
from webui import WebController,create_app
from battle_engine.native_pve import validate_host
from content_adapter import native_battle_status
from game_workflows import WorkflowPrecondition
from game_catalog import DATA
from unittest.mock import Mock
controller=WebController(connector=Mock(side_effect=AssertionError('No account connection')),evidence=Path(sys.argv[2]))
try:
    client=create_app(controller).test_client()
    meta=client.get('/api/meta').json
    assert meta['source_changed'] is False
    assert runtime.restart_required() is False
    icons=client.get('/static/game-icons/manifest.json')
    assert icons.status_code==200
    from client_data import load_client_data
    from routine_design import SceneCatalog
    try:
        scenes=SceneCatalog(controller.catalog.tables)
    except ValueError:
        scenes=None  # A previous candidate can truthfully lack this capability.
    native=native_battle_status(load_client_data()['assembly_sha256'],DATA)
    try:
        validate_host()
        native_host_valid=True
    except WorkflowPrecondition:
        native_host_valid=False
    if native['ready']:assert native_host_valid
    print(json.dumps(dict(data_root=str(DATA),data_version=meta['data_version'],
        app_version=meta['version'],names=sum(r['total'] for r in meta['catalog']),
        icons=len(icons.json['entries']),native_host_valid=native_host_valid,
        scene_maps=len(scenes.data['scenes']) if scenes else 0,scene_source_matches=scenes is not None,
        native_battle=native),ensure_ascii=False))
finally:controller.close()
'''


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--candidate',required=True)
    parser.add_argument('--output',type=Path,default=ROOT/'local-validation/content-adapter/activation-regression.private.json')
    args=parser.parse_args()
    import runtime_content as runtime
    production_before=runtime.POINTER.read_bytes() if runtime.POINTER.exists() else None
    with tempfile.TemporaryDirectory(prefix='bd2-content-validation-') as temporary:
        base=Path(temporary)
        runtime.POINTER=base/'active.private.json'
        baseline=json.loads(production_before) if production_before else None
        if baseline and baseline.get('candidate')==args.candidate:
            baseline=baseline.get('previous')
        if baseline is not None:
            runtime.POINTER.write_text(json.dumps(baseline),'utf-8')
        runtime.active_bundle.cache_clear()
        # Import the data consumers only after selecting the isolated baseline.
        from webui import WebController,create_app
        connector=Mock(side_effect=AssertionError('No account connection'))
        controller=WebController(connector=connector,evidence=base/'controller')
        try:
            client=create_app(controller).test_client()
            html=client.get('/').text
            headers={'X-BD2-CSRF':re.search(r'name="bd2-csrf" content="([^"]+)"',html)[1]}
            def execute(name,params={}):
                # This verifier boots isolated child processes below. Never
                # launch the production restart worker from a test client.
                with patch('content_update.ensure_available'), \
                     patch('content_update.arm',return_value=dict(validation='isolated restart verification')), \
                     patch('content_update.release'):
                    response=client.post('/api/run',json=dict(kind='workflow',name=name,parameters=params),headers=headers)
                    assert response.status_code==202,response.json
                    controller.pool.submit(lambda:None).result(timeout=30)
                job=controller.jobs[response.json['id']]
                assert job['state'] in ('succeeded','restarting'),job
                return job['result']['data']
            original=client.get('/api/meta').json['data_version']
            enabled=execute('content_activate',dict(candidate=args.candidate))
            if enabled['restart_required']:
                assert client.post('/api/run',json=dict(kind='workflow',name='free_all',parameters={}),headers=headers).status_code==400
            def restart(label):
                result=subprocess.run([sys.executable,'-X','utf8','-c',CHILD,str(runtime.POINTER),str(base/label)],
                                      cwd=ROOT,capture_output=True,text=True,encoding='utf-8',timeout=60)
                if result.returncode:raise AssertionError(result.stderr)
                return json.loads(result.stdout)
            loaded=restart('loaded')
            assert loaded['data_root'].endswith(args.candidate)
            assert loaded['scene_source_matches'],loaded
            # Reapplying the current candidate is a valid no-op.
            execute('content_rollback')
            reverted=restart('reverted')
            assert reverted['data_version']==original
            assert not controller.pending_case
            connector.assert_not_called()
            result=dict(candidate=args.candidate,activation=enabled,loaded=loaded,rollback=reverted,
                        production_pointer_unchanged=True,game_requests_sent=0,mutation_requests_sent=0,
                        verification_mode='isolated_webui_handoff_and_fresh_process_boot')
        finally:
            controller.close()
            runtime.active_bundle.cache_clear()
    # This script never redirects or edits the actual production pointer.
    live=runtime.STORE/'active.private.json'
    assert (live.read_bytes() if live.exists() else None)==production_before
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n','utf-8')
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=='__main__':main()
