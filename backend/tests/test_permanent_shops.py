"""Offline current-table shop coverage and exact finite purchase accounting."""
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from assistant_service import AssistantService, AssistantCondition, normalize, settings, feature_registry
from assistant_shops import payment_award, ShopAdapter, normalize_preferences, reconcile_shop, wallet_values
from captured_api import CapturedAPI
from game_catalog import NameCatalog
from game_workflows import WorkflowFailure


class ShopClient:
    def __init__(self, catalog, directory):
        self.catalog=catalog; self.directory=directory; self.now=1000; self.next_reset=100000
        self.counts={}; self.calls=[]; self.last_result={}; self.balance=10**9; self.mode='ok'
        self.managed_refresh_wallet=self.refresh
        self.state_context=dict(account='offline-account',data_version='offline-version')

    def refresh(self, phase):
        if self.mode=='cross-reset' and phase=='shop_precheck':self.next_reset+=100000
        return pb.UserDBInfo(hope_powder=self.balance, medal=10**9, gold=10**9, free_jewelry=10**9)

    def send_request(self,path,request,response_type,**kwargs):
        self.calls.append((path,deepcopy(request)))
        if path=='/CashShopInfo':return pb.CashShopInfoResponse(daily_reset_time=self.next_reset,weekly_reset_time=self.next_reset,monthly_reset_time=self.next_reset)
        if path=='/CashShopPurchaseCountInfo':return pb.CashShopPurchaseCountInfoResponse(purchase_count_info=[pb.PurchaseCountDBInfo(group_id=g,id=i,sale_group=s,count=n) for (g,i,s),n in self.counts.items()])
        if path=='/ItemInfo':return pb.ItemInfoResponse()
        if path in ('/CharInfo','/CostumeInfo','/EquipInfo'):
            return getattr(pb,path.lstrip('/')+'Response')()
        if path=='/ServerNowTime':return pb.ServerNowTimeResponse(server_time=self.now)
        if path=='/CashShopBuy':
            if self.mode=='unknown':return None
            for buy in request.buy_info:
                key=request.group_id,buy.product_id,buy.sale_group
                row=self.catalog.tables.rows('CashProductTable')[key]
                self.balance-=row.priceCount*buy.buy_count
                self.counts[key]=self.counts.get(key,0)+(0 if self.mode=='no-count' else buy.buy_count)
            r=pb.CashShopBuyResponse()
            if self.mode!='no-reward-receipt':r.reward_info_bundle.SetInParent()
            return r
        raise AssertionError(path)


class PermanentShopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.catalog=NameCatalog()

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.client=ShopClient(self.catalog,self.temp.name)
        self.service=AssistantService(CapturedAPI(self.client),self.catalog)
        self.adapter=ShopAdapter(self.service)

    def parameters(self,count=1,two=False):
        values=self.adapter.state();cards=[p for s in self.adapter.cards(*values) for p in s['products']
            if p['price']['type']==22 and p['limit_type']==3 and p['available'] and p['max_count']>=count]
        selected=cards[:2 if two else 1]
        return normalize('shop_buy',dict(products=[{**{k:c[k] for k in ('group_id','id','sale_group','expected')},'count':count} for c in selected],reserves={})),selected

    def mutations(self):return [r for r in self.client.calls if r[0]=='/CashShopBuy']

    def case(self,params):
        return dict(evidence=self.temp.name,parameters=params,account='offline-account',data_version='offline-version')

    def test_payment_awards_include_refunds_without_display_duplicates(self):
        item=pb.ItemDBInfo(type=22,item_count=5)
        bundle=pb.RewardDBInfoBundle(item_info=[item],view_item_info=[item],
            repaid_currency=[pb.RewardDBInfo(reward_type=22,reward_count=10),pb.RewardDBInfo(reward_type=4,reward_count=99)])
        self.assertEqual(payment_award(bundle,22,0),15)

    def test_groups_are_exactly_current_cash_shop_table_groups(self):
        result=self.adapter.panel()
        self.assertEqual({s['id'] for s in result['shops']},{s.productGroupId for s in self.catalog.tables.rows('CashShopTable').values()})
        self.assertEqual(len(result['shops']),12)
        self.assertEqual(self.mutations(),[])

    def test_public_privacy_filter_preserves_distinct_product_and_currency_identifiers(self):
        from webui import safe
        panel=safe(self.adapter.panel())
        products=[p for s in panel['shops'] for p in s['products']]
        self.assertEqual(len({p['product_key'] for p in products}),len(products))
        for product in products:
            self.assertRegex(product['product_key'],r'^\d+:\d+:\d+$')
            self.assertRegex(product['price']['currency_key'],r'^\d+:\d+$')
        for shop in panel['shops']:
            for currency in shop['currencies']:
                self.assertRegex(currency['currency_key'],r'^\d+:\d+$')

    def test_time_limited_products_need_server_offer(self):
        values=self.adapter.state()
        visible={r['product_key'] for s in self.adapter.cards(*values) for r in s['products']}
        timed=next(r for r in self.catalog.tables.rows('CashProductTable').values() if r.groupId in {s.productGroupId for s in self.catalog.tables.rows('CashShopTable').values()} and r.timeLimitType)
        key=f'{timed.groupId}:{timed.id}:{timed.saleGroup}'
        self.assertNotIn(key,visible)
        values[0].product_info.add(group_id=timed.groupId,id=timed.id,sale_group=timed.saleGroup,start_time=1,end_time=5000)
        self.assertIn(key,{r['product_key'] for s in self.adapter.cards(*values) for r in s['products']})
        values[0].product_info[0].event_index=1
        self.assertNotIn(key,{r['product_key'] for s in self.adapter.cards(*values) for r in s['products']})

    def test_finite_purchase_uses_exact_currency_and_zero_event_schedule(self):
        params,cards=self.parameters();result=self.service.run('shop_buy',params)
        self.assertEqual(result['completed'],1);self.assertEqual(len(self.mutations()),1)
        request=self.mutations()[0][1]
        self.assertEqual(request.event_schedule_id,0)
        self.assertEqual(request.use_item_info[0].type,22)
        self.assertEqual(request.use_item_info[0].item_count,cards[0]['price']['count'])
        self.assertFalse(self.service.pending)

    def test_same_currency_reserve_applies_to_aggregate_plan(self):
        params,cards=self.parameters(two=True)
        total=sum(c['price']['count'] for c in cards)
        params['reserves']={'22:0':self.client.balance-total+1}
        with self.assertRaises(AssistantCondition):self.service.run('shop_buy',params)
        self.assertEqual(self.mutations(),[])

    def test_reserve_boundary_is_allowed(self):
        params,cards=self.parameters();params['reserves']={'22:0':self.client.balance-cards[0]['price']['count']}
        self.service.run('shop_buy',params);self.assertEqual(len(self.mutations()),1)

    def test_reset_crossing_rejects_old_preview_before_purchase(self):
        params,_=self.parameters();self.client.mode='cross-reset'
        with self.assertRaises(AssistantCondition):self.service.run('shop_buy',params)
        self.assertEqual(self.mutations(),[])

    def test_stale_purchase_count_rejects_old_preview(self):
        params,cards=self.parameters();c=cards[0];self.client.counts[c['group_id'],c['id'],c['sale_group']]=1
        with self.assertRaises(AssistantCondition):self.service.run('shop_buy',params)
        self.assertEqual(self.mutations(),[])

    def test_unknown_response_single_send_and_persistent_recovery_record(self):
        params,_=self.parameters();self.client.mode='unknown'
        with self.assertRaises(WorkflowFailure):self.service.run('shop_buy',params)
        self.assertEqual(len(self.mutations()),1);self.assertTrue(self.service.pending)
        with self.assertRaises(ValueError):reconcile_shop(self.service,self.case(params))
        self.assertEqual(len(self.mutations()),1)

    def test_received_result_can_complete_postcheck_without_buying_again(self):
        params,_=self.parameters();self.client.mode='no-count'
        with self.assertRaises(WorkflowFailure):self.service.run('shop_buy',params)
        p=params['products'][0];self.client.counts[p['group_id'],p['id'],p['sale_group']]=1
        result=reconcile_shop(self.service,self.case(params))
        self.assertTrue(result['resolved']);self.assertEqual(len(self.mutations()),1)

    def test_missing_reward_receipt_never_counts_as_a_verified_purchase(self):
        params,_=self.parameters();self.client.mode='no-reward-receipt'
        with self.assertRaises(WorkflowFailure):self.service.run('shop_buy',params)
        self.assertTrue(self.service.pending)
        with self.assertRaises(WorkflowFailure):reconcile_shop(self.service,self.case(params))
        self.assertEqual(len(self.mutations()),1)

    def test_old_period_cannot_be_reconciled_against_new_period(self):
        params,_=self.parameters();self.client.mode='no-count'
        with self.assertRaises(WorkflowFailure):self.service.run('shop_buy',params)
        self.client.now=200000
        with self.assertRaises(WorkflowFailure):reconcile_shop(self.service,self.case(params))

    def test_switching_account_cannot_clear_original_purchase(self):
        params,_=self.parameters();self.client.mode='no-count'
        with self.assertRaises(WorkflowFailure):self.service.run('shop_buy',params)
        p=params['products'][0];self.client.counts[p['group_id'],p['id'],p['sale_group']]=1
        self.client.state_context['account']='different-account'
        with self.assertRaises(ValueError):reconcile_shop(self.service,self.case(params))
        self.assertEqual(len(self.mutations()),1)

    def test_settings_store_only_wishlist_and_currency_reserves(self):
        value=settings(dict(routine_steps=[],shops=dict(wishlist=['500001:1:1'],reserves={'22:0':'500'})))
        self.assertEqual(value['shops']['reserves'],{'22:0':500})
        with self.assertRaises(AssistantCondition):settings(dict(routine_steps=[],shops=dict(wishlist=[],reserves={'1:0':5})))
        with self.assertRaises(AssistantCondition):settings(dict(routine_steps=[],shops=dict(wishlist=[],reserves={},auto_buy=True)))

    def test_plan_rejects_duplicate_unbounded_and_forged_fields(self):
        params,_=self.parameters()
        for bad in [dict(params,products=params['products']*2),dict(params,products=[]),dict(params,products=[dict(params['products'][0],count=101)]),dict(params,wallet_balance=10**12)]:
            with self.assertRaises(AssistantCondition):normalize('shop_buy',bad)

    def test_wallet_export_whitelist_excludes_credentials(self):
        value=wallet_values(pb.UserDBInfo(gold=5,hope_powder=7))
        self.assertEqual(value['4:0'],5);self.assertEqual(value['22:0'],7)
        self.assertTrue(all(':' in k for k in value))

    def test_shop_routes_have_exactly_one_visible_owner(self):
        registry=feature_registry()
        for route in ('CashShopBuy','CashShopInfo','CashShopPurchaseCountInfo'):
            self.assertEqual([f['id'] for f in registry if route in f['routes']],['shops'])


if __name__=='__main__':unittest.main()
