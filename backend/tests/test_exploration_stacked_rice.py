"""Explicit finite manual hunting rice; raw wallets and local transport only."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import protos_pb2 as pb
from assistant_exploration import (JOURNAL,run_exploration,resume_quest,_battle_binding)
from assistant_service import normalize,AssistantCondition
from exploration_rules import World
from game_catalog import NameCatalog
from game_workflows import WorkflowFailure
from test_exploration_battle import HuntService
import test_exploration_battle as battle_fixture
from test_exploration_manual import parameters


class StackedHuntService(HuntService):
    def __init__(self,catalog,directory):
        super().__init__(catalog,directory)
        self.rice=0;self.stacked=3;self.encounters=[204,205]
        self.wallet_values=dict(gold=1000,free_jewelry=100,medal=5)
        self.wallet_calls=[];self.context_stage=3;self.battle_active=False
        self.reward_gold=0;self.extra_gold=0;self.wrong_order=False;self.fail_post_wallet=False
        self.global_active=False
        self.api.client.managed_refresh_wallet=self.wallet
    def wallet(self,phase):
        if self.battle_active:raise AssertionError('Wallet login inside a battle')
        if self.fail_post_wallet and phase=='exploration_hunting_postcheck':
            raise WorkflowFailure('Injected post-wallet failure',reconciliation_required=True)
        self.wallet_calls.append(phase);self.context_stage=0
        user=pb.UserDBInfo(owner_index=1,free_hunting_ap=self.rice,bonus_hunting_ap=self.stacked,**self.wallet_values)
        self.record('LoginUser',{},pb.LoginUserResponse(user_info=user))
        return user
    def read(self,name,**params):
        if name=='BattleVerifyState'and self.global_active:
            self.calls.append((name,params));return self.record(name,params,pb.BattleVerifyStateResponse(state=1,blue_char_info=[pb.BattleCharDBInfo()]))
        if name=='PackInfo'and self.context_stage==0:self.context_stage=1
        if name=='PackInGameInfo'and self.context_stage==1:self.context_stage=3
        return super().read(name,**params)
    def record(self,name,params,response):
        free=self.rice
        if name=='BattleEnter':
            if self.context_stage!=3:raise AssertionError('Missing PackInfo -> PackInGameInfo after login')
            self.battle_active=True
        if name=='BattleEnd'and self.reward_gold:
            response.reward_bundle.item_info.add(type=4,item_count=self.reward_gold)
        result=super().record(name,params,response)
        if name=='BattleEnd':
            if self.wrong_order:self.rice=free;self.stacked-=1
            else:self.rice=max(0,free-1);self.stacked-=max(0,1-free)
            self.wallet_values['gold']+=self.reward_gold+self.extra_gold
        if name=='BattleExit':self.battle_active=False
        return result


class ExplorationStackedRiceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.catalog=NameCatalog()
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.s=StackedHuntService(self.catalog,self.root/'source')
        self.proofs={};self.defeat=False
        for guard in [patch('socket.socket',side_effect=AssertionError('Offline only')),
            patch('assistant_permanent_combat.run_quest_battle',side_effect=self.battle),
            patch('assistant_permanent_recovery.field_terminal_proof',side_effect=lambda d:self.proofs[str(Path(d).resolve())])]:
            guard.start();self.addCleanup(guard.stop)
    def battle(self,service,quests,row,*,encounter,charge_baseline=None):
        deck=World(service.tables,row.packId).design.rows('BattleDeckTable')[encounter['battle_deck']]
        service.deaths=[]if self.defeat else[i for i in deck.charId if i>0]
        service.outcome=2 if self.defeat else 1
        result=battle_fixture.ExplorationBattleTests.battle(self,service,quests,row,encounter=encounter,charge_baseline=charge_baseline)
        if not service.encounters and encounter['monster_id']!=206:service.encounters=[206]
        return result
    def params(self,**changes):
        limit=dict(stage_id=1,allowed_monster_ids=[204,205,206],max_battles=3,free_rice_cap=0,stacked_rice_cap=3)
        limit.update(changes);return dict(parameters(self.s),hunting_limit=limit)
    def current(self):
        value=StackedHuntService(self.catalog,self.root/'continuation')
        for name in('position','quests','missions','packs','objects','encounters','rice','stacked','deaths','active_hunt_id','wallet_values'):
            setattr(value,name,deepcopy(getattr(self.s,name)))
        return value
    def journal(self,service=None):
        return json.loads(((service or self.s).api.client.directory/JOURNAL).read_text('utf8'))
    def test_explicit_cap_normalizes_and_missing_cap_is_not_added(self):
        p=self.params();self.assertEqual(normalize('exploration_quest',p),p)
        old=self.params();old['hunting_limit'].pop('stacked_rice_cap')
        self.assertEqual(normalize('exploration_quest',old),old)
        for cap in(True,-1,'3',100001):
            with self.subTest(cap=cap),self.assertRaises(AssistantCondition):normalize('exploration_quest',self.params(stacked_rice_cap=cap))
    def test_three_real_source_monsters_use_exactly_three_stacked_and_zero_free(self):
        result=run_exploration(self.s,self.params())
        self.assertFalse(result['incomplete']);self.assertEqual(result['actual_free_rice'],0)
        self.assertEqual(result['actual_stacked_rice'],3);self.assertEqual(self.s.stacked,0)
        self.assertEqual([p['monster_id']for n,p in self.s.calls if n=='BattleEnter'],[204,205,206])
        self.assertTrue(all(set(p)=={'battle_mode','battle_deck','group_id','monster_id'}for n,p in self.s.calls if n=='BattleEnter'))
        for state in self.journal()['battles']:
            self.assertEqual(state['source']['rice_payment'],dict(free=0,stacked=1,total=1))
            self.assertEqual(state['hunting_settlement']['free_spent'],0)
            self.assertEqual(state['hunting_settlement']['stacked_spent'],1)
            _battle_binding(self.s,state)
        self.assertEqual(self.s.context_stage,3);self.assertFalse(self.s.battle_active)
    def test_missing_stacked_authorization_never_reads_wallet_or_spends(self):
        p=self.params();p['hunting_limit'].pop('stacked_rice_cap')
        result=run_exploration(self.s,p)
        self.assertTrue(result['incomplete']);self.assertEqual(self.s.battle_calls,0)
        self.assertEqual(self.s.wallet_calls,[]);self.assertEqual(self.s.stacked,3)
    def test_any_daily_checkpoint_rejects_nonzero_manual_stacked_cap(self):
        self.s.daily_checkpoint=dict(steps=[],budget=dict(free_rice_limit=100,free_rice_spent=0))
        with self.assertRaisesRegex(ValueError,'日常检查点'):run_exploration(self.s,self.params())
        self.assertEqual(self.s.calls,[]);self.assertEqual(self.s.wallet_calls,[])
    def test_stacked_cap_two_stops_before_third_battle(self):
        result=run_exploration(self.s,self.params(stacked_rice_cap=2))
        self.assertTrue(result['incomplete']);self.assertEqual(result['actual_stacked_rice'],2)
        self.assertEqual(result['actual_free_rice'],0);self.assertEqual(self.s.battle_calls,2)
    def test_real_free_first_split_is_reported_separately(self):
        self.s.rice=1
        result=run_exploration(self.s,self.params(free_rice_cap=1,stacked_rice_cap=2))
        self.assertFalse(result['incomplete']);self.assertEqual(result['actual_free_rice'],1)
        self.assertEqual(result['actual_stacked_rice'],2)
        self.assertEqual([(s['hunting_settlement']['free_spent'],s['hunting_settlement']['stacked_spent'])for s in self.journal()['battles']],[(1,0),(0,1),(0,1)])
    def test_zero_free_cap_cannot_bypass_source_free_first_rule(self):
        self.s.rice=1;result=run_exploration(self.s,self.params())
        self.assertTrue(result['incomplete']);self.assertEqual(self.s.battle_calls,0)
    def test_insufficient_current_stacked_wallet_stops_before_battle(self):
        self.s.stacked=0;result=run_exploration(self.s,self.params())
        self.assertTrue(result['incomplete']);self.assertEqual(self.s.battle_calls,0)
    def test_actual_raw_end_gold_rewards_are_allowed_and_bound(self):
        self.s.reward_gold=7;result=run_exploration(self.s,self.params())
        self.assertFalse(result['incomplete']);self.assertEqual(self.s.wallet_values['gold'],1021)
        self.assertEqual([s['hunting_settlement']['wallet_gains']['4']for s in self.journal()['battles']],[7,7,7])
    def test_unrelated_wallet_change_or_wrong_payment_order_fails(self):
        self.s.extra_gold=1
        with self.assertRaisesRegex(ValueError,'钱包扣费'):run_exploration(self.s,self.params())
        self.assertEqual(self.s.battle_calls,1);self.assertIsNotNone(self.journal()['battle'])
    def test_stacked_first_deduction_cannot_pass_free_first_postcheck(self):
        self.s.rice=1;self.s.wrong_order=True
        with self.assertRaisesRegex(ValueError,'钱包扣费'):run_exploration(self.s,self.params(free_rice_cap=1))
        self.assertEqual(self.s.battle_calls,1)
    def test_resume_preserves_cap_and_does_not_recharge_settled_battle(self):
        params=self.params(stacked_rice_cap=2);original=self.s.mutation
        def interrupt(name,**values):
            if name=='SaveUserPosition'and self.s.battle_calls==1:self.s.fail_route=name
            return original(name,**values)
        self.s.mutation=interrupt
        with self.assertRaises(WorkflowFailure):run_exploration(self.s,params)
        self.assertEqual(self.s.battle_calls,1);current=self.current()
        case=dict(name='exploration_quest',parameters=params,evidence=str(self.s.api.client.directory),**self.s.api.client.state_context)
        result=resume_quest(current,case)
        self.assertTrue(result['incomplete']);self.assertEqual(current.battle_calls,1)
        self.assertEqual(current.stacked,1)
        self.assertEqual(result['actual_stacked_rice'],2)
        self.assertEqual(self.journal(current)['parameters']['hunting_limit'],params['hunting_limit'])
        self.assertEqual([p['monster_id']for n,p in current.calls if n=='BattleEnter'],[205])
    def test_post_wallet_failure_recovers_original_battle_without_reopening_it(self):
        params=self.params();self.s.fail_post_wallet=True
        with self.assertRaises(WorkflowFailure):run_exploration(self.s,params)
        self.assertEqual(self.s.battle_calls,1);current=self.current()
        case=dict(name='exploration_quest',parameters=params,evidence=str(self.s.api.client.directory),**self.s.api.client.state_context)
        result=resume_quest(current,case)
        self.assertFalse(result['incomplete'],result);self.assertEqual(current.battle_calls,2)
        self.assertEqual(result['actual_stacked_rice'],3)
        self.assertEqual([p['monster_id']for n,p in current.calls if n=='BattleEnter'],[205,206])
    def test_tampered_raw_pre_wallet_proof_is_rejected(self):
        run_exploration(self.s,self.params());state=self.journal()['battles'][0]
        state['source']['rice_wallet']['wallet']['23']+=1
        with self.assertRaises(ValueError):_battle_binding(self.s,state)
    def test_latest_source_initialization_receipt_cannot_be_replaced_by_an_earlier_equal_one(self):
        run_exploration(self.s,self.params());state=self.journal()['battles'][0]
        rows=json.loads((self.s.api.client.directory/'ledger.private.json').read_text('utf8'))
        row=rows[state['source']['rice_wallet']['start']-1]
        path=self.s.api.client.directory/(row['prefix']+'.response.private.pb')
        changed=pb.ChargeCostInfoResponse.FromString(path.read_bytes());changed.cost_time_info[0].cost_item_info.item_count+=1
        path.write_bytes(changed.SerializeToString())
        with self.assertRaises(ValueError):_battle_binding(self.s,state)
    def test_latest_source_all8_request_rejects_unknown_wire_parameters(self):
        run_exploration(self.s,self.params());state=self.journal()['battles'][0]
        rows=json.loads((self.s.api.client.directory/'ledger.private.json').read_text('utf8'))
        row=rows[state['source']['rice_wallet']['start']-1]
        path=self.s.api.client.directory/(row['prefix']+'.request.private.pb')
        path.write_bytes(path.read_bytes()+b'\xa0\x06\x01')
        with self.assertRaises(ValueError):_battle_binding(self.s,state)
    def test_legal_empty_missing_and_additional_clock_rows_keep_independent_rice_payment(self):
        from assistant_permanent_combat import FIELD_CHARGE_TYPES
        for index,kinds in enumerate(((),(30,),(30,999))):
            with self.subTest(kinds=kinds):
                self.s=StackedHuntService(self.catalog,self.root/('callback-'+str(index)))
                original=self.s.read
                def read(name,**params):
                    if name=='ChargeCostInfo'and params['element_type']==list(FIELD_CHARGE_TYPES):
                        self.s.calls.append((name,params))
                        return self.s.record(name,params,pb.ChargeCostInfoResponse(cost_time_info=[
                            dict(cost_item_info=dict(type=kind,item_count=9 if kind==999 else 0))for kind in kinds]))
                    return original(name,**params)
                self.s.read=read
                result=run_exploration(self.s,self.params())
                self.assertFalse(result['incomplete']);self.assertEqual(result['actual_free_rice'],0)
                self.assertEqual(result['actual_stacked_rice'],3)
                for state in self.journal()['battles']:_battle_binding(self.s,state)
    def test_real_supporter_read_is_bound_to_the_original_mode_and_native_observation(self):
        from exploration_battle_recovery import _receipts
        run_exploration(self.s,self.params());state=self.journal()['battles'][0];child=Path(state['evidence'])
        self.assertEqual(_receipts(child),4)
        rows=json.loads((child/'ledger.private.json').read_text('utf8'))
        row=next(r for r in rows if r['path']=='/SupporterBattleInfo')
        request=pb.SupporterBattleInfoRequest.FromString((child/(row['prefix']+'.request.private.pb')).read_bytes());request.ClearField('seq')
        self.assertEqual(request,pb.SupporterBattleInfoRequest(battle_mode=5))
        self.assertEqual((child/(row['prefix']+'.response.private.pb')).read_bytes(),(child/'combat-observed-supporter.private.pb').read_bytes())
    def test_supporter_wrong_mode_unknown_parameter_response_or_unrelated_route_is_rejected(self):
        from exploration_battle_recovery import _receipts
        run_exploration(self.s,self.params());state=self.journal()['battles'][0];child=Path(state['evidence'])
        ledger=child/'ledger.private.json';rows=json.loads(ledger.read_text('utf8'));row=next(r for r in rows if r['path']=='/SupporterBattleInfo')
        request=child/(row['prefix']+'.request.private.pb');response=child/(row['prefix']+'.response.private.pb')
        originals={p:p.read_bytes()for p in(ledger,request,response)}
        for change in('mode','unknown_request','response','unrelated_route'):
            with self.subTest(change=change):
                if change=='mode':
                    value=pb.SupporterBattleInfoRequest.FromString(originals[request]);value.battle_mode=4
                    request.write_bytes(value.SerializeToString())
                elif change=='unknown_request':request.write_bytes(originals[request]+b'\xa0\x06\x01')
                elif change=='response':response.write_bytes(originals[response]+b'\xa0\x06\x01')
                else:ledger.write_text(json.dumps(rows+[dict(path='/UnrelatedRead',status='returned',decoded=True,transport=dict(http_status=200,error_type=0))]),encoding='utf8')
                try:
                    with self.assertRaises(ValueError):_receipts(child)
                finally:
                    for path,raw in originals.items():path.write_bytes(raw)
    def test_global_active_battle_blocks_login_before_target_pack_query(self):
        self.s.global_active=True
        with self.assertRaisesRegex(ValueError,'其他进行中'):run_exploration(self.s,self.params())
        self.assertEqual(self.s.wallet_calls,[]);self.assertEqual(self.s.battle_calls,0)
        self.assertTrue(any(n=='BattleVerifyState'for n,_ in self.s.calls))


if __name__=='__main__':unittest.main()
