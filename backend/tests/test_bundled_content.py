"""Release baselines load without a game installation; local updates retain priority."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import runtime_content as rt
import content_adapter as ca


class BundledContentTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        for name,value in (('STORE',self.root/'private'),('POINTER',self.root/'private/active.private.json'),
                           ('BUNDLED_STORE',self.root/'public'),('LEGACY',self.root/'legacy')):
            p=patch.object(rt,name,value);p.start();self.addCleanup(p.stop)
        rt.active_bundle.cache_clear();self.addCleanup(rt.active_bundle.cache_clear)

    def bundle(self,store,ident):
        base=store/'candidates'/ident;base.mkdir(parents=True)
        files={}
        for name in ('design-db/index.json','current-design-protocol.pb','current-client-protocol.pb',
                     'client_data.json','field_scenes.json'):
            path=base/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(b'fixture')
            files[name]=rt.digest(path)
        value=dict(schema=1,id=ident,files=files,app_version='2.39.10',bundle_version='20261118162058',assembly_sha256='c'*64)
        (base/'bundle.json').write_text(json.dumps(value),encoding='utf-8')
        return base,dict(candidate=ident,manifest_sha256=rt.digest(base/'bundle.json'))

    def baseline(self):
        base,pointer=self.bundle(rt.BUNDLED_STORE,'a'*16)
        ca.write_json(rt.BUNDLED_STORE/'active.json',pointer)
        return base,pointer

    def test_clean_install_loads_bundled_versions_scenes_and_data_without_private_files(self):
        base,pointer=self.baseline()
        self.assertEqual(rt.read_pointer(),pointer)
        self.assertEqual(rt.data_root(),base)
        self.assertEqual(rt.client_data_path(),base/'client_data.json')
        self.assertEqual(rt.field_scenes_path(),base/'field_scenes.json')
        self.assertEqual(rt.versions('old','old'),('2.39.10','20261118162058'))
        self.assertFalse(rt.restart_required())
        self.assertFalse(rt.STORE.exists())

    def test_local_update_is_pinned_until_restart_and_can_rollback_to_bundled_baseline(self):
        baseline,old=self.baseline();self.assertEqual(rt.data_root(),baseline)
        updated,new=self.bundle(rt.STORE,'b'*16)
        manifest=json.loads((updated/'bundle.json').read_text())
        with patch.object(ca,'validate_activation',return_value=(updated,manifest)), \
             patch.object(ca,'native_battle_status',return_value=dict(ready=False)):
            ca.activate(new['candidate'])
        self.assertEqual(rt.read_pointer()['previous'],old)
        self.assertEqual(rt.data_root(),baseline)
        self.assertTrue(rt.restart_required())
        rt.active_bundle.cache_clear()
        self.assertEqual(rt.data_root(),updated);self.assertFalse(rt.restart_required())
        ca.rollback();self.assertTrue(rt.restart_required())
        rt.active_bundle.cache_clear()
        self.assertEqual(rt.data_root(),baseline);self.assertFalse(rt.restart_required())

    def test_existing_private_selection_and_corruption_are_never_hidden_by_baseline(self):
        self.baseline();local,pointer=self.bundle(rt.STORE,'b'*16)
        ca.write_json(rt.POINTER,pointer)
        self.assertEqual(rt.data_root(),local)
        (local/'client_data.json').write_bytes(b'changed');rt.active_bundle.cache_clear()
        with self.assertRaisesRegex(ValueError,'已变化'):rt.data_root()

    def test_corrupt_local_candidate_with_same_id_cannot_fallback_to_bundled_copy(self):
        _,pointer=self.baseline();local,_=self.bundle(rt.STORE,pointer['candidate'])
        (local/'bundle.json').write_text('{}');ca.write_json(rt.POINTER,pointer)
        with self.assertRaises(ValueError):rt.data_root()

    def test_explicit_disabled_selection_is_not_replaced_by_default_baseline(self):
        self.baseline();ca.write_json(rt.POINTER,dict(candidate=None))
        self.assertIsNone(rt.active_bundle());self.assertEqual(rt.data_root(),rt.LEGACY)
        self.assertFalse(rt.restart_required())

    def test_tampered_packaged_baseline_is_rejected(self):
        base,_=self.baseline();(base/'client_data.json').write_bytes(b'tampered')
        with self.assertRaisesRegex(ValueError,'已变化'):rt.data_root()

    def test_initial_baseline_cannot_rollback_into_missing_legacy_data(self):
        base,_=self.baseline()
        self.assertFalse(ca.status()['can_rollback'])
        with self.assertRaisesRegex(ValueError,'初始数据基线'):ca.rollback()
        self.assertEqual(rt.data_root(),base)
        self.assertFalse(rt.POINTER.exists())


if __name__=='__main__':unittest.main()
