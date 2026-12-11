"""Protected authorization persistence; no production paths, tokens or network."""
from concurrent.futures import ThreadPoolExecutor
import contextlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import auth_store
from auth_store import AuthStore, AuthStoreError


def protect(value):
    return b'test-protected\x00' + bytes(x ^ 0xa5 for x in value)


def unprotect(value):
    prefix = b'test-protected\x00'
    if not value.startswith(prefix):
        raise ValueError('synthetic-private-failure')
    return bytes(x ^ 0xa5 for x in value[len(prefix):])


class AuthStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / 'private-store'
        self.store = AuthStore(self.root, protect=protect, unprotect=unprotect)
        self.secret = 'synthetic-token-never-plaintext-123456789'

    def test_missing_record_returns_default_without_creating_directory(self):
        default = {'missing': True}
        self.assertIs(self.store.load('account', default), default)
        self.assertFalse(self.store.exists('account'))
        self.store.delete('account')
        self.assertFalse(self.root.exists())

    def test_utf8_roundtrip_and_reopen_store_contains_only_encrypted_data(self):
        value = {'token': self.secret, 'remark': '测试账号', 'nullable': None, 'items': [1, True]}
        self.store.save('account-1', value)
        reopened = AuthStore(self.root, protect=protect, unprotect=unprotect)
        self.assertEqual(reopened.load('account-1'), value)
        self.assertTrue(reopened.exists('account-1'))
        files = list(self.root.iterdir())
        self.assertEqual(len(files), 1)
        content = files[0].read_bytes()
        self.assertTrue(content.startswith(auth_store._MAGIC))
        self.assertNotIn(self.secret.encode(), content)
        self.assertNotIn('测试账号'.encode(), content)
        self.assertNotIn(b'"token"', content)

    def test_default_location_is_per_user_outside_project(self):
        with patch.dict(os.environ, {'LOCALAPPDATA': self.temp.name}):
            store = AuthStore(protect=protect, unprotect=unprotect)
        self.assertEqual(store.root, (Path(self.temp.name) / 'BD2-PyFlow/web-auth').resolve())
        self.assertFalse(store.root.exists())

    def test_missing_local_app_data_fails_closed(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(AuthStoreError):
                AuthStore(protect=protect, unprotect=unprotect)

    def test_non_windows_has_no_plaintext_fallback(self):
        with patch.object(auth_store, '_IS_WINDOWS', False):
            with self.assertRaises(AuthStoreError):
                AuthStore(self.root)
        self.assertFalse(self.root.exists())

    def test_protectors_must_be_a_complete_callable_pair(self):
        for kwargs in ({'protect': protect}, {'unprotect': unprotect},
                       {'protect': False, 'unprotect': False}):
            with self.subTest(keys=list(kwargs)):
                with self.assertRaises(AuthStoreError):
                    AuthStore(self.root, **kwargs)

    def test_name_whitelist_applies_to_every_operation(self):
        names = ['', 'A', '..', '../outside', 'a/b', r'a\b', 'a.b',
                 '授权', 'x' * 65, 'x\x00', 'account\n', None, 7]
        for name in names:
            for operation in (lambda: self.store.save(name, {}),
                              lambda: self.store.load(name),
                              lambda: self.store.exists(name),
                              lambda: self.store.delete(name)):
                with self.subTest(name=repr(name)):
                    with self.assertRaises(AuthStoreError):
                        operation()
        self.assertFalse(self.root.exists())

    def test_maximum_length_record_name_is_accepted(self):
        name = 'a' * 64
        self.store.save(name, {'ok': True})
        self.assertEqual(self.store.load(name), {'ok': True})

    def test_bad_header_rejected_before_decryption(self):
        self.root.mkdir()
        (self.root / 'account.dpapi').write_bytes(b'{"token":"' + self.secret.encode() + b'"}')
        decrypt = Mock(side_effect=AssertionError('must not run'))
        store = AuthStore(self.root, protect=protect, unprotect=decrypt)
        with self.assertRaises(AuthStoreError) as result:
            store.load('account')
        self.assertNotIn(self.secret, str(result.exception))
        decrypt.assert_not_called()

    def test_empty_or_corrupt_encrypted_record_fails_closed(self):
        self.root.mkdir()
        for content in (auth_store._MAGIC, auth_store._MAGIC + b'not-protected',
                        auth_store._MAGIC + protect(b'not-json')):
            (self.root / 'account.dpapi').write_bytes(content)
            with self.assertRaises(AuthStoreError):
                self.store.load('account', {'must_not': 'replace_corruption'})

    def test_wrong_principal_error_never_exposes_native_message(self):
        self.store.save('account', {'token': self.secret})
        wrong = AuthStore(self.root, protect=protect,
                          unprotect=Mock(side_effect=OSError(self.secret)))
        with self.assertRaises(AuthStoreError) as result:
            wrong.load('account')
        self.assertNotIn(self.secret, str(result.exception))
        self.assertIn('重新授权', str(result.exception))

    def test_protection_failure_does_not_write_or_fallback(self):
        self.store.save('account', {'old': True})
        old = (self.root / 'account.dpapi').read_bytes()
        broken = AuthStore(self.root, protect=Mock(side_effect=OSError(self.secret)),
                           unprotect=unprotect)
        with self.assertRaises(AuthStoreError) as result:
            broken.save('account', {'token': self.secret})
        self.assertNotIn(self.secret, str(result.exception))
        self.assertEqual((self.root / 'account.dpapi').read_bytes(), old)
        self.assertEqual(len(list(self.root.iterdir())), 1)

    def test_replace_failure_preserves_old_record_and_cleans_encrypted_temp(self):
        self.store.save('account', {'old': True})
        observed = []

        def fail_replace(source, target):
            content = Path(source).read_bytes()
            observed.append(content)
            self.assertTrue(content.startswith(auth_store._MAGIC))
            self.assertNotIn(self.secret.encode(), content)
            raise PermissionError(self.secret)

        with patch.object(auth_store.os, 'replace', side_effect=fail_replace):
            with self.assertRaises(AuthStoreError) as result:
                self.store.save('account', {'token': self.secret})
        self.assertEqual(len(observed), 1)
        self.assertNotIn(self.secret, str(result.exception))
        self.assertEqual(self.store.load('account'), {'old': True})
        self.assertEqual(len(list(self.root.iterdir())), 1)

    def test_fsync_failure_cleans_temp_and_does_not_create_target(self):
        with patch.object(auth_store.os, 'fsync', side_effect=OSError(self.secret)):
            with self.assertRaises(AuthStoreError):
                self.store.save('account', {'token': self.secret})
        self.assertEqual(list(self.root.iterdir()), [])

    def test_invalid_json_value_and_invalid_protector_output_fail_closed(self):
        for value in (object(), {'bad': float('nan')}):
            with self.assertRaises(AuthStoreError):
                self.store.save('account', value)
        for bad in (b'', 'plaintext', None):
            store = AuthStore(self.root, protect=lambda value: bad, unprotect=unprotect)
            with self.assertRaises(AuthStoreError):
                store.save('account', {'token': self.secret})
        self.assertFalse(self.root.exists())

    def test_permission_error_is_safe(self):
        self.store.save('account', {'token': self.secret})
        with patch.object(Path, 'open', side_effect=PermissionError(self.secret)):
            with self.assertRaises(AuthStoreError) as result:
                self.store.load('account')
        self.assertNotIn(self.secret, str(result.exception))

    def test_delete_is_idempotent_and_keeps_other_records(self):
        self.store.save('one', {'token': self.secret})
        self.store.save('two', {'keep': True})
        self.store.delete('one')
        self.store.delete('one')
        self.assertFalse(self.store.exists('one'))
        self.assertEqual(self.store.load('two'), {'keep': True})

    def test_symlink_record_cannot_escape_root(self):
        outside = Path(self.temp.name) / 'outside.dpapi'
        outside.write_bytes(b'untouched')
        self.root.mkdir()
        try:
            (self.root / 'account.dpapi').symlink_to(outside)
        except OSError:
            self.skipTest('Current Windows account cannot create symbolic links')
        for operation in (lambda: self.store.save('account', {}),
                          lambda: self.store.load('account'),
                          lambda: self.store.exists('account'),
                          lambda: self.store.delete('account')):
            with self.assertRaises(AuthStoreError):
                operation()
        self.assertEqual(outside.read_bytes(), b'untouched')

    def test_concurrent_threads_always_read_complete_json(self):
        def update(number):
            value = {'number': number, 'token': self.secret}
            self.store.save('account', value)
            loaded = self.store.load('account')
            self.assertIn(loaded['number'], range(30))
            self.assertEqual(loaded['token'], self.secret)
        with ThreadPoolExecutor(max_workers=6) as pool:
            list(pool.map(update, range(30)))
        self.assertEqual(len(list(self.root.iterdir())), 1)

    def test_store_operations_have_no_console_output(self):
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            self.store.save('account', {'token': self.secret})
            self.store.load('account')
            self.store.exists('account')
            self.store.delete('account')
        self.assertEqual(stdout.getvalue(), '')
        self.assertEqual(stderr.getvalue(), '')

    @unittest.skipUnless(os.name == 'nt', 'Real DPAPI requires Windows')
    def test_real_windows_current_user_dpapi_roundtrip(self):
        store = AuthStore(self.root)
        value = {'token': self.secret, 'remark': '真实DPAPI测试'}
        store.save('native', value)
        self.assertEqual(AuthStore(self.root).load('native'), value)
        content = (self.root / 'native.dpapi').read_bytes()
        self.assertNotIn(self.secret.encode(), content)
        damaged = content[:len(auth_store._MAGIC)] + bytes([content[len(auth_store._MAGIC)] ^ 0xff]) + content[len(auth_store._MAGIC) + 1:]
        (self.root / 'native.dpapi').write_bytes(damaged)
        with self.assertRaises(AuthStoreError):
            store.load('native')


if __name__ == '__main__':
    unittest.main()
