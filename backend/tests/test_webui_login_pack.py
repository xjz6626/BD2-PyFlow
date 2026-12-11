"""Login pack identity survives stale wallets; every transport is an offline fake."""
from contextlib import ExitStack
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock,patch

from google.protobuf.json_format import MessageToDict

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from assistant_cache import QueryCache
from assistant_service import AssistantCondition
from webui import WebController


class LoginPackContextTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        self.stack=ExitStack()
        self.stack.enter_context(patch('webui.ROOT',self.root))
        self.stack.enter_context(patch('webui.data_version',return_value='offline-design'))
        self.connector=Mock(side_effect=AssertionError('Unexpected game connection'))
        tables=Mock();tables.rows.side_effect=lambda n:{1001:NS(fieldMonsterGroupId=[9])} if n=='PackTable' else {}
        self.catalog=NS(tables=tables,annotate=lambda v:MessageToDict(v,preserving_proto_field_name=True))
        self.controller=WebController(self.catalog,self.connector,self.root/'live')
        self.controller.evidence.mkdir()
        self.user=pb.UserDBInfo(owner_index=7,user_key='offline-key',last_play_pack_id=1001,gold=100)
        self.controller.session=dict(owner_index='7',user_key='offline-key',session_cookie='offline-cookie')
        self.controller.user=self.user;self.controller.logged_in_at='offline-login'
        self.controller.bind_login_pack(self.user)
        self.controller.attach_cache(self.user,'offline-login')
        self.calls=[];self.clients=[]

    def tearDown(self):
        self.controller.close();self.stack.close();self.temp.cleanup()

    def connect_fake(self,directory,refresh=False):
        self.assertFalse(refresh,'Background/action reads may not create LoginUser')
        directory.mkdir(parents=True)
        client=NS(directory=directory,owner_index='7',rows=[],reward_responses=[],login_response=None,
            close=Mock(),save=Mock(),on_event=None)
        self.clients.append(client)
        def call(name,**params):
            self.calls.append((name,params))
            self.assertNotEqual(name,'LoginUser')
            request=getattr(pb,name+'Request')(**params)
            response=getattr(pb,name+'Response')()
            if name=='ServerNowTime':response.server_time=100000
            if name=='PackInGameInfo':
                response.position=json.dumps(dict(MapId=101,PlayerPosition=dict(x=0,y=0,z=0)))
            client.rows.append(dict(path='/'+name,status='returned',decoded=True,transport=dict(http_status=200,error_type=0)))
            callback=getattr(client,'on_response',None)
            if callback:callback('/'+name,request,response)
            return response
        return NS(client=client,call=call),None

    def life_sync(self):
        self.connector.side_effect=self.connect_fake
        with patch('assistant_field_talents._world'),patch('assistant_field_talents.candidates',return_value=dict(
                reward=[],monster=[],research=[],manual_rewards=[],blocked_objects=[])):
            self.controller._synchronize('life',True)
        self.assertEqual(self.controller.sync_status['life']['state'],'succeeded')
        options=self.controller.panels['life']['field_talents']
        self.assertTrue(options['available'],options)
        self.assertEqual(options['pack_id'],1001)
        self.assertEqual(options['map_id'],101)
        self.assertIn(('PackInGameInfo',dict(pack_id=1001)),self.calls)
        self.assertIn(('FieldObjectInfo',dict(pack_id=1001)),self.calls)
        self.assertIn(('MonsterInfo',dict(group_id=[9])),self.calls)
        self.assertTrue(all(client.current_pack_id==1001 for client in self.clients))

    def test_workflow_wallet_invalidation_preserves_pack_for_real_life_adapter(self):
        self.connector.side_effect=self.connect_fake
        def run(service,name,value):
            service.api.call('EquipLock',inven_index=1,lock_flag=1)
            return dict(completed=True)
        self.controller.jobs['offline-job']=dict(id='offline-job',started_at='offline-start')
        preview=dict(kind='workflow',name='equip_lock',label='offline mutation',parameters={},mutation=True)
        with patch('webui.AssistantService.run',autospec=True,side_effect=run):
            self.controller._run('offline-job',preview)
        self.assertEqual(self.controller.jobs['offline-job']['state'],'succeeded',self.controller.jobs['offline-job'])
        self.assertIsNone(self.controller.user)
        self.assertFalse(self.controller.wallet_current)
        self.assertEqual(self.controller.cache.data['wallet']['validity'],'stale')
        self.assertEqual(self.controller.current_login_pack(),1001)
        self.life_sync()
        self.assertEqual(self.clients[-1].managed_wallet_snapshot,{})
        self.assertEqual(self.controller.cache.data['wallet']['validity'],'stale')
        self.assertFalse(self.controller.wallet_current)

    def test_restart_restores_verified_wallet_reference_pack_without_http(self):
        login_dir=self.root/'verified-login';login_dir.mkdir()
        login=pb.LoginUserResponse(user_info=self.user)
        (login_dir/'login-response.private.pb').write_bytes(login.SerializeToString())
        self.controller.wallet_login_path.write_text(json.dumps(dict(evidence=str(login_dir),observed_at='offline-login')),'utf8')
        self.controller.cache.data['wallet']['validity']='stale';self.controller.cache.save()
        session=self.root/'session.private.json';session.write_text(json.dumps(self.controller.session),'utf8')
        self.controller.login_pack_context={};self.controller.user=None
        with patch('config.SESSION_CACHE_FILE',str(session)):
            self.controller.restore_explicit_session()
        self.connector.assert_not_called()
        self.assertEqual(self.controller.current_login_pack(),1001)
        self.assertFalse(self.controller.wallet_current)
        self.assertEqual(self.controller.cache.data['wallet']['validity'],'stale')
        self.controller.user=None
        self.life_sync()
        self.assertEqual(self.clients[-1].managed_wallet_snapshot,{})
        self.assertEqual(self.controller.cache.data['wallet']['validity'],'stale')

    def test_explicit_login_switches_owner_and_records_only_its_pack(self):
        login=pb.LoginUserResponse(user_info=dict(owner_index=8,user_key='new-offline-key',last_play_pack_id=2001))
        def connector(directory,refresh=False):
            self.assertTrue(refresh);directory.mkdir(parents=True)
            client=NS(directory=directory,owner_index='8',user_key='new-offline-key',session_cookie='new-offline-cookie',
                rows=[],reward_responses=[],login_response=login,close=Mock(),save=Mock())
            def call(name,**params):
                self.assertIn(name,('Attendance','AttendanceInfo'))
                client.rows.append(dict(path='/'+name,status='returned',decoded=True,transport=dict(http_status=200,error_type=0)))
                return getattr(pb,name+'Response')()
            return NS(client=client,call=call),login.user_info
        self.connector.side_effect=connector
        self.controller.jobs['new-login']=dict(id='new-login',started_at='new-offline-start')
        relationship=NS(refresh=Mock(),user=login.user_info,wallet_current=False,completed=[])
        with patch('webui.RelationshipService',return_value=relationship),patch.object(self.controller,'_named_summary',return_value={}):
            self.controller._run('new-login',dict(kind='action',name='login',label='offline login',parameters={},mutation=False))
        self.assertEqual(self.controller.jobs['new-login']['state'],'succeeded',self.controller.jobs['new-login'])
        self.assertEqual(self.controller.current_login_pack(),2001)
        self.assertEqual(self.controller.login_pack_context,dict(owner_index='8',pack_id=2001))
        self.assertFalse(self.controller.wallet_current)
        self.assertNotEqual(self.controller.cache.data['wallet']['validity'],'valid')

    def test_restart_restores_verified_historical_login_pack_without_http(self):
        login_dir=self.root/'historical-login';login_dir.mkdir()
        (login_dir/'login-response.private.pb').write_bytes(pb.LoginUserResponse(user_info=self.user).SerializeToString())
        self.controller.jobs['original']=dict(name='login',state='succeeded',evidence='historical-login',started_at='offline-login')
        session=self.root/'session.private.json';session.write_text(json.dumps(self.controller.session),'utf8')
        self.controller.user=None;self.controller.login_pack_context={}
        with patch('config.SESSION_CACHE_FILE',str(session)):
            self.controller.restore_explicit_session()
        self.connector.assert_not_called()
        self.controller.user=None
        self.life_sync()
        self.assertFalse(self.controller.wallet_current)

    def test_account_switch_and_invalid_login_cannot_reuse_old_pack(self):
        self.controller.session['owner_index']='8'
        self.assertEqual(self.controller.current_login_pack(),0)
        self.controller.bind_login_pack(self.user)
        self.assertEqual(self.controller.login_pack_context,{})
        self.controller.session['owner_index']='7'
        self.controller.bind_login_pack(pb.UserDBInfo(owner_index=7,last_play_pack_id=0))
        self.assertEqual(self.controller.current_login_pack(),0)
        self.controller.bind_login_pack(self.user)
        self.controller.cache=QueryCache(self.root/'other-cache','8','offline-design')
        self.assertEqual(self.controller.current_login_pack(),0)

    def test_unverified_restart_response_cannot_supply_pack(self):
        login_dir=self.root/'wrong-login';login_dir.mkdir()
        (login_dir/'login-response.private.pb').write_bytes(pb.LoginUserResponse(
            user_info=dict(owner_index=8,user_key='wrong-key',last_play_pack_id=9000)).SerializeToString())
        self.controller.wallet_login_path.write_text(json.dumps(dict(evidence=str(login_dir))),'utf8')
        session=self.root/'session.private.json';session.write_text(json.dumps(self.controller.session),'utf8')
        self.controller.user=None
        with patch('config.SESSION_CACHE_FILE',str(session)):
            self.controller.restore_explicit_session()
        self.assertEqual(self.controller.current_login_pack(),0)
        self.connector.assert_not_called()

    def test_managed_refresh_rebinds_pack_but_does_not_validate_wallet(self):
        current=self.root/'managed-original';current.mkdir()
        client=NS(directory=current,owner_index='7',rows=[],on_event=None,save=Mock())
        login=pb.LoginUserResponse(user_info=dict(owner_index=7,user_key='new-key',last_play_pack_id=1002))
        def connector(directory,refresh=False):
            self.assertTrue(refresh);directory.mkdir()
            return NS(client=NS(owner_index='7',user_key='new-key',session_cookie='new-cookie',login_response=login,close=Mock())),login.user_info
        self.connector.side_effect=connector
        self.controller.refresh_arena_wallet(client,'offline-managed')
        self.assertEqual(self.controller.current_login_pack(),1002)
        self.assertEqual(client.current_pack_id,1002)
        self.assertFalse(self.controller.wallet_current)
        self.assertNotEqual(self.controller.cache.data['wallet']['validity'],'valid')

    def test_managed_refresh_owner_mismatch_clears_login_identity(self):
        current=self.root/'managed-original';current.mkdir()
        client=NS(directory=current,owner_index='7',rows=[],on_event=None,save=Mock())
        login=pb.LoginUserResponse(user_info=dict(owner_index=8,user_key='other-key',last_play_pack_id=9000))
        def connector(directory,refresh=False):
            directory.mkdir();return NS(client=NS(login_response=login,close=Mock())),login.user_info
        self.connector.side_effect=connector
        with self.assertRaises(AssistantCondition):self.controller.refresh_arena_wallet(client,'offline-switch')
        self.assertIsNone(self.controller.session)
        self.assertIsNone(self.controller.user)
        self.assertEqual(self.controller.current_login_pack(),0)
        self.assertFalse(self.controller.wallet_current)


if __name__=='__main__':unittest.main()
