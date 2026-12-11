"""Onboarding, A/B isolation and web access with synthetic local identities."""
import base64
import json
from pathlib import Path
import re
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from auth_store import AuthStore
from neon_auth import LoginError, NeonAuthClient
from web_accounts import AccountManager, account_id
from webui import WebController, create_app
from test_neon_auth import FakeTransport, PROTOCOL, identity_token


class WebAuthTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.catalog = SimpleNamespace(ready=False, tables=SimpleNamespace(databases={}))
        self.connector = Mock(side_effect=AssertionError('No implicit game calls'))
        self.c = WebController(catalog=self.catalog, connector=self.connector, evidence=self.root/'legacy')
        self.addCleanup(self.c.close)
        self.store = AuthStore(self.root/'vault', protect=lambda b:b'protected:'+b[::-1], unprotect=lambda b:b[10:][::-1])
        self.transport = FakeTransport()
        self.manager = AccountManager(self.c, store=self.store,
            client=NeonAuthClient(transport=self.transport, protocol=PROTOCOL, installation_id='new-install'))
        self.app = create_app(self.c, account_manager=self.manager, web_password='synthetic-lan-password')
        self.browser = self.app.test_client()
        page = self.browser.get('/login').text
        self.csrf = re.search('name="bd2-csrf" content="([^"]+)"', page)[1]
        self.headers = {'X-BD2-CSRF':self.csrf}
        self.broker = self.app.extensions['bd2_auth']

    def post(self, path, value, **kwargs):
        return self.browser.post(path, json=value, headers=self.headers, **kwargs)

    def drain(self):
        self.broker.pool.submit(lambda: None).result(timeout=10)

    def verify(self, provider='google'):
        self.broker.beginnings.clear()
        payload = dict(provider=provider)
        if provider == 'guest':payload['confirm_new_guest'] = True
        result = self.post('/api/auth/begin', payload)
        self.assertEqual(result.status_code,200, result.text)
        ident = result.json['attempt']
        result = self.post('/api/auth/complete', dict(attempt=ident,id_token=identity_token(provider),refresh_token='synthetic-refresh-token-000000'))
        self.assertEqual(result.status_code,202,result.text)
        self.drain()
        return ident

    def activate(self, owner=1001):
        self.transport.owner = owner
        ident = self.verify()
        result = self.post('/api/auth/activate', {'attempt':ident})
        self.assertEqual(result.status_code,200,result.text)
        return result.json['account']

    def test_empty_environment_serves_login_without_game_or_legacy_cache(self):
        self.assertEqual(self.browser.get('/').location,'/login')
        self.assertEqual(self.browser.get('/login').status_code,200)
        self.assertEqual(self.transport.calls,[])
        self.assertEqual(self.browser.get('/api/auth/accounts').json['accounts'],[])
        self.assertEqual(self.browser.get('/api/state').status_code,200)
        self.assertEqual(self.browser.get('/api/names').status_code,409)
        self.connector.assert_not_called()

    def test_config_never_exposes_application_or_personal_secrets(self):
        result = self.browser.get('/api/auth/config')
        self.assertTrue(result.json['available'])
        self.assertTrue(result.json['origin_allowed'])
        self.assertEqual({p['id'] for p in result.json['providers']},{'google','apple','email','guest'})
        for secret in ('synthetic-application-secret','synthetic-application-key','game_fixed_key','refresh_token'):
            self.assertNotIn(secret,result.text)
        self.assertIn('缺少游戏设计数据',result.json['message'])

    def test_verified_identity_requires_explicit_activation_and_is_single_use(self):
        ident = self.verify()
        preview = self.browser.get('/api/auth/attempt/'+ident)
        self.assertEqual(preview.json['state'],'verified',preview.text)
        self.assertIsNone(self.c.logged_in_at)
        self.assertFalse(self.manager.index['accounts'])
        for secret in ('synthetic-neon-access-token','synthetic-refresh','synthetic-cookie','synthetic-user-key'):
            self.assertNotIn(secret,preview.text)
        result = self.post('/api/auth/activate',dict(attempt=ident))
        self.assertTrue(result.json['connected'])
        self.assertEqual(str(self.c.user.owner_index),'1001')
        self.assertEqual(self.post('/api/auth/activate',dict(attempt=ident)).status_code,400)

    def test_credentials_are_not_plaintext_on_disk_or_in_jobs(self):
        self.activate()
        contents = b''.join(p.read_bytes() for p in self.root.rglob('*') if p.is_file())
        for secret in (b'synthetic-neon-access-token',b'synthetic-refresh-token',b'synthetic-cookie',b'synthetic-user-key'):
            self.assertNotIn(secret,contents)
        self.assertFalse(self.c.jobs)

    def test_browser_binding_and_csrf_are_required(self):
        ident = self.verify()
        other = self.app.test_client()
        self.assertEqual(other.get('/api/auth/attempt/'+ident).status_code,400)
        other.get('/login')
        self.assertEqual(other.get('/api/auth/attempt/'+ident).status_code,400)
        self.assertEqual(self.browser.post('/api/auth/activate',json={'attempt':ident}).status_code,403)
        response = self.browser.post('/api/auth/activate',json={'attempt':ident},headers={**self.headers,'Origin':'https://evil.test'})
        self.assertEqual(response.status_code,403)

    def test_canceled_and_expired_attempt_cannot_activate(self):
        ident = self.verify()
        self.assertEqual(self.post('/api/auth/cancel',{'attempt':ident}).status_code,200)
        self.assertEqual(self.post('/api/auth/activate',{'attempt':ident}).status_code,400)
        ident = self.verify()
        self.broker.attempts[ident]['created'] -= 601
        self.assertEqual(self.post('/api/auth/activate',{'attempt':ident}).status_code,400)

    def test_invalid_provider_and_unconfirmed_guest_do_not_contact_game(self):
        for provider in ('facebook','steam','password','guest'):
            self.assertEqual(self.post('/api/auth/begin',{'provider':provider}).status_code,400)
        self.assertEqual(self.transport.calls,[])

    def test_email_code_is_explicit_validated_cooled_down_and_private(self):
        self.assertEqual(self.post('/api/auth/email/send',{'email':'bad'}).status_code,400)
        self.assertEqual(self.transport.calls,[])
        result = self.post('/api/auth/email/send',dict(email='user@example.test',language='cn'))
        self.assertEqual(result.status_code,200,result.text)
        ident = result.json['attempt']
        self.assertEqual(self.post('/api/auth/email/send',dict(email='user@example.test')).status_code,400)
        self.assertEqual(self.post('/api/auth/email/complete',dict(attempt=ident,code='wrong')).status_code,400)
        self.assertEqual(self.post('/api/auth/email/complete',dict(attempt=ident,code='123456')).status_code,202)
        self.drain()
        self.assertEqual(self.browser.get('/api/auth/attempt/'+ident).json['state'],'verified')
        self.assertNotIn('123456',self.browser.get('/api/auth/attempt/'+ident).text)

    def test_duplicate_import_updates_same_owner_and_retains_note(self):
        account = self.activate()
        self.assertEqual(self.post('/api/auth/accounts/note',dict(id=account['id'],note='测试账号')).status_code,200)
        self.activate()
        self.assertEqual(len(self.manager.index['accounts']),1)
        self.assertEqual(self.manager.index['accounts'][0]['note'],'测试账号')

    def test_account_switch_preserves_preferences_history_and_pending_for_A(self):
        self.catalog.ready=True
        def save_target(count):
            return self.browser.post('/api/settings/crafting-targets',json={'325':count},
                headers={**self.headers,'X-BD2-Account-Epoch':str(self.c.account_epoch)})
        a = self.activate(1001)
        self.c.save_preferences({'routine_steps':[]})
        self.assertEqual(save_target(2).json,{'325':2})
        self.c.jobs = {'old-a':dict(id='old-a',name='old-a',state='failed',evidence='explicit-a-evidence')}
        self.c.history_path.write_text(json.dumps(list(self.c.jobs.values())),'utf-8')
        pending = dict(name='arena_batch',evidence='explicit-a-evidence',account=account_id('1001'),data_version=self.c.data_version)
        self.c.persist_pending(pending)
        self.c.reconciliation_required = True
        self.c.snapshot = {'from':'A'}; self.c.panels = {'inventory':{'from':'A'}}
        self.c.intents = {'a-preview':{'preview':{},'expires':time.monotonic()+300}}
        b = self.activate(1002)
        saved = {v['id']: v for v in self.browser.get('/api/auth/accounts').json['accounts']}
        self.assertTrue(saved[a['id']]['needs_reconnection'])
        self.assertFalse(saved[a['id']]['needs_reauthorization'])
        self.assertTrue(saved[b['id']]['connected'])
        self.assertIsNone(self.c.snapshot)
        self.assertFalse(self.c.panels)
        self.assertFalse(self.c.intents)
        self.assertIsNone(self.c.pending_case)
        self.assertFalse(self.c.reconciliation_required)
        self.assertFalse(self.c.jobs)
        self.assertNotEqual(self.c.preferences['routine_steps'],[])
        self.assertNotIn('crafting_targets',self.c.preferences)
        self.assertEqual(save_target(8).json,{'325':8})
        self.transport.owner = 1001
        self.broker.beginnings.clear()
        switched = self.post('/api/auth/accounts/switch',{'id':a['id']})
        self.assertEqual(switched.status_code,202,switched.text)
        self.drain()
        ident = switched.json['attempt']
        self.assertEqual(self.post('/api/auth/activate',{'attempt':ident}).status_code,200)
        self.assertEqual(self.c.pending_case,pending)
        self.assertTrue(self.c.reconciliation_required)
        self.assertEqual(self.c.preferences['routine_steps'],[])
        self.assertEqual(self.browser.get('/api/state').json['settings']['crafting_targets'],{'325':2})
        self.assertIn('old-a',self.c.jobs)
        self.assertIn(b['id'],[v['id'] for v in self.manager.index['accounts']])

    def test_running_or_queued_background_work_blocks_switch_and_activation(self):
        a = self.activate()
        ident = self.verify()
        for key, value in (('active','task'),('background_active','inventory'),('sync_tasks',{'inventory':True})):
            before = getattr(self.c,key);setattr(self.c,key,value)
            self.assertEqual(self.post('/api/auth/accounts/switch',{'id':a['id']}).status_code,409)
            self.assertEqual(self.post('/api/auth/activate',{'attempt':ident}).status_code,409)
            setattr(self.c,key,before)
        self.assertEqual(self.post('/api/auth/activate',{'attempt':ident}).status_code,200)

    def test_late_authorization_result_after_cancel_is_discarded(self):
        started = threading.Event();release = threading.Event()
        self.addCleanup(release.set)
        original = self.manager.client.game_login
        def delayed(token):
            started.set();release.wait(5)
            return original(token)
        with patch.object(self.manager.client,'game_login',side_effect=delayed):
            result = self.post('/api/auth/begin',{'provider':'google'})
            ident = result.json['attempt']
            self.post('/api/auth/complete',dict(attempt=ident,id_token=identity_token(),refresh_token='synthetic-refresh-token-000000'))
            self.assertTrue(started.wait(5))
            self.assertTrue(self.c.auth_busy)
            self.assertEqual(self.c.synchronize('account')['state'],'deferred')
            self.assertEqual(self.post('/api/auth/cancel',{'attempt':ident}).status_code,200)
            release.set();self.drain()
        self.assertIsNone(self.c.session)
        self.assertFalse(self.manager.index['accounts'])
        self.assertEqual(self.browser.get('/api/auth/attempt/'+ident).status_code,400)

    def test_restart_restores_selected_owner_without_network(self):
        a = self.activate(1001)
        calls = len(self.transport.calls)
        c = WebController(catalog=self.catalog,connector=self.connector,evidence=self.root/'new-controller')
        self.addCleanup(c.close)
        m = AccountManager(c,store=self.store,client=self.manager.client)
        self.assertEqual(m.actual,a['id'])
        self.assertEqual(c.session['owner_index'],'1001')
        self.assertEqual(len(self.transport.calls),calls)

    def test_expired_restart_retains_selection_but_requires_reconnection(self):
        a = self.activate()
        profile = self.manager.profile(a['id']); profile['session']['timestamp'] = 0
        self.manager.save_profile(profile)
        c = WebController(catalog=self.catalog,connector=self.connector,evidence=self.root/'restart')
        self.addCleanup(c.close)
        manager = AccountManager(c,store=self.store,client=self.manager.client)
        self.assertEqual(manager.index['selected'],a['id'])
        self.assertIsNone(manager.actual)
        self.assertIsNone(c.logged_in_at)
        self.assertFalse(manager.list_accounts()['accounts'][0]['needs_reauthorization'])

    def test_reauthorization_is_required_only_after_a_definitive_credential_failure(self):
        a = self.activate()
        profile = self.manager.profile(a['id'])
        with patch.object(self.manager.client, 'game_login', side_effect=LoginError('network_error', '网络不可用')):
            with self.assertRaises(LoginError):
                self.manager.reauthorize(profile)
        self.assertFalse(self.manager.list_accounts()['accounts'][0]['needs_reauthorization'])
        with patch.object(self.manager.client, 'game_login', side_effect=LoginError('authorization_expired', '授权过期')):
            with self.assertRaises(LoginError):
                self.manager.reauthorize(profile)
        self.assertTrue(self.manager.list_accounts()['accounts'][0]['needs_reauthorization'])
        self.activate()
        self.assertFalse(self.manager.list_accounts()['accounts'][0]['needs_reauthorization'])

    def reconnect(self,account):
        self.broker.beginnings.clear()
        result=self.post('/api/auth/reconnect',dict(id=account['id'],account_epoch=self.c.account_epoch))
        self.assertEqual(result.status_code,202,result.text)
        self.drain()
        return self.browser.get('/api/auth/attempt/'+result.json['attempt'])

    def test_saved_authorization_reconnects_expired_game_session_without_provider_interaction(self):
        account=self.activate()
        profile=self.manager.profile(account['id']);profile['session']['timestamp']=0
        self.manager.save_profile(profile);self.manager._apply(profile,restore=True)
        self.assertIsNone(self.manager.actual)
        before=len(self.transport.calls)
        result=self.reconnect(account)
        self.assertEqual(result.json['state'],'connected',result.text)
        self.assertEqual(self.manager.actual,account['id'])
        self.assertEqual(self.manager.index['selected'],account['id'])
        self.assertEqual(len(self.manager.index['accounts']),1)
        self.assertTrue(self.c.logged_in_at)
        names=[name for name,params in self.transport.calls[before:]]
        self.assertEqual(names.count('LoginUser'),1)
        self.assertFalse(any('emailpincode' in name or 'send' in name or name in ('Attendance','JoinUser') for name in names))
        for secret in ('synthetic-refresh','synthetic-cookie','synthetic-user-key','synthetic-neon-access-token'):
            self.assertNotIn(secret,result.text)

    def test_game_reconnect_cannot_switch_identity_or_accept_a_stale_epoch(self):
        a=self.activate(1001);b=self.activate(1002)
        before=len(self.transport.calls)
        for ident,epoch in ((a['id'],self.c.account_epoch),(b['id'],self.c.account_epoch-1),(b['id'],True)):
            result=self.post('/api/auth/reconnect',dict(id=ident,account_epoch=epoch))
            self.assertEqual(result.status_code,409,result.text)
        self.assertEqual(len(self.transport.calls),before)
        self.assertEqual(self.manager.actual,b['id'])

    def test_game_reconnect_preserves_pending_evidence_preferences_and_history(self):
        account=self.activate()
        self.c.save_preferences({'routine_steps':[]})
        self.c.jobs={'original':dict(id='original',name='daily',state='failed',evidence='synthetic-original')}
        self.c.history_path.write_text(json.dumps(list(self.c.jobs.values())),'utf-8')
        pending=dict(name='arena_batch',evidence='synthetic-original',account=account['id'])
        self.c.persist_pending(pending);self.c.reconciliation_required=True
        self.assertEqual(self.reconnect(account).json['state'],'connected')
        self.assertEqual(self.c.preferences['routine_steps'],[])
        self.assertEqual(self.c.pending_case,pending)
        self.assertTrue(self.c.reconciliation_required)
        self.assertIn('original',self.c.jobs)

    def test_game_reconnect_blocks_running_queries_tasks_and_duplicate_submissions(self):
        account=self.activate()
        for key,value in (('active','task'),('background_active','inventory'),('sync_tasks',{'inventory':True}),('auth_busy',True)):
            original=getattr(self.c,key);setattr(self.c,key,value)
            result=self.post('/api/auth/reconnect',dict(id=account['id'],account_epoch=self.c.account_epoch))
            self.assertEqual(result.status_code,409,result.text)
            setattr(self.c,key,original)

    def test_game_reconnect_cancellation_discards_late_session_before_activation(self):
        account=self.activate();epoch=self.c.account_epoch
        started=threading.Event();release=threading.Event();self.addCleanup(release.set)
        original=self.manager.client.game_login
        def delayed(token, **options):
            started.set();release.wait(5);return original(token, **options)
        self.broker.beginnings.clear()
        with patch.object(self.manager.client,'game_login',side_effect=delayed):
            result=self.post('/api/auth/reconnect',dict(id=account['id'],account_epoch=epoch))
            self.assertTrue(started.wait(5))
            second=self.post('/api/auth/reconnect',dict(id=account['id'],account_epoch=epoch))
            self.assertEqual(second.status_code,409)
            self.assertEqual(self.post('/api/auth/cancel',dict(attempt=result.json['attempt'])).status_code,200)
            release.set();self.drain()
        self.assertEqual(self.c.account_epoch,epoch)
        self.assertEqual(self.manager.actual,account['id'])

    def test_game_reconnect_network_failure_does_not_demand_new_account_authorization(self):
        account=self.activate();epoch=self.c.account_epoch
        with patch.object(self.manager.client,'game_login',side_effect=LoginError('network','网络暂时不可用，请稍后重试游戏连接。')):
            result=self.reconnect(account)
        self.assertEqual(result.json['state'],'failed')
        self.assertEqual(self.c.account_epoch,epoch)
        self.assertFalse(self.manager.list_accounts()['accounts'][0]['needs_reauthorization'])
        self.assertFalse(self.browser.get('/api/state').json['login']['needs_reauthorization'])

    def test_definitive_authorization_expiry_is_distinct_from_game_session_expiry(self):
        account=self.activate()
        with patch.object(self.manager.client,'game_login',side_effect=LoginError('authorization_expired','账号授权已失效，请更新此账号授权。')):
            result=self.reconnect(account)
        self.assertEqual(result.json['state'],'failed')
        self.assertEqual(result.json['code'],'authorization_expired')
        self.assertTrue(self.browser.get('/api/state').json['login']['needs_reauthorization'])
        self.assertTrue(self.manager.profile(account['id']))

    def test_reconnect_identity_mismatch_never_replaces_selected_account(self):
        account=self.activate();epoch=self.c.account_epoch;self.transport.owner=2002
        result=self.reconnect(account)
        self.assertEqual(result.json['state'],'failed')
        self.assertEqual(result.json['code'],'identity_changed')
        self.assertEqual(self.c.account_epoch,epoch)
        self.assertEqual(self.manager.actual,account['id'])
        self.assertEqual(str(self.c.user.owner_index),'1001')

    def test_console_sets_browser_binding_for_game_login_without_visiting_account_page(self):
        account=self.activate();browser=self.app.test_client()
        self.assertEqual(browser.get('/').status_code,302)
        cookie=browser.get_cookie('bd2-auth-browser')
        self.assertIsNotNone(cookie);self.assertTrue(cookie.http_only)
        self.broker.beginnings.clear()
        result=browser.post('/api/auth/reconnect',json=dict(id=account['id'],account_epoch=self.c.account_epoch),headers=self.headers)
        self.assertEqual(result.status_code,202,result.text)
        self.drain()
        self.assertEqual(browser.get('/api/auth/attempt/'+result.json['attempt']).json['state'],'connected')

    def test_reconnect_keeps_csrf_and_browser_binding_and_is_read_only_on_page_open(self):
        account=self.activate();before=len(self.transport.calls)
        self.browser.get('/login');self.browser.get('/api/auth/accounts');self.browser.get('/api/state')
        self.assertEqual(len(self.transport.calls),before)
        value=dict(id=account['id'],account_epoch=self.c.account_epoch)
        self.assertEqual(self.browser.post('/api/auth/reconnect',json=value).status_code,403)
        self.assertEqual(self.app.test_client().post('/api/auth/reconnect',json=value,headers=self.headers).status_code,400)
        self.assertEqual(len(self.transport.calls),before)

    def test_removing_only_account_disconnects_but_keeps_pending_evidence(self):
        a = self.activate()
        self.c.persist_pending({'name':'arena','evidence':'saved-original-a'})
        path = self.c.pending_path
        self.assertEqual(self.post('/api/auth/accounts/remove',{'id':a['id']}).status_code,200)
        self.assertIsNone(self.c.session)
        self.assertIsNone(self.manager.index['selected'])
        self.assertTrue(path.is_file())
        self.assertFalse(self.store.exists('account-'+a['id']))

    def test_legacy_migration_copies_context_once_without_changing_original(self):
        session,login = self.manager.client.game_login('synthetic-access')
        c = WebController(catalog=self.catalog,connector=self.connector,evidence=self.root/'old-install')
        self.addCleanup(c.close)
        c.user=login.user_info;c.session=session;c.logged_in_at='previous-login'
        c.settings_path.parent.mkdir(parents=True)
        old=b'{"routine_steps":[]}'
        c.settings_path.write_bytes(old)
        store=AuthStore(self.root/'legacy-vault',protect=lambda b:b'protected:'+b[::-1],unprotect=lambda b:b[10:][::-1])
        manager=AccountManager(c,store=store,client=self.manager.client,migrate=True)
        self.assertEqual(manager.index['accounts'][0]['provider'],'legacy')
        self.assertEqual((self.root/'old-install/settings.private.json').read_bytes(),old)
        self.assertEqual(c.preferences['routine_steps'],[])

    def test_lan_requires_separate_access_auth_and_login_password_is_not_returned(self):
        remote={'REMOTE_ADDR':'192.168.1.42'}
        self.assertEqual(self.browser.get('/api/auth/accounts',environ_overrides=remote).status_code,401)
        result=self.post('/api/access/login',{'password':'wrong'},environ_overrides=remote)
        self.assertEqual(result.status_code,403)
        result=self.post('/api/access/login',{'password':'synthetic-lan-password'},environ_overrides=remote)
        self.assertEqual(result.status_code,200)
        self.assertNotIn('synthetic-lan-password',result.text)
        self.assertEqual(self.browser.get('/api/auth/accounts',environ_overrides=remote).status_code,200)

    def test_unexpected_errors_do_not_return_secrets_or_break_old_connection(self):
        self.activate()
        self.transport.error=RuntimeError('PRIVATE-ERROR-DO-NOT-EXPOSE')
        ident=self.verify()
        result=self.browser.get('/api/auth/attempt/'+ident)
        self.assertEqual(result.json['state'],'failed')
        self.assertNotIn('PRIVATE-ERROR',result.text)
        self.assertEqual(self.c.session['owner_index'],'1001')

    def test_stale_page_cannot_save_settings_after_switch(self):
        self.activate(1001)
        epoch=self.c.account_epoch
        self.activate(1002)
        for url,values in (('/api/settings',{'routine_steps':[]}),('/api/settings/crafting-targets',{'325':5})):
            response=self.browser.post(url,json=values,headers={**self.headers,'X-BD2-Account-Epoch':str(epoch)})
            self.assertEqual(response.status_code,409)
            self.assertEqual(response.json['code'],'account_changed')
        self.assertNotEqual(self.c.preferences['routine_steps'],[])
        self.assertNotIn('crafting_targets',self.c.preferences)

    def test_diagnostics_export_has_no_paths_or_account_authorization(self):
        self.activate()
        result=self.browser.get('/api/auth/diagnostics')
        self.assertEqual(result.status_code,200)
        for value in ('synthetic-',str(self.root),'access_token','refresh_token','session_cookie','owner_index'):
            self.assertNotIn(value,result.text)

    def test_browser_diagnostics_are_whitelisted_and_bound_to_the_attempt(self):
        ident = self.post('/api/auth/begin', {'provider':'google'}).json['attempt']
        event = dict(attempt=ident, stage='popup_closed_waiting', code='auth/popup-closed-by-user')
        self.assertEqual(self.post('/api/auth/client-event', event).status_code, 200)
        other = self.app.test_client()
        other.get('/login')
        self.assertEqual(other.post('/api/auth/client-event', json=event, headers=self.headers).status_code, 400)
        self.assertEqual(other.get('/api/auth/diagnostics').json['authorization_events'], [])
        for invalid in ({**event, 'code':'PRIVATE-CREDENTIAL'}, {**event, 'stage':'https://private.test'},
                        {**event, 'code':{}}, {**event, 'stage':[]}, {**event, 'token':'PRIVATE-CREDENTIAL'}):
            self.assertEqual(self.post('/api/auth/client-event', invalid).status_code, 400)
        result = self.browser.get('/api/auth/diagnostics')
        events = result.json['authorization_events']
        self.assertEqual(len(events), 1)
        self.assertEqual(set(events[0]), {'timestamp','provider','stage','code'})
        self.assertEqual(events[0]['stage'], 'popup_closed_waiting')
        for private in (ident, 'PRIVATE-CREDENTIAL', 'https://private.test'):
            self.assertNotIn(private, result.text)
        self.assertEqual(self.transport.calls, [])

    def test_safe_browser_events_survive_cancel_but_expire_and_have_submission_limits(self):
        ident = self.post('/api/auth/begin', {'provider':'apple'}).json['attempt']
        event = dict(attempt=ident, stage='popup_result_missing', code='auth/popup-closed-by-user')
        for _ in range(20):
            self.assertEqual(self.post('/api/auth/client-event', event).status_code, 200)
        self.assertEqual(self.post('/api/auth/client-event', event).status_code, 400)
        self.post('/api/auth/cancel', {'attempt':ident})
        self.assertEqual(len(self.browser.get('/api/auth/diagnostics').json['authorization_events']), 20)
        self.assertEqual(self.post('/api/auth/client-event', event).status_code, 400)
        for row in self.broker.client_events:
            row['at'] -= 601
        self.assertEqual(self.browser.get('/api/auth/diagnostics').json['authorization_events'], [])

    def test_diagnostics_can_still_be_read_before_visiting_login(self):
        fresh = self.app.test_client()
        result = fresh.get('/api/auth/diagnostics')
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json['authorization_events'], [])

    def test_failed_authorization_has_a_persistent_trace_and_safe_http_details(self):
        from auth_diagnostics import AuthLog
        self.transport.error = LoginError('authorization_rejected', 'NEON 身份交换被官方拒绝（HTTP 403）。',
            diagnostics={'endpoint':'neon_account','http_status':403,'official_code':'INVALID_TOKEN',
                         'body':'SYNTHETIC-PRIVATE-HTTP-BODY'})
        ident = self.verify()
        result = self.browser.get('/api/auth/attempt/'+ident).json
        self.assertEqual(result['state'], 'failed')
        self.assertRegex(result['trace_id'], r'^[a-f0-9]{24}$')
        self.assertEqual(result['code'], 'authorization_rejected')
        response = self.browser.get('/api/auth/logs')
        self.assertEqual(response.status_code, 200)
        rows = response.json['logs']
        self.assertEqual(rows[-1]['stage'], 'validation_failed')
        self.assertEqual(rows[-1]['trace_id'], result['trace_id'])
        self.assertEqual(rows[-1]['http_status'], 403)
        self.assertEqual(rows[-1]['endpoint'], 'neon_account')
        self.assertEqual(rows[-1]['official_code'], 'INVALID_TOKEN')
        self.assertNotIn('SYNTHETIC-PRIVATE', response.text)
        self.post('/api/auth/cancel', {'attempt':ident})
        self.broker.log = AuthLog(self.root/'logs')
        restored = self.browser.get('/api/auth/logs').json['logs']
        self.assertTrue(any(row['stage']=='validation_failed' and row['trace_id']==result['trace_id'] for row in restored))
        self.assertEqual(restored[-1]['stage'], 'authorization_cancelled')

    def test_authorization_logs_enforce_lan_access_and_browser_isolation(self):
        self.verify()
        remote = {'REMOTE_ADDR':'192.168.1.42'}
        self.assertEqual(self.browser.get('/api/auth/logs', environ_overrides=remote).status_code, 401)
        self.post('/api/access/login', {'password':'synthetic-lan-password'}, environ_overrides=remote)
        own = self.browser.get('/api/auth/logs', environ_overrides=remote)
        self.assertEqual(own.status_code, 200)
        self.assertEqual(own.json['scope'], 'current_browser')
        self.assertGreater(len(own.json['logs']), 0)
        other = self.app.test_client()
        other.get('/login')
        other.post('/api/access/login', json={'password':'synthetic-lan-password'}, headers=self.headers, environ_overrides=remote)
        self.assertEqual(other.get('/api/auth/logs', environ_overrides=remote).json['logs'], [])
        self.assertGreater(len(other.get('/api/auth/logs').json['logs']), 0)
        for forbidden in ('synthetic-', 'browser_hash', 'owner_index', 'refresh_token', str(self.root)):
            self.assertNotIn(forbidden, own.text)

    def test_disk_logging_failure_is_visible_and_does_not_break_read_only_authorization(self):
        from auth_diagnostics import AuthLog
        blocked = self.root/'blocked'
        blocked.write_text('existing file', 'utf-8')
        self.broker.log = AuthLog(blocked)
        ident = self.verify()
        self.assertEqual(self.browser.get('/api/auth/attempt/'+ident).json['state'], 'verified')
        result = self.browser.get('/api/auth/logs').json
        self.assertFalse(result['persistent'])
        self.assertGreater(len(result['logs']), 0)
        self.assertIsNone(self.c.logged_in_at)
        self.assertEqual(blocked.read_text('utf-8'), 'existing file')


if __name__=='__main__':unittest.main()
