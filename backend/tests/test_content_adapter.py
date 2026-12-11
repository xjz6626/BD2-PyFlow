"""Offline content-update contracts. No game requests, credentials or live data writes."""
import base64
from contextlib import closing
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from google.protobuf import descriptor_pb2 as pb
from Crypto.Cipher import AES
import content_adapter as ca
import runtime_content as rt


def schema():
    result = pb.FileDescriptorSet()
    file = result.file.add(name='test.proto', package='proto.net', syntax='proto3')
    message = file.message_type.add(name='Example')
    message.field.add(name='value', number=1, type=5, label=1)
    return result


class DescriptorTests(unittest.TestCase):
    def test_design_field_number_shift_is_compatible(self):
        old = schema(); new = schema()
        message = new.file[0].message_type[0]
        message.field[0].number = 2
        message.field.add(name='inserted', number=1, type=9, label=1)
        self.assertTrue(ca.descriptor_diff(old, new, design=True)['compatible'])
        self.assertFalse(ca.descriptor_diff(old, new)['compatible'])

    def test_unknown_official_version_is_not_compared_with_old_runtime_config(self):
        installed = dict(app_version='2.39.10', bundle_version='20261118162058')
        blockers = ca.version_blockers(installed, {})
        self.assertEqual(len(blockers), 1)
        self.assertIn('未能确认官方', blockers[0])
        self.assertNotIn('官方与本机客户端／资源版本不一致', blockers[0])
        self.assertEqual(ca.version_blockers(installed, installed), [])
        self.assertIn('不一致', ca.version_blockers(installed, dict(installed, app_version='2.40.0'))[0])

    def test_prepared_candidate_is_never_described_as_enabled(self):
        self.assertIn('新版数据未启用', ca.scan_validation(dict(ready=False)))
        self.assertIn('尚未启用', ca.scan_validation(dict(ready=True)))
        message=ca.scan_validation(dict(ready=True,native_battle=dict(ready=False)))
        self.assertIn('战斗入口保持阻塞',message)
        self.assertIn('独立更新',message)

    def test_protocol_alias_is_allowed_but_design_field_rename_is_breaking(self):
        old = schema(); new = schema(); new.file[0].message_type[0].field[0].name = 'renamed'
        self.assertTrue(ca.descriptor_diff(old, new)['compatible'])
        self.assertFalse(ca.descriptor_diff(old, new, design=True)['compatible'])

    def test_new_optional_fields_and_types_are_compatible(self):
        old = schema(); new = schema()
        new.file[0].message_type[0].field.add(name='extra', number=2, type=9, label=1)
        new.file[0].message_type.add(name='NewFeature')
        result = ca.descriptor_diff(old, new)
        self.assertTrue(result['compatible']); self.assertIn('proto.net.NewFeature', result['new_messages'])

    def test_type_repeated_and_field_removal_are_breaking(self):
        for mode in ('type', 'repeated', 'removed'):
            with self.subTest(mode=mode):
                old = schema(); new = schema(); m = new.file[0].message_type[0]
                if mode == 'type':m.field[0].type = 9
                elif mode == 'repeated':m.field[0].label = 3
                else:del m.field[:]
                self.assertFalse(ca.descriptor_diff(old, new)['compatible'])

    def test_nested_messages_and_enum_meanings_are_checked(self):
        old = schema(); message = old.file[0].message_type[0]
        child = message.nested_type.add(name='Child'); child.field.add(name='v',number=1,type=5,label=1)
        e = message.enum_type.add(name='Kind');e.value.add(name='ZERO',number=0)
        new = pb.FileDescriptorSet.FromString(old.SerializeToString())
        new.file[0].message_type[0].nested_type[0].field[0].type = 9
        new.file[0].message_type[0].enum_type[0].value[0].name = 'OTHER'
        self.assertEqual(ca.descriptor_diff(old,new)['issue_count'],2)

    def test_descriptor_metadata_does_not_depend_on_current_method_tokens(self):
        file = schema().file[0]
        r = ca.decode_descriptors([dict(type='Proto.Net.AnyReflection',data=base64.b64encode(file.SerializeToString()).decode())], 'Proto.Net.')
        self.assertEqual(len(r.file),1)

    def test_missing_dependencies_and_invalid_base64_fail(self):
        file = schema().file[0];file.dependency.append('missing.proto')
        with self.assertRaises(ValueError):
            ca.decode_descriptors([dict(type='Proto.Net.XReflection',data=base64.b64encode(file.SerializeToString()).decode())],'Proto.Net.')
        with self.assertRaises(ValueError):ca.decode_descriptors([], 'Proto.Net.')

    def test_no_path_version_or_download_override_from_the_browser(self):
        self.assertEqual(ca.normalize('content_scan',{}),{})
        self.assertEqual(ca.normalize('content_activate',dict(candidate='a'*16)),dict(candidate='a'*16))
        for name, value in [('content_scan',{'url':'https://invalid.example'}),
                            ('content_activate',dict(candidate='../elsewhere')),
                            ('content_rollback',dict(app_version='99'))]:
            with self.subTest(name=name),self.assertRaises(ValueError):ca.normalize(name,value)


class DatabaseExtractionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory();self.root = Path(self.temp.name)
        self.local = self.root/'local';self.source=self.local/'Data/t';self.source.mkdir(parents=True)
        self.name=hashlib.sha1(b'common_v1').hexdigest().upper()
        plain=self.root/'original.db'
        with closing(sqlite3.connect(plain)) as db:
            db.execute('CREATE TABLE Example(id INTEGER PRIMARY KEY,ProtoBuf BLOB)')
            db.execute('INSERT INTO Example VALUES(1,?)',(b'\x08\x01',))
            db.commit()
        seed, salt = 'synthetic-seed', '0123456789abcdef'
        self.metadata=dict(cipher_seeds=[seed],cipher_salts=[salt],database_naming=[dict(format='{0}_v{1}',version=1)])
        password=hashlib.sha1(seed.encode()).hexdigest().upper().encode()
        self.key=hashlib.pbkdf2_hmac('sha1',password,salt.encode(),2010,32);self.iv=salt.encode()
        raw=plain.read_bytes();self.plain=raw
        self.encrypted=b''.join(AES.new(self.key,AES.MODE_CBC,self.iv).encrypt(raw[i:i+4096]) for i in range(0,len(raw),4096))
        (self.source/self.name).write_bytes(self.encrypted)
        (self.source/'.gamedata_filelist').write_text(self.name+'\n','utf-8')
        self.schema=schema();self.schema.file[0].package='Proto.Design.common'
    def tearDown(self):self.temp.cleanup()
    def run_extract(self,progress=lambda *args:None):
        return ca.extract_databases(self.metadata,self.schema,self.local,self.root/'output',progress)

    def test_full_round_trip_integrity_namespace_and_stale_cache_exclusion(self):
        (self.source/('F'*40)).write_bytes(b'stale cached file ignored')
        result=self.run_extract()
        self.assertEqual(result['database_count'],1)
        self.assertEqual((self.root/'output'/(self.name+'.db')).read_bytes(),self.plain)
        index=json.loads((self.root/'output/index.json').read_text('utf-8'))
        self.assertEqual(index[0]['package'],'common');self.assertEqual(index[0]['tables'],['Example'])
        self.assertEqual((self.source/self.name).read_bytes(),self.encrypted)

    def test_incomplete_resource_is_never_published(self):
        (self.source/self.name).write_bytes(self.encrypted[:-1])
        with self.assertRaises(ValueError):self.run_extract()
        self.assertFalse((self.root/'output/index.json').exists())

    def test_update_during_scan_is_detected(self):
        def mutate(*args):(self.source/self.name).write_bytes(b'x'*len(self.encrypted))
        with self.assertRaisesRegex(ValueError,'扫描期间'):self.run_extract(mutate)

    def test_malformed_and_unmapped_filelist_are_rejected(self):
        for name in ('../escape','F'*40):
            with self.subTest(name=name):
                (self.source/'.gamedata_filelist').write_text(name+'\n','utf-8')
                if name=='F'*40:(self.source/name).write_bytes(self.encrypted)
                with self.assertRaises(ValueError):self.run_extract()

    def test_wrong_cipher_and_changed_naming_fail_closed(self):
        self.metadata['cipher_seeds']=['wrong']
        with self.assertRaises(ValueError):self.run_extract()

    def test_duplicate_identical_naming_helpers_are_unambiguous(self):
        self.metadata['database_naming']*=2
        self.assertEqual(self.run_extract()['database_count'],1)


class BundleTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.store=Path(self.temp.name)
        self.patches=[patch.object(rt,'STORE',self.store),patch.object(rt,'POINTER',self.store/'active.private.json')]
        for item in self.patches:item.start()
        rt.active_bundle.cache_clear()
    def tearDown(self):
        rt.active_bundle.cache_clear()
        for item in reversed(self.patches):item.stop()
        self.temp.cleanup()
    def bundle(self,ident='a'*16):
        base=self.store/'candidates'/ident;base.mkdir(parents=True)
        files={}
        for name in ['design-db/index.json','current-design-protocol.pb','current-client-protocol.pb','client_data.json']:
            p=base/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(b'fixture');files[name]=rt.digest(p)
        m=dict(schema=1,id=ident,files=files,app_version='2.38.11',bundle_version='101',assembly_sha256='a'*64)
        ca.write_json(base/'bundle.json',m)
        ca.write_json(base/'report.json',dict(ready=True,manifest_sha256=rt.digest(base/'bundle.json')))
        return base,m

    def test_unused_design_table_change_does_not_block_referenced_check(self):
        root = self.store/'project'
        backend = root/'backend'
        (backend/'tests').mkdir(parents=True)
        (backend/'used.py').write_text('BattleDefaultTable\n', 'utf-8')
        (backend/'tests/unused.py').write_text('UnusedTable\n', 'utf-8')
        old = schema()
        old.file[0].package = 'proto.design.common'
        old.file[0].message_type[0].name = 'BattleDefaultTable'
        unused = old.file[0].message_type.add(name='UnusedTable')
        unused.field.add(name='id', number=1, type=5, label=1)
        enum = unused.enum_type.add(name='Kind')
        enum.value.add(name='ZERO', number=0)
        (root/'current-design-protocol.pb').write_bytes(old.SerializeToString())
        (root/'current-client-protocol.pb').write_bytes(schema().SerializeToString())
        versions = dict(app_version='1', bundle_version='1')

        def extract(command, **kwargs):
            Path(command[command.index('-Output') + 1]).write_text(
                json.dumps(dict(assembly_sha256='sha', descriptors=[])), 'utf-8')
            return NS(returncode=0)

        for referenced_changed in (False, True):
            with self.subTest(referenced_changed=referenced_changed):
                new = pb.FileDescriptorSet.FromString(old.SerializeToString())
                new.file[0].message_type[1].field[0].type = 9
                new.file[0].message_type[1].enum_type[0].value[0].name = 'OTHER'
                if referenced_changed:
                    new.file[0].message_type[0].field[0].type = 9
                with patch.object(ca, 'ROOT', root), \
                     patch.object(ca, 'installed_versions', return_value=versions), \
                     patch.object(ca.shutil, 'which', return_value='pwsh'), \
                     patch.object(ca.subprocess, 'run', side_effect=extract), \
                     patch.object(ca, 'decode_descriptors', side_effect=[new, schema()]), \
                     patch.object(ca, 'extract_databases', return_value={}), \
                     patch.object(rt, 'digest', return_value='sha'), \
                     patch.object(rt, 'data_root', return_value=root), \
                     patch('battle_engine.tables.DesignTables', side_effect=ValueError('stop after schema check')):
                    self.assertEqual(ca._referenced_design_tables(), {'BattleDefaultTable'})
                    result = ca.scan(None, paths=dict(assembly=root/'assembly.dll',
                                                    dnlib=root/'dnlib.dll', local_data=root),
                                     official=versions)
                report = result['design_schema']
                self.assertEqual(report['compatible'], not referenced_changed)
                self.assertEqual(report['issue_count'], int(referenced_changed))
                self.assertEqual(report['unused_issue_count'], 2)
                self.assertTrue(all('UnusedTable.' in issue for issue in report['unused_issues']))
                self.assertEqual(any('设计表字段存在不兼容' in b for b in result['blockers']),
                                 referenced_changed)
                self.assertTrue(any('不影响当前功能' in notice for notice in result['notices']))

    def test_corrupted_candidate_and_path_traversal_are_rejected(self):
        base,m=self.bundle();rt.verify_bundle(m['id'])
        (base/'client_data.json').write_text('modified','utf-8')
        with self.assertRaises(ValueError):rt.verify_bundle(m['id'])
        with self.assertRaises(ValueError):rt.verify_bundle('../escape')

    def test_manifest_hash_and_missing_required_files_are_rejected(self):
        base,m=self.bundle()
        with self.assertRaises(ValueError):rt.verify_bundle(m['id'],'0'*64)
        del m['files']['current-client-protocol.pb'];ca.write_json(base/'bundle.json',m)
        with self.assertRaises(ValueError):rt.verify_bundle(m['id'])

    def test_scene_objects_are_pinned_to_the_active_candidate_and_hash_checked(self):
        base,m=self.bundle()
        scene=base/'field_scenes.json';scene.write_text('{"schema":1}','utf-8')
        m['files']['field_scenes.json']=rt.digest(scene);ca.write_json(base/'bundle.json',m)
        ca.write_json(rt.POINTER,dict(candidate=m['id']))
        self.assertEqual(rt.field_scenes_path(),scene)
        scene.write_text('tampered','utf-8');rt.active_bundle.cache_clear()
        with self.assertRaisesRegex(ValueError,'已变化'):rt.field_scenes_path()

    def test_activation_is_pinned_until_restart_and_rollback_preserves_bundle(self):
        base,m=self.bundle();self.assertIsNone(rt.active_bundle())
        with patch.object(ca,'validate_activation',return_value=(base,m)):
            result=ca.activate(m['id'])
        self.assertTrue(result['restart_required']);self.assertTrue(rt.restart_required())
        self.assertIsNone(rt.active_bundle())
        # Simulate the next process startup.
        rt.active_bundle.cache_clear();self.assertEqual(rt.data_root(),base)
        self.assertFalse(rt.restart_required())
        ca.rollback();self.assertTrue(rt.restart_required());self.assertTrue(base.is_dir())
        rt.active_bundle.cache_clear();self.assertIsNone(rt.active_bundle())
        self.assertFalse(rt.restart_required())

    def test_changed_installed_assembly_cannot_be_enabled(self):
        base,m=self.bundle();fake=self.store/'assembly.dll';fake.write_bytes(b'new assembly')
        with patch.object(ca,'settings',return_value={'assembly':fake}):
            with self.assertRaisesRegex(ValueError,'客户端'):ca.validate_activation(m['id'])

    def test_unverified_report_cannot_be_enabled(self):
        base,m=self.bundle();ca.write_json(base/'report.json',dict(ready=False))
        with self.assertRaises(ValueError):ca.validate_activation(m['id'])

    def test_failed_scan_is_reported_without_changing_the_active_pointer(self):
        with patch.object(ca,'installed_versions',side_effect=ValueError('下载尚未完成')):
            result=ca.scan(None,paths={},official=dict(app_version='2.38.11',bundle_version='101'))
        self.assertFalse(result['ready']);self.assertEqual(result['status'],'failed')
        self.assertIn('下载尚未完成',result['blockers']);self.assertFalse(rt.POINTER.exists())
        base=self.store/'candidates'/result['id']
        self.assertTrue((base/'report.json').is_file());self.assertFalse((base/'source.private.json').exists())

    def test_only_public_version_query_retries_transient_network_failure(self):
        import requests
        versions=dict(app_version='2.39.10',bundle_version='20261118162058')
        remote=NS(market_info=NS(version=versions['app_version'],bundle_version=versions['bundle_version']))
        with patch.object(ca,'installed_versions',return_value=versions), \
             patch('get_catalog.get_maintenance_status',side_effect=[requests.ReadTimeout('private'),remote]) as query, \
             patch.object(ca.shutil,'which',return_value='pwsh'), \
             patch.object(ca.subprocess,'run',side_effect=ValueError('stop before extraction')):
            result=ca.scan(None,paths={'assembly':self.store/'assembly.dll'})
        self.assertEqual(query.call_count,2)
        query.assert_called_with(**versions)
        self.assertEqual(result['game_requests_sent'],2)
        self.assertEqual(result['official_versions'],versions)
        self.assertEqual(result['official_check']['status'],'confirmed')
        self.assertNotIn('private',json.dumps(result))

    def test_public_certificate_error_is_not_retried_or_called_version_mismatch(self):
        import requests
        versions=dict(app_version='2.39.10',bundle_version='20261118162058')
        with patch.object(ca,'installed_versions',return_value=versions), \
             patch('get_catalog.get_maintenance_status',side_effect=requests.exceptions.SSLError('private')) as query, \
             patch.object(ca.shutil,'which',return_value='pwsh'), \
             patch.object(ca.subprocess,'run',side_effect=ValueError('stop before extraction')):
            result=ca.scan(None,paths={'assembly':self.store/'assembly.dll'})
        self.assertEqual(query.call_count,1)
        self.assertEqual(result['official_check']['failure_type'],'SSLError')
        self.assertEqual(result['versions'],versions)
        self.assertFalse(any('官方与本机客户端／资源版本不一致' in s for s in result['blockers']))

    def test_changed_local_patch_version_invalidates_a_prepared_candidate(self):
        base,m=self.bundle();assembly=self.store/'assembly.dll';assembly.write_bytes(b'assembly')
        m['assembly_sha256']=rt.digest(assembly);ca.write_json(base/'bundle.json',m)
        ca.write_json(base/'report.json',dict(ready=True,manifest_sha256=rt.digest(base/'bundle.json')))
        with patch.object(ca,'settings',return_value=dict(assembly=assembly)),patch.object(ca,'source_manifest_sha',return_value=m['assembly_sha256']),patch.object(ca,'installed_versions',return_value=dict(app_version='new',bundle_version='new')):
            with self.assertRaisesRegex(ValueError,'本机版本'):ca.validate_activation(m['id'])


class LocalWebTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from game_catalog import NameCatalog
        cls.catalog=NameCatalog()
    def setUp(self):
        from webui import WebController,create_app
        self.temp=tempfile.TemporaryDirectory()
        self.connector=Mock(side_effect=AssertionError('Local updates must not connect to an account'))
        self.controller=WebController(self.catalog,self.connector,Path(self.temp.name))
        self.client=create_app(self.controller).test_client()
        self.host={'Host':'127.0.0.1:8765'}
        token=re.search(r'name="bd2-csrf" content="([^"]+)"',self.client.get('/',headers=self.host).text)[1]
        self.headers={**self.host,'X-BD2-CSRF':token}
    def tearDown(self):
        self.controller.close();self.temp.cleanup()
    def submit(self,name,params={}):
        return self.client.post('/api/run',json=dict(kind='workflow',name=name,parameters=params),headers=self.headers)
    def drain(self):self.controller.pool.submit(lambda:None).result(timeout=15)

    def test_scanning_without_login_never_opens_connector_or_alters_recovery(self):
        original=dict(name='arena',evidence='preserved')
        self.controller.pending_case=original;self.controller.reconciliation_required=True
        with patch.object(ca,'scan',return_value=dict(status='current',ready=True,validation='offline')):
            response=self.submit('content_scan');self.assertEqual(response.status_code,202);self.drain()
        self.assertEqual(self.controller.jobs[response.json['id']]['state'],'succeeded')
        self.assertEqual(self.controller.pending_case,original);self.assertTrue(self.controller.reconciliation_required)
        self.connector.assert_not_called()

    def test_review_required_scan_does_not_report_success_or_enabled(self):
        report = dict(id='b'*16, status='review_required', ready=False,
                      validation=ca.scan_validation(dict(ready=False)), game_requests_sent=1,
                      blockers=['宿主尚未适配'])
        with patch.object(ca, 'scan', return_value=report):
            response=self.submit('content_scan');self.assertEqual(response.status_code,202);self.drain()
        job=self.controller.jobs[response.json['id']]
        self.assertEqual(job['state'],'failed')
        self.assertEqual(job['failure_category'],'content_review_required')
        self.assertIn('新版数据未启用',job['error'])
        self.assertIn('已查询官方版本',job['request_status'])
        self.assertTrue(job['evidence'].endswith('b'*16))
        self.connector.assert_not_called()

    def test_apply_with_pending_operation_is_rejected(self):
        self.controller.pending_case=dict(name='arena');self.controller.reconciliation_required=True
        response=self.submit('content_activate',dict(candidate='a'*16))
        self.assertEqual(response.status_code,400);self.connector.assert_not_called()

    def test_apply_with_paused_daily_is_rejected(self):
        with patch.object(self.controller,'daily_recovery',return_value={'job_id':'old'}):
            response=self.submit('content_activate',dict(candidate='a'*16))
        self.assertEqual(response.status_code,400)

    def test_selected_bundle_blocks_old_prepared_game_mutations_and_login(self):
        with patch.object(rt,'restart_required',return_value=True):
            response=self.submit('free_all');self.assertEqual(response.status_code,400)
            response=self.client.post('/api/run',json=dict(kind='action',name='login',parameters={}),headers=self.headers)
            self.assertEqual(response.status_code,400)
        self.connector.assert_not_called()

    def test_foreign_paths_are_not_accepted_and_state_exposes_local_report(self):
        response=self.submit('content_scan',dict(path='C:/secret'))
        self.assertEqual(response.status_code,400)
        self.assertIn('content_adapter',self.client.get('/api/state',headers=self.host).json)


if __name__=='__main__':unittest.main()
