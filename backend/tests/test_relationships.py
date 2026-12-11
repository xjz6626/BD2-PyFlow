"""Synthetic state-machine tests. These are not live/server validation."""
import copy
import sys
import unittest
import tempfile
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock,patch
import requests

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from captured_api import CapturedAPI
from game_workflows import WorkflowFailure
from relationship_module import (RelationshipService, RelationshipSnapshot,
                                 RelationshipCondition, clone, json_parameters)
from relationship_journal import RelationshipJournalClient


class Tables:
    def __init__(self):
        self.data = {
            'FriendshipDefaultTable':{0:NS(friendshipMaxLevel1=10,friendshipMaxLevel2=15,
                friendshipMaxLevel3=20,quickCounselingUnlockCount=5,correctSelectDialogIndex=0)},
            'FriendshipCostumeTable':{101:NS(costumeId=101)},
            'CostumeTable':{101:NS(useUniqueCharId=10)},
            'CostumeNodeTable':{(101,i):NS(groupId=101,id=i) for i in (1,2)},
            'FriendshipLevelTable':{(101,i):NS(requiredExpNextLevel=100) for i in range(1,21)},
            'GameDefaultTable':{0:NS(dailyResetTime='09:00:00',partnerLikabilityMax=1000)},
            'CounselingSessionTable':{(101,i):NS(groupId=101,id=i) for i in range(1,7)},
            'FriendshipGiftTable':{
                1:NS(itemType=8,itemId=7001,giftType=0,expValue=20,favorExp=40,favorFriendshipCostumeId=[101]),
                2:NS(itemType=8,itemId=7002,giftType=0,expValue=20,favorExp=40,favorFriendshipCostumeId=[]),
                7:NS(itemType=8,itemId=7007,giftType=1,expValue=0,favorExp=150,favorFriendshipCostumeId=[])},
            'FriendshipSpecialEpisodeTable':{
                (101,1):NS(groupId=101,id=1,unlockFriendshipLevel=1),
                (101,2):NS(groupId=101,id=2,unlockFriendshipLevel=5)},
            'DatingCostumeTable':{9:NS(id=9,costumeId=101,episodeGroupId=9,glutalkNewCostume=0)},
            'DatingEpisodeTable':{(9,i):NS(groupId=9,id=i,episodeType=0 if i==1 else 1,datingMessage1=899+i*2,
                                         datingMessage2=900+i*2) for i in range(1,4)},
            'DatingMessageTable':{},
            'DatingDefaultTable':{0:NS(DailyPurchaseLimit=3,PurchasePriceType=[44,3],
                PurchasePriceId=[0,0],PurchasePriceCount=[50,100])},
            'LikabilityPartnerTable':{1:NS(partnerUniqueIds=[2])},
            'SolidarityLevelTable':{1:NS(id=1,solidarityLevelRequire=100),
                2:NS(id=2,solidarityLevelRequire=200),3:NS(id=3,solidarityLevelRequire=0)},
        }
        for group in range(901,907):
            for i in range(1,3):
                self.data['DatingMessageTable'][group,i]=NS(groupId=group,id=i,messageType=2,triggerType=0,
                    speakerType=0,message1DatingTextId=0,message2DatingTextId=0)
        self.data['DatingMessageTable'][902,2].messageType=3
        self.data['DatingMessageTable'][903,1]=NS(groupId=903,id=1,messageType=1,triggerType=0,
                    speakerType=1,message1DatingTextId=12001,message2DatingTextId=12002)

    def rows(self,name):return self.data[name]
    def get(self,name,key):return copy.deepcopy(self.data[name][key])


def snapshot():
    return RelationshipSnapshot(
        pb.FriendshipInfoResponse(friendship_info=[dict(friendship_costume_id=101,level=1)],
            counseling_info=[dict(friendship_costume_id=101,counseling_session_id=[1])]),
        pb.DatingInfoResponse(episode_info=[dict(group_id=9,last_clear_id=1,
            last_message_group_id=901,last_message_id=2)]),
        pb.FriendshipSpecialEpisodeInfoResponse(),
        pb.CostumeInfoResponse(costume_info=[dict(id=101,potential_id=[])]),
        pb.CharInfoResponse(char_info=[dict(id=10,inven_index=100,solidarity_reward=1),
                                     dict(id=20,inven_index=200)]),
        pb.CharAwakeInfoResponse(),
        pb.ItemInfoResponse(item_info=[dict(item_unique_id=700,type=8,item_id=7007,item_count=20),
            dict(item_unique_id=701,type=8,item_id=7001,item_count=2),
            dict(item_unique_id=702,type=8,item_id=7002,item_count=2)]),
        pb.CharPartnerInfoResponse(),1794727451000,{41:1,71:1,42:0,72:0,44:1000,3:1000})


class FakeAPI:
    def __init__(self,state):
        self.state=state
        self.calls=[]
        self.failure=None

    def call(self,name,**p):
        self.calls.append((name,json_parameters(p)))
        if name==self.failure:
            return None
        if name=='ServerNowTime':return pb.ServerNowTimeResponse(server_time=self.state.now_ms)
        if name=='ChargeCostInfo':
            return pb.ChargeCostInfoResponse(cost_time_info=[dict(cost_item_info=dict(type=k,item_count=self.state.balances[k])) for k in (41,71)])
        fields={'FriendshipInfo':'friendship','DatingInfo':'dating','FriendshipSpecialEpisodeInfo':'special',
                'CostumeInfo':'costumes','CharInfo':'characters','CharAwakeInfo':'awakening','ItemInfo':'items','CharPartnerInfo':'partners'}
        if name in fields:return clone(getattr(self.state,fields[name]))
        if name=='DatingMessageReward':
            self.state.dating.reward_info.add(group_id=p['group_id'],id=p['id'])
            return pb.DatingMessageRewardResponse()
        if name=='DatingApBuy':
            self.state.dating.daily_purchase_count+=p['buy_count']
            return pb.DatingApBuyResponse(daily_purchase_count=self.state.dating.daily_purchase_count)
        if name in ('DatingMessageUpdate','DatingEpisodeClear'):
            e=self.state.dating.episode_info[0]
            if name=='DatingMessageUpdate':
                e.last_message_group_id=p['group_id'];e.last_message_id=p['id']
                if p['select_text_id']:
                    self.state.dating.message_choice_info.add(**p)
                return pb.DatingMessageUpdateResponse(episode_info=e)
            e.last_clear_id=p['id']
            if p['id']>1 and self.state.balances[41]:self.state.balances[41]-=1
            return pb.DatingEpisodeClearResponse(episode_info=e)
        raise AssertionError('Unexpected fake route '+name)


class RelationshipTests(unittest.TestCase):
    def setUp(self):
        self.source=snapshot()
        self.api=FakeAPI(self.source)
        self.service=RelationshipService(self.api,Tables())
        self.service.state=copy.deepcopy(self.source)

    def test_source_routes_wire_roundtrip(self):
        api=CapturedAPI(Mock())
        cases={
            'FriendshipGift':dict(costume_id=101,item_info=[pb.ItemDBInfo(item_unique_id=700,type=8,item_id=7007,item_count=1)]),
            'FriendshipSpecialEpisodeClear':dict(group_id=101,id=1),
            'DatingMessageReward':dict(group_id=902,id=2),
            'DatingApBuy':dict(buy_count=1,use_item_info=pb.ItemDBInfo(type=44,item_count=50)),
            'CharPartnerReward':dict(inven_index=100,reward_step=2),
            'CharPartnerStoryReward':dict(inven_index=100,partner_char_index=200)}
        for name,fields in cases.items():
            with self.subTest(name=name):
                call=api.build(name,**fields)
                self.assertEqual(type(call.request).FromString(call.serialize()),call.request)
                self.assertEqual(call.path,'/'+name)

    def test_invalid_requests_never_send(self):
        client=Mock();api=CapturedAPI(client)
        for name in ('FriendshipGift','FriendshipSpecialEpisodeClear','DatingMessageReward',
                     'DatingApBuy','CharPartnerReward','CharPartnerStoryReward'):
            with self.subTest(name=name),self.assertRaises(ValueError):api.call(name)
        client.send_request.assert_not_called()

    def test_journal_transport_failure_does_not_retry_mutation(self):
        with tempfile.TemporaryDirectory() as directory,patch('relationship_journal.requests.Session') as factory:
            http=factory.return_value
            http.put.side_effect=requests.exceptions.SSLError('synthetic handshake failure')
            client=RelationshipJournalClient({'user_key':'0'*16,'session_cookie':'test'},Path(directory)/'evidence')
            client._sequence_store=Path(directory)/'sequence.sqlite3'
            api=CapturedAPI(client)
            with self.assertLogs(level='ERROR'):
                result=api.call('DatingEpisodeClear',group_id=9,id=2)
            self.assertIsNone(result)
            self.assertEqual(http.put.call_count,1)
            self.assertEqual(client.rows[0]['status'],'returned')
            self.assertFalse(client.rows[0]['decoded'])
            self.assertEqual(client.rows[0]['transport']['transport_error'],'SSLError')
            self.assertTrue(client.ledger.exists())
            client.close();http.close.assert_called_once()

    def test_only_read_queries_retry_transient_transport(self):
        self.service.api=Mock()
        self.service.api.client.last_result={'transport_error':'SSLError'}
        self.service.api.call.side_effect=[None,pb.FriendshipInfoResponse()]
        with patch('relationship_module.time.sleep'):
            self.assertIsNotNone(self.service._query('FriendshipInfo'))
        self.assertEqual(self.service.api.call.call_count,2)
        self.service.api.call.reset_mock()
        self.service.api.call.side_effect=None
        self.service.api.call.return_value=None
        self.service.api.client.last_result={'error_type':5}
        with self.assertRaises(WorkflowFailure):self.service._query('FriendshipInfo')
        self.assertEqual(self.service.api.call.call_count,1)
        with self.assertRaises(ValueError):self.service._query('FriendshipGift')

    def test_refresh_real_wallet_field(self):
        self.service.user=pb.UserDBInfo(my_room_deco_coin=123,dating_ap_stack=2,friendship_ap_stack=3)
        self.service.wallet_current=True
        s=self.service.refresh()
        self.assertEqual((s.balances[44],s.balances[42],s.balances[72]),(123,2,3))

    def test_friendship_caps_owned_awake_and_full_nodes(self):
        self.assertEqual(self.service.max_friendship_level(101),10)
        self.service.state.awakening.char_awake_info.add(unique_char_id=10,is_awake=True)
        self.assertEqual(self.service.max_friendship_level(101),15)
        self.service.state.costumes.costume_info[0].potential_id.extend([1,2])
        self.assertEqual(self.service.max_friendship_level(101),20)
        self.service.state.costumes.costume_info[0].potential_id[:]=[1,99]
        self.assertEqual(self.service.max_friendship_level(101),15)

    def test_unowned_cannot_counsel(self):
        self.service.state.costumes.ClearField('costume_info')
        with self.assertRaises(RelationshipCondition):self.service.counseling_plan(101)

    def test_normal_unread_and_correct_zero(self):
        a=self.service.counseling_plan(101)
        self.assertEqual((a.parameters['session_id'],a.parameters['select_index']),(2,0))

    def test_quick_requires_five_read_and_uses_one(self):
        with self.assertRaises(RelationshipCondition):self.service.counseling_plan(101,quick=True)
        self.service.state.friendship.counseling_info[0].counseling_session_id[:]=[1,2,3,4,5]
        self.assertEqual(self.service.counseling_plan(101,quick=True).parameters['select_index'],1)
        with self.assertRaises(RelationshipCondition):self.service.counseling_plan(101,quick=True,session_id=6)
        with self.assertRaises(RelationshipCondition):self.service.counseling_plan(101,quick=True,select_index=0)

    def test_daily_server_kst_reset(self):
        info=self.service.state.friendship.friendship_info[0]
        info.last_counseling_date=self.service.state.now_ms
        with self.assertRaises(RelationshipCondition):self.service.counseling_plan(101)
        # Configured 09 KST is exactly UTC midnight, independent of host zone.
        boundary=1794700800000
        self.assertEqual(self.service._day(boundary)-self.service._day(boundary-1),1)

    def test_no_ap_and_absolute_cap_replay(self):
        self.service.state.balances[71]=0
        with self.assertRaises(RelationshipCondition):self.service.counseling_plan(101)
        self.service.state.awakening.char_awake_info.add(unique_char_id=10,is_awake=True)
        self.service.state.costumes.costume_info[0].potential_id.extend([1,2])
        self.service.state.friendship.friendship_info[0].level=20
        self.assertEqual(self.service.counseling_plan(101).name,'FriendshipCounseling')

    def test_gift_favorite_ordinary_and_universal_exp(self):
        for index,expected in ((700,150),(701,40),(702,20)):
            with self.subTest(index=index):
                materials,exp=self.service.gift_plan(101,{index:1})
                self.assertEqual(exp,expected)
                self.assertEqual(materials[0].item_count,1)
        self.assertEqual(self.service.state.items.item_info[0].item_count,20)

    def test_permanent_negative_expiry_gift_is_not_expired(self):
        item=self.service.state.items.item_info[0]
        item.expiry_time=-32400000
        materials,_=self.service.gift_plan(101,{700:1})
        self.assertEqual(materials[0].item_unique_id,700)
        self.assertEqual(materials[0].item_count,1)

    def test_gift_rejects_protection_expiry_count_and_unknown_type(self):
        item=self.service.state.items.item_info[0]
        item.keep_flag=1
        with self.assertRaises(RelationshipCondition):self.service.gift_plan(101,{700:1})

        item.keep_flag=0;item.expiry_time=self.source.now_ms-1
        with self.assertRaises(RelationshipCondition):self.service.gift_plan(101,{700:1})
        item.expiry_time=0
        with self.assertRaises(RelationshipCondition):self.service.gift_plan(101,{700:21})
        with self.assertRaises(ValueError):self.service.gift_plan(101,{700:0})
        self.service.tables.data['FriendshipGiftTable'][7].giftType=99
        with self.assertRaises(RelationshipCondition):self.service.gift_plan(101,{700:1})

    def test_gift_allows_last_unit_overflow_but_not_extra_after_cap(self):
        info=self.service.state.friendship.friendship_info[0]
        info.level=9;info.exp=99
        self.assertEqual(self.service.gift_plan(101,{700:1})[1],150)
        with self.assertRaises(RelationshipCondition):self.service.gift_plan(101,{700:2})
        with self.assertRaises(RelationshipCondition):self.service.gift_plan(101,{700:1,701:1})

    def test_special_level_and_duplicate_filters(self):
        self.assertEqual(self.service.available_specials(),[(101,1)])
        self.service.state.special.info.add(group_id=101,id=1)
        self.assertEqual(self.service.available_specials(),[])
        self.service.state.friendship.friendship_info[0].level=5
        self.assertEqual(self.service.available_specials(),[(101,2)])

    def test_uncertain_mutation_queries_but_never_retries_or_continues(self):
        self.api.failure='DatingMessageUpdate'
        with self.assertRaises(WorkflowFailure) as c:self.service.dating_step(9)
        self.assertTrue(c.exception.reconciliation_required)
        self.assertEqual(sum(n=='DatingMessageUpdate' for n,_ in self.api.calls),1)
        self.assertEqual(self.api.calls[-1][0],'DatingInfo')
        before=len(self.api.calls)
        with self.assertRaises(WorkflowFailure):self.service.dating_step(9)
        self.assertEqual(len(self.api.calls),before)

    def test_post_state_mismatch_locks_instance(self):
        self.api.call=Mock(return_value=pb.DatingMessageUpdateResponse())
        with self.assertRaises(WorkflowFailure):
            self.service._mutate('x',{},lambda:None,lambda r,p:False)
        self.assertTrue(self.service.reconciliation_required)

    def test_verified_receipt_is_written_after_state_check(self):
        client=Mock()
        self.service.api=Mock(client=client)
        self.service.api.call.return_value=pb.DatingMessageUpdateResponse()
        self.service._mutate('DatingMessageUpdate',dict(group_id=901,id=4),lambda:'observed',lambda r,p:p=='observed')
        client.record_verified.assert_called_once_with({'name':'DatingMessageUpdate',
            'parameters':{'group_id':901,'id':4},'verified':True})

    def test_durable_receipt_failure_stops_followup(self):
        client=Mock()
        client.record_verified.side_effect=OSError('synthetic disk failure')
        self.service.api=Mock(client=client)
        self.service.api.call.return_value=pb.DatingMessageUpdateResponse()
        with self.assertRaises(WorkflowFailure):
            self.service._mutate('DatingMessageUpdate',dict(group_id=901,id=4),lambda:True,lambda r,p:p)
        self.assertTrue(self.service.reconciliation_required)

    def test_public_dating_flow_uses_current_state_machine(self):
        from game_workflows import DatingFlow
        flow=DatingFlow(self.api,tables=self.service.tables)
        self.assertEqual(flow.run(9,max_episodes=1)['episodes_completed'],1)
        with self.assertRaises(ValueError):DatingFlow(self.api).run(9)

    def test_dating_pre_post_and_actual_choice_text_id(self):
        self.assertEqual(self.service.dating_next(9).parameters['group_id'],902)
        e=self.service.state.dating.episode_info[0]
        e.last_message_group_id=902;e.last_message_id=2
        self.service.state.dating.reward_info.add(group_id=902,id=2)
        a=self.service.dating_next(9,choice=1)
        self.assertEqual(a.parameters,dict(group_id=903,id=1,select_text_id=12002))

    def test_message_gift_blocks_advance_until_claim(self):
        e=self.service.state.dating.episode_info[0]
        e.last_message_group_id=902;e.last_message_id=2
        self.assertEqual(self.service.dating_next(9).name,'DatingMessageReward')

    def test_single_answer_sends_zero_not_the_visible_text_id(self):
        row=self.service.tables.data['DatingMessageTable'][902,1]
        row.messageType=1;row.speakerType=1;row.message1DatingTextId=7060204
        for choice in (0,1):
            self.assertEqual(self.service.dating_next(9,choice=choice).parameters['select_text_id'],0)

    def test_full_dating_one_chapter_and_post_chat(self):
        r=self.service.run_dating(9,max_episodes=1)
        self.assertEqual(r['episodes_completed'],1)
        self.assertEqual(self.service._dating_state(9).last_clear_id,2)
        self.assertEqual(self.service._dating_state(9).last_message_group_id,904)
        self.assertEqual(self.service._dating_state(9).last_message_id,2)
        names=[n for n,_ in self.api.calls]
        self.assertEqual(names.count('DatingEpisodeClear'),1)
        self.assertEqual(names.count('DatingMessageReward'),1)
        self.assertEqual(names.count('CostumeInfo'),0)
        self.assertEqual(names.count('ServerNowTime'),1)

    def test_chapter_limit_does_not_start_next_pre_chat(self):
        self.source.balances[41]=3
        self.service.state.balances[41]=3
        r=self.service.run_dating(9,max_episodes=1)
        self.assertIn('episode limit',r['stop'])
        self.assertFalse(any(n=='DatingMessageUpdate' and p['group_id']==905 for n,p in self.api.calls))

    def test_dating_no_ap_still_drains_post_chat(self):
        self.source.balances[41]=0
        r=self.service.run_dating(9)
        self.assertEqual(r['episodes_completed'],0)
        self.assertEqual(self.service._dating_state(9).last_message_group_id,902)
        self.assertFalse(any(n=='DatingEpisodeClear' for n,p in self.api.calls))

    def test_new_costume_cannot_spend_stack(self):
        self.service.tables.data['DatingCostumeTable'][9].glutalkNewCostume=1
        self.service.state.balances.update({41:0,42:5})
        self.assertEqual(self.service._dating_ap(9),0)

    def test_meeting_needs_completed_next_pre_chat_and_ap(self):
        e=self.service.state.dating.episode_info[0];e.last_message_group_id=903;e.last_message_id=2
        self.service.state.dating.reward_info.add(group_id=902,id=2)
        a=self.service.dating_next(9)
        self.assertEqual(a.parameters,dict(group_id=9,id=2))
        self.service.state.balances[41]=0
        self.assertEqual(self.service.dating_next(9).name,'blocked')

    def test_unknown_message_mechanism_fails(self):
        self.service.tables.data['DatingMessageTable'][902,1].messageType=99
        with self.assertRaises(RelationshipCondition):self.service.dating_next(9)

    def test_unknown_trigger_or_episode_mechanism_fails(self):
        self.service.tables.data['DatingMessageTable'][902,1].triggerType=99
        with self.assertRaises(RelationshipCondition):self.service.dating_next(9)
        self.service.tables.data['DatingMessageTable'][902,1].triggerType=0
        self.service.tables.data['DatingEpisodeTable'][9,1].episodeType=99
        with self.assertRaises(RelationshipCondition):self.service.dating_next(9)

    def test_first_meeting_is_free_and_requires_owned_costume(self):
        self.service.state.dating.ClearField('episode_info')
        self.service.state.balances[41]=0
        self.assertEqual(self.service.dating_next(9).parameters,dict(group_id=9,id=1))
        self.service.state.costumes.ClearField('costume_info')
        with self.assertRaises(RelationshipCondition):self.service.dating_next(9)

    def test_purchase_table_currency_and_daily_limit(self):
        self.service.wallet_current=True
        r=self.service.buy_dating_ap(2,price_index=0)
        self.assertEqual((r['payment_type'],r['payment_count'],r['purchased']),(44,100,2))
        self.assertEqual(self.service.state.balances[42],2)
        with self.assertRaises(RelationshipCondition):self.service.buy_dating_ap(2)
        call=next(p for n,p in self.api.calls if n=='DatingApBuy')
        self.assertEqual(call['use_item_info']['type'],44)

    def test_purchase_refuses_stale_wallet_or_currency_fallback(self):
        with self.assertRaises(RelationshipCondition):self.service.buy_dating_ap(1)
        self.service.wallet_current=True;self.service.state.balances[44]=0
        with self.assertRaises(RelationshipCondition):self.service.buy_dating_ap(1)
        self.assertFalse(any(n=='DatingApBuy' for n,p in self.api.calls))

    def test_currency_reward_invalidates_old_login_wallet(self):
        self.service.wallet_current=True
        self.service.user=pb.UserDBInfo(my_room_deco_coin=1000)
        self.service.api.call=Mock(return_value=pb.DatingMessageRewardResponse(
            reward_info_bundle=dict(item_info=[dict(type=44,item_count=200)])))
        self.service._mutate('DatingMessageReward',dict(group_id=902,id=2),lambda:True,lambda r,p:p)
        self.assertFalse(self.service.wallet_current)
        self.assertNotIn(44,self.service.state.balances)

    def test_stacked_ap_decrements_without_reappearing_on_refresh(self):
        self.service.wallet_current=True
        self.service.user=pb.UserDBInfo(dating_ap_stack=2)
        self.service.state.balances[42]=2
        self.service._consume_ap(41,42,0)
        self.assertEqual(self.service.refresh().balances[42],1)

    def test_old_login_stacked_ap_cannot_authorize_new_meeting_or_counsel(self):
        self.service.user=pb.UserDBInfo(dating_ap_stack=999,friendship_ap_stack=999)
        self.service.wallet_current=False
        self.service.state.balances.update({41:0,42:999,71:0,72:999})
        self.assertEqual(self.service._dating_ap(9),0)
        with self.assertRaises(RelationshipCondition):self.service.counseling_plan(101)
        self.assertFalse(any(n in ('FriendshipCounseling','DatingEpisodeClear') for n,_ in self.api.calls))

    def test_partner_story_needs_max_points_and_both_owned_characters(self):
        self.service.state.partners.char_partner_info.add(main_unique_id=1,sub_unique_id=2,point=999)
        self.assertFalse(any(a.name=='CharPartnerStoryReward' for a in self.service.partner_plans()))
        self.service.state.partners.char_partner_info[0].point=1000
        action=next(a for a in self.service.partner_plans() if a.name=='CharPartnerStoryReward')
        self.assertEqual(action.parameters,dict(inven_index=100,partner_char_index=200))
        self.service.state.partners.char_partner_info[0].reward=1
        self.assertFalse(any(a.name=='CharPartnerStoryReward' for a in self.service.partner_plans()))

    def test_partner_stage_is_next_unclaimed_only(self):
        self.service.state.partners.char_partner_info.add(main_unique_id=1,sub_unique_id=2,point=101)
        actions=self.service.partner_plans()
        self.assertEqual(actions[0].parameters,dict(inven_index=100,reward_step=2))


if __name__=='__main__':unittest.main()
