"""Offline daily AP/coin/claim workflows with independent fake server balances."""
import copy
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from assistant_relationship_daily import (run_daily_relationships,claim_daily_relationship_rewards,
                                           relationship_daily_options)
from game_workflows import WorkflowFailure
from relationship_module import RelationshipCondition,RelationshipService,clone,json_parameters
from test_relationships import Tables,snapshot,FakeAPI


class DailyAPI(FakeAPI):
    def __init__(self,state):
        super().__init__(state)
        self.wallet_reads=[];self.receipts=[];self.wrong_stack=False
        self.client=NS(relationship_refresh_wallet=self.wallet,record_verified=self.receipts.append)

    def wallet(self,phase):
        self.wallet_reads.append(phase)
        return pb.UserDBInfo(dating_ap_stack=self.state.balances[42]+(1 if self.wrong_stack and 'stack-postcheck' in phase else 0),
                            friendship_ap_stack=self.state.balances[72],my_room_deco_coin=self.state.balances[44],free_jewelry=999999)

    def call(self,name,**params):
        if name=='FriendshipCounseling':
            self.calls.append((name,json_parameters(params)))
            info=next((f for f in self.state.friendship.friendship_info if f.friendship_costume_id==params['costume_id']),None)
            if info is None:info=self.state.friendship.friendship_info.add(friendship_costume_id=params['costume_id'],level=1)
            info.exp+=100;info.last_counseling_date=self.state.now_ms
            history=next((h for h in self.state.friendship.counseling_info if h.friendship_costume_id==params['costume_id']),None)
            if history is None:history=self.state.friendship.counseling_info.add(friendship_costume_id=params['costume_id'])
            if params['session_id'] not in history.counseling_session_id:history.counseling_session_id.append(params['session_id'])
            self.state.balances[71 if self.state.balances[71]>0 else 72]-=1
            return pb.FriendshipCounselingResponse(friendship_info=info,is_correct=True,gained_exp=100)
        if name=='DatingEpisodeClear' and params['id']>1 and self.state.balances[41]<=0:
            self.state.balances[42]-=1
        if name=='DatingApBuy':
            payment=params['use_item_info']
            if payment.type!=44:raise AssertionError('Diamonds must never be used')
            self.state.balances[44]-=payment.item_count
            self.state.balances[42]+=params['buy_count']
        return super().call(name,**params)


class DailyAssistant:
    def __init__(self,api,tables):
        self.api=api;self.tables=tables;self.pending=False;self.completed=[]
        self.stopped=lambda:False
    def begin(self):self.pending=True
    def verified(self,name,result,checks=None):
        self.pending=False;self.completed.append(name)
        return result


class MultiDatingAPI(DailyAPI):
    """Synthetic server that keeps each owned dating storyline independent."""
    def __init__(self,state,tables):
        super().__init__(state);self.tables=tables

    def call(self,name,**params):
        if name not in ('DatingMessageUpdate','DatingEpisodeClear'):return super().call(name,**params)
        self.calls.append((name,json_parameters(params)))
        group=params['group_id'] if name=='DatingEpisodeClear' else next(
            row.groupId for row in self.tables.rows('DatingEpisodeTable').values()
            if params['group_id'] in (row.datingMessage1,row.datingMessage2))
        info=next((value for value in self.state.dating.episode_info if value.group_id==group),None)
        if info is None:info=self.state.dating.episode_info.add(group_id=group)
        if name=='DatingEpisodeClear':
            info.last_clear_id=params['id']
            if params['id']>1:self.state.balances[41 if self.state.balances[41]>0 else 42]-=1
            return pb.DatingEpisodeClearResponse(episode_info=info)
        info.last_message_group_id=params['group_id'];info.last_message_id=params['id']
        if params['select_text_id']:self.state.dating.message_choice_info.add(**params)
        return pb.DatingMessageUpdateResponse(episode_info=info)


def extended_tables():
    tables=Tables()
    # Ordinary test progression has no gift gate; dedicated tests below add
    # one at the exact source-client blocking location.
    tables.data['DatingMessageTable'][902,2].messageType=2
    for i in range(4,9):
        tables.data['DatingEpisodeTable'][9,i]=NS(groupId=9,id=i,episodeType=1,datingMessage1=899+i*2,datingMessage2=900+i*2)
    for group in range(901,917):
        for i in (1,2):
            tables.data['DatingMessageTable'].setdefault((group,i),NS(groupId=group,id=i,messageType=2,triggerType=0,speakerType=0,message1DatingTextId=0,message2DatingTextId=0))
    return tables


class DailyRelationshipsTests(unittest.TestCase):
    def make(self,*,free=1,stack=1,friend_free=1,friend_stack=0,coins=1000):
        state=snapshot();state.balances.update({41:free,42:stack,71:friend_free,72:friend_stack,44:coins})
        api=DailyAPI(state);assistant=DailyAssistant(api,extended_tables())
        return state,api,assistant

    def test_dating_consumes_free_then_stack_and_defers_every_message_gift(self):
        state,api,assistant=self.make()
        # An older, nonblocking gift stays deferred; stop at the last AP clear
        # instead of reading another post-chat merely to expose a new gift.
        info=state.dating.episode_info[0]
        info.last_clear_id=2;info.last_message_group_id=904;info.last_message_id=2
        assistant.tables.data['DatingMessageTable'][902,2].messageType=3
        result=run_daily_relationships(assistant,'dating')
        self.assertEqual((result['actual_free_dating'],result['actual_stacked_dating']),(1,1))
        self.assertTrue(result['summary']['exhausted'])
        self.assertEqual((state.balances[41],state.balances[42]),(0,0))
        self.assertFalse(any(n in ('DatingApBuy','DatingMessageReward','FriendshipGift') for n,_ in api.calls))
        self.assertTrue(any('stack-postcheck' in phase for phase in api.wallet_reads))
        self.assertFalse(assistant.pending)
        before=len(api.calls);ap_before=(state.balances[41],state.balances[42])
        claim=claim_daily_relationship_rewards(assistant)
        self.assertEqual(claim['claimed_count'],1)
        self.assertEqual((state.balances[41],state.balances[42]),ap_before)
        self.assertEqual([n for n,_ in api.calls[before:] if n in ('DatingMessageReward','DatingEpisodeClear','DatingMessageUpdate','DatingApBuy')],['DatingMessageReward'])

    def test_friendship_uses_distinct_owned_targets_and_all_known_ap(self):
        state,api,assistant=self.make(friend_free=1,friend_stack=1)
        tables=assistant.tables
        tables.data['FriendshipCostumeTable'][102]=NS(costumeId=102)
        tables.data['CostumeTable'][102]=NS(useUniqueCharId=20)
        tables.data['CounselingSessionTable'][102,1]=NS(groupId=102,id=1)
        state.costumes.costume_info.add(id=102)
        result=run_daily_relationships(assistant,'friendship')
        self.assertEqual((result['actual_free_friendship'],result['actual_stacked_friendship']),(1,1))
        self.assertTrue(result['summary']['exhausted'])
        sent=[p['costume_id'] for n,p in api.calls if n=='FriendshipCounseling']
        self.assertEqual(sent,[101,102])
        self.assertFalse(any(n in ('FriendshipGift','DatingApBuy','DatingMessageReward') for n,_ in api.calls))

    def test_friendship_reports_target_exhaustion_without_claiming_all_ap_used(self):
        state,api,assistant=self.make(friend_free=3,friend_stack=2)
        result=run_daily_relationships(assistant,'friendship')
        self.assertEqual(result['actual_free_friendship'],1)
        self.assertFalse(result['summary']['exhausted'])
        self.assertEqual((result['summary']['remaining_free'],result['summary']['remaining_stacked']),(2,2))
        self.assertIn('剩余次数未消耗',result['summary']['stop_reason'])
        self.assertEqual(sum(n=='FriendshipCounseling' for n,_ in api.calls),1)

    def test_dating_opt_in_purchases_only_deco_and_obeys_three_daily_limit(self):
        state,api,assistant=self.make(free=0,stack=0)
        result=run_daily_relationships(assistant,'dating',buy_deco=True)
        self.assertEqual((result['summary']['purchased_ap'],result['deco_spent'],result['actual_stacked_dating']),(3,150,3))
        self.assertEqual(state.balances[44],850)
        purchases=[p for n,p in api.calls if n=='DatingApBuy']
        self.assertEqual(len(purchases),3)
        self.assertTrue(all(p['use_item_info']['type']==44 and p['use_item_info']['item_count']==50 for p in purchases))
        self.assertEqual(sum(phase=='daily-dating-buy-after' for phase in api.wallet_reads),3)

    def test_daily_quota_is_fresh_and_can_leave_only_one_purchase(self):
        state,api,assistant=self.make(free=0,stack=0)
        state.dating.daily_purchase_count=2
        result=run_daily_relationships(assistant,'dating',buy_deco=True)
        self.assertEqual((result['summary']['purchased_ap'],state.dating.daily_purchase_count),(1,3))
        self.assertEqual(result['deco_spent'],50)

    def test_buy_false_never_spends_decoration_coin(self):
        _,api,assistant=self.make(free=0,stack=0)
        result=run_daily_relationships(assistant,'dating')
        self.assertEqual(result['deco_spent'],0)
        self.assertFalse(any(n=='DatingApBuy' for n,_ in api.calls))

    def test_insufficient_deco_never_falls_back_to_diamonds(self):
        state,api,assistant=self.make(free=0,stack=0,coins=49)
        result=run_daily_relationships(assistant,'dating',buy_deco=True)
        self.assertEqual(result['deco_spent'],0)
        self.assertIn('未改用钻石',result['summary']['stop_reason'])
        self.assertFalse(any(n=='DatingApBuy' for n,_ in api.calls))
        self.assertEqual(state.balances[44],49)

    def test_complete_or_free_only_story_does_not_buy_unusable_ap(self):
        for mode in ('complete','free_only'):
            with self.subTest(mode=mode):
                state,api,assistant=self.make(free=0,stack=0)
                if mode=='complete':
                    e=state.dating.episode_info[0];e.last_clear_id=8;e.last_message_group_id=916;e.last_message_id=2
                else:assistant.tables.data['DatingCostumeTable'][9].glutalkNewCostume=1
                result=run_daily_relationships(assistant,'dating',buy_deco=True)
                self.assertEqual(result['deco_spent'],0)
                self.assertFalse(any(n=='DatingApBuy' for n,_ in api.calls))

    def test_unknown_real_wallet_blocks_before_any_ap_mutation(self):
        _,api,assistant=self.make()
        del api.client.relationship_refresh_wallet
        with self.assertRaises(RelationshipCondition):run_daily_relationships(assistant,'dating')
        self.assertEqual(api.calls,[])

    def test_real_stack_delta_mismatch_stops_without_another_charge(self):
        _,api,assistant=self.make(free=0,stack=2)
        api.wrong_stack=True
        with self.assertRaises(WorkflowFailure) as caught:run_daily_relationships(assistant,'dating')
        self.assertTrue(caught.exception.reconciliation_required)
        self.assertEqual(sum(n=='DatingEpisodeClear' and p['id']>1 for n,p in api.calls),1)

    def test_friendship_cannot_invent_a_purchase_endpoint(self):
        _,api,assistant=self.make()
        with self.assertRaises(RelationshipCondition):run_daily_relationships(assistant,'friendship',buy_deco=True)
        self.assertEqual(api.calls,[])

    def test_daily_purchase_option_is_selected_by_currency_not_hardcoded_index(self):
        _,api,assistant=self.make(free=0,stack=0)
        row=assistant.tables.data['DatingDefaultTable'][0]
        row.PurchasePriceType=[3,44];row.PurchasePriceCount=[100,50]
        result=run_daily_relationships(assistant,'dating',buy_deco=True)
        self.assertEqual(result['deco_spent'],150)
        self.assertTrue(all(p['use_item_info']['type']==44 for n,p in api.calls if n=='DatingApBuy'))

    def test_stops_after_a_confirmed_action_and_keeps_actual_budget_remaining(self):
        state,api,assistant=self.make(free=2,stack=1)
        assistant.stopped=lambda:state.balances[41]<2
        result=run_daily_relationships(assistant,'dating')
        self.assertTrue(result['summary']['stopped'])
        self.assertEqual(result['actual_free_dating'],1)
        self.assertEqual(result['summary']['remaining_budget'],dict(free=1,stacked=1,purchases=0))
        self.assertFalse(assistant.pending)
        self.assertEqual(sum(n=='DatingEpisodeClear' and p['id']>1 for n,p in api.calls),1)

    def test_old_manual_dating_still_claims_before_progress_when_not_deferred(self):
        state,api,assistant=self.make()
        assistant.tables.data['DatingMessageTable'][902,2].messageType=3
        state.dating.episode_info[0].last_message_group_id=902;state.dating.episode_info[0].last_message_id=2
        relationship=RelationshipService(api,assistant.tables)
        relationship.refresh()
        self.assertEqual(relationship.dating_next(9).name,'DatingMessageReward')
        self.assertEqual(relationship.dating_next(9,claim_rewards=False).name,'blocked')

    def test_current_blocking_gift_is_claimed_once_then_all_existing_ap_is_used(self):
        state,api,assistant=self.make(free=2,stack=1)
        assistant.tables.data['DatingMessageTable'][902,2].messageType=3
        result=run_daily_relationships(assistant,'dating')
        self.assertEqual((result['actual_free_dating'],result['actual_stacked_dating'],result['deco_spent']),(2,1,0))
        self.assertTrue(result['summary']['exhausted'])
        self.assertEqual(result['summary']['blocking_gifts_claimed'],1)
        self.assertFalse(result['claims_deferred']);self.assertTrue(result['other_claims_deferred'])
        rewards=[p for n,p in api.calls if n=='DatingMessageReward']
        self.assertEqual(rewards,[dict(group_id=902,id=2)])
        gift_index=next(i for i,(n,_) in enumerate(api.calls) if n=='DatingMessageReward')
        clear_index=next(i for i,(n,p) in enumerate(api.calls) if n=='DatingEpisodeClear' and p['id']>1)
        self.assertLess(gift_index,clear_index)
        self.assertFalse(any(n=='DatingApBuy' for n,_ in api.calls))
        before=len(api.calls)
        claimed=claim_daily_relationship_rewards(assistant)
        self.assertEqual(claimed['claimed_count'],0)
        self.assertFalse(any(n in ('DatingMessageReward','DatingEpisodeClear','DatingApBuy','DatingMessageUpdate') for n,_ in api.calls[before:]))
        self.assertEqual((state.balances[41],state.balances[42]),(0,0))

    def test_purchase_lookahead_crosses_blocking_gifts_and_consumes_purchased_ap(self):
        state,api,assistant=self.make(free=0,stack=0)
        state.dating.episode_info[0].last_message_group_id=902
        state.dating.episode_info[0].last_message_id=2
        for key in ((902,2),(903,1),(903,2)):assistant.tables.data['DatingMessageTable'][key].messageType=3
        result=run_daily_relationships(assistant,'dating',buy_deco=True)
        self.assertEqual((result['deco_spent'],result['summary']['purchased_ap'],result['actual_stacked_dating']),(150,3,3))
        self.assertEqual([p for n,p in api.calls if n=='DatingMessageReward'],
                         [dict(group_id=902,id=2),dict(group_id=903,id=1),dict(group_id=903,id=2)])
        self.assertEqual(result['summary']['blocking_gifts_claimed'],3)
        gift_index=next(i for i,(n,_) in enumerate(api.calls) if n=='DatingMessageReward')
        clear_index=next(i for i,(n,p) in enumerate(api.calls) if n=='DatingEpisodeClear' and p['id']>1)
        self.assertLess(gift_index,clear_index)
        self.assertEqual((state.balances[42],state.balances[44]),(0,850))

    def test_unrelated_old_gifts_remain_for_final_claim_while_current_blocker_is_cleared(self):
        state,api,assistant=self.make(free=1,stack=0)
        state.dating.episode_info[0].last_clear_id=2
        state.dating.episode_info[0].last_message_group_id=904
        state.dating.episode_info[0].last_message_id=2
        for key in ((902,2),(905,1)):assistant.tables.data['DatingMessageTable'][key].messageType=3
        result=run_daily_relationships(assistant,'dating')
        self.assertEqual(result['actual_free_dating'],1)
        self.assertEqual([p for n,p in api.calls if n=='DatingMessageReward'],[dict(group_id=905,id=1)])
        before=len(api.calls);claimed=claim_daily_relationship_rewards(assistant)
        self.assertEqual(claimed['claimed_count'],1)
        self.assertEqual([p for n,p in api.calls[before:] if n=='DatingMessageReward'],[dict(group_id=902,id=2)])

    def test_gift_that_cannot_enable_progress_stays_in_final_claim_phase(self):
        for mode in ('no_ap','story_complete'):
            with self.subTest(mode=mode):
                state,api,assistant=self.make(free=0 if mode=='no_ap' else 1,stack=0)
                info=state.dating.episode_info[0]
                if mode=='story_complete':info.last_clear_id=8;info.last_message_group_id=916;info.last_message_id=2
                else:info.last_message_group_id=902;info.last_message_id=2
                assistant.tables.data['DatingMessageTable'][info.last_message_group_id,info.last_message_id].messageType=3
                result=run_daily_relationships(assistant,'dating')
                self.assertEqual(result['summary']['blocking_gifts_claimed'],0)
                self.assertFalse(any(n in ('DatingMessageReward','DatingEpisodeClear','DatingApBuy') for n,_ in api.calls))
                self.assertEqual(claim_daily_relationship_rewards(assistant)['claimed_count'],1)

    def test_blocking_gift_failure_stops_before_any_ap_consumption_or_retry(self):
        _,api,assistant=self.make(free=2,stack=0)
        assistant.tables.data['DatingMessageTable'][902,2].messageType=3
        api.failure='DatingMessageReward'
        with self.assertRaises(WorkflowFailure) as caught:run_daily_relationships(assistant,'dating')
        self.assertTrue(caught.exception.reconciliation_required);self.assertTrue(assistant.pending)
        self.assertEqual(sum(n=='DatingMessageReward' for n,_ in api.calls),1)
        self.assertFalse(any(n in ('DatingEpisodeClear','DatingApBuy') for n,_ in api.calls))

    def test_stop_after_blocking_gift_persists_claim_and_resumes_without_reclaiming(self):
        state,api,assistant=self.make(free=2,stack=0)
        assistant.tables.data['DatingMessageTable'][902,2].messageType=3
        base_call=api.call;api.client.rows=[]
        def call(name,**parameters):
            api.client.rows.append(dict(name=name))
            return base_call(name,**parameters)
        api.call=call
        assistant.stopped=lambda:any(n=='DatingMessageReward' for n,_ in api.calls)
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'checkpoint.json'
            assistant.daily_checkpoint={'steps':[dict(name='daily_dating',status='running')], '_checkpoint_path':str(path)}
            first=run_daily_relationships(assistant,'dating')
            self.assertTrue(first['summary']['stopped'])
            saved=json.loads(path.read_text(encoding='utf-8'))['steps'][0]
            self.assertEqual(saved['relationship_state']['remaining_budget'],dict(free=2,stacked=0,purchases=0))
            self.assertEqual(saved['relationship_state']['actual_free_dating'],0)
            self.assertEqual(sum(e['action']=='DatingMessageReward' for e in saved['relationship_state']['events']),1)
            assistant.daily_checkpoint['steps'][0]=saved;assistant.stopped=lambda:False
            result=run_daily_relationships(assistant,'dating')
            self.assertTrue(result['summary']['exhausted']);self.assertEqual(result['actual_free_dating'],2)
            self.assertEqual(result['summary']['blocking_gifts_claimed'],1)
            self.assertEqual(sum(n=='DatingMessageReward' for n,_ in api.calls),1)

    def multiple_targets(self,*,free=1,stack=0):
        state,_,assistant=self.make(free=free,stack=stack)
        tables=assistant.tables
        # The first owned group has a long unfinished post-chat. A later owned
        # group has already finished its pre-chat and can consume AP now.
        for index in range(3,61):
            tables.data['DatingMessageTable'][902,index]=NS(groupId=902,id=index,messageType=2,triggerType=0,
                speakerType=0,message1DatingTextId=0,message2DatingTextId=0)
        tables.data['DatingCostumeTable'][10]=NS(id=10,costumeId=102,episodeGroupId=10,glutalkNewCostume=0)
        for index in (1,2):
            tables.data['DatingEpisodeTable'][10,index]=NS(groupId=10,id=index,episodeType=0 if index==1 else 1,
                datingMessage1=999+index*2,datingMessage2=1000+index*2)
        for group in range(1001,1005):
            for index in (1,2):
                tables.data['DatingMessageTable'][group,index]=NS(groupId=group,id=index,messageType=2,triggerType=0,
                    speakerType=0,message1DatingTextId=0,message2DatingTextId=0)
        state.costumes.costume_info.add(id=102)
        state.dating.episode_info.add(group_id=10,last_clear_id=1,last_message_group_id=1003,last_message_id=2)
        api=MultiDatingAPI(state,tables);assistant.api=api
        return state,api,assistant

    def test_daily_prefers_ready_ap_chapter_over_unrelated_long_post_chats(self):
        state,api,assistant=self.multiple_targets()
        result=run_daily_relationships(assistant,'dating')
        self.assertEqual(result['actual_free_dating'],1)
        self.assertEqual([(name,params['group_id']) for name,params in api.calls
                          if name in ('DatingEpisodeClear','DatingMessageUpdate')],[('DatingEpisodeClear',10)])
        self.assertEqual(state.dating.episode_info[0].last_message_group_id,901)
        self.assertEqual(state.dating.episode_info[0].last_message_id,2)

    def test_zero_ap_does_not_walk_any_owned_post_chat(self):
        _,api,assistant=self.multiple_targets(free=0)
        result=run_daily_relationships(assistant,'dating')
        self.assertTrue(result['summary']['exhausted'])
        self.assertFalse(any(name in ('DatingMessageUpdate','DatingEpisodeClear','DatingMessageReward','DatingApBuy')
                             for name,_ in api.calls))

    def test_purchase_precedes_story_work_and_new_ap_uses_the_shortest_target(self):
        state,api,assistant=self.multiple_targets(free=0)
        state.dating.daily_purchase_count=2
        result=run_daily_relationships(assistant,'dating',buy_deco=True)
        actions=[(name,params) for name,params in api.calls
                 if name in ('DatingMessageUpdate','DatingEpisodeClear','DatingMessageReward','DatingApBuy')]
        self.assertEqual([name for name,_ in actions],['DatingApBuy','DatingEpisodeClear'])
        self.assertEqual(actions[1][1]['group_id'],10)
        self.assertEqual((result['actual_stacked_dating'],result['deco_spent']),(1,50))

    def test_stacked_ap_does_not_visit_a_free_only_story(self):
        _,api,assistant=self.multiple_targets(free=0,stack=1)
        assistant.tables.data['DatingCostumeTable'][9].glutalkNewCostume=1
        result=run_daily_relationships(assistant,'dating')
        self.assertEqual(result['actual_stacked_dating'],1)
        self.assertEqual([(name,params['group_id']) for name,params in api.calls
                          if name in ('DatingMessageUpdate','DatingEpisodeClear')],[('DatingEpisodeClear',10)])

    def test_completed_story_post_chat_is_not_a_daily_consumption_target(self):
        state,api,assistant=self.make(free=1,stack=0)
        info=state.dating.episode_info[0]
        info.last_clear_id=8;info.last_message_group_id=915;info.last_message_id=2
        result=run_daily_relationships(assistant,'dating')
        self.assertEqual(result['actual_free_dating'],0)
        self.assertEqual(result['summary']['remaining_free'],1)
        self.assertFalse(any(name in ('DatingMessageUpdate','DatingEpisodeClear','DatingMessageReward') for name,_ in api.calls))

    def test_nested_progress_reports_ap_consumption_without_losing_daily_step_position(self):
        _,_,assistant=self.multiple_targets()
        assistant.daily_checkpoint={'steps':[
            *[dict(name='prior-'+str(index),status='completed') for index in range(5)],
            dict(name='daily_dating',status='running'),
            *[dict(name='later-'+str(index),status='pending') for index in range(10)]]}
        assistant.progress=unittest.mock.Mock()
        run_daily_relationships(assistant,'dating')
        updates=[call.args for call in assistant.progress.call_args_list]
        self.assertTrue(updates)
        self.assertTrue(all((done,total)==(5,16) for done,total,_,_ in updates))
        self.assertIn('已消耗 1 次',updates[-1][2]);self.assertIn('剩余 0 次',updates[-1][2])

    def test_initial_budget_is_durable_before_any_mutation(self):
        state,api,assistant=self.make(free=2,stack=1)
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'checkpoint.json'
            assistant.daily_checkpoint={'steps':[dict(name='daily_dating',status='running')], '_checkpoint_path':str(path)}
            api.client.rows=[]
            assistant.stopped=lambda:True
            result=run_daily_relationships(assistant,'dating',buy_deco=True)
            frozen=json.loads(path.read_text(encoding='utf-8'))['steps'][0]['relationship_state']
            self.assertEqual(frozen['remaining_budget'],dict(free=2,stacked=1,purchases=3))
            self.assertEqual((frozen['initial_free'],frozen['initial_stacked'],frozen['completed_actions']),(2,1,0))
            self.assertTrue(result['summary']['stopped'])
            self.assertFalse(any(n in ('DatingEpisodeClear','DatingMessageUpdate','DatingApBuy') for n,_ in api.calls))

    def test_confirmed_action_survives_read_failure_without_resetting_budget_or_totals(self):
        state,api,assistant=self.make(free=2,stack=0)
        base_call=api.call
        fail=[True]
        def call(name,**parameters):
            if name=='ServerNowTime' and state.balances[41]<2 and fail[0]:
                fail[0]=False
                raise RuntimeError('synthetic later read failure')
            api.client.rows.append(dict(name=name))
            return base_call(name,**parameters)
        api.call=call;api.client.rows=[]
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'checkpoint.json'
            assistant.daily_checkpoint={'steps':[dict(name='daily_dating',status='running')], '_checkpoint_path':str(path)}
            with self.assertRaisesRegex(RuntimeError,'later read failure'):
                run_daily_relationships(assistant,'dating')
            active=json.loads(path.read_text(encoding='utf-8'))['steps'][0]
            self.assertEqual(active['operation_start'],len(api.client.rows))
            self.assertEqual(active['relationship_state']['actual_free_dating'],1)
            self.assertEqual(active['relationship_state']['remaining_budget'],dict(free=1,stacked=0,purchases=0))
            self.assertFalse(assistant.pending)
            # A later regeneration must not enlarge the original run budget.
            state.balances[41]=2
            assistant.daily_checkpoint['steps'][0]=active
            result=run_daily_relationships(assistant,'dating')
            self.assertEqual((result['actual_free_dating'],result['initial_free']),(2,2))
            self.assertEqual(result['summary']['remaining_budget'],dict(free=0,stacked=0,purchases=0))
            self.assertEqual(state.balances[41],1)
            self.assertEqual(sum(n=='DatingEpisodeClear' and p['id']>1 for n,p in api.calls),2)

    def test_purchase_budget_and_coin_total_are_cumulative_across_resume(self):
        state,api,assistant=self.make(free=0,stack=0)
        assistant.daily_checkpoint={'steps':[dict(name='daily_dating',status='running')]}
        api.client.rows=[]
        assistant.stopped=lambda:any(n=='DatingApBuy' for n,_ in api.calls)
        first=run_daily_relationships(assistant,'dating',buy_deco=True)
        self.assertTrue(first['summary']['stopped'])
        saved=assistant.daily_checkpoint['steps'][0]['relationship_state']
        self.assertEqual((saved['deco_spent'],saved['purchased_ap']),(50,1))
        self.assertEqual(saved['remaining_budget'],dict(free=0,stacked=1,purchases=2))
        assistant.stopped=lambda:False
        result=run_daily_relationships(assistant,'dating',buy_deco=True)
        self.assertEqual((result['deco_spent'],result['summary']['purchased_ap'],result['actual_stacked_dating']),(150,3,3))
        self.assertEqual((result['initial_free'],result['initial_stacked']),(0,0))
        self.assertEqual(sum(n=='DatingApBuy' for n,_ in api.calls),3)

    def test_durable_checkpoint_failure_after_charge_requires_reconciliation(self):
        _,api,assistant=self.make(free=2,stack=0)
        assistant.daily_checkpoint={'steps':[dict(name='daily_dating',status='running')]}
        api.client.rows=[]
        def save(checkpoint):
            if checkpoint['steps'][0].get('relationship_state',{}).get('actual_free_dating',0):
                raise OSError('synthetic disk full')
        with patch('assistant_daily._save',side_effect=save),self.assertRaises(WorkflowFailure) as caught:
            run_daily_relationships(assistant,'dating')
        self.assertTrue(caught.exception.reconciliation_required)
        self.assertTrue(assistant.pending)
        self.assertEqual(sum(n=='DatingEpisodeClear' and p['id']>1 for n,p in api.calls),1)


class InstalledRelationshipDailyOptions(unittest.TestCase):
    def test_actual_deco_payment_and_no_friendship_purchase(self):
        from game_catalog import NameCatalog
        options=relationship_daily_options(NameCatalog().tables)
        self.assertEqual(options['dating_purchase_limit'],3)
        self.assertEqual(options['dating_deco_price'],50)
        self.assertEqual(options['dating_deco_prices'],[dict(price_index=0,type=44,id=0,count=50)])
        self.assertFalse(options['friendship_buy_deco_available'])


if __name__=='__main__':unittest.main()
