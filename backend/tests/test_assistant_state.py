"""Business status, source provenance and shared gate integration. No sockets."""
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from assistant_cache import QueryCache, PanelAPI
from assistant_resources import cafeteria_gate, hunt_gate, hunt_plan
from assistant_service import AssistantCondition, AssistantService
from assistant_state import decision
from captured_api import CapturedAPI
from game_catalog import NameCatalog, DATA


def balances(amount=None):
    return pb.ChargeCostInfoResponse(cost_time_info=[] if amount is None else
        [dict(cost_item_info=dict(type=21,item_count=amount))])


class BusinessStateTests(unittest.TestCase):
    def setUp(self):
        self.row=NS(groupId=2,typeGroupId=1,typeId=1,packId=1,difficulty=0,apPerTime=8)
        self.tables=NS(rows=lambda _: {})
        self.responses=dict(PackInfo=pb.PackInfoResponse(pack_info=[dict(id=1,is_pack_complete=True)]),
                            SkyWayInfo=pb.SkyWayInfoResponse(sky_way_info=[dict(group_id=1,max_clear_level=0)]))

    def test_missing_progress_is_not_locked_account(self):
        gate=hunt_gate(self.row,{})
        self.assertEqual(gate['status'],'missing_state')
        self.assertEqual(set(gate['missing_state']),{'PackInfo','SkyWayInfo'})
        gate=hunt_gate(self.row,dict(PackInfo=pb.PackInfoResponse(),SkyWayInfo=pb.SkyWayInfoResponse()))
        self.assertEqual(gate['status'],'unavailable')

    def test_missing_currency_is_not_zero(self):
        missing=hunt_plan(self.row,{**self.responses,'ChargeCostInfo':balances()},self.tables)
        empty=hunt_plan(self.row,{**self.responses,'ChargeCostInfo':balances(0)},self.tables)
        self.assertEqual(missing['status'],'missing_state')
        self.assertIn('ChargeCostInfo:21',missing['missing_state'])
        self.assertEqual(empty['status'],'unavailable')

    def test_count_uses_same_free_only_payment_and_limit_as_panel(self):
        responses={**self.responses,'ChargeCostInfo':balances(17)}
        panel=hunt_plan(self.row,responses,self.tables)
        selected=hunt_plan(self.row,responses,self.tables,2)
        exceeded=hunt_plan(self.row,responses,self.tables,3)
        self.assertTrue(panel['available']);self.assertEqual(panel['max_count'],2)
        self.assertTrue(selected['available']);self.assertEqual(selected['expected_cost'][0]['count'],16)
        self.assertTrue(selected['expected_cost'][0]['free_only'])
        self.assertFalse(exceeded['available']);self.assertEqual(exceeded['max_count'],2)
        self.assertFalse(hunt_plan(self.row,responses,self.tables,True)['available'])

    def test_unknown_price_or_resource_is_unsupported(self):
        self.row.typeGroupId=99
        self.assertEqual(hunt_plan(self.row,self.responses,self.tables)['status'],'unsupported')
        self.row.typeGroupId=1;self.row.apPerTime=0
        self.assertEqual(hunt_plan(self.row,self.responses,self.tables)['status'],'unsupported')

    def test_cafeteria_missing_clock_not_account_requirement(self):
        tables=NS(rows=lambda _: {1:NS(minRewardTime=10)})
        info=pb.CafeteriaInfoResponse(cafeteria_info=dict(level=1,reward_receipt_time=1))
        gate=cafeteria_gate(info,tables,0)
        self.assertEqual(gate['status'],'missing_state');self.assertIn('ServerNowTime',gate['missing_state'])
        self.assertFalse(gate['eligible'])
        self.assertEqual(cafeteria_gate(info,NS(rows=lambda _: {}),1000)['status'],'unsupported')

    def test_cache_hit_preserves_original_observation_and_identity(self):
        with tempfile.TemporaryDirectory() as root,patch('assistant_cache.time.time',return_value=100):
            cache=QueryCache(root,'account-a','version-a')
            cache.put('ServerNowTime',{},pb.ServerNowTimeResponse(server_time=1_000))
            api=Mock()
            wrapped=PanelAPI(api,cache,{'ServerNowTime'})
            wrapped.call('ServerNowTime')
            fact=wrapped.observations['ServerNowTime']
            self.assertEqual(fact['source'],'account_cache');self.assertEqual(fact['account'],cache.account)
            self.assertEqual(fact['data_version'],'version-a');self.assertEqual(fact['server_time'],'1000')
            api.call.assert_not_called()

    def test_decision_serializes_a_missing_fact_without_a_balance(self):
        result=decision('missing_state','需要补查',missing=['wallet'],context={'validity':'stale'})
        self.assertFalse(result['available']);self.assertNotIn('balance',result)
        self.assertIn('wallet',json.dumps(result))


@unittest.skipUnless((DATA/'current-design-protocol.pb').exists(),'Local design snapshot required')
class SharedGateIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.catalog=NameCatalog()

    def test_arena_panel_exports_server_decision_and_provenance(self):
        class API:
            client=NS(state_context=dict(account='account-hash',data_version='version'))
            def call(self,name,**params):
                if name=='BattleVerifyState':return pb.BattleVerifyStateResponse(state=3)
                if name=='ChargeCostInfo':return pb.ChargeCostInfoResponse()
                if name=='PvpBattleUserInfo':return pb.PvpBattleUserInfoResponse(engine_type=1)
                if name=='ServerNowTime':return pb.ServerNowTimeResponse(server_time=1794787200000)
                return getattr(pb,name+'Response')()
        result=AssistantService(API(),self.catalog).panel('arena')
        self.assertEqual(result['eligibility']['status'],'missing_state')
        self.assertIn('ChargeCostInfo.type15',result['eligibility']['missing_state'])
        self.assertEqual(result['facts']['BattleVerifyState']['account'],'account-hash')
        self.assertEqual(result['facts']['ServerNowTime']['server_time'],'1794787200000')

    def test_dispatch_panel_describes_candidates_without_claiming_live_wallet(self):
        tables=self.catalog.tables
        char=next(c for c in tables.rows('CharTable').values()
                  if tables.rows('TalentTable').get(c.talentId) and tables.rows('TalentTable')[c.talentId].classType==18)
        client=NS(state_context={},wallet_snapshot=None)
        responses={'DispatchInfo':pb.DispatchInfoResponse(),
            'CharInfo':pb.CharInfoResponse(char_info=[dict(inven_index=1,id=char.id,talent_level=1)]),
            'ServerNowTime':pb.ServerNowTimeResponse(server_time=1794787200000)}
        api=NS(client=client,call=lambda name,**_: responses[name])
        result=AssistantService(api,self.catalog).panel('dispatch')
        self.assertTrue(result['characters'][0]['options'])
        self.assertEqual(result['eligibility']['status'],'missing_state')
        self.assertNotIn('场景',result['start_blocked'])
        self.assertIn('wallet.12.current_balance',result['eligibility']['missing_state'])

    def test_local_exception_preserves_structured_eligibility(self):
        gate=decision('missing_state','数量待核对',missing=['ChargeCostInfo:21'])
        error=AssistantCondition(gate['reason'],gate)
        self.assertIs(error.eligibility,gate)


if __name__=='__main__':unittest.main()
