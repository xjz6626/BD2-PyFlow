"""Offline web/catalog checks. No game requests and no login-cache writes."""
import json
from pathlib import Path
import re
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from captured_api import CapturedAPI
from game_catalog import NameCatalog, DATA
from webui import WebController, create_app, routes_public, safe


@unittest.skipUnless((DATA/'current-design-protocol.pb').exists(),'Local current design snapshot required')
class WebUITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalog=NameCatalog()

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.connector=Mock(side_effect=AssertionError('Unexpected game connection'))
        self.controller=WebController(self.catalog,self.connector,Path(self.temp.name))
        self.app=create_app(self.controller)
        self.client=self.app.test_client()
        self.host={'Host':'127.0.0.1:8765'}
        html=self.client.get('/',headers=self.host).text
        token=re.search(r'name="bd2-csrf" content="([^"]+)"',html).group(1)
        self.headers={**self.host,'X-BD2-CSRF':token}

    def tearDown(self):
        self.controller.close()
        self.temp.cleanup()

    def post(self,path,value):return self.client.post(path,json=value,headers=self.headers)

    def connect_fake(self,api):
        def connect(directory,**kwargs):
            directory.mkdir(parents=True)
            return api,None
        self.connector.side_effect=connect
        self.controller.logged_in_at='test-session'

    def wait_job(self):
        # Drain the executor using a barrier instead of timing/polling the test.
        self.controller.pool.submit(lambda:None).result(timeout=10)
        return list(self.controller.jobs.values())[-1]

    def test_open_search_and_prepare_are_offline(self):
        for path in ('/','/api/meta','/api/state','/api/names?q=7007','/static/app.js'):
            with self.client.get(path,headers=self.host) as response:
                self.assertEqual(response.status_code,200)
        r=self.post('/api/prepare',dict(kind='route',name='CharInfo',parameters={}))
        self.assertEqual(r.status_code,200)
        self.assertEqual(r.json['network_requests_sent'],0)
        self.connector.assert_not_called()

    def test_state_polling_does_not_read_the_active_workers_recovery_journal(self):
        self.controller.active='active-local-job'
        self.controller.pending_case=dict(name='arena',evidence='synthetic-active-journal')
        self.controller.reconciliation_required=True
        with patch('webui.recovery_descriptor',side_effect=json.JSONDecodeError('write in progress','',0)) as descriptor:
            response=self.client.get('/api/state',headers=self.host)
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.json['active'],'active-local-job')
        self.assertIsNone(response.json['recovery'])
        self.assertTrue(response.json['reconciliation_required'])
        self.assertTrue(response.json['arena_pending'])
        self.assertIsNotNone(self.controller.pending_case)
        descriptor.assert_not_called()
        self.connector.assert_not_called()

    def test_state_polling_exposes_recovery_after_the_worker_stops(self):
        self.controller.pending_case=dict(name='arena',evidence='synthetic-stopped-journal')
        expected=dict(operation='arena',action='arena_check',can_resume=False,stage='settlement_unknown')
        with patch('webui.recovery_descriptor',return_value=expected) as descriptor:
            response=self.client.get('/api/state',headers=self.host)
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.json['recovery'],expected)
        descriptor.assert_called_once()
        self.connector.assert_not_called()

    def test_abandon_old_operations_clears_lock_and_resume_without_sending_game_requests(self):
        c=self.controller
        root=Path(self.temp.name)/'old'
        root.mkdir()
        ledger=root/'ledger.private.json'
        ledger.write_text('[]','utf-8')
        case=dict(name='equipment_salvage',kind='workflow',evidence=str(root))
        c.persist_pending(case)
        c.reconciliation_required=True
        error='流程未完成；已停止后续步骤，请核对当前状态。'
        daily_job='0'*16
        c.jobs={'failed':dict(id='failed',name='equipment_salvage',state='failed',error=error,evidence=str(root)),
                daily_job:dict(id=daily_job,name='daily_run',state='succeeded',result={'daily_summary':{'status':'partial'}}),
                'done':dict(id='done',name='mail',state='succeeded')}
        c.panels={'equipment':{'queried_at':'old'}}
        c.intents={'old':{}}
        state=self.client.get('/api/state',headers=self.host).json
        offer=state['abandonment']
        self.assertEqual(offer['jobs'],['failed',daily_job])
        url='/api/recovery/abandon'
        self.assertEqual(self.client.post(url,json=dict(confirm=True,token=offer['token']),headers=self.host).status_code,403)
        self.assertEqual(self.post(url,dict(confirm=False,token=offer['token'])).status_code,400)
        self.assertEqual(self.post(url,dict(confirm=True,token='a'*64)).status_code,409)
        self.assertTrue(c.reconciliation_required)
        result=self.post(url,dict(confirm=True,token=offer['token']))
        self.assertEqual(result.status_code,200)
        self.assertEqual(result.json['network_requests_sent'],0)
        self.assertEqual(result.json['abandoned_jobs'],2)
        self.assertFalse(c.reconciliation_required)
        self.assertIsNone(json.loads(c.pending_path.read_text('utf8')))
        archive,=list((Path(self.temp.name)/'abandoned-recovery').glob('*.private.json'))
        self.assertEqual(json.loads(archive.read_text('utf8'))['pending'],case)
        saved=json.loads(c.history_path.read_text('utf8'))
        self.assertEqual(saved[0]['error'],error)
        self.assertIn('abandoned_at',saved[0])
        self.assertNotIn('abandoned_at',saved[2])
        self.assertEqual(ledger.read_text('utf8'),'[]')
        self.assertFalse(c.panels)
        self.assertFalse(c.intents)
        self.assertIsNone(c.daily_recovery())
        self.assertIsNone(c.abandonment())
        denied=self.post('/api/prepare',dict(kind='action',name='daily_resume',parameters={'job_id':daily_job}))
        self.assertEqual(denied.status_code,400)
        self.assertIn('没有对应的已保存日常计划',denied.json['error'])
        self.assertEqual(self.post('/api/prepare',dict(kind='workflow',name='equip_lock',parameters={'equipment':1,'locked':True})).status_code,200)
        self.connector.assert_not_called()

    def test_abandonment_cannot_clear_a_changed_case_or_a_running_query(self):
        c=self.controller
        c.pending_case=dict(name='equipment_salvage',evidence='first')
        c.reconciliation_required=True
        original=c.abandonment()['token']
        c.pending_case=dict(name='smelt',evidence='second')
        url='/api/recovery/abandon'
        self.assertEqual(self.post(url,dict(confirm=True,token=original)).status_code,409)
        token=c.abandonment()['token']
        c.sync_tasks['equipment']=True
        self.assertEqual(self.post(url,dict(confirm=True,token=token)).status_code,409)
        self.assertTrue(c.reconciliation_required)
        self.assertEqual(c.pending_case['evidence'],'second')
        self.connector.assert_not_called()

    def test_unreadable_recovery_still_offers_local_abandonment(self):
        c=self.controller
        c.pending_case=dict(name='equipment_salvage',evidence='old')
        c.reconciliation_required=True
        with patch('webui.recovery_descriptor',side_effect=json.JSONDecodeError('broken journal','',0)):
            state=self.client.get('/api/state',headers=self.host)
        self.assertEqual(state.status_code,200)
        self.assertIsNotNone(state.json['abandonment'])
        self.assertIsNone(state.json['recovery']['action'])

    def test_new_recovery_entries_are_read_only_even_while_mutations_are_locked(self):
        self.controller.reconciliation_required=True
        for name in ('shop_check','refine_check','routine_check','equip_main_check','equipment_economy_check',
                     'growth_plan_check','inventory_loadout_check','crafting_plan_check','field_check','field_talent_check','arcade_check','permanent_check','exploration_battle_check'):
            with self.subTest(name=name):
                response=self.post('/api/prepare',dict(kind='action',name=name,parameters={}))
                self.assertEqual(response.status_code,200)
                self.assertFalse(response.json['mutation'])
                self.assertEqual(response.json['network_requests_sent'],0)
        self.connector.assert_not_called()

    def test_routine_recovery_keeps_pending_until_resolution_is_proven(self):
        case=dict(name='daily_room_visit',evidence=self.temp.name)
        self.controller.pending_case=case
        self.controller.reconciliation_required=True
        api=CapturedAPI(Mock())
        with patch('assistant_routine_tasks.reconcile_routine',return_value=dict(resolved=False)):
            with self.assertRaises(ValueError):self.controller.reconcile_routine(api)
        self.assertEqual(self.controller.pending_case,case)
        self.assertTrue(self.controller.reconciliation_required)
        with patch('assistant_routine_tasks.reconcile_routine',return_value=dict(resolved=True,mutation_requests_sent=0)), \
                patch.object(self.controller,'resolve_daily_recovery',side_effect=ValueError('missing proof')):
            with self.assertRaises(ValueError):self.controller.reconcile_routine(api)
        self.assertEqual(self.controller.pending_case,case)
        self.assertTrue(self.controller.reconciliation_required)
        with patch('assistant_routine_tasks.reconcile_routine',return_value=dict(resolved=True,mutation_requests_sent=0)):
            result=self.controller.reconcile_routine(api)
        self.assertTrue(result['resolved'])
        self.assertIsNone(self.controller.pending_case)
        self.assertFalse(self.controller.reconciliation_required)

    def test_new_original_battle_resume_requires_matching_recoverable_case(self):
        self.controller.reconciliation_required=True
        case=dict(name='daily_run',evidence=self.temp.name)
        self.controller.pending_case=case
        for action,operation in(('exploration_battle_resume','exploration_battle'),('permanent_resume','permanent')):
            with self.subTest(action=action):
                for status in(None,dict(operation='arena',can_resume=True),dict(operation=operation,can_resume=False)):
                    with patch.object(self.controller,'recovery',return_value=status):
                        response=self.post('/api/prepare',dict(kind='action',name=action,parameters={}))
                    self.assertEqual(response.status_code,400)
                with patch.object(self.controller,'recovery',return_value=dict(operation=operation,can_resume=True)):
                    response=self.post('/api/prepare',dict(kind='action',name=action,parameters={}))
                self.assertEqual(response.status_code,200)
                self.assertTrue(response.json['mutation'])
                self.assertEqual(response.json['network_requests_sent'],0)
                self.assertEqual(self.controller.pending_case,case)
        self.connector.assert_not_called()

    def test_daily_settings_save_preserves_existing_shop_preferences(self):
        shops=dict(wishlist=['500001:1:1'],reserves={'22:0':200})
        self.controller.preferences['shops']=shops
        response=self.post('/api/settings',dict(routine_steps=['mail']))
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.json['shops'],shops)
        self.connector.assert_not_called()

    def test_crafting_targets_merge_persist_and_survive_daily_save(self):
        url='/api/settings/crafting-targets'
        self.assertEqual(self.post(url,{'325':2,'301':5}).json,{'325':2,'301':5})
        self.assertEqual(self.post(url,{'325':0}).json,{'325':0,'301':5})
        for invalid in ({'1':3},{'325':-1},{'325':True},[325,2]):
            self.assertEqual(self.post(url,invalid).status_code,400)
        response=self.post('/api/settings',dict(routine_steps=['mail'],crafting_targets={'325':99}))
        self.assertEqual(response.json['crafting_targets'],{'325':0,'301':5})
        stored=json.loads(self.controller.settings_path.read_text('utf-8'))
        self.assertEqual(stored['crafting_targets'],{'325':0,'301':5})
        self.connector.assert_not_called()

    def test_coverage_keeps_capture_and_source_distinct(self):
        rows=routes_public()
        from captured_api import FISH_MANIFEST, MANIFEST, ROUTES
        self.assertEqual(sum(r['captured'] for r in rows),len(MANIFEST['routes'])+len(FISH_MANIFEST['routes']))
        self.assertEqual(sum(r['archived'] for r in rows),7)
        self.assertEqual(len(rows),len(ROUTES))
        self.assertEqual(len({r['name'] for r in rows}),len(ROUTES))
        sweep=next(r for r in rows if r['name']=='QuickBattle')
        self.assertFalse(sweep['captured']);self.assertEqual(sweep['mode'],'managed')
        self.assertFalse(next(r for r in rows if r['name']=='DatingApBuy')['captured'])
        change=next(r for r in rows if r['name']=='MonsterHuntChangeTeam')
        self.assertFalse(change['captured'])
        self.assertEqual(change['mode'],'managed')
        fish=next(r for r in rows if r['name']=='FishingShopSell')
        self.assertTrue(fish['captured']);self.assertEqual(fish['mode'],'managed')

    def test_dangerous_info_suffix_is_not_used_as_policy(self):
        rows={r['name']:r for r in routes_public()}
        self.assertEqual(rows['AllCharRefresh']['mode'],'mutation')
        self.assertEqual(rows['PvpBattleMatching']['mode'],'mutation')
        self.assertEqual(rows['Attendance']['mode'],'mutation')

    def test_cross_origin_and_csrf_are_rejected(self):
        data=dict(kind='route',name='CharInfo',parameters={})
        self.assertEqual(self.client.post('/api/prepare',json=data,headers=self.host).status_code,403)
        self.assertEqual(self.client.get('/api/meta',headers={'Host':'evil.test'}).status_code,403)
        self.assertEqual(self.client.post('/api/prepare',json=data,headers={**self.headers,'Origin':'https://evil.test'}).status_code,403)
        self.connector.assert_not_called()

    def test_wildcard_listener_accepts_lan_addresses_and_local_hostname(self):
        import socket
        client=create_app(self.controller,bind_host='0.0.0.0').test_client()
        for host in ('192.168.1.10:8772','10.0.0.20:8773',socket.gethostname().lower()+':8772'):
            with self.subTest(host=host):
                response=client.get('/api/meta',headers={'Host':host})
                self.assertEqual(response.status_code,200)
                self.assertEqual(response.json['canonical_url'],'http://'+host)
                self.assertEqual(response.json['listen_host'],'0.0.0.0')
        for host in ('evil.test:8772','192.168.1.10.evil.test:8772'):
            self.assertEqual(client.get('/api/meta',headers={'Host':host}).status_code,403)
        self.connector.assert_not_called()

    def test_lan_settings_keep_same_origin_and_csrf_checks(self):
        client=create_app(self.controller,bind_host='0.0.0.0').test_client()
        host={'Host':'192.168.1.10:8772'}
        html=client.get('/',headers=host).text
        token=re.search(r'name="bd2-csrf" content="([^"]+)"',html).group(1)
        headers={**host,'X-BD2-CSRF':token,'Origin':'http://192.168.1.10:8772'}
        value=dict(routine_steps=['mail'])
        self.assertEqual(client.post('/api/settings',json=value,headers=host).status_code,403)
        for extra in ({'Origin':'http://evil.test'},{'Origin':'http://192.168.1.10:8773'},
                      {'Sec-Fetch-Site':'cross-site'}):
            self.assertEqual(client.post('/api/settings',json=value,headers={**headers,**extra}).status_code,403)
        self.assertEqual(client.post('/api/settings',json=value,headers=headers).status_code,200)
        self.connector.assert_not_called()

    def test_loopback_override_rejects_lan_and_ipv6_listener_accepts_ipv6_hosts(self):
        self.assertEqual(self.client.get('/api/meta',headers={'Host':'192.168.1.10:8772'}).status_code,403)
        client=create_app(self.controller,bind_host='::').test_client()
        response=client.get('/api/meta',headers={'Host':'[fd00::123]:8772'})
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.json['canonical_url'],'http://[fd00::123]:8772')
        self.assertEqual(response.json['listen_host'],'::')
        self.connector.assert_not_called()

    def test_managed_login_settlement_and_relationship_routes_blocked(self):
        for name in ('LoginUser','BattleEnd','PvpBattleEnd','FriendshipGift','DatingMessageUpdate'):
            self.assertEqual(self.post('/api/prepare',dict(kind='route',name=name,parameters={})).status_code,400)
        self.connector.assert_not_called()

    def test_unknown_fields_sequence_and_credentials_fail_before_network(self):
        for params in ({'id':1},{'seq':10},{'access_token':'never-echo-this'}):
            r=self.post('/api/prepare',dict(kind='route',name='CharInfo',parameters=params))
            self.assertEqual(r.status_code,400)
            self.assertNotIn('never-echo-this',r.text)
        self.connector.assert_not_called()

    def test_single_use_intent_sends_once(self):
        api=Mock();api.call.return_value=pb.ServerNowTimeResponse(server_time=123456)
        self.connect_fake(api)
        r=self.post('/api/prepare',dict(kind='route',name='ServerNowTime',parameters={}))
        self.assertEqual(self.post('/api/execute',{'intent':r.json['intent']}).status_code,202)
        job=self.wait_job()
        self.assertEqual(job['state'],'succeeded')
        self.assertEqual(self.post('/api/execute',{'intent':r.json['intent']}).status_code,400)
        self.assertEqual(api.call.call_count,1)

    def test_generic_unverified_mutation_is_blocked_before_connection(self):
        api=Mock();api.call.return_value=None
        api.client.last_result={'transport_error':True}
        self.connect_fake(api)
        p=self.post('/api/prepare',dict(kind='route',name='Attendance',parameters={}))
        self.assertEqual(p.status_code,400)
        self.assertEqual(p.json['network_requests_sent'],0)
        api.call.assert_not_called()

    def test_human_action_bounds_and_cost_preview(self):
        for name,params in [('dating',{'group_id':1,'episodes':4}),('buy',{'count':4}),
                            ('gift',{'friendship_id':1002,'inventory_index':'1','count':0}),
                            ('counsel',{'friendship_id':1002,'quick':'false'})]:
            self.assertEqual(self.post('/api/prepare',dict(kind='action',name=name,parameters=params)).status_code,400)
        p=self.post('/api/prepare',dict(kind='action',name='buy',parameters={'count':2,'price_index':0}))
        self.assertEqual(p.json['cost'],{'name':'装饰币','count':100})
        p=self.post('/api/prepare',dict(kind='action',name='partner_claim',parameters={'route':'PvpBattleEnd','inven_index':1,'reward_step':1}))
        self.assertEqual(p.status_code,400)
        p=self.post('/api/prepare',dict(kind='action',name='partner_claim',parameters={'route':'CharPartnerReward','inven_index':'123','reward_step':1}))
        self.assertEqual(p.status_code,200)
        self.connector.assert_not_called()

    def test_inventory_indices_remain_exact_strings(self):
        index=9007199254740993
        value=pb.ItemInfoResponse(item_info=[pb.ItemDBInfo(item_unique_id=index,item_id=7007,type=8,item_count=19)])
        obj=self.catalog.annotate(value)['item_info'][0]
        self.assertEqual(obj['item_unique_id'],str(index))
        self.assertEqual(obj['_name']['name'],'特调饮料')
        p=self.post('/api/prepare',dict(kind='action',name='gift',parameters={'friendship_id':1002,'inventory_index':str(index),'count':1}))
        # Stored Python integer never passes through a JavaScript number; the UI
        # preview/receipt is exported as a string for inventory index fields.
        self.assertEqual(self.controller.intents[p.json['intent']]['preview']['parameters']['inventory_index'],index)
        self.assertEqual(p.json['parameters']['inventory_index'],str(index))

    def test_namespaces_do_not_conflate_character_costume_and_inventory(self):
        self.assertEqual(self.catalog.lookup('character',10)['name'],'拉德尔')
        self.assertEqual(self.catalog.lookup('unique_character',10)['name'],'席比雅')
        self.assertEqual(self.catalog.lookup('friendship',1002)['display_name'],'席比雅 · 剑后')
        self.assertFalse(self.catalog.lookup('character',9007199254740993)['resolved'])
        self.assertEqual(self.catalog.lookup('dating',1)['costume_id'],'3303')

    def test_common_local_text_and_missing_text_explicit(self):
        title=self.catalog.lookup('title',1)
        self.assertEqual(title['name'],'恶魔审判者')
        self.assertEqual(title['text_table'],'LocalTextTable')
        self.assertFalse(self.catalog.lookup('box',1)['resolved'])
        self.assertEqual(self.catalog.lookup('box',1)['text_id'],'0')

    def test_redaction_nested_and_name_labels_safe(self):
        obj=safe({'userKey':'a','nested':[{'accessToken':'b','Cookie':'c','user_id':'d','item_id':7007}]})
        self.assertEqual(obj['userKey'],'[已隐藏]')
        self.assertEqual(obj['nested'][0]['item_id'],7007)
        self.assertNotIn('"b"',json.dumps(obj))
        value=pb.UserDBInfo(user_key='not-public',user_id='not-public-either',gold=100)
        self.assertNotIn('not-public',json.dumps(safe(self.catalog.annotate(value))))

    def test_query_response_gets_real_names_without_changing_ids(self):
        api=Mock();api.call.return_value=pb.CostumeInfoResponse(costume_info=[pb.CostumeDBInfo(id=1002,inven_index=123)])
        self.connect_fake(api)
        p=self.post('/api/prepare',dict(kind='route',name='CostumeInfo',parameters={}))
        self.post('/api/execute',{'intent':p.json['intent']})
        result=self.wait_job()['result']['response']['costume_info'][0]
        self.assertEqual(result['id'],1002)
        self.assertEqual(result['inven_index'],'123')
        self.assertEqual(result['_name']['display_name'],'席比雅 · 剑后')


if __name__=='__main__':unittest.main()
