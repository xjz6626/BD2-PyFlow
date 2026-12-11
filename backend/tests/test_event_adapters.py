"""Offline event workflow checks: dynamic IDs, exact payment, single-send errors."""
from pathlib import Path
import sys
import tempfile
import json
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from assistant_service import AssistantService, AssistantCondition, normalize
from assistant_events import EventAdapter, active, payment, unsupported_minigames
from assistant_gacha import gacha_details
from assistant_event_recovery import reconcile_received
from captured_api import CapturedAPI
from game_catalog import NameCatalog, DATA
from game_workflows import WorkflowFailure
from assistant_recovery import RecoveryCondition
from assistant_daily import build_daily_plan, resolve_daily_step, load_daily_checkpoint, validate_daily_resume, _digest
from assistant_service import DAILY_DEFAULTS
from assistant_recovery import recovery_descriptor
from webui import READ_ONLY


class Client:
    def __init__(self, values):
        self.values = iter(values)
        self.calls = []
        self.rows = []
        self.last_result = {}
        self.state_context = {}
        self.login_context = {}

    def send_request(self, path, request, response_type, **kwargs):
        self.calls.append((path, request))
        if kwargs.get('retries') != 1:
            raise AssertionError('Mutation/query retry policy changed')
        expected, value = next(self.values)
        if path != '/' + expected:
            raise AssertionError((path, expected))
        if isinstance(value, Exception):
            raise value
        return value


@unittest.skipUnless((DATA / 'current-design-protocol.pb').exists(), 'Current extracted design data required')
class EventsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalog = NameCatalog()
        cls.tables = cls.catalog.tables

    def service(self, values):
        client = Client(values)
        self.client = client
        return AssistantService(CapturedAPI(client), self.catalog)

    def schedule(self, kind=19, event=8, uid=987654321, **kwargs):
        return pb.EventScheduleDBInfo(id=uid, event_type=kind, event_id=event,
            start_date=1, end_date=2000, is_active=True, **kwargs)

    def prefix(self, schedule):
        return [('EventScheduleInfo', pb.EventScheduleInfoResponse(event_schedule_info=[schedule])),
                ('ServerNowTime', pb.ServerNowTimeResponse(server_time=1000))]

    def items(self, row, count):
        return pb.ItemInfoResponse(item_info=[dict(item_unique_id=9007199254740993,
            type=row.itemType, item_id=row.itemId, item_count=count)])

    def roulette(self, state):
        return pb.MiniGameRouletteInfoResponse(roulette_info=[state])

    def test_schedule_excludes_end_inactive_and_invalid_clock(self):
        s = self.schedule()
        self.assertTrue(active(s, 1000))
        self.assertFalse(active(s, 2000)); self.assertFalse(active(s, 0))
        s.is_active=False
        self.assertFalse(active(s, 1000))

    def test_tactics_bingo_is_visible_but_never_treated_as_random_bingo(self):
        schedule=self.schedule(pb.EVENT_TACTICS_BINGO,event=10)
        info=pb.EventScheduleInfoResponse(event_schedule_info=[schedule])
        cards=unsupported_minigames(info,1000)
        self.assertEqual(len(cards),1);self.assertEqual(cards[0]['uid'],schedule.id)
        self.assertEqual(cards[0]['name'],'塔罗战术宾果');self.assertFalse(cards[0]['supported'])
        self.assertEqual(unsupported_minigames(info,2000),[])
        info.event_schedule_info[0].is_active=False
        self.assertEqual(unsupported_minigames(info,1000),[])

    def test_event_titles_prefer_name_table_over_colliding_dialogue_ids(self):
        adapter=EventAdapter(self.service([]))
        from unittest.mock import patch
        values={('NameTextTable',7):('正确活动名称',None),('LocalTextTable',7):('无关剧情对白',None)}
        with patch.object(self.catalog,'text',side_effect=lambda table,ident:values.get((table,ident),('',None))):
            self.assertEqual(adapter.event_title(7,'后备名称'),'正确活动名称')
            self.assertEqual(adapter.event_title(8,'后备名称'),'后备名称')

    def test_current_unreported_tasks_are_visible_without_inventing_zero_or_claimability(self):
        from mission_rules import mission_index
        indexed=mission_index(self.tables)
        group=next(r for r in self.tables.rows('EventMissionGroupTable').values()
                   if any(kind==2 and gid in r.missionGroupId for kind,gid,ident in indexed))
        schedule=self.schedule(4,group.id)
        info=pb.EventScheduleInfoResponse(event_schedule_info=[schedule])
        adapter=EventAdapter(self.service([]));reported=pb.EventMissionInfoResponse()
        cards=adapter.unreported_missions(info,1000,reported,indexed)
        self.assertTrue(cards)
        self.assertTrue(all(r['value'] is None and not r['claimable'] and not r['complete'] for r in cards))
        first=cards[0];reported.event_mission_info.add(event_id=group.id,group_id=first['group_id'],id=first['id'])
        self.assertEqual(len(adapter.unreported_missions(info,1000,reported,indexed)),len(cards)-1)
        info.event_schedule_info[0].is_active=False
        self.assertEqual(adapter.unreported_missions(info,1000,reported,indexed),[])

    def test_payment_preserves_int64_and_skips_protected_expired(self):
        items=pb.ItemInfoResponse(item_info=[
            dict(item_unique_id=1,type=8,item_id=3,item_count=50,keep_flag=1),
            dict(item_unique_id=2,type=8,item_id=3,item_count=50,expiry_time=900),
            dict(item_unique_id=9007199254740993,type=8,item_id=3,item_count=5,expiry_time=1500),
            dict(item_unique_id=4,type=8,item_id=3,item_count=10)])
        selected=payment(items,8,3,7,1000)
        self.assertEqual([(r.item_unique_id,r.item_count) for r in selected],[(9007199254740993,5),(4,2)])
        self.assertEqual(items.item_info[2].item_count,5)
        with self.assertRaises(ValueError):payment(items,8,3,16,1000)

    def test_permanent_negative_expiry_remains_available_after_timed_stack(self):
        items=pb.ItemInfoResponse(item_info=[
            dict(item_unique_id=9007199254740993,type=8,item_id=3,item_count=4,expiry_time=-32400000),
            dict(item_unique_id=2,type=8,item_id=3,item_count=2,expiry_time=1100),
            dict(item_unique_id=3,type=8,item_id=3,item_count=99,expiry_time=999)])
        selected=payment(items,8,3,5,1000)
        self.assertEqual([(i.item_unique_id,i.item_count)for i in selected],[(2,2),(9007199254740993,3)])
        self.assertEqual(items.item_info[0].expiry_time,-32400000)

    def test_expired_event_never_mutates(self):
        schedule=self.schedule();schedule.end_date=999
        service=self.service(self.prefix(schedule))
        with self.assertRaises(AssistantCondition):service.run('event_mini',dict(uid=schedule.id,mini_action='free',count=1,cell=0))
        self.assertFalse(service.mutation_started)

    def test_free_roulette_uses_no_items_and_verifies_current_state(self):
        schedule=self.schedule();row=self.tables.rows('MiniGameRouletteTable')[schedule.event_id]
        before=pb.MiniGameRouletteDBInfo(event_schedule_id=schedule.id,free_ap_count=1,try_count=4)
        after=pb.MiniGameRouletteDBInfo(event_schedule_id=schedule.id,try_count=5)
        service=self.service(self.prefix(schedule)+[
            ('MiniGameRouletteInfo',self.roulette(before)),('ItemInfo',self.items(row,100)),
            ('MiniGameRouletteDraw',pb.MiniGameRouletteDrawResponse(roulette_info=after)),
            ('MiniGameRouletteInfo',self.roulette(after))])
        service.run('event_mini',dict(uid=schedule.id,mini_action='free',count=1,cell=0))
        request=next(r for p,r in self.client.calls if p=='/MiniGameRouletteDraw')
        self.assertEqual(request.draw_type,0);self.assertFalse(request.consume_item)
        self.assertFalse(service.pending)

    def test_paid_roulette_accounts_for_same_currency_reward(self):
        schedule=self.schedule();row=self.tables.rows('MiniGameRouletteTable')[schedule.event_id]
        before=pb.MiniGameRouletteDBInfo(event_schedule_id=schedule.id,try_count=7)
        after=pb.MiniGameRouletteDBInfo(event_schedule_id=schedule.id,try_count=9)
        gained=pb.RewardDBInfoBundle(item_info=[dict(type=row.itemType,item_id=row.itemId,item_count=1)])
        service=self.service(self.prefix(schedule)+[
            ('MiniGameRouletteInfo',self.roulette(before)),('ItemInfo',self.items(row,10)),
            ('MiniGameRouletteDraw',pb.MiniGameRouletteDrawResponse(roulette_info=after,roulette_reward=gained)),
            ('MiniGameRouletteInfo',self.roulette(after)),('ItemInfo',self.items(row,10-row.itemCount*2+1))])
        service.run('event_mini',dict(uid=schedule.id,mini_action='paid',count=2,cell=0))
        request=next(r for p,r in self.client.calls if p=='/MiniGameRouletteDraw')
        self.assertEqual(sum(r.item_count for r in request.consume_item),row.itemCount*2)
        self.assertEqual(request.consume_item[0].item_unique_id,9007199254740993)

    def test_roulette_payment_mismatch_keeps_pending(self):
        schedule=self.schedule();row=self.tables.rows('MiniGameRouletteTable')[schedule.event_id]
        before=pb.MiniGameRouletteDBInfo(event_schedule_id=schedule.id,try_count=7)
        after=pb.MiniGameRouletteDBInfo(event_schedule_id=schedule.id,try_count=8)
        service=self.service(self.prefix(schedule)+[
            ('MiniGameRouletteInfo',self.roulette(before)),('ItemInfo',self.items(row,10)),
            ('MiniGameRouletteDraw',pb.MiniGameRouletteDrawResponse(roulette_info=after)),
            ('MiniGameRouletteInfo',self.roulette(after)),('ItemInfo',self.items(row,10))])
        with self.assertRaises(WorkflowFailure):service.run('event_mini',dict(uid=schedule.id,mini_action='paid',count=1,cell=0))
        self.assertTrue(service.pending)
        self.assertEqual(sum(p=='/MiniGameRouletteDraw' for p,_ in self.client.calls),1)

    def test_roulette_unknown_reply_is_not_retried(self):
        schedule=self.schedule();row=self.tables.rows('MiniGameRouletteTable')[schedule.event_id]
        before=pb.MiniGameRouletteDBInfo(event_schedule_id=schedule.id,free_ap_count=1)
        service=self.service(self.prefix(schedule)+[
            ('MiniGameRouletteInfo',self.roulette(before)),('ItemInfo',self.items(row,0)),('MiniGameRouletteDraw',None)])
        with self.assertRaises(WorkflowFailure):service.run('event_mini',dict(uid=schedule.id,mini_action='free',count=1,cell=0))
        self.assertTrue(service.pending);self.assertEqual(self.client.calls[-1][0],'/MiniGameRouletteDraw')

    def test_roulette_free_count_or_paid_batch_cannot_be_invented(self):
        for action,count in [('free',1),('free',2),('paid',100)]:
            schedule=self.schedule();row=self.tables.rows('MiniGameRouletteTable')[schedule.event_id]
            state=pb.MiniGameRouletteDBInfo(event_schedule_id=schedule.id)
            service=self.service(self.prefix(schedule)+[('MiniGameRouletteInfo',self.roulette(state)),('ItemInfo',self.items(row,1))])
            with self.assertRaises(AssistantCondition):service.run('event_mini',dict(uid=schedule.id,mini_action=action,count=count,cell=0))
            self.assertFalse(service.mutation_started)

    def test_puzzle_explicit_cell_uses_server_board_reward_id(self):
        schedule=self.schedule(17,1);row=self.tables.rows('MiniGamePuzzleEventTable')[1]
        before=pb.MiniPuzzleDBInfo(event_schedule_id=schedule.id,clear_count=1,puzzle=[3,2,1],puzzle_open=[3])
        after=pb.MiniPuzzleDBInfo(event_schedule_id=schedule.id,clear_count=1,puzzle=[3,2,1],puzzle_open=[3,2])
        service=self.service(self.prefix(schedule)+[
            ('MiniPuzzleInfo',pb.MiniPuzzleInfoResponse(mini_puzzle_info=[before])),('ItemInfo',self.items(row,10)),
            ('MiniPuzzleOpen',pb.MiniPuzzleOpenResponse(mini_puzzle_info=after)),
            ('MiniPuzzleInfo',pb.MiniPuzzleInfoResponse(mini_puzzle_info=[after])),('ItemInfo',self.items(row,10-row.itemCount))])
        service.run('event_mini',dict(uid=schedule.id,mini_action='paid',count=1,cell=2))
        self.assertEqual(next(r for p,r in self.client.calls if p=='/MiniPuzzleOpen').puzzle_reward_id,2)

    def test_puzzle_cannot_open_an_already_opened_cell(self):
        schedule=self.schedule(17,1);row=self.tables.rows('MiniGamePuzzleEventTable')[1]
        before=pb.MiniPuzzleDBInfo(event_schedule_id=schedule.id,clear_count=1,puzzle=[1,2],puzzle_open=[1])
        service=self.service(self.prefix(schedule)+[
            ('MiniPuzzleInfo',pb.MiniPuzzleInfoResponse(mini_puzzle_info=[before])),('ItemInfo',self.items(row,10))])
        with self.assertRaises(AssistantCondition):service.run('event_mini',dict(uid=schedule.id,mini_action='paid',count=1,cell=1))
        self.assertFalse(service.mutation_started)

    def test_bingo_bulk_is_bounded_by_remaining_spaces(self):
        schedule=self.schedule(13,1);row=self.tables.rows('MiniGameBingoTable')[1]
        state=pb.MiniGameBingoDBInfo(event_schedule_id=schedule.id,clear_count=1,bingo_board=[3,1,2],open_bingo_board_index=[0,1])
        card=EventAdapter(self.service([])).mini_card(schedule,state,self.items(row,10000),1000)
        self.assertEqual(card['max_count'],1)
        self.assertEqual([c['opened'] for c in card['cells']],[True,True,False])

    def shop_setup(self, count=2, bought=0, limit=None):
        schedule=self.schedule(15,74)
        shop=self.tables.rows('EventShopTable')[74]
        product=next(r for r in self.tables.rows('CashProductTable').values() if r.groupId==shop.productGroupId and r.priceType==8 and r.purchaseLimitCount>=2)
        item=pb.ItemInfoResponse(item_info=[dict(item_unique_id=17,type=product.priceType,item_id=product.priceId,item_count=product.priceCount*3)])
        counts=pb.CashShopPurchaseCountInfoResponse(purchase_count_info=[dict(group_id=product.groupId,id=product.id,sale_group=product.saleGroup,count=bought)])
        return schedule,product,item,counts

    def test_event_shop_fixed_products_follow_schedule_not_offer_presence(self):
        schedule,product,item,counts=self.shop_setup()
        adapter=EventAdapter(self.service([]))
        shops=adapter.shops(pb.EventScheduleInfoResponse(event_schedule_info=[schedule]),pb.CashShopInfoResponse(),counts,item,1000)
        card=next(r for r in shops[0]['products'] if r['id']==product.id)
        self.assertTrue(card['available']);self.assertEqual(card['max_count'],3)
        self.assertEqual(card['remaining'],product.purchaseLimitCount)

    def test_event_shop_verifies_exact_purchase_count_and_payment(self):
        schedule,product,item,counts=self.shop_setup()
        post=pb.CashShopPurchaseCountInfoResponse(purchase_count_info=[dict(group_id=product.groupId,id=product.id,sale_group=product.saleGroup,count=2)])
        remaining=pb.ItemInfoResponse(item_info=[dict(item_unique_id=17,type=product.priceType,item_id=product.priceId,item_count=product.priceCount)])
        service=self.service(self.prefix(schedule)+[('CashShopInfo',pb.CashShopInfoResponse()),('CashShopPurchaseCountInfo',counts),('ItemInfo',item),
            ('CashShopBuy',pb.CashShopBuyResponse(reward_info_bundle={})),('CashShopPurchaseCountInfo',post),('ItemInfo',remaining)])
        service.run('event_shop_buy',dict(uid=schedule.id,group_id=product.groupId,id=product.id,sale_group=product.saleGroup,count=2))
        request=next(r for p,r in self.client.calls if p=='/CashShopBuy')
        self.assertEqual(request.event_schedule_id,schedule.id)
        self.assertEqual(request.billing_info.price_info.price_currency_code,'NONE')
        self.assertEqual(sum(r.item_count for r in request.use_item_info),product.priceCount*2)
        self.assertFalse(service.pending)

    def test_event_shop_limit_prevents_purchase(self):
        schedule,product,item,_=self.shop_setup()
        counts=pb.CashShopPurchaseCountInfoResponse(purchase_count_info=[dict(group_id=product.groupId,id=product.id,count=product.purchaseLimitCount)])
        service=self.service(self.prefix(schedule)+[('CashShopInfo',pb.CashShopInfoResponse()),('CashShopPurchaseCountInfo',counts),('ItemInfo',item)])
        with self.assertRaises(AssistantCondition):service.run('event_shop_buy',dict(uid=schedule.id,group_id=product.groupId,id=product.id,sale_group=product.saleGroup,count=1))
        self.assertFalse(service.mutation_started)

    def test_regular_customers_claim_when_accumulated_income_not_ready(self):
        before=pb.CafeteriaInfoResponse(cafeteria_info=dict(level=1,reward_receipt_time=999,daily_regular_costume_id=[101,103],rewarded_daily_regular_costume_id=[103]))
        after=pb.CafeteriaInfoResponse(cafeteria_info=dict(level=1,reward_receipt_time=999,daily_regular_costume_id=[101,103],rewarded_daily_regular_costume_id=[101,103]))
        service=self.service([('CafeteriaInfo',before),('ServerNowTime',pb.ServerNowTimeResponse(server_time=1000)),
            ('CafeteriaRegularCostumeNoteInfo',pb.CafeteriaRegularCostumeNoteInfoResponse()),
            ('CafeteriaRegularCostumeInteractionAllReward',pb.CafeteriaRegularCostumeInteractionAllRewardResponse(rewarded_costume_id=[101])),
            ('CafeteriaInfo',after),('CafeteriaRegularCostumeNoteInfo',pb.CafeteriaRegularCostumeNoteInfoResponse())])
        result=service.run('cafeteria',{})
        self.assertFalse(result['skipped']);self.assertFalse(any(p=='/CafeteriaCumulativeReward' for p,_ in self.client.calls))
        self.assertFalse(service.pending)

    def cafeteria_income_and_regular_values(self):
        before=pb.CafeteriaInfoResponse(cafeteria_info=dict(level=1,reward_receipt_time=1000,daily_regular_costume_id=[101]))
        income=pb.CafeteriaInfoResponse(cafeteria_info=dict(level=1,reward_receipt_time=2_000_000,daily_regular_costume_id=[101]))
        regular=pb.CafeteriaInfoResponse(cafeteria_info=dict(level=1,reward_receipt_time=2_000_000,
            daily_regular_costume_id=[101],rewarded_daily_regular_costume_id=[101]))
        notes=pb.CafeteriaRegularCostumeNoteInfoResponse()
        return [('CafeteriaInfo',before),('ServerNowTime',pb.ServerNowTimeResponse(server_time=1_000_000_000)),
            ('CafeteriaCumulativeReward',pb.CafeteriaCumulativeRewardResponse(reward_receipt_time=2_000_000)),
            ('CafeteriaInfo',income),('CafeteriaInfo',income),('CafeteriaRegularCostumeNoteInfo',notes),
            ('CafeteriaRegularCostumeInteractionAllReward',pb.CafeteriaRegularCostumeInteractionAllRewardResponse(rewarded_costume_id=[101])),
            ('CafeteriaInfo',regular),('CafeteriaRegularCostumeNoteInfo',notes)]

    def test_accumulated_income_and_regular_results_are_both_dictionaries(self):
        service=self.service(self.cafeteria_income_and_regular_values())
        result=service.run('cafeteria',{})
        self.assertFalse(result['skipped'])
        self.assertEqual(len(result['results']),2)
        self.assertTrue(all(isinstance(r,dict) and 'verification' in r for r in result['results']))
        self.assertEqual(service.completed,['cafeteria_income','cafeteria_regular'])
        self.assertFalse(service.pending)
        self.assertEqual(sum(p=='/CafeteriaCumulativeReward' for p,_ in self.client.calls),1)
        self.assertEqual(sum(p=='/CafeteriaRegularCostumeInteractionAllReward' for p,_ in self.client.calls),1)

    def test_cafeteria_aggregation_failure_recovers_both_receipts_with_queries_only(self):
        values=self.cafeteria_income_and_regular_values()
        with tempfile.TemporaryDirectory() as temp:
            directory=Path(temp);rows=[]
            for index,(name,response) in enumerate(values):
                prefix=str(index);request=getattr(pb,name+'Request')()
                (directory/(prefix+'.request.private.pb')).write_bytes(request.SerializeToString())
                (directory/(prefix+'.response.private.pb')).write_bytes(response.SerializeToString())
                rows.append(dict(path='/'+name,prefix=prefix,status='returned',decoded=True,
                    transport=dict(http_status=200,error_type=0)))
            (directory/'ledger.private.json').write_text(json.dumps(rows),encoding='utf-8')
            api=CapturedAPI(Client(values[-2:]))
            result=reconcile_received(api,dict(name='cafeteria',parameters={},evidence=str(directory)),self.catalog,READ_ONLY)
            self.assertTrue(result['resolved']);self.assertEqual(result['mutation_requests_sent'],0)
            self.assertEqual(result['completed'],['cafeteria_income','cafeteria_regular'])
            self.assertEqual([p for p,_ in api.client.calls],['/CafeteriaInfo','/CafeteriaRegularCostumeNoteInfo'])

    def test_statue_and_tower_only_claim_obtainable_rewards(self):
        for name,query,route in [('statue','SquareRewardInfo','SquareReward'),('tower','EvilCastleDailyRewardState','EvilCastleDailyReward')]:
            service=self.service([(query,getattr(pb,query+'Response')())])
            self.assertTrue(service.run(name,{})['skipped']);self.assertFalse(service.mutation_started)
            values=[(query,getattr(pb,query+'Response')(is_obtainable_daily_reward=True))]
            if name=='statue':values.append(('MissionInfo',pb.MissionInfoResponse()))
            values.extend([(route,getattr(pb,route+'Response')(reward_info_bundle={})),(query,getattr(pb,query+'Response')())])
            if name=='statue':values.append(('MissionInfo',pb.MissionInfoResponse()))
            service=self.service(values)
            service.run(name,{});self.assertFalse(service.pending)

    def test_daily_reward_unchanged_flag_keeps_lock(self):
        service=self.service([('SquareRewardInfo',pb.SquareRewardInfoResponse(is_obtainable_daily_reward=True)),
            ('MissionInfo',pb.MissionInfoResponse()),
            ('SquareReward',pb.SquareRewardResponse(reward_info_bundle={})),
            ('SquareRewardInfo',pb.SquareRewardInfoResponse(is_obtainable_daily_reward=True))])
        with self.assertRaises(WorkflowFailure):service.run('statue',{})
        self.assertTrue(service.pending)

    def test_statue_displays_actual_weekly_progress_without_fabricated_updates(self):
        row=next(r for r in self.tables.rows('MissionTable').values() if r.conditionType==344 and r.groupType==1)
        def missions(value):
            return pb.MissionInfoResponse(daily_mission_reset_time=1000,weekly_mission_reset_time=2000,
                mission_info=[dict(group_type=row.groupType,group_id=row.groupId,id=row.id,value=value)])
        service=self.service([('SquareRewardInfo',pb.SquareRewardInfoResponse(is_obtainable_daily_reward=True)),
            ('MissionInfo',missions(1)),('SquareReward',pb.SquareRewardResponse(reward_info_bundle={})),
            ('SquareRewardInfo',pb.SquareRewardInfoResponse()),('MissionInfo',missions(2))])
        result=service.run('statue',{})
        self.assertEqual(result['mission_progress']['after'][0]['value'],2)
        self.assertEqual(result['incomplete'],2<row.conditionValue)
        self.assertFalse(service.pending)
        self.assertEqual([p for p,_ in self.client.calls].count('/SquareReward'),1)
        self.assertNotIn('/MissionUpdate',[p for p,_ in self.client.calls])

    def test_statue_unchanged_mission_progress_does_not_repeat_reward(self):
        service=self.service([('SquareRewardInfo',pb.SquareRewardInfoResponse(is_obtainable_daily_reward=True)),
            ('MissionInfo',pb.MissionInfoResponse()),('SquareReward',pb.SquareRewardResponse(reward_info_bundle={})),
            ('SquareRewardInfo',pb.SquareRewardInfoResponse()),('MissionInfo',pb.MissionInfoResponse())])
        result=service.run('statue',{})
        self.assertEqual(result['mission_progress']['after'],[])
        self.assertEqual([p for p,_ in self.client.calls].count('/SquareReward'),1)
        self.assertFalse(service.pending)

    def attendance_prefix(self, schedules=None, history=None):
        return [('EventScheduleInfo',pb.EventScheduleInfoResponse(event_schedule_info=schedules or [])),
            ('ServerNowTime',pb.ServerNowTimeResponse(server_time=1000)),
            ('AttendanceInfo',pb.AttendanceInfoResponse(attendance_time=[100])),
            ('EventRewardHistory',history or pb.EventRewardHistoryResponse())]

    def test_attendance_obtained_entries_use_current_client_local_stamps(self):
        schedule=self.schedule(0,1)
        known=pb.EventRewardHistoryResponse(history_info=[dict(event_schedule_id=schedule.id,event_group_id=1,reward_id=[1])])
        service=self.service(self.attendance_prefix([schedule],known)+[
            ('Attendance',pb.AttendanceResponse(attendance_always_info=[dict(event_schedule_id=schedule.id,attendance_group_id=1,attendance_count=2)])),
            ('AttendanceInfo',pb.AttendanceInfoResponse(attendance_time=[100,1000])),
            ('ServerNowTime',pb.ServerNowTimeResponse(server_time=1000))])
        result=service.run('attendance',{})
        self.assertNotIn('/EventReward',[p for p,_ in self.client.calls])
        self.assertEqual(result['stamped'],[]);self.assertFalse(service.pending)
        self.assertEqual(result['stamp_mode'],'client_local_only')

    def test_attendance_obtained_record_already_stamped_is_not_repeated(self):
        schedule=self.schedule(1,1)
        known=pb.EventRewardHistoryResponse(history_info=[dict(event_schedule_id=schedule.id,event_group_id=123,reward_id=[7])])
        service=self.service(self.attendance_prefix([schedule],known)+[
            ('Attendance',pb.AttendanceResponse(attendance_event_reward_obtain_info=[dict(event_schedule_id=schedule.id,group_id=123,id=7)])),
            ('AttendanceInfo',pb.AttendanceInfoResponse(attendance_time=[100,1000])),
            ('ServerNowTime',pb.ServerNowTimeResponse(server_time=1000))])
        self.assertEqual(service.run('attendance',{})['stamped'],[])
        self.assertFalse(any(p=='/EventReward' for p,_ in self.client.calls))

    def test_attendance_does_not_stamp_inactive_future_or_expired_schedules(self):
        for kwargs in [dict(is_active=False),dict(start_date=1500),dict(end_date=999)]:
            schedule=self.schedule(0,1)
            for key,value in kwargs.items():setattr(schedule,key,value)
            service=self.service(self.attendance_prefix([schedule])+[
                ('Attendance',pb.AttendanceResponse(attendance_always_info=[dict(event_schedule_id=schedule.id,attendance_group_id=1,attendance_count=7)])),
                ('AttendanceInfo',pb.AttendanceInfoResponse(attendance_time=[100,1000])),
                ('ServerNowTime',pb.ServerNowTimeResponse(server_time=1000))])
            self.assertEqual(service.run('attendance',{})['stamped'],[])
            self.assertFalse(any(p=='/EventReward' for p,_ in self.client.calls))

    def test_attendance_explicit_obtained_record_does_not_call_old_stamp_endpoint(self):
        schedule=self.schedule(1,1)
        service=self.service(self.attendance_prefix([schedule])+[
            ('Attendance',pb.AttendanceResponse(attendance_event_reward_obtain_info=[dict(event_schedule_id=schedule.id,group_id=123,id=7)])),
            ('AttendanceInfo',pb.AttendanceInfoResponse(attendance_time=[100,1000])),
            ('ServerNowTime',pb.ServerNowTimeResponse(server_time=1000))])
        result=service.run('attendance',{})
        self.assertFalse(service.pending)
        self.assertEqual(sum(p=='/Attendance' for p,_ in self.client.calls),1)
        self.assertNotIn('/EventReward',[p for p,_ in self.client.calls])
        self.assertEqual(result['stamp_mode'],'client_local_only')

    def test_attendance_empty_history_is_valid_without_inventing_new_rewards(self):
        schedule=self.schedule(0,1)
        history=pb.EventRewardHistoryResponse(history_info=[dict(event_schedule_id=schedule.id,event_group_id=1,reward_id=[1,2])])
        responses=[pb.AttendanceResponse(),pb.AttendanceResponse(attendance_always_info=[
            dict(event_schedule_id=schedule.id,attendance_group_id=1,attendance_count=2)])]
        for response in responses:
            with self.subTest(response=response):
                prefix=self.attendance_prefix([schedule],history)
                prefix[2]=('AttendanceInfo',pb.AttendanceInfoResponse())
                service=self.service(prefix+[
                    ('Attendance',response),('AttendanceInfo',pb.AttendanceInfoResponse()),
                    ('ServerNowTime',pb.ServerNowTimeResponse(server_time=1002))])
                result=service.run('attendance',{})
                self.assertFalse(result['newly_attended']);self.assertEqual(result['stamped'],[])
                self.assertFalse(service.pending);self.assertEqual(service.completed,['attendance'])
                self.assertEqual([p for p,_ in self.client.calls].count('/Attendance'),1)
                self.assertNotIn('/EventReward',[p for p,_ in self.client.calls])

    def test_attendance_new_timestamp_uses_fresh_postquery_server_clock(self):
        service=self.service(self.attendance_prefix()+[
            ('Attendance',pb.AttendanceResponse()),
            ('AttendanceInfo',pb.AttendanceInfoResponse(attendance_time=[100,1001])),
            ('ServerNowTime',pb.ServerNowTimeResponse(server_time=1002))])
        result=service.run('attendance',{})
        self.assertTrue(result['newly_attended']);self.assertFalse(service.pending)
        self.assertEqual([p for p,_ in self.client.calls][-3:],
            ['/Attendance','/AttendanceInfo','/ServerNowTime'])

    def test_attendance_invalid_or_regressing_history_or_clock_keeps_pending(self):
        for times,clock in [([],1002),([99],1002),([100,1003],1002),
                ([0,1001],1002),([-1,1001],1002),([100,1001],0),([100],999)]:
            with self.subTest(times=times,clock=clock):
                service=self.service(self.attendance_prefix()+[
                    ('Attendance',pb.AttendanceResponse()),
                    ('AttendanceInfo',pb.AttendanceInfoResponse(attendance_time=times)),
                    ('ServerNowTime',pb.ServerNowTimeResponse(server_time=clock))])
                with self.assertRaisesRegex(WorkflowFailure,'Attendance timestamp postcheck'):
                    service.run('attendance',{})
                self.assertTrue(service.pending)
                self.assertEqual([p for p,_ in self.client.calls].count('/Attendance'),1)
                self.assertNotIn('/EventReward',[p for p,_ in self.client.calls])

    def test_attendance_empty_history_still_requires_fresh_clock(self):
        for clock in (0,999):
            with self.subTest(clock=clock):
                prefix=self.attendance_prefix();prefix[2]=('AttendanceInfo',pb.AttendanceInfoResponse())
                service=self.service(prefix+[
                    ('Attendance',pb.AttendanceResponse()),('AttendanceInfo',pb.AttendanceInfoResponse()),
                    ('ServerNowTime',pb.ServerNowTimeResponse(server_time=clock))])
                with self.assertRaises(WorkflowFailure):service.run('attendance',{})
                self.assertTrue(service.pending)

    def test_attendance_expiring_during_claim_is_not_stamped_after_end(self):
        schedule=self.schedule(1,1)
        service=self.service(self.attendance_prefix([schedule])+[
            ('Attendance',pb.AttendanceResponse(attendance_event_reward_obtain_info=[
                dict(event_schedule_id=schedule.id,group_id=123,id=7)])),
            ('AttendanceInfo',pb.AttendanceInfoResponse(attendance_time=[100,1001])),
            ('ServerNowTime',pb.ServerNowTimeResponse(server_time=2000))])
        self.assertEqual(service.run('attendance',{})['stamped'],[])
        self.assertNotIn('/EventReward',[p for p,_ in self.client.calls])

    def test_attendance_missing_post_clock_does_not_resend_or_clear_pending(self):
        service=self.service(self.attendance_prefix()+[
            ('Attendance',pb.AttendanceResponse()),
            ('AttendanceInfo',pb.AttendanceInfoResponse(attendance_time=[100,1001])),
            ('ServerNowTime',OSError('offline clock unavailable'))])
        with self.assertRaises(OSError):service.run('attendance',{})
        self.assertTrue(service.pending)
        self.assertEqual([p for p,_ in self.client.calls].count('/Attendance'),1)

    def test_attendance_empty_history_recovery_uses_original_receipt_and_only_two_reads(self):
        with tempfile.TemporaryDirectory() as temp:
            directory=Path(temp);rows=[]
            prefix=self.attendance_prefix();prefix[2]=('AttendanceInfo',pb.AttendanceInfoResponse())
            for i,(name,response) in enumerate(prefix+[('Attendance',pb.AttendanceResponse())]):
                request=getattr(pb,name+'Request')()
                (directory/(str(i)+'.request.private.pb')).write_bytes(request.SerializeToString())
                (directory/(str(i)+'.response.private.pb')).write_bytes(response.SerializeToString())
                rows.append(dict(path='/'+name,prefix=str(i),status='returned',decoded=True,
                    transport=dict(http_status=200,error_type=0)))
            (directory/'ledger.private.json').write_text(json.dumps(rows))
            original={p.name:p.read_bytes() for p in directory.iterdir()}
            service=self.service([('AttendanceInfo',pb.AttendanceInfoResponse()),
                ('ServerNowTime',pb.ServerNowTimeResponse(server_time=1002))])
            result=reconcile_received(service.api,dict(name='attendance',parameters={},evidence=temp),self.catalog,READ_ONLY)
            self.assertTrue(result['resolved']);self.assertEqual(result['mutation_requests_sent'],0)
            self.assertFalse(result['result']['newly_attended'])
            self.assertEqual([p for p,_ in self.client.calls],['/AttendanceInfo','/ServerNowTime'])
            self.assertEqual(original,{p.name:p.read_bytes() for p in directory.iterdir()})

    def test_attendance_unknown_clock_does_not_send_mutation(self):
        service=self.service([('EventScheduleInfo',pb.EventScheduleInfoResponse()),('ServerNowTime',pb.ServerNowTimeResponse())])
        with self.assertRaises(ValueError):service.run('attendance',{})
        self.assertFalse(service.mutation_started)

    def test_puzzle_renew_requires_word_rewards_and_another_board(self):
        schedule=self.schedule(17,1);row=self.tables.rows('MiniGamePuzzleEventTable')[1]
        rewards=[r for r in self.tables.rows('PuzzleCompleteRewardGroupTable').values() if r.groupId==row.puzzleCompleteRewardGroupId]
        adapter=EventAdapter(self.service([]))
        first=min(rewards,key=lambda r:r.clearCount);last=max(rewards,key=lambda r:r.clearCount)
        state=pb.MiniPuzzleDBInfo(event_schedule_id=schedule.id,clear_count=first.clearCount,puzzle=list(first.puzzleRewardgroupId),puzzle_open=list(first.puzzleRewardgroupId))
        self.assertTrue(adapter.mini_card(schedule,state,self.items(row,10),1000)['can_renew'])
        state.clear_count=last.clearCount;state.puzzle_open[:]=list(last.puzzleRewardgroupId)
        self.assertFalse(adapter.mini_card(schedule,state,self.items(row,10),1000)['can_renew'])

    def test_bingo_initial_absent_record_can_play_and_verify_new_board(self):
        schedule=self.schedule(13,1);row=self.tables.rows('MiniGameBingoTable')[1]
        post=pb.MiniGameBingoDBInfo(event_schedule_id=schedule.id,bingo_board=list(range(1,26)),open_bingo_board_index=[7])
        service=self.service(self.prefix(schedule)+[
            ('MiniGameBingoInfo',pb.MiniGameBingoInfoResponse()),('ItemInfo',self.items(row,10)),
            ('MiniGameBingoPlay',pb.MiniGameBingoPlayResponse(mini_game_bingo_info=post,open_bingo_index=[7])),
            ('MiniGameBingoInfo',pb.MiniGameBingoInfoResponse(mini_game_bingo_info=[post])),('ItemInfo',self.items(row,10-row.itemCount))])
        service.run('event_mini',dict(uid=schedule.id,mini_action='paid',count=1,cell=0))
        self.assertFalse(service.pending)

    def test_cafeteria_notebook_rewards_postcheck_exact_costumes(self):
        threshold=next(iter(self.tables.rows('CafeteriaDefaultTable').values())).cafeteriaNoteConditionValue
        service=self.service([
            ('CafeteriaInfo',pb.CafeteriaInfoResponse(cafeteria_info=dict(level=1,reward_receipt_time=999))),
            ('ServerNowTime',pb.ServerNowTimeResponse(server_time=1000)),
            ('CafeteriaRegularCostumeNoteInfo',pb.CafeteriaRegularCostumeNoteInfoResponse(regular_costume_info=[dict(costume_id=101,serve_count=threshold)])),
            ('CafeteriaRegularCostumeNoteAllReward',pb.CafeteriaRegularCostumeNoteAllRewardResponse(reward_received_costume_id=[101])),
            ('CafeteriaRegularCostumeNoteInfo',pb.CafeteriaRegularCostumeNoteInfoResponse(regular_costume_info=[dict(costume_id=101,serve_count=threshold,is_received_reward=True)]))])
        service.run('cafeteria',{});self.assertFalse(service.pending)

    def test_story_requires_previous_scheduled_episode(self):
        adapter=EventAdapter(self.service([]))
        entries=[self.schedule(24,68001,uid=300+i,event_sub_id=i) for i in [1,2]]
        cards=adapter.stories(pb.EventScheduleInfoResponse(event_schedule_info=entries),pb.PackEventStoryInfoResponse(),pb.FriendshipSpecialEpisodeInfoResponse(),1000)
        self.assertTrue(cards[0]['available']);self.assertFalse(cards[1]['available'])

    def test_special_event_story_completion_matches_receipt(self):
        schedule=self.schedule(24,68001,event_sub_id=1)
        service=self.service(self.prefix(schedule)+[('FriendshipSpecialEpisodeInfo',pb.FriendshipSpecialEpisodeInfoResponse()),
            ('FriendshipSpecialEpisodeClear',pb.FriendshipSpecialEpisodeClearResponse(clear_info=dict(group_id=68001,id=1))),
            ('FriendshipSpecialEpisodeInfo',pb.FriendshipSpecialEpisodeInfoResponse(info=[dict(group_id=68001,id=1)]))])
        service.run('event_story',dict(uid=schedule.id));self.assertFalse(service.pending)

    def test_pack_event_story_advances_only_the_confirmed_chapter(self):
        schedule = self.schedule(pb.EVENT_STORY, 1, event_sub_id=1)
        params = normalize('event_story', dict(uid=str(schedule.id), group_id=1, id=1))
        cleared = dict(event_uid=schedule.id, group_id=1, id=1)
        service = self.service(self.prefix(schedule) + [
            ('PackEventStoryInfo', pb.PackEventStoryInfoResponse()),
            ('PackEventStoryClear', pb.PackEventStoryClearResponse(clear_info=cleared)),
            ('PackEventStoryInfo', pb.PackEventStoryInfoResponse(info=[cleared])),
        ])
        service.run('event_story', params)
        self.assertFalse(service.pending)
        self.assertEqual([r for path, r in self.client.calls if path == '/PackEventStoryClear'],
                         [pb.PackEventStoryClearRequest(**cleared)])
        service = self.service(self.prefix(schedule))
        with self.assertRaisesRegex(AssistantCondition, '活动章节已变化'):
            service.run('event_story', dict(params, id=2))
        self.assertFalse(service.mutation_started)
        service = self.service(self.prefix(schedule) + [
            ('PackEventStoryInfo', pb.PackEventStoryInfoResponse(info=[cleared])),
        ])
        with self.assertRaisesRegex(AssistantCondition, '已完成'):
            service.run('event_story', params)
        self.assertFalse(service.mutation_started)

    def test_gacha_rates_do_not_mix_pools_and_history_has_cursor(self):
        pools=[dict(group_id=211),dict(group_id=987654321)]
        result=gacha_details(self.catalog,pools,pb.GachaLogResponse(gacha_log=[dict(gacha_group_id=211,gacha_count=1,log_time=1234)]))
        self.assertTrue(pools[0]['rates']);self.assertEqual(pools[1]['rates'],[])
        self.assertAlmostEqual(sum(r['rate'] for r in pools[0]['rates']),1)
        self.assertEqual(result['next_cursor'],'1234');self.assertTrue(result['has_more'])

    def test_normalize_rejects_unknown_payment_and_bad_counts(self):
        for v in [dict(uid=1,mini_action='free',count=True,cell=0),dict(uid=1,mini_action='diamonds',count=1,cell=0),
                  dict(uid=1,mini_action='paid',count=0,cell=0)]:
            with self.assertRaises(AssistantCondition):normalize('event_mini',v)
        self.assertEqual(normalize('event_shop_buy',dict(uid='1',group_id='2',id='3',sale_group='0',count='2'))['sale_group'],0)

    def test_success_code_without_event_mission_claim_progress_keeps_pending(self):
        info=pb.EventMissionInfoResponse(event_mission_info=[dict(event_id=6,group_id=201,id=2011,value=1)])
        schedule=self.schedule(4,6)
        service=self.service([('EventMissionInfo',info),*self.prefix(schedule),('EventMissionInfo',info),
            ('MissionClear',pb.MissionClearResponse()),('EventMissionInfo',info)])
        with self.assertRaises(WorkflowFailure):service.run('event',dict(event_id=6,group_id=201))
        self.assertTrue(service.pending);self.assertEqual(sum(p=='/MissionClear' for p,_ in self.client.calls),1)

    def test_recovery_replays_received_reply_and_only_sends_postquery(self):
        with tempfile.TemporaryDirectory() as temp:
            directory=Path(temp);rows=[]
            for i,(name,request,response) in enumerate([
                ('SquareRewardInfo',pb.SquareRewardInfoRequest(),pb.SquareRewardInfoResponse(is_obtainable_daily_reward=True)),
                ('SquareReward',pb.SquareRewardRequest(),pb.SquareRewardResponse(reward_info_bundle={}))]):
                prefix=str(i);(directory/(prefix+'.request.private.pb')).write_bytes(request.SerializeToString())
                (directory/(prefix+'.response.private.pb')).write_bytes(response.SerializeToString())
                rows.append(dict(path='/'+name,prefix=prefix,status='returned',decoded=True,transport=dict(http_status=200,error_type=0)))
            (directory/'ledger.private.json').write_text(json.dumps(rows))
            service=self.service([('SquareRewardInfo',pb.SquareRewardInfoResponse())])
            result=reconcile_received(service.api,dict(name='statue',parameters={},evidence=temp),self.catalog,READ_ONLY)
            self.assertTrue(result['resolved']);self.assertEqual([p for p,_ in self.client.calls],['/SquareRewardInfo'])
            rows[-1]['decoded']=False;(directory/'ledger.private.json').write_text(json.dumps(rows))
            with self.assertRaises(RecoveryCondition):reconcile_received(service.api,dict(name='statue',parameters={},evidence=temp),self.catalog,READ_ONLY)

    def daily_collection_evidence(self, directory):
        rows=[]
        for i,(name,request,response) in enumerate([
            ('ChargeCostInfo',pb.ChargeCostInfoRequest(),pb.ChargeCostInfoResponse()),
            ('SquareRewardInfo',pb.SquareRewardInfoRequest(),pb.SquareRewardInfoResponse(is_obtainable_daily_reward=True)),
            ('SquareReward',pb.SquareRewardRequest(),pb.SquareRewardResponse(reward_info_bundle={}))]):
            prefix=str(i)
            (directory/(prefix+'.request.private.pb')).write_bytes(request.SerializeToString())
            (directory/(prefix+'.response.private.pb')).write_bytes(response.SerializeToString())
            rows.append(dict(path='/'+name,prefix=prefix,status='returned',decoded=True,transport=dict(http_status=200,error_type=0)))
        (directory/'ledger.private.json').write_text(json.dumps(rows))
        checkpoint=build_daily_plan(dict(DAILY_DEFAULTS,steps=['statue']),account='synthetic',data_version='synthetic-version')
        checkpoint.update(status='paused',initial_free_resources={})
        checkpoint['budget'].update(free_rice_limit=0,frozen=True)
        checkpoint['budget_source']=dict(evidence=str(directory),start=0,end=1,ledger_hash=_digest(rows[:1]))
        checkpoint['steps'][0].update(status='uncertain',ledger_start=1)
        (directory/'daily-checkpoint.private.json').write_text(json.dumps(checkpoint))
        return dict(name='daily_run',parameters=checkpoint['parameters'],evidence=str(directory))

    def test_daily_collection_recovery_is_scoped_and_resumes_only_remaining_steps(self):
        with tempfile.TemporaryDirectory() as temp:
            original=Path(temp)/'original';original.mkdir()
            case=self.daily_collection_evidence(original)
            self.assertEqual(recovery_descriptor(case,READ_ONLY)['action'],'events_check')
            service=self.service([('SquareRewardInfo',pb.SquareRewardInfoResponse())])
            result=reconcile_received(service.api,case,self.catalog,READ_ONLY)
            self.assertEqual([p for p,_ in self.client.calls],['/SquareRewardInfo'])
            recovery=Path(temp)/'recovery';recovery.mkdir()
            (recovery/'0.request.private.pb').write_bytes(pb.SquareRewardInfoRequest().SerializeToString())
            (recovery/'0.response.private.pb').write_bytes(pb.SquareRewardInfoResponse().SerializeToString())
            (recovery/'ledger.private.json').write_text(json.dumps([dict(path='/SquareRewardInfo',prefix='0',status='returned',decoded=True,transport=dict(http_status=200,error_type=0))]))
            resolution=resolve_daily_step(original,evidence=recovery,outcome='completed',result=result)
            self.assertEqual(resolution['step'],'statue')
            current=load_daily_checkpoint(original)
            validated=validate_daily_resume(current,current['parameters'],account='synthetic',data_version='synthetic-version')
            self.assertEqual(validated['steps'][0]['status'],'completed')

    def test_daily_collection_cannot_unlock_from_a_claimed_success_with_bad_raw_postcheck(self):
        with tempfile.TemporaryDirectory() as temp:
            original=Path(temp)/'original';original.mkdir();self.daily_collection_evidence(original)
            before=(original/'daily-checkpoint.private.json').read_bytes()
            recovery=Path(temp)/'recovery';recovery.mkdir()
            (recovery/'0.request.private.pb').write_bytes(pb.SquareRewardInfoRequest().SerializeToString())
            (recovery/'0.response.private.pb').write_bytes(pb.SquareRewardInfoResponse(is_obtainable_daily_reward=True).SerializeToString())
            (recovery/'ledger.private.json').write_text(json.dumps([dict(path='/SquareRewardInfo',prefix='0',status='returned',decoded=True,transport=dict(http_status=200,error_type=0))]))
            with self.assertRaises(WorkflowFailure):
                resolve_daily_step(original,evidence=recovery,outcome='completed',result=dict(resolved=True))
            self.assertEqual((original/'daily-checkpoint.private.json').read_bytes(),before)


if __name__=='__main__':unittest.main()
