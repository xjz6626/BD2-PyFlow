"""Focused usability/recovery/cache regressions. Synthetic only, no sockets."""
import json
from pathlib import Path
import sys
import tempfile
import threading
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from google.protobuf.json_format import MessageToDict
from assistant_cache import QueryCache, PanelAPI
from assistant_recovery import reconcile_hunt, recovery_descriptor, RecoveryCondition
from assistant_resources import hunt_currency, resource_cards, cafeteria_gate
from webui import WebController, READ_ONLY
from webui_support import failure_category


def costs(kind=32,count=60):
    return pb.ChargeCostInfoResponse(cost_time_info=[dict(cost_item_info=dict(type=kind,item_count=count))])


class CacheTests(unittest.TestCase):
    def test_account_and_data_version_are_isolated_and_persistent(self):
        with tempfile.TemporaryDirectory() as d:
            a=QueryCache(d,'account-A','v1');a.put('CharInfo',{},pb.CharInfoResponse(char_info=[dict(id=10)]));a.save()
            self.assertEqual(QueryCache(d,'account-A','v1').get('CharInfo',{}).char_info[0].id,10)
            self.assertIsNone(QueryCache(d,'account-B','v1').get('CharInfo',{}))
            self.assertIsNone(QueryCache(d,'account-A','v2').get('CharInfo',{}))
            self.assertNotIn('account-A',a.path.name)

    def test_same_int64_protobuf_query_shares_cache_entry(self):
        self.assertEqual(QueryCache.key('MyRoomUserInfo',{'target_owner_index':123,'all':True}),
                         QueryCache.key('MyRoomUserInfo',{'target_owner_index':'123','all':True}))
        self.assertEqual(QueryCache.key('MailInfo',{'start_inven_index':0}),QueryCache.key('MailInfo',{}))

    def test_dynamic_ttl_does_not_expire_stable_inventory(self):
        with tempfile.TemporaryDirectory() as d,patch('assistant_cache.time.time',return_value=100):
            c=QueryCache(d,'a','v');c.put('CharInfo',{},pb.CharInfoResponse());c.put('ItemInfo',{},pb.ItemInfoResponse())
            with patch('assistant_cache.time.time',return_value=121):
                self.assertIsNone(c.get('ItemInfo',{}));self.assertIsNotNone(c.get('CharInfo',{}))

    def test_schedule_start_and_end_use_server_clock_not_permanent_cache(self):
        for start,end in ((110000,200000),(1,110000)):
            with tempfile.TemporaryDirectory() as d,patch('assistant_cache.time.time',return_value=90):
                c=QueryCache(d,'a','v');c.put('ServerNowTime',{},pb.ServerNowTimeResponse(server_time=100000))
                c.put('GachaInfo',{},pb.GachaInfoResponse(schedule_info=[dict(id=1,start_date=start,end_date=end)]))
                with patch('assistant_cache.time.time',return_value=101):self.assertIsNone(c.get('GachaInfo',{}))

    def test_targeted_invalidation_preserves_unrelated_reads(self):
        with tempfile.TemporaryDirectory() as d:
            c=QueryCache(d,'a','v');c.put('ItemInfo',{},pb.ItemInfoResponse());c.put('CharInfo',{},pb.CharInfoResponse())
            c.data['panels']={'growth':dict(responses={'CharInfo':{}}),'adventure':dict(responses={'ItemInfo':{}})}
            c.invalidate({'ItemInfo'})
            self.assertIsNone(c.get('ItemInfo',{}));self.assertIsNotNone(c.get('CharInfo',{}))
            self.assertTrue(c.data['panels']['adventure']['stale']);self.assertNotIn('stale',c.data['panels']['growth'])

    def test_background_panel_reuses_queries_and_cannot_mutate_or_login(self):
        with tempfile.TemporaryDirectory() as d:
            api=Mock();api.call.return_value=pb.ItemInfoResponse()
            p=PanelAPI(api,QueryCache(d,'a','v'),READ_ONLY)
            p.call('ItemInfo');p.call('ItemInfo');self.assertEqual(api.call.call_count,1)
            for name in ('LoginUser','HuntDispatch','PvpBattleMatching'):
                with self.assertRaises(ValueError):p.call(name)
            self.assertEqual(api.call.call_count,1)


class ResourceTests(unittest.TestCase):
    def test_cafeteria_minimum_uses_server_milliseconds_and_table_minutes(self):
        tables=NS(rows=lambda _:{1:NS(minRewardTime=10)})
        info=pb.CafeteriaInfoResponse(cafeteria_info=dict(level=1,reward_receipt_time=1_000))
        self.assertFalse(cafeteria_gate(info,tables,601_000)['eligible'])
        self.assertTrue(cafeteria_gate(info,tables,601_001)['eligible'])
        info.cafeteria_info.level=0
        self.assertFalse(cafeteria_gate(info,tables,999_000)['eligible'])

    def test_rice_and_torch_follow_skyway_design_not_dungeon_label(self):
        tables=NS(rows=lambda _:{(3,1):NS(groupId=3,id=1,apType=2)})
        self.assertEqual(hunt_currency(NS(typeGroupId=1,typeId=1),tables),21)
        self.assertEqual(hunt_currency(NS(typeGroupId=3,typeId=1),tables),32)
        with self.assertRaises(ValueError):hunt_currency(NS(typeGroupId=4,typeId=1),tables)

    def test_free_and_stack_are_separate_with_noncurrent_provenance(self):
        default=NS(huntingApMax=90,torchLightApMax=60,maxFreePvpTicket=40,dailyResetTime='09:00:00')
        tables=NS(rows=lambda _:{0:default})
        for kind,stack in ((15,24),(21,23),(32,33)):
            card=resource_cards(costs(kind,52),tables,1794787200000,
                dict(balances={str(stack):999},observed_at='explicit-login'))[0]
            self.assertEqual((card['type'],card['count'],card['stack_type'],card['stack_count']),(kind,52,stack,999))
            self.assertFalse(card['stack_current']);self.assertIn('不能',card['expiry'])
            self.assertIn('每日',card['recovery']);self.assertGreater(int(card['next_recovery_time']),1794787200000)


class RecoveryTests(unittest.TestCase):
    def test_arena_rejection_in_daily_runner_uses_actual_operation(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);before=costs(15,3);user=pb.PvpBattleUserInfoResponse()
            rows=[dict(path='/ChargeCostInfo',prefix='001',decoded=True),
                  dict(path='/PvpBattleUserInfo',prefix='002',decoded=True),
                  dict(path='/PvpBattleMatching',prefix='003',status='returned',transport=dict(http_status=200,error_type=-18))]
            (root/'ledger.private.json').write_text(json.dumps(rows))
            (root/'001.response.private.pb').write_bytes(before.SerializeToString())
            (root/'002.response.private.pb').write_bytes(user.SerializeToString())
            (root/'003.request.private.pb').write_bytes(pb.PvpBattleMatchingRequest(boost_pvp_ticket=1).SerializeToString())
            controller=NS(pending_case=dict(name='daily_run',evidence=d),persist_pending=Mock(),
                          recovery=lambda:dict(operation='arena'),reconciliation_required=True)
            api=Mock();api.call.side_effect=[pb.BattleVerifyStateResponse(state=3),before,user]
            WebController.reconcile_arena(controller,api)
            controller.persist_pending.assert_called_once_with(None)
            self.assertFalse(controller.reconciliation_required)
            self.assertTrue(all(c.args[0] in READ_ONLY for c in api.call.call_args_list))

    def fixture(self,root):
        source=root/'failure';source.mkdir();previous=root/'before';previous.mkdir();destination=root/'check';destination.mkdir()
        rows=[dict(path='/HuntDispatchInfo',prefix='001',decoded=True,status='returned'),
              dict(path='/HuntDispatch',prefix='002',decoded=False,status='returned',transport=dict(http_status=200,error_type=-18,
                  error_message="User's charge cost time has not yet been reset. (elementType: 32, lastChargeTime: 2026-11-15 11:48:36)"))]
        (source/'ledger.private.json').write_text(json.dumps(rows))
        before=pb.HuntDispatchInfoResponse();items=pb.ItemInfoResponse(item_info=[dict(type=8,item_id=115,item_count=2)])
        (source/'001.response.private.pb').write_bytes(before.SerializeToString())
        (source/'002.request.private.pb').write_bytes(pb.HuntDispatchRequest(hunt_dispatch_group_id=2,hunt_dispatch_id=21,count=1).SerializeToString())
        (previous/'ledger.private.json').write_text(json.dumps([dict(path='/ItemInfo',prefix='001',decoded=True)]))
        (previous/'001.response.private.pb').write_bytes(items.SerializeToString())
        case=dict(name='hunt',evidence=str(source),started_at='2026-11-16T12:31:00')
        history=[dict(name='panel',state='succeeded',evidence=str(previous),started_at='2026-11-16T12:30:00')]
        table=NS(rows=lambda n:{(2,21):NS(typeGroupId=7,typeId=1)} if n=='HuntDispatchTable' else {(7,1):NS(apType=2)})
        api=Mock();api.client.directory=destination;api.call.side_effect=[before,items,costs()]
        return case,history,NS(tables=table),api,rows,items

    def test_old_hunt_exact_rejection_can_recover_with_three_queries_zero_mutations(self):
        with tempfile.TemporaryDirectory() as d:
            case,history,catalog,api,_,_=self.fixture(Path(d))
            result=reconcile_hunt(api,case,history,catalog,READ_ONLY)
            self.assertTrue(result['checks']['inventory_unchanged'])
            self.assertEqual([v.args[0] for v in api.call.call_args_list],['HuntDispatchInfo','ItemInfo','ChargeCostInfo'])
            self.assertEqual(api.call.call_args.kwargs,{'element_type':[32]})

    def test_same_code_wrong_diagnostic_timeout_and_missing_preflight_cannot_unlock(self):
        for mode in ('wrong-diagnostic','timeout','missing-preflight'):
            with tempfile.TemporaryDirectory() as d:
                case,history,catalog,api,rows,_=self.fixture(Path(d))
                if mode=='wrong-diagnostic':rows[-1]['transport']['error_message']='Some other -18'
                if mode=='timeout':rows[-1]['transport']={'transport_error':True}
                if mode=='missing-preflight':rows=rows[1:]
                (Path(case['evidence'])/'ledger.private.json').write_text(json.dumps(rows))
                with self.assertRaises(RecoveryCondition):reconcile_hunt(api,case,history,catalog,READ_ONLY)
                api.call.assert_not_called()

    def test_inventory_drift_never_unlocks_or_replays_hunt(self):
        with tempfile.TemporaryDirectory() as d:
            case,history,catalog,api,_,_=self.fixture(Path(d))
            api.call.side_effect=[pb.HuntDispatchInfoResponse(),pb.ItemInfoResponse(),costs()]
            with self.assertRaises(RecoveryCondition):reconcile_hunt(api,case,history,catalog,READ_ONLY)
            self.assertTrue(all(c.args[0] in READ_ONLY for c in api.call.call_args_list))

    def test_pending_dispatch_uses_actual_last_mutation_inside_daily_runner(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'ledger.private.json'
            for path,expected in (('/HuntDispatch','hunt_check'),('/PvpBattleMatching','arena_check'),('/MissionClear','missions_check'),('/MailOpen',None)):
                p.write_text(json.dumps([dict(path=path,decoded=True,status='returned',transport=dict(http_status=200,error_type=0))]))
                r=recovery_descriptor(dict(name='daily_run',evidence=d),READ_ONLY)
                self.assertEqual(r['action'],expected)
                self.assertEqual(r['can_resume'],path=='/PvpBattleMatching')


class SynchronizationTests(unittest.TestCase):
    def test_background_uses_one_worker_deduplicates_and_never_writes_user_history(self):
        with tempfile.TemporaryDirectory() as d:
            tables=NS(databases={})
            api=Mock();api.hits=[];api.client.rows=[];api.call.side_effect=lambda name,**_: getattr(pb,name+'Response')()
            connected=threading.Event();release=threading.Event()
            def connector(*_,**kw):connected.set();release.wait(5);return api,None
            c=WebController(NS(tables=tables,annotate=lambda m:MessageToDict(m)),connector,Path(d));c.logged_in_at='explicit-login'
            try:
                first=c.synchronize('system');self.assertTrue(connected.wait(5))
                second=c.synchronize('system');self.assertTrue(second['deduplicated'])
                self.assertFalse(first['deduplicated']);self.assertEqual(c.pool._max_workers,1)
                release.set();c.pool.submit(lambda:None).result(5)
                self.assertEqual(c.sync_status['system']['state'],'succeeded')
                self.assertFalse(c.jobs);self.assertFalse(c.history_path.exists())
                self.assertEqual([v.args[0] for v in api.call.call_args_list],['NoticeInfo','ServerNowTime'])
                self.assertEqual(c.synchronize('system')['state'],'cached')
            finally:release.set();c.close()

    def test_open_without_explicit_session_never_connects(self):
        with tempfile.TemporaryDirectory() as d:
            connector=Mock();c=WebController(NS(tables=NS(databases={})),connector,Path(d))
            try:
                with self.assertRaises(ValueError):c.synchronize('system')
                connector.assert_not_called()
            finally:c.close()

    def test_failed_sync_preserves_cached_panel_and_reports_failure(self):
        with tempfile.TemporaryDirectory() as d:
            connector=Mock(side_effect=RuntimeError('offline'));c=WebController(NS(tables=NS(databases={})),connector,Path(d))
            c.logged_in_at='explicit-login';c.panels['system']=dict(responses={'NoticeInfo':{}},queried_at='before')
            try:
                c.synchronize('system');c.pool.submit(lambda:None).result(5)
                self.assertTrue(c.panels['system']['stale']);self.assertEqual(c.panels['system']['queried_at'],'before')
                self.assertEqual(c.sync_status['system']['state'],'failed');self.assertFalse(c.jobs)
            finally:c.close()


class FailureTests(unittest.TestCase):
    def test_distinguishes_local_rejection_unknown_post_query_and_engine(self):
        row=lambda name,**t:dict(path='/'+name,status='returned',transport=t)
        good=row('HuntDispatch',http_status=200,error_type=0)
        refused=row('HuntDispatch',http_status=200,error_type=-18)
        unknown=row('HuntDispatch',transport_error=True)
        post=row('ItemInfo',transport_error=True)
        classify=lambda rows,**kw:failure_category(rows,READ_ONLY,**kw)
        self.assertEqual(classify([],local=True),'local_validation')
        self.assertEqual(classify([refused],uncertain=True),'business_rejected')
        self.assertEqual(classify([unknown],uncertain=True),'network_unknown')
        self.assertEqual(classify([good,post],uncertain=True),'post_query_failed')
        self.assertEqual(classify([post]),'query_failed')
        self.assertEqual(classify([good],unsupported=True,uncertain=True),'engine_unsupported')


if __name__=='__main__':unittest.main()
