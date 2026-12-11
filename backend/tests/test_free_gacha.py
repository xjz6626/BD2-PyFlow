import sys
import unittest
import io
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from gacha_module import available_free_pulls, perform_free_pull, perform_all_free_pulls
from assistant_daily import _confirmed_step_mutation
from assistant_service import AssistantService, WorkflowFailure


class FreeGachaTests(unittest.TestCase):
    def info(self, used=0):
        return pb.GachaInfoResponse(schedule_info=[pb.GachaScheduleDBInfo(id=211, start_date=1, end_date=9_999_999_999_999)],
            gacha_user_info=[pb.GachaUserDBInfo(group_id=211, one_free_pick_count=used)])

    def test_expired_unknown_and_used_free_products_are_excluded(self):
        self.assertEqual(available_free_pulls(self.info(1)), [])
        self.assertEqual(available_free_pulls(self.info(), now_ms=10_000_000_000_000), [])
        info = self.info()
        info.schedule_info[0].id = 999999
        self.assertEqual(available_free_pulls(info), [])

    def test_free_request_has_no_ticket_or_paid_fallback(self):
        client = Mock()
        client.send_request.side_effect = [self.info(), pb.GachaBuyResponse()]
        perform_free_pull(client, 10100151)
        call = client.send_request.call_args
        request = call.kwargs['request_proto']
        self.assertEqual((request.id, request.buy_type, len(request.use_gacha_ticket_info)), (10100151, 0, 0))

    def test_used_daily_allowance_never_sends_purchase(self):
        client = Mock()
        client.send_request.return_value = self.info(1)
        self.assertIsNone(perform_free_pull(client, 10100151))
        self.assertEqual(client.send_request.call_count, 1)

    def test_all_free_workflow_does_not_probe_exhausted_pools(self):
        client = Mock()
        client.send_request.return_value = self.info(1)
        with patch('gacha_module.load_gacha_mapping', return_value=[]), redirect_stdout(io.StringIO()):
            perform_all_free_pulls(client)
        self.assertEqual(client.send_request.call_count, 1)


class BatchFreeGachaTests(unittest.TestCase):
    def setUp(self):
        self.used={100:0,200:0}
        self.draws=[]
        self.client=SimpleNamespace(last_result={},rows=[],save=Mock())
        self.service=AssistantService(SimpleNamespace(client=self.client,call=self.call),Mock())
        data=dict(gacha_groups={'100':{'single_id':101},'200':{'single_id':201}},
            gacha_products={str(i):{'count':1,'daily_free':1} for i in (101,201)})
        for target in ('assistant_service.load_client_data','client_data.load_client_data'):
            patcher=patch(target,return_value=data)
            patcher.start()
            self.addCleanup(patcher.stop)
        sleeper=patch('assistant_service.time.sleep')
        self.sleep=sleeper.start()
        self.addCleanup(sleeper.stop)

    def call(self, path, **params):
        if path=='GachaInfo':
            return pb.GachaInfoResponse(schedule_info=[dict(id=i,start_date=1,end_date=10000) for i in self.used],
                gacha_user_info=[dict(group_id=i,one_free_pick_count=count) for i,count in self.used.items()])
        if path=='ServerNowTime':return pb.ServerNowTimeResponse(server_time=1000)
        if path=='ItemInfo':return pb.ItemInfoResponse()
        self.assertEqual(path,'GachaBuy')
        self.assertEqual(params,dict(id=params['id'],buy_type=0))
        self.draws.append(params['id'])
        outcome=next(self.outcomes)
        if outcome=='already_used':self.used[params['id']-1]=1
        transport=dict(path='/GachaBuy',attempt_count=1)
        if outcome=='ok':
            self.used[params['id']-1]+=1
            transport.update(http_status=200,error_type=0)
        elif outcome in ('busy','already_used'):
            transport.update(http_status=200,error_type=-6,packet_code=146,empty_error_payload=True,
                error_message='[GachaBuy] redisSetNx ERROR TRANSACTION')
        self.client.last_result=transport
        self.client.rows.append(dict(path='/GachaBuy',status='returned',decoded=outcome=='ok',transport=transport))
        return pb.GachaBuyResponse() if outcome=='ok' else None

    def test_qualified_retry_continues_free_batch(self):
        self.outcomes=iter(['ok','busy','ok'])
        result=self.service.run('free_all',{})
        self.assertEqual(self.draws,[101,201,201])
        self.assertEqual(len(result),2)
        self.assertFalse(self.service.pending)
        self.assertGreaterEqual(self.sleep.call_count,2)
        self.assertTrue(all(_confirmed_step_mutation('free_all',row) for row in self.client.rows))
        self.assertFalse(_confirmed_step_mutation('pull',self.client.rows[1]))

    def test_persistent_busy_skips_pool_and_keeps_other_pools(self):
        self.outcomes=iter(['busy','busy','ok'])
        result=self.service.run('free_all',{})
        self.assertEqual(self.draws,[101,101,201])
        self.assertTrue(result[0]['result']['skipped'])
        self.assertEqual(self.used,{100:0,200:1})
        self.assertTrue(all(_confirmed_step_mutation('free_all',row) for row in self.client.rows))

    def test_newly_used_allowance_is_not_retried(self):
        self.outcomes=iter(['already_used','ok'])
        self.service.run('free_all',{})
        self.assertEqual(self.draws,[101,201])

    def test_unknown_result_is_not_retried(self):
        self.outcomes=iter(['unknown'])
        with self.assertRaises(WorkflowFailure):self.service.run('free_all',{})
        self.assertEqual(self.draws,[101])
        self.assertTrue(self.service.pending)

