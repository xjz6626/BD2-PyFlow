"""A readable new client hash cannot bypass the full native build receipt."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from battle_engine import native_registry as registry


class NativeRegistryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.base = self.root / 'build'
        self.base.mkdir()
        self.sha = 'f' * 64
        self.files = {}
        def put(name, value='fixture'):
            path = self.base / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(value, encoding='utf-8')
            self.files[name] = registry.digest(path)
        self.put = put
        for name in registry.REQUIRED:
            put(name)
        kit_names = ('aliases.json', 'token-map.json', 'tools/native_battle_initialization.json',
                     'tools/native_battle_bootstrap.ps1', 'tools/native_battle_actions.ps1',
                     'tools/native_pve_rounds.ps1', 'tools/native_permanent_rounds.ps1',
                     'tools/native_roguelike_rounds.ps1', 'tools/native_totalwar.ps1')
        for name in kit_names:
            put('kit/' + name)
        kit = dict(assembly_sha256=self.sha, status='rendered_unbuilt',
                   files={name:self.files['kit/'+name] for name in kit_names})
        put('kit/kit-manifest.json', json.dumps(kit))
        put('offline.json', json.dumps(dict(assembly_sha256=self.sha, passed=True,
            game_requests_sent=0, modes=['event','monster_hunt','field','roguelike','totalwar'])))
        self.entry = dict(ready=True, base='build', source_root='kit', regression='offline.json', files=self.files)
        self.addCleanup(patch.stopall)
        patch.object(registry, 'ROOT', self.root).start()
        patch.object(registry, 'entries', return_value={self.sha:self.entry}).start()

    def test_complete_pinned_receipt_is_accepted(self):
        self.assertEqual(registry.verify_registered_host(self.base), (self.sha,self.base/'kit'))

    def test_ready_flag_without_artifacts_is_rejected(self):
        self.files.pop('totalwar.dll')
        with self.assertRaisesRegex(ValueError, 'not complete'):
            registry.verify_registered_host(self.base)

    def test_regression_and_kit_must_be_pinned(self):
        for name in ('offline.json', 'kit/kit-manifest.json'):
            wanted = self.files.pop(name)
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, 'hash-pinned'):
                registry.verify_registered_host(self.base)
            self.files[name] = wanted

    def test_every_rendered_source_file_must_be_pinned(self):
        self.files.pop('kit/token-map.json')
        with self.assertRaisesRegex(ValueError, 'not hash-pinned'):
            registry.verify_registered_host(self.base)

    def test_changed_artifact_is_rejected(self):
        (self.base/'pve-rounds.dll').write_text('changed', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'artifact or audit changed'):
            registry.verify_registered_host(self.base)

    def test_regression_must_cover_every_mode_without_network(self):
        self.put('offline.json', json.dumps(dict(assembly_sha256=self.sha, passed=True,
            game_requests_sent=1, modes=['event'])))
        with self.assertRaisesRegex(ValueError, 'regression proof'):
            registry.verify_registered_host(self.base)


if __name__ == '__main__':
    unittest.main()
