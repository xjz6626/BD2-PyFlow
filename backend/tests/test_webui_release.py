"""Distribution boundaries with planted synthetic private files, no live data."""
import importlib.util
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'backend'))
import neon_auth

spec=importlib.util.spec_from_file_location('bd2_release_builder',ROOT/'tools/build_webui_release.py')
release=importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)
PROTOCOL=dict(schema=1,app_id='5063',app_key='synthetic-app-key',app_secret='synthetic-app-secret',game_fixed_key='0123456789abcdef')
TOOLS=('extract_content_source.ps1','extract_ui_icons.py','extract_ui_artwork.py',
       'export_growth_catalog.py','export_field_scenes.py','requirements-icons.txt','apply_content_update.py')


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.addCleanup(patch.stopall)
        patch.object(sys,'path',list(sys.path)).start()
        patch.object(neon_auth,'load_protocol',return_value=dict(PROTOCOL)).start()
        def write(name,text):
            path=self.root/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_text(text,encoding='utf-8')
        self.write=write
        for name in release.ROOT_FILES:write(name,'release entry')
        for name in release.JSON_FILES:write('backend/'+name,'{}')
        for name in TOOLS:write('tools/'+name,'# source only')
        write('backend/webui.py','import config\nimport login_module\nimport public_runtime\n')
        write('backend/public_runtime.py','PUBLIC_VALUE = "ok"\n')
        write('backend/config.example.py','SAFE_CONFIGURATION = True\n')
        write('backend/protos.proto','syntax="proto3";')
        write('docs/web-login.md','public instructions')
        write('backend/templates/web-login.html','public page')
        write('backend/static/web-login.js','// public script')
        for name in ('backend/config.py','backend/login_module.py','backend/session_cache.json',
                     'backend/static/game-icons/private.svg','captures/private.txt',
                     'local-validation/evidence/private.txt','.venv/private.txt','accounts/private.dpapi'):
            write(name,'SYNTHETIC_PERSONAL_SENTINEL')
        self.ident='a'*16
        self.store=self.root/'local-validation/content-adapter'
        self.baseline=self.store/'candidates'/self.ident
        self.db_name='A'*40+'.db'
        self.art_name='b'*24+'.webp'
        data={name:b'fixture' for name in release.CONTENT_FILES}
        data['design-db/index.json']=json.dumps([dict(database=self.db_name,package='common',tables=['Example'])]).encode()
        data['design-db/'+self.db_name]=b'SQLite fixture'
        for name in ('game-icons/manifest.json','game-icons/artwork-manifest.json'):
            data[name]=json.dumps(dict(entries={'item:1':'sprite'},sprites={'sprite':dict(file=self.art_name)})).encode()
        for name in ('client_data.json','field_scenes.json','game-icons/growth-catalog.json'):
            data[name]=b'{"schema":1}'
        data['game-icons/'+self.art_name]=b'WEBP fixture'
        data['game-icons/extraction-report.json']=b'{"path":"SYNTHETIC_PERSONAL_SENTINEL"}'
        for name,value in data.items():
            path=self.baseline/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(value)
        self.manifest=dict(schema=1,id=self.ident,app_version='2.39.10',bundle_version='20261118162058',
            assembly_sha256='c'*64,files={n:hashlib.sha256(v).hexdigest() for n,v in data.items()})
        self.save_baseline()
        write(str((self.baseline/'session.private.json').relative_to(self.root)),'SYNTHETIC_PERSONAL_SENTINEL')

    def save_baseline(self,**report):
        path=self.baseline/'bundle.json';path.write_text(json.dumps(self.manifest),encoding='utf-8')
        sha=hashlib.sha256(path.read_bytes()).hexdigest()
        (self.baseline/'report.json').write_text(json.dumps(dict(ready=True,blockers=[],manifest_sha256=sha,**report)),encoding='utf-8')
        (self.store/'active.private.json').write_text(json.dumps(dict(candidate=self.ident,manifest_sha256=sha,
            previous={'private':'SYNTHETIC_PERSONAL_SENTINEL'})),encoding='utf-8')

    def test_only_allowlisted_runtime_and_real_update_tools_are_distributed(self):
        payload=release.files(self.root)
        self.assertIn('backend/public_runtime.py',payload)
        self.assertEqual(payload['backend/config.py'],(self.root/'backend/config.example.py').read_bytes())
        self.assertTrue(all('tools/'+name in payload for name in TOOLS))
        self.assertFalse(any(b'SYNTHETIC_PERSONAL_SENTINEL' in data for data in payload.values()))
        self.assertEqual(payload['backend/login_protocol.private.json'].decode().count('synthetic-app'),2)

    def test_private_literal_in_a_runtime_dependency_aborts_the_build(self):
        self.write('backend/public_runtime.py','USER_KEY = "SYNTHETIC_PERSONAL_SENTINEL"\n')
        with self.assertRaisesRegex(ValueError,'Private literal'):
            release.files(self.root)

    def test_missing_required_export_tool_cannot_produce_a_successful_release(self):
        (self.root/'tools/extract_ui_icons.py').unlink()
        with self.assertRaises(FileNotFoundError):release.files(self.root)

    def test_archive_is_complete_and_existing_artifacts_are_never_overwritten(self):
        target=self.root/'dist/release.zip'
        count=release.build(target,self.root)
        original=target.read_bytes()
        with zipfile.ZipFile(target) as archive:
            self.assertEqual(len(archive.namelist()),count)
            self.assertTrue(all(name.startswith('BD2-PyFlow/') for name in archive.namelist()))
        with self.assertRaisesRegex(ValueError,'overwrite'):release.build(target,self.root)
        self.assertEqual(target.read_bytes(),original)

    def test_complete_baseline_is_shipped_under_public_data_and_can_be_verified(self):
        import runtime_content as rt
        payload=release.files(self.root)
        self.assertIn('data/content/active.json',payload)
        self.assertFalse(any('extraction-report' in name or 'report.json' in name for name in payload))
        for name,data in payload.items():
            path=self.root/'extracted'/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(data)
        pointer=json.loads(payload['data/content/active.json'])
        self.assertEqual(set(pointer),{'candidate','manifest_sha256'})
        base,manifest=rt.verify_bundle(self.ident,pointer['manifest_sha256'],store=self.root/'empty',
            bundled_store=self.root/'extracted/data/content')
        self.assertEqual(manifest['app_version'],'2.39.10')
        self.assertEqual((base/'design-db'/self.db_name).read_bytes(),b'SQLite fixture')
        self.assertIn('game-icons/'+self.art_name,manifest['files'])
        # A prepared distribution can itself be repackaged without the private
        # developer scan report or the developer's local-validation directory.
        self.assertEqual(release.content_files(self.root/'extracted'),
                         {k:v for k,v in payload.items() if k.startswith('data/content/')})

    def test_missing_baseline_cannot_produce_a_successful_release(self):
        (self.store/'active.private.json').unlink()
        with self.assertRaisesRegex(ValueError,'baseline'):release.files(self.root)

    def test_failed_compatibility_report_cannot_be_distributed(self):
        report=self.baseline/'report.json'
        value=json.loads(report.read_text());value['ready']=False;report.write_text(json.dumps(value))
        with self.assertRaisesRegex(ValueError,'qualified'):release.files(self.root)

    def test_corrupted_baseline_and_missing_artwork_are_rejected(self):
        path=self.baseline/'design-db'/self.db_name;original=path.read_bytes();path.write_bytes(b'changed')
        with self.assertRaises(ValueError):release.files(self.root)
        path.write_bytes(original)
        del self.manifest['files']['game-icons/'+self.art_name];self.save_baseline()
        with self.assertRaisesRegex(ValueError,'artwork'):release.files(self.root)

    def test_personal_fields_in_static_json_are_rejected_even_with_valid_hash(self):
        name='client_data.json';data=b'{"access_token":"SYNTHETIC_PERSONAL_SENTINEL"}'
        (self.baseline/name).write_bytes(data);self.manifest['files'][name]=hashlib.sha256(data).hexdigest()
        self.save_baseline()
        with self.assertRaisesRegex(ValueError,'Personal field'):release.files(self.root)

    def test_machine_paths_in_static_json_are_rejected_even_with_valid_hash(self):
        name='field_scenes.json';data=json.dumps({'source':'C:/Users/example/private'}).encode()
        (self.baseline/name).write_bytes(data);self.manifest['files'][name]=hashlib.sha256(data).hexdigest()
        self.save_baseline()
        with self.assertRaisesRegex(ValueError,'Machine-specific'):release.files(self.root)
